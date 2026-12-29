import { describe, expect, it } from 'bun:test'
import {
  convertBackendMessage,
  convertBackendMessages,
  isBackendMessage,
  type BackendMessage,
} from './message-converter'

function message(overrides: Partial<BackendMessage>): BackendMessage {
  return {
    id: 'message-1',
    conversation_id: 'conversation-1',
    role: 'assistant',
    content: 'Hello',
    created_at: '2026-07-19T00:00:00.000Z',
    ...overrides,
  }
}

describe('message converter', () => {
  it('skips system, tool, and empty assistant messages', () => {
    expect(convertBackendMessage(message({ role: 'system' }))).toBeNull()
    expect(convertBackendMessage(message({ role: 'tool' }))).toBeNull()
    expect(convertBackendMessage(message({ content: '', tool_calls: null, steps: null }))).toBeNull()
  })

  it('converts user text, images, and files in order', () => {
    const converted = convertBackendMessage(message({
      role: 'user',
      content: 'See attachments',
      images: [{ type: 'image', url: 'https://example.com/image.png' }],
      file_urls: [{ filename: 'notes.txt', url: 'https://example.com/notes.txt', size: 42, mime_type: 'text/plain' }],
    }))

    expect(converted?.parts).toEqual([
      { type: 'text', text: 'See attachments', state: 'done' },
      { type: 'image', url: 'https://example.com/image.png' },
      { type: 'file', filename: 'notes.txt', url: 'https://example.com/notes.txt', size: 42, mimeType: 'text/plain' },
    ])
  })

  it('restores truncation even when the round has no answer or reasoning', () => {
    const converted = convertBackendMessage(message({ content: '', round_status: 'output_truncated' }))
    expect(converted?.parts).toEqual([{ type: 'truncated' }])
  })

  it('converts assistant reasoning, status, and metadata', () => {
    const converted = convertBackendMessage(message({
      content: 'Partial answer',
      reasoning_content: 'Consider both paths',
      duration_ms: 1250,
      round_status: 'max_iterations_reached',
      is_manually_stopped: true,
      version_number: 2,
      version_count: 3,
    }))

    expect(converted).toMatchObject({
      parts: [
        { type: 'reasoning', text: 'Consider both paths', state: 'done', duration: 1250 },
        { type: 'text', text: 'Partial answer', state: 'done' },
        { type: 'iteration-cap-reached' },
        { type: 'stopped' },
      ],
      metadata: {
        isManuallyStopped: true,
        isError: false,
        roundStatus: 'max_iterations_reached',
        preservedPartialProgress: false,
      },
      versionNumber: 2,
      versionCount: 3,
    })
  })

  it('reconstructs usage and timing metadata from persisted token fields', () => {
    const converted = convertBackendMessage(message({
      token_usage: { prompt: 120, completion: 45, cache_read: 30, cache_creation: 10, total_input: 40 },
      duration_ms: 2000,
      first_token_ms: 300,
    }))

    expect(converted?.metadata).toEqual({
      isManuallyStopped: false,
      isError: false,
      preservedPartialProgress: false,
      usage: {
        prompt_tokens: 120,
        completion_tokens: 45,
        total_tokens: 165,
        cache_read_tokens: 30,
        cache_creation_tokens: 10,
        total_input_tokens: 40,
      },
      timing: {
        first_token_ms: 300,
        duration_ms: 2000,
        tokens_per_second: 22.5,
      },
    })
  })

  it('omits usage/timing metadata when no token usage was recorded', () => {
    const converted = convertBackendMessage(message({ duration_ms: 2000 }))

    expect(converted?.metadata).toEqual({
      isManuallyStopped: false,
      isError: false,
      preservedPartialProgress: false,
    })
    expect(converted?.metadata).not.toHaveProperty('roundStatus')
  })

  it('omits timing.duration_ms when usage was persisted without a duration', () => {
    const converted = convertBackendMessage(message({
      token_usage: { prompt: 120, completion: 45 },
      first_token_ms: 300,
    }))

    expect(converted?.metadata).toEqual({
      isManuallyStopped: false,
      isError: false,
      preservedPartialProgress: false,
      usage: {
        prompt_tokens: 120,
        completion_tokens: 45,
        total_tokens: 165,
        cache_read_tokens: 0,
        cache_creation_tokens: 0,
        total_input_tokens: 120,
      },
      timing: {
        first_token_ms: 300,
        tokens_per_second: null,
      },
    })
    // The renderer types timing.duration_ms as a number; null must never be emitted.
    expect(converted?.metadata?.timing).not.toHaveProperty('duration_ms')
  })

  it('converts ordered assistant steps and their tool results', () => {
    const converted = convertBackendMessage(message({
      content: 'Final answer',
      steps: [
        {
          id: 'tool-step',
          role: 'tool',
          content: JSON.stringify({ answer: 42 }),
          tool_call_id: 'call-1',
          tool_name: 'calculator',
          created_at: '2026-07-19T00:00:02.000Z',
          round_index: 2,
        },
        {
          id: 'assistant-step',
          role: 'assistant',
          content: 'Using calculator',
          reasoning_content: 'Need arithmetic',
          tool_calls: [{ id: 'call-1', name: 'calculate', display_name: 'Calculator', arguments: { expression: '6 * 7' } }],
          created_at: '2026-07-19T00:00:01.000Z',
          round_index: 1,
        },
      ],
    }))
    expect(converted?.parts).toEqual([
      { type: 'reasoning', text: 'Need arithmetic', state: 'done' },
      { type: 'text', text: 'Using calculator', state: 'done' },
      { type: 'tool-call', toolCallId: 'call-1', toolName: 'calculate', toolDisplayName: 'Calculator', input: { expression: '6 * 7' }, state: 'done' },
      { type: 'tool-result', toolCallId: 'call-1', toolName: 'calculator', output: { answer: 42 }, isError: false },
      { type: 'text', text: 'Final answer', state: 'done' },
    ])
  })

  it('restores durable compression events between the corresponding tool steps', () => {
    const converted = convertBackendMessage(message({
      content: 'Done',
      steps: [
        { id: 'one', role: 'assistant', content: 'before', created_at: '2026-07-19T00:00:01Z', round_index: 1 },
        { id: 'two', role: 'assistant', content: 'after', created_at: '2026-07-19T00:00:03Z', round_index: 2 },
      ],
      compression_events: [{ timestamp: '2026-07-19T00:00:02Z', payload: { stage: 'micro', before_tokens: 900, after_tokens: 500 } }],
    }))
    expect(converted?.parts).toEqual([
      { type: 'text', text: 'before', state: 'done' },
      { type: 'task', taskType: 'compression', state: 'completed', info: { stage: 'micro', before_tokens: 900, after_tokens: 500 } },
      { type: 'text', text: 'after', state: 'done' },
      { type: 'text', text: 'Done', state: 'done' },
    ])
  })
  it('places compression events between tool calls and their later results', () => {
    const converted = convertBackendMessage(message({
      content: 'Done',
      steps: [
        {
          id: 'assistant-step',
          role: 'assistant',
          content: 'Calling tool',
          tool_calls: [{ id: 'call-1', name: 'lookup', arguments: {} }],
          created_at: '2026-07-19T00:00:01Z',
          round_index: 1,
        },
        {
          id: 'tool-step',
          role: 'tool',
          content: '{"ok":true}',
          tool_call_id: 'call-1',
          tool_name: 'lookup',
          created_at: '2026-07-19T00:00:03Z',
          round_index: 1,
        },
      ],
      compression_events: [{ timestamp: '2026-07-19T00:00:02Z', payload: { stage: 'micro' } }],
    }))

    expect(converted?.parts.map((part) => part.type)).toEqual([
      'text',
      'tool-call',
      'task',
      'tool-result',
      'text',
    ])
  })

  it('preserves steered assistant rounds as normal non-errored messages alongside canonical user messages', () => {
    const converted = convertBackendMessages([
      message({
        id: 'u-1',
        role: 'user',
        content: 'Check Shanghai weather',
      }),
      message({
        id: 'a-1',
        role: 'assistant',
        content: '',
        round_status: 'steered',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'Checking Shanghai weather',
            tool_calls: [{ id: 'call-1', name: 'web_search', display_name: 'Search', arguments: { query: 'Shanghai' } }],
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
        ],
      }),
      message({
        id: 'u-2',
        role: 'user',
        content: 'What about Beijing?',
        round_role: 'user_input',
      }),
      message({
        id: 'a-2',
        role: 'assistant',
        content: 'Here is the Beijing weather report',
        round_status: 'completed',
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['u-1', 'user'],
      ['a-1', 'assistant'],
      ['u-2', 'user'],
      ['a-2', 'assistant'],
    ])
    expect(converted[1].metadata?.isError).toBe(false)
    expect(converted[1].metadata?.isManuallyStopped).toBe(false)
    expect(converted[1].metadata?.roundStatus).toBe('steered')
    expect(converted[1].parts.some((p) => p.type === 'tool-call')).toBe(true)
    expect(converted[2].parts).toEqual([{ type: 'text', text: 'What about Beijing?', state: 'done' }])
  })

  it('restores legacy nested steering rows read-only at their original timeline position', () => {
    const converted = convertBackendMessages([
      message({
        id: 'u-1',
        role: 'user',
        content: 'Check Shanghai weather',
      }),
      message({
        id: 'a-1',
        content: 'Shanghai is sunny.',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'Checking Shanghai weather',
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
          {
            id: 'steer-1',
            role: 'user',
            round_role: 'user_input',
            content: 'What about Beijing?',
            round_index: 10001,
            created_at: '2026-07-19T00:00:02.000Z',
          },
        ],
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['u-1', 'user'],
      ['a-1:legacy-steer-segment-0', 'assistant'],
      ['steer-1', 'user'],
      ['a-1', 'assistant'],
    ])
    // Work that preceded the steer stays before it.
    expect(converted[1].id).toBe('a-1:legacy-steer-segment-0')
    expect(converted[1].parts).toEqual([{ type: 'text', text: 'Checking Shanghai weather', state: 'done' }])
    expect(converted[1].metadata).toEqual({ readOnly: true })
    expect(converted[1].versionNumber).toBeUndefined()
    expect(converted[1].versionCount).toBeUndefined()
    expect(converted[2].parts).toEqual([{ type: 'text', text: 'What about Beijing?', state: 'done' }])
    expect(converted[2].metadata).toEqual({ readOnly: true })
    expect(converted[2].createdAt?.toISOString()).toBe('2026-07-19T00:00:02.000Z')
    // The final answer and round metadata only live on the last segment.
    expect(converted[3].id).toBe('a-1')
    expect(converted[3].parts).toEqual([{ type: 'text', text: 'Shanghai is sunny.', state: 'done' }])
    expect(converted[3].metadata).toMatchObject({ isError: false, isManuallyStopped: false })
  })

  it('keeps assistant work that followed a legacy steer after the steering row', () => {
    const converted = convertBackendMessages([
      message({
        id: 'a-1',
        content: 'Final answer',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'Searching Shanghai',
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
          {
            id: 'steer-1',
            role: 'user',
            round_role: 'user_input',
            content: 'Also check Beijing',
            round_index: 2,
            created_at: '2026-07-19T00:00:02.000Z',
          },
          {
            id: 'step-2',
            role: 'assistant',
            content: 'Beijing is windy',
            round_index: 3,
            created_at: '2026-07-19T00:00:03.000Z',
          },
        ],
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['a-1:legacy-steer-segment-0', 'assistant'],
      ['steer-1', 'user'],
      ['a-1', 'assistant'],
    ])
    expect(converted.map((m) => m.parts.map((part) => (
      part.type === 'text' ? part.text : part.type
    )))).toEqual([
      ['Searching Shanghai'],
      ['Also check Beijing'],
      ['Beijing is windy', 'Final answer'],
    ])
  })

  it('places a legacy steer by created_at when its offset round_index sorts after later assistant steps', () => {
    const converted = convertBackendMessages([
      message({
        id: 'a-1',
        content: '',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'First assistant step',
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
          {
            id: 'steer-1',
            role: 'user',
            round_role: 'user_input',
            content: 'Steer after the first step',
            round_index: 10001,
            created_at: '2026-07-19T00:00:02.000Z',
          },
          {
            id: 'step-2',
            role: 'assistant',
            content: 'Second assistant step',
            round_index: 3,
            created_at: '2026-07-19T00:00:03.000Z',
          },
        ],
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['a-1:legacy-steer-segment-0', 'assistant'],
      ['steer-1', 'user'],
      ['a-1', 'assistant'],
    ])
    // The steer sits between the two assistant steps even though round_index
    // 10001 sorts after round_index 3.
    expect(converted.map((m) => m.parts.map((part) => (
      part.type === 'text' ? part.text : part.type
    )))).toEqual([
      ['First assistant step'],
      ['Steer after the first step'],
      ['Second assistant step'],
    ])
  })

  it('places a compression event before a legacy steer when it precedes the steer', () => {
    const converted = convertBackendMessages([
      message({
        id: 'a-1',
        content: 'Done',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'First assistant step',
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
          {
            id: 'steer-1',
            role: 'user',
            round_role: 'user_input',
            content: 'Steer after compression',
            round_index: 10001,
            created_at: '2026-07-19T00:00:03.000Z',
          },
          {
            id: 'step-2',
            role: 'assistant',
            content: 'Second assistant step',
            round_index: 3,
            created_at: '2026-07-19T00:00:04.000Z',
          },
        ],
        compression_events: [
          { timestamp: '2026-07-19T00:00:02.000Z', payload: { stage: 'micro' } },
        ],
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['a-1:legacy-steer-segment-0', 'assistant'],
      ['steer-1', 'user'],
      ['a-1', 'assistant'],
    ])
    // Compression at t2 happened before the steer at t3, so it stays ahead of
    // the steer even though it is appended while walking the later step.
    expect(converted.map((m) => m.parts.map((part) => (
      part.type === 'text' ? part.text : part.type
    )))).toEqual([
      ['First assistant step', 'task'],
      ['Steer after compression'],
      ['Second assistant step', 'Done'],
    ])
  })

  it('renders multiple legacy steers in timestamp order when round_index order is reversed', () => {
    const converted = convertBackendMessages([
      message({
        id: 'a-1',
        content: '',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'First assistant step',
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
          {
            id: 'steer-early',
            role: 'user',
            round_role: 'user_input',
            content: 'Early steer',
            // Sorted after steer-late, although it happened first.
            round_index: 10002,
            created_at: '2026-07-19T00:00:02.000Z',
          },
          {
            id: 'step-2',
            role: 'assistant',
            content: 'Second assistant step',
            round_index: 3,
            created_at: '2026-07-19T00:00:03.000Z',
          },
          {
            id: 'steer-late',
            role: 'user',
            round_role: 'user_input',
            content: 'Late steer',
            // Sorted before steer-early, although it happened second.
            round_index: 10001,
            created_at: '2026-07-19T00:00:04.000Z',
          },
          {
            id: 'step-3',
            role: 'assistant',
            content: 'Third assistant step',
            round_index: 5,
            created_at: '2026-07-19T00:00:05.000Z',
          },
        ],
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['a-1:legacy-steer-segment-0', 'assistant'],
      ['steer-early', 'user'],
      ['a-1:legacy-steer-segment-1', 'assistant'],
      ['steer-late', 'user'],
      ['a-1', 'assistant'],
    ])
    expect(converted.map((m) => m.parts.map((part) => (
      part.type === 'text' ? part.text : part.type
    )))).toEqual([
      ['First assistant step'],
      ['Early steer'],
      ['Second assistant step'],
      ['Late steer'],
      ['Third assistant step'],
    ])
  })

  it('keeps legacy steering text identical to a canonical user message from another turn', () => {
    const converted = convertBackendMessages([
      message({
        id: 'u-1',
        role: 'user',
        content: 'Check Shanghai weather',
      }),
      message({
        id: 'a-1',
        content: 'Shanghai is sunny.',
        steps: [
          {
            id: 'steer-1',
            role: 'user',
            round_role: 'user_input',
            content: 'Continue',
            round_index: 10001,
            created_at: '2026-07-19T00:00:02.000Z',
          },
        ],
      }),
      message({
        id: 'u-2',
        role: 'user',
        content: 'Continue',
        round_role: 'user_input',
      }),
      message({
        id: 'a-2',
        content: 'Beijing is windy.',
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['u-1', 'user'],
      ['steer-1', 'user'],
      ['a-1', 'assistant'],
      ['u-2', 'user'],
      ['a-2', 'assistant'],
    ])
  })

  it('skips a nested steering row that is already present as a canonical message', () => {
    const converted = convertBackendMessages([
      message({
        id: 'u-1',
        role: 'user',
        content: 'Check Shanghai weather',
      }),
      message({
        id: 'a-1',
        content: 'Shanghai is sunny.',
        steps: [
          {
            id: 'u-2',
            role: 'user',
            round_role: 'user_input',
            content: 'What about Beijing?',
            round_index: 10001,
            created_at: '2026-07-19T00:00:02.000Z',
          },
        ],
      }),
      message({
        id: 'u-2',
        role: 'user',
        content: 'What about Beijing?',
        round_role: 'user_input',
      }),
      message({
        id: 'a-2',
        content: 'Beijing is windy.',
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['u-1', 'user'],
      ['a-1', 'assistant'],
      ['u-2', 'user'],
      ['a-2', 'assistant'],
    ])
  })

  it('carries the original turn RAG sources onto later split segments that cite them', () => {
    const converted = convertBackendMessages([
      message({
        id: 'u-1',
        role: 'user',
        content: 'Question about Shanghai',
        rag_context: [{
          citation_id: 'doc-cite-1',
          document_id: 'doc-1',
          document_name: 'Guide',
          content: 'Shanghai chunk',
          kb_id: 'kb-1',
        }],
      }),
      message({
        id: 'a-1',
        content: 'Final answer[[cite:doc-cite-1]]',
        steps: [
          {
            id: 'step-1',
            role: 'assistant',
            content: 'Checking sources',
            round_index: 1,
            created_at: '2026-07-19T00:00:01.000Z',
          },
          {
            id: 'steer-1',
            role: 'user',
            round_role: 'user_input',
            content: 'Also check Beijing',
            round_index: 10001,
            created_at: '2026-07-19T00:00:02.000Z',
          },
        ],
      }),
    ])

    expect(converted.map((m) => [m.id, m.role])).toEqual([
      ['u-1', 'user'],
      ['a-1:legacy-steer-segment-0', 'assistant'],
      ['steer-1', 'user'],
      ['a-1', 'assistant'],
    ])
    // The retrieval task stays on the first segment only.
    expect(converted[1].parts.some((part) => part.type === 'task' && part.taskType === 'rag')).toBe(true)
    expect(converted[3].parts.some((part) => part.type === 'task' && part.taskType === 'rag')).toBe(false)
    // The final answer cites a source from the original user turn, so the
    // source part must be resolvable inside the final segment.
    expect(converted[3].parts).toContainEqual({
      type: 'text',
      text: 'Final answer[[cite:doc-cite-1]]',
      state: 'done',
    })
    const finalSources = converted[3].parts.filter((part) => part.type === 'source-document')
    expect(finalSources).toHaveLength(1)
    expect(finalSources[0]).toMatchObject({
      type: 'source-document',
      sourceId: 'doc-cite-1',
      documentId: 'doc-1',
      documentName: 'Guide',
      content: 'Shanghai chunk',
    })
  })

  it('restores citation sources from persisted Agentic tool results', () => {
    const converted = convertBackendMessage(message({
      content: 'Cited answer[[cite:web_result_1]]',
      steps: [
        {
          id: 'assistant-step',
          role: 'assistant',
          tool_calls: [{ id: 'web-call', name: 'web_search', arguments: { query: 'latest' } }],
          created_at: '2026-07-19T00:00:01.000Z',
          round_index: 1,
        },
        {
          id: 'tool-step',
          role: 'tool',
          content: JSON.stringify({
            success: true,
            results: [{
              citation_id: 'web_result_1',
              title: 'Latest result',
              url: 'https://example.test/latest',
              content: 'Current information',
            }],
          }),
          tool_call_id: 'web-call',
          tool_name: 'web_search',
          created_at: '2026-07-19T00:00:02.000Z',
          round_index: 2,
        },
      ],
    }))

    expect(converted?.parts).toContainEqual({
      type: 'source-url',
      sourceId: 'web_result_1',
      title: 'Latest result',
      url: 'https://example.test/latest',
      snippet: 'Current information',
    })
  })

  it('reconstructs multiple persisted iterations and keeps the final answer last', () => {
    const converted = convertBackendMessage(message({
      content: 'Final answer',
      reasoning_content: 'Final reasoning',
      steps: [
        {
          id: 'assistant-step-1',
          role: 'assistant',
          content: 'Answer A',
          reasoning_content: 'Reasoning A',
          tool_calls: [{ id: 'call-a', name: 'lookup', arguments: { q: 'a' } }],
          duration_ms: 100,
          created_at: '2026-07-19T00:00:01.000Z',
          round_index: 1,
        },
        {
          id: 'tool-step-1',
          role: 'tool',
          content: JSON.stringify({ result: 'A' }),
          tool_call_id: 'call-a',
          tool_name: 'lookup',
          created_at: '2026-07-19T00:00:02.000Z',
          round_index: 2,
        },
        {
          id: 'assistant-step-2',
          role: 'assistant',
          content: 'Answer B',
          reasoning_content: 'Reasoning B',
          tool_calls: [{ id: 'call-b', name: 'lookup', arguments: { q: 'b' } }],
          duration_ms: 200,
          created_at: '2026-07-19T00:00:03.000Z',
          round_index: 3,
        },
        {
          id: 'tool-step-2',
          role: 'tool',
          content: JSON.stringify({ result: 'B' }),
          tool_call_id: 'call-b',
          tool_name: 'lookup',
          created_at: '2026-07-19T00:00:04.000Z',
          round_index: 4,
        },
      ],
    }))

    expect(converted?.parts.map((part) => part.type)).toEqual([
      'reasoning',
      'text',
      'tool-call',
      'tool-result',
      'reasoning',
      'text',
      'tool-call',
      'tool-result',
      'reasoning',
      'text',
    ])
    expect(converted?.parts.filter((part) => part.type === 'reasoning').map((part) => part.text)).toEqual([
      'Reasoning A',
      'Reasoning B',
      'Final reasoning',
    ])
    expect(converted?.parts.filter((part) => part.type === 'tool-call').map((part) => part.toolCallId)).toEqual([
      'call-a',
      'call-b',
    ])
    expect(converted?.parts.filter((part) => part.type === 'text').map((part) => part.text)).toEqual([
      'Answer A',
      'Answer B',
      'Final answer',
    ])
  })

  it('maps per-step duration_ms onto step reasoning parts', () => {
    const converted = convertBackendMessage(message({
      content: 'Final answer',
      duration_ms: 5000,
      steps: [
        {
          id: 'step-1',
          role: 'assistant',
          content: '',
          reasoning_content: 'First reasoning round',
          duration_ms: 1200,
          created_at: '2026-07-19T00:00:00.000Z',
        },
        {
          id: 'step-2',
          role: 'assistant',
          content: 'Interim text',
          reasoning_content: 'Second reasoning round',
          created_at: '2026-07-19T00:00:01.000Z',
        },
      ],
    }))

    expect(converted?.parts).toEqual([
      { type: 'reasoning', text: 'First reasoning round', state: 'done', duration: 1200 },
      // Last step with no explicit duration: anchored at final created_at +
      // duration_ms (streaming flow), 00:00:00 + 5000ms − 00:00:01 = 4000ms.
      { type: 'reasoning', text: 'Second reasoning round', state: 'done', duration: 4000 },
      { type: 'text', text: 'Interim text', state: 'done' },
      { type: 'text', text: 'Final answer', state: 'done' },
    ])
  })

  it('falls back to created_at deltas when steps lack duration_ms', () => {
    const converted = convertBackendMessage(message({
      content: 'Final answer',
      created_at: '2026-07-19T00:00:06.000Z',
      steps: [
        {
          id: 'step-1',
          role: 'assistant',
          content: '',
          reasoning_content: 'First reasoning round',
          created_at: '2026-07-19T00:00:01.000Z',
        },
        {
          id: 'step-2',
          role: 'assistant',
          content: 'Interim text',
          reasoning_content: 'Second reasoning round',
          created_at: '2026-07-19T00:00:04.000Z',
        },
      ],
    }))

    expect(converted?.parts).toEqual([
      { type: 'reasoning', text: 'First reasoning round', state: 'done', duration: 3000 },
      { type: 'reasoning', text: 'Second reasoning round', state: 'done', duration: 2000 },
      { type: 'text', text: 'Interim text', state: 'done' },
      { type: 'text', text: 'Final answer', state: 'done' },
    ])
  })

  it('renders media results from assistant step traces', () => {
    const output = {
      kind: 'media.image',
      success: true,
      images: [{ image: { url: 'https://example.com/step.png' } }],
    }
    const converted = convertBackendMessage(message({
      content: '',
      steps: [
        {
          id: 'assistant-step',
          role: 'assistant',
          content: '',
          tool_calls: [{ id: 'call-1', name: 'generate_image', arguments: {} }],
          created_at: '2026-07-19T00:00:01.000Z',
        },
        {
          id: 'tool-step',
          role: 'tool',
          content: JSON.stringify(output),
          tool_call_id: 'call-1',
          created_at: '2026-07-19T00:00:02.000Z',
        },
      ],
    }))

    expect(converted?.parts).toEqual([
      { type: 'tool-call', toolCallId: 'call-1', toolName: 'generate_image', toolDisplayName: undefined, input: {}, state: 'done' },
      { type: 'media-result', output },
    ])
  })

  it('attaches failed legacy tool results and marks their calls as errors', () => {
    const converted = convertBackendMessages([
      message({
        tool_calls: [{ id: 'call-1', name: 'search', arguments: { query: 'test' } }],
      }),
      message({
        id: 'tool-result',
        role: 'tool',
        content: JSON.stringify({ success: false, error: 'Unavailable' }),
        tool_call_id: 'call-1',
        tool_name: 'search',
      }),
    ])

    expect(converted[0].parts).toEqual([
      { type: 'text', text: 'Hello', state: 'done' },
      { type: 'tool-call', toolCallId: 'call-1', toolName: 'search', toolDisplayName: undefined, input: { query: 'test' }, state: 'error' },
      { type: 'tool-result', toolCallId: 'call-1', toolName: 'search', output: { success: false, error: 'Unavailable' }, isError: true },
    ])
  })

  it('renders successful media tool results as media parts', () => {
    const converted = convertBackendMessages([
      message({
        tool_calls: [{ id: 'call-1', name: 'generate_image', arguments: {} }],
      }),
      message({
        id: 'tool-result',
        role: 'tool',
        content: JSON.stringify({
          kind: 'media.image',
          success: true,
          prompt: 'a cat',
          images: [{ image: { url: 'https://example.com/cat.png' } }],
        }),
        tool_call_id: 'call-1',
      }),
    ])

    expect(converted[0].parts.at(-1)).toEqual({
      type: 'media-result',
      output: {
        kind: 'media.image',
        success: true,
        prompt: 'a cat',
        images: [{ image: { url: 'https://example.com/cat.png' } }],
      },
    })
    expect(converted[0].parts.some((part) => part.type === 'tool-result')).toBe(false)
  })

  it('aggregates RAG chunks onto the next assistant response', () => {
    const converted = convertBackendMessages([
      message({
        role: 'user',
        content: 'Question',
        rag_context: [
          { document_id: 'doc-1', document_name: 'Guide', content: 'First chunk', kb_id: 'kb-1', score: 0.4 },
          { document_id: 'doc-1', document_name: 'Guide', content: 'Second chunk', kb_id: 'kb-1', kb_name: 'Docs', score: 0.9 },
          { document_id: 'doc-2', document_name: 'FAQ', content: 'Other answer' },
        ],
      }),
      message({ id: 'assistant-1', content: 'Answer' }),
      message({ id: 'assistant-2', content: 'Follow-up' }),
    ])

    expect(converted[1].parts.slice(-2)).toEqual([
      {
        type: 'source-document',
        sourceId: 'doc-1',
        documentId: 'doc-1',
        documentName: 'Guide',
        content: 'First chunk\n\nSecond chunk',
        metadata: { kb_id: 'kb-1', kb_name: undefined, score: 0.9 },
      },
      {
        type: 'source-document',
        sourceId: 'doc-2',
        documentId: 'doc-2',
        documentName: 'FAQ',
        content: 'Other answer',
        metadata: { kb_id: undefined, kb_name: undefined, score: undefined },
      },
    ])
    expect(converted[2].parts.some((part) => part.type === 'source-document')).toBe(false)
  })

  it('marks error metadata and preserved partial progress', () => {
    const converted = convertBackendMessage(message({
      content: 'Provider unavailable',
      reasoning_content: 'Partial reasoning',
      round_status: 'error',
    }))

    expect(converted?.metadata).toEqual({
      isManuallyStopped: false,
      isError: true,
      roundStatus: 'error',
      preservedPartialProgress: true,
      errorMessage: 'Provider unavailable',
    })
  })

  it('prefers the persisted run error over partial content', () => {
    const converted = convertBackendMessage(message({
      content: 'Partial answer',
      reasoning_content: 'Partial reasoning',
      round_status: 'error',
      run_id: 'run-42',
      error_code: 'ProviderError',
      error_message: 'Provider unavailable',
      error_detail: 'ProviderError: Connection error.',
    }))

    expect(converted?.metadata).toMatchObject({
      isError: true,
      preservedPartialProgress: true,
      runId: 'run-42',
      errorCode: 'ProviderError',
      errorMessage: 'Provider unavailable',
      errorDetail: 'ProviderError: Connection error.',
    })
  })

  it('keeps empty failed assistant turns so the historical error diagnostic renders', () => {
    // A failure before content/reasoning/steps were persisted must not be
    // dropped: the UI renders the error banner from metadata alone.
    const converted = convertBackendMessage(message({
      content: null,
      reasoning_content: null,
      tool_calls: null,
      steps: null,
      round_status: 'error',
    }))

    expect(converted).not.toBeNull()
    expect(converted).toMatchObject({
      role: 'assistant',
      parts: [],
      metadata: { isError: true, errorMessage: undefined, preservedPartialProgress: false },
    })
  })

  it('propagates linked_activity_id into metadata.linkedActivityId', () => {
    const assistant = convertBackendMessage(message({
      content: 'Background task finished',
      linked_activity_id: 'activity-42',
    }))
    expect(assistant?.metadata).toMatchObject({ linkedActivityId: 'activity-42' })

    const user = convertBackendMessage(message({
      role: 'user',
      content: 'Start the task',
      linked_activity_id: 'activity-43',
    }))
    expect(user?.metadata).toEqual({ linkedActivityId: 'activity-43' })
  })

  it('recognizes only message-shaped objects', () => {
    expect(isBackendMessage(message({}))).toBe(true)
    expect(isBackendMessage(null)).toBe(false)
    expect(isBackendMessage({ id: 'message-1', role: 'assistant' })).toBe(false)
  })
})
