/* eslint-disable react-hooks/rules-of-hooks */
import { beforeEach, describe, expect, mock, test } from 'bun:test'

type Chat = ReturnType<typeof import('./use-chat').useChat>
type Message = Chat['messages'][number]
type Event = { event: string; data: unknown }

let states: unknown[] = []
let refs: Array<{ current: unknown }> = []
let stateIndex = 0
let refIndex = 0
let streamEvents: Event[] = []

const chatStream = mock()
const regenerateStream = mock()
const editMessageStream = mock()
const getConversation = mock()
const agentsApi = {
  startRun: undefined,
  streamRun: undefined,
  chatStream,
  regenerateStream,
  editMessageStream,
  getConversation,
  getMessageVersions: mock(),
  switchMessageVersion: mock(),
}

const reactInternals = { H: null, A: null, T: null, S: null, V: null, recentlyCreatedOwnerStacks: 0 }
mock.module('react', () => ({
  default: { __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: reactInternals },
  __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: reactInternals,
  act: (callback: () => unknown) => callback(),
  useCallback: <T>(callback: T) => callback,
  useMemo: <T>(factory: () => T) => factory(),
  useEffect: () => undefined,
  useRef: <T>(initial: T) => refs[refIndex++] ??= { current: initial },
  useState: <T>(initial: T) => {
    const index = stateIndex++
    if (states[index] === undefined) states[index] = initial
    const setter = (value: T | ((previous: T) => T)) => {
      states[index] = typeof value === 'function'
        ? (value as (previous: T) => T)(states[index] as T)
        : value
    }
    return [states[index] as T, setter] as const
  },
}))

mock.module('@/lib/i18n', () => ({
  useTranslations: (namespace: string) => (key: string) => `${namespace}.${key}`,
}))

mock.module('@/lib/api', () => ({
  agentsApi,
  publicAgentsApi: agentsApi,
  async *parseSSEStream() {
    for (const event of streamEvents) yield event
  },
}))

mock.module('@/lib/api/client', () => ({ getErrorMessage: (key: string) => `api.${key}` }))
mock.module('@/lib/utils/message-converter', () => ({ convertBackendMessages: (messages: Message[]) => messages }))
mock.module('@/lib/utils/tool-result', () => ({
  parseToolResultOutput: (output: unknown) => output,
  extractToolCitationSources: () => [],
  shouldDisplayMediaResultInBody: (output: { hidden?: boolean }) => !output.hidden,
}))

const { getErrorMsgKey, useChat } = await import('./use-chat')

function render(options: Parameters<typeof useChat>[0] = { agentId: 'agent-1' }) {
  stateIndex = 0
  refIndex = 0
  return useChat(options)
}

function ok() {
  return Promise.resolve(new Response())
}

function response(status: number) {
  return Promise.resolve(new Response('{}', { status }))
}

function setMessages(messages: Message[], options: Parameters<typeof useChat>[0] = { agentId: 'agent-1' }) {
  render(options).setMessages(messages)
  return render(options)
}

beforeEach(() => {
  states = []
  refs = []
  stateIndex = 0
  refIndex = 0
  streamEvents = []
  for (const fn of Object.values(agentsApi)) {
    if (typeof fn === 'function') fn.mockReset()
  }
  getConversation.mockResolvedValue({ messages: [] })
})

describe('useChat issue 255 branches', () => {
  test('finalizes batched send progress and ignores hidden media', async () => {
    const frames: FrameRequestCallback[] = []
    const originalWindow = globalThis.window
    const cancelAnimationFrame = mock()
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        requestAnimationFrame: (callback: FrameRequestCallback) => {
          frames.push(callback)
          return frames.length
        },
        cancelAnimationFrame,
      },
    })
    streamEvents = [
      { event: 'rag_start', data: {} },
      { event: 'reasoning_start', data: {} },
      { event: 'reasoning_delta', data: { delta: 'thinking' } },
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', arguments: {} } },
      { event: 'media_result', data: { hidden: true } },
      { event: 'content_delta', data: { delta: 'answer' } },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: ok(), abort: mock() })

    await render().sendMessage('question')
    const result = render()

    expect(cancelAnimationFrame).toHaveBeenCalled()
    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({ type: 'reasoning', text: 'thinking' }))
    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({ type: 'tool-call', state: 'done' }))
    expect(result.messages[1].parts).toContainEqual({ type: 'text', text: 'answer', state: 'done' })
    expect(result.messages[1].parts.some((part) => part.type === 'media-result')).toBe(false)

    Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
  })

  test('maps send HTTP and transport failures to safe user-facing errors', async () => {
    const cases = [
      [401, 'auth.sessionExpired'],
      [404, 'errors.resourceNotFound'],
      [503, 'errors.serverErrorDescription'],
      [418, 'api.requestFailed'],
    ] as const

    for (const [status, errorMessage] of cases) {
      states = []
      refs = []
      const onError = mock()
      chatStream.mockReturnValue({ stream: response(status), abort: mock() })
      await render({ agentId: 'agent-1', onError }).sendMessage('question')
      expect(onError).toHaveBeenCalledWith({ message: errorMessage })
    }

    states = []
    refs = []
    const onError = mock()
    chatStream.mockReturnValue({ stream: Promise.reject(new Error('Failed to fetch')), abort: mock() })
    await render({ agentId: 'agent-1', onError }).sendMessage('question')
    expect(render({ agentId: 'agent-1', onError }).messages[1].metadata?.errorMessage).toBe('errors.networkError')
  })

  test('maps streamed error families and preserves recovery progress', async () => {
    const cases = [
      [{ message: 'Timeout waiting' }, 'errors.timeout'],
      [{ code: 6100, message: 'missing' }, 'errors.modelNotFound'],
      [{ code: 6104, message: 'forbidden' }, 'errors.modelNotAuthorized'],
      [{ code: 2001, message: 'session' }, 'auth.sessionExpired'],
      [{ code: 404, message: 'missing' }, 'errors.resourceNotFound'],
      [{ code: 500, message: 'broken' }, 'errors.serverErrorDescription'],
      [{ message: 'model is not configured' }, 'errors.modelNotConfigured'],
      [{ message: 'A useful backend explanation' }, 'A useful backend explanation'],
      [{ message: 'internal.error_key' }, 'errors.unknown'],
    ]

    for (const [error, expected] of cases) {
      states = []
      refs = []
      streamEvents = [
        { event: 'content_delta', data: { delta: 'partial' } },
        { event: 'error', data: { code: error.code, msg: error.message } },
      ]
      chatStream.mockReturnValue({ stream: ok(), abort: mock() })
      await render().sendMessage('question')
      expect(render().messages[1].metadata?.errorMessage).toBe(expected)
      expect(render().messages[1].metadata?.preservedPartialProgress).toBe(true)
    }
  })

  test('attaches server progress to the running tool call', async () => {
    streamEvents = [
      {
        event: 'tool_call',
        data: { tool_call_id: 'call-1', tool_name: 'mcp_docs_index', arguments: {} },
      },
      {
        event: 'tool_progress',
        data: {
          tool_call_id: 'call-1',
          tool_name: 'mcp_docs_index',
          progress: 2,
          total: 8,
          message: 'indexing',
        },
      },
      // A tick for a call this message never saw carries nothing to render.
      {
        event: 'tool_progress',
        data: { tool_call_id: 'orphan', tool_name: 'other', progress: 1 },
      },
      {
        event: 'tool_result',
        data: {
          tool_call_id: 'call-1',
          tool_name: 'mcp_docs_index',
          result: '{"ok":true}',
          is_error: false,
        },
      },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: ok(), abort: mock() })

    await render().sendMessage('question')
    const parts = render().messages[1].parts
    const toolCalls = parts.filter((part) => part.type === 'tool-call')

    expect(toolCalls).toHaveLength(1)
    expect(toolCalls[0]).toEqual(
      expect.objectContaining({
        type: 'tool-call',
        toolCallId: 'call-1',
        state: 'done',
        progress: { progress: 2, total: 8, message: 'indexing' },
      }),
    )
  })

  test('attaches progress carried by the run envelope', async () => {
    // The worker wraps every loop event in a run envelope; the flat-event test
    // above never exercises that shape, so this pins the real wire form.
    const sequence = (n: number, type: string, payload: unknown) => ({
      run_id: 'run-1',
      sequence: n,
      timestamp: '2026-11-24T00:00:00Z',
      type,
      payload,
    })
    streamEvents = [
      { event: 'run_start', data: sequence(1, 'run_start', { status: 'running' }) },
      {
        event: 'tool_call',
        data: sequence(2, 'tool_call', {
          tool_call_id: 'call-1',
          tool_name: 'mcp_docs_index',
          arguments: {},
        }),
      },
      {
        event: 'tool_progress',
        data: sequence(3, 'tool_progress', {
          tool_call_id: 'call-1',
          tool_name: 'mcp_docs_index',
          progress: 2,
          total: 8,
          message: 'indexing',
        }),
      },
    ]
    chatStream.mockReturnValue({ stream: ok(), abort: mock() })

    await render().sendMessage('question')
    const parts = render().messages[1].parts
    const toolCalls = parts.filter((part) => part.type === 'tool-call')

    expect(toolCalls).toHaveLength(1)
    expect(toolCalls[0]).toEqual(
      expect.objectContaining({
        type: 'tool-call',
        toolCallId: 'call-1',
        progress: { progress: 2, total: 8, message: 'indexing' },
      }),
    )
  })

  test('stops after backend ID recovery and calls stream end once', async () => {
    let reject!: (error: Error) => void
    const blocked = new Promise<Event>((_, rejectPromise) => { reject = rejectPromise })
    const abortError = new Error('aborted')
    abortError.name = 'AbortError'
    const abort = mock(() => reject(abortError))
    const onStreamEnd = mock()
    streamEvents = [
      { event: 'message_start', data: { message_id: 'backend-message' } },
      { event: 'content_delta', data: { delta: 'recoverable' } },
    ]
    chatStream.mockReturnValue({ stream: ok(), abort })

    await render({ agentId: 'agent-1', onStreamEnd }).sendMessage('question')
    const result = render({ agentId: 'agent-1', onStreamEnd })
    void result.stop()

    expect(result.messages[1].id).toBe('backend-message')
    expect(render({ agentId: 'agent-1', onStreamEnd }).status).toBe('idle')
    expect(onStreamEnd).toHaveBeenCalled()
    void blocked.catch(() => undefined)
  })

  test('covers regeneration reasoning, RAG, compression, markers, and recovery', async () => {
    const id = '22222222-2222-2222-2222-222222222222'
    const options = { agentId: 'agent-1', onError: mock(), onStreamEnd: mock() }
    setMessages([{ id, role: 'assistant', parts: [{ type: 'text', text: 'old' }] }] as Message[], options)
    streamEvents = [
      { event: 'message_start', data: { message_id: 'version-2', version_number: 2, version_count: 2 } },
      { event: 'rag_start', data: {} },
      { event: 'reasoning_start', data: {} },
      { event: 'reasoning_delta', data: { delta: 'reason' } },
      { event: 'reasoning_end', data: {} },
      { event: 'rag_context', data: { contexts: [{ document_id: 'doc', document_name: 'Doc', content: 'chunk', kb_id: 'kb', kb_name: 'KB', score: 1 }] } },
      { event: 'compression_start', data: {} },
      { event: 'compression_end', data: { before_tokens: 9, after_tokens: 4 } },
      { event: 'tool_call', data: { tool_call_id: 'a', tool_name: 'o', arguments: {} } },
      { event: 'tool_call', data: { tool_call_id: 'a', tool_name: 'one', arguments: { value: 1 } } },
      { event: 'tool_call', data: { tool_call_id: 'b', tool_name: 'two', arguments: {} } },
      { event: 'tool_result', data: { tool_call_id: 'a', tool_name: 'one', result: 'ok', is_error: false } },
      { event: 'tool_result', data: { tool_call_id: 'b', tool_name: 'two', result: 'bad', is_error: true } },
      { event: 'output_truncated', data: {} },
      { event: 'iteration_cap_reached', data: { content: 'limit' } },
      { event: 'message_end', data: {} },
    ]
    regenerateStream.mockReturnValue({ stream: ok(), abort: mock() })

    await render(options).regenerate(id)
    const parts = render(options).messages[0].parts

    expect(parts).toContainEqual(expect.objectContaining({ type: 'reasoning', text: 'reason', state: 'done' }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'source-document', documentId: 'doc' }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'tool-call', toolCallId: 'b', state: 'error' }))
    expect(parts.filter((part) => part.type === 'tool-call')).toHaveLength(2)
    expect(parts).toContainEqual(expect.objectContaining({
      type: 'tool-call', toolCallId: 'a', toolName: 'one', input: { value: 1 }, state: 'done',
    }))
    expect(parts).toContainEqual({ type: 'truncated' })
    expect(parts).toContainEqual({ type: 'iteration-cap-reached' })
  })

  test('recovers conversation after edit HTTP and transport errors', async () => {
    const id = '11111111-1111-1111-1111-111111111111'
    const recovered = [{ id, role: 'user', parts: [{ type: 'text', text: 'original' }] }] as Message[]
    const options = { agentId: 'agent-1', conversationId: 'conversation-1', onError: mock() }

    for (const failure of [response(503), Promise.reject(new Error('network unavailable'))]) {
      states = []
      refs = []
      render(options).setConversationId('conversation-1')
      setMessages(recovered, options)
      editMessageStream.mockReturnValue({ stream: failure, abort: mock() })
      getConversation.mockResolvedValue({ messages: recovered })
      await render(options).editMessage(id, 'edited')
      expect(getConversation).toHaveBeenCalledWith('conversation-1')
      expect(render(options).status).toBe('idle')
    }
  })

  test('recovers a saved regeneration after HTTP and transport failures', async () => {
    const id = '22222222-2222-2222-2222-222222222222'
    const options = { agentId: 'agent-1', onError: mock() }

    for (const failure of [response(503), Promise.reject(new Error('network unavailable'))]) {
      states = []
      refs = []
      setMessages([{ id, role: 'assistant', parts: [{ type: 'text', text: 'old' }] }] as Message[], options)
      regenerateStream.mockReturnValue({ stream: failure, abort: mock() })
      await render(options).regenerate(id)
      expect(render(options).status).toBe('idle')
      expect(render(options).messages[0].metadata).toMatchObject({ isLoading: false, isError: true })
    }
  })
  test('ignores blank sends and resets visible conversation state', async () => {
    const onConversationChange = mock()
    const options = { agentId: 'agent-1', initialMessages: [{ id: 'initial', role: 'assistant', parts: [{ type: 'text', text: 'welcome' }] }] as Message[], onConversationChange }
    render(options).setConversationId('conversation-1')

    await render(options).sendMessage('   ')
    expect(chatStream).not.toHaveBeenCalled()
    expect(render(options).messages).toHaveLength(1)

    render(options).reset()
    const reset = render(options)
    expect(reset.messages).toHaveLength(1)
    expect(reset.messages[0].id).toBe('initial')
    expect(reset.conversationId).toBeNull()
    expect(reset.status).toBe('idle')
  })

  test('switches to a requested message version and reloads conversation messages', async () => {
    const id = '22222222-2222-2222-2222-222222222222'
    const options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    setMessages([{ id, role: 'assistant', parts: [{ type: 'text', text: 'old' }] }] as Message[], options)
    agentsApi.getMessageVersions.mockResolvedValue([{ id: 'version-1' }, { id: 'version-2' }])
    agentsApi.switchMessageVersion.mockResolvedValue(undefined)
    getConversation.mockResolvedValue({ messages: [{ id: 'reloaded', role: 'assistant', parts: [{ type: 'text', text: 'new version' }] }] })

    await render(options).switchVersion(id, 1)

    expect(agentsApi.getMessageVersions).toHaveBeenCalledWith('agent-1', id)
    expect(agentsApi.switchMessageVersion).toHaveBeenCalledWith('agent-1', id, 'version-2')
    expect(render(options).messages[0].id).toBe('reloaded')
  })

  test('does not switch an out-of-range version or call the switch API', async () => {
    const id = '22222222-2222-2222-2222-222222222222'
    const options = { agentId: 'agent-1' }
    setMessages([{ id, role: 'assistant', parts: [{ type: 'text', text: 'current' }] }] as Message[], options)
    agentsApi.getMessageVersions.mockResolvedValue([{ id: 'version-1' }])

    await render(options).switchVersion(id, 2)

    expect(agentsApi.switchMessageVersion).not.toHaveBeenCalled()
    expect(render(options).messages[0].parts).toEqual([{ type: 'text', text: 'current' }])
  })
  test('exposes stable public error keys', () => {
    expect(getErrorMsgKey({ message: 'ignored', msgKey: 'custom.key' })).toBe('custom.key')
    expect(getErrorMsgKey({ message: 'model_vision_not_supported' })).toBe('modelVisionNotSupported')
    expect(getErrorMsgKey({ code: 6100, message: '' })).toBe('modelNotFound')
    expect(getErrorMsgKey({ code: 6104, message: '' })).toBe('modelNotAuthorized')
    expect(getErrorMsgKey({ code: 6103, message: '' })).toBe('quotaExceeded')
    expect(getErrorMsgKey({ message: 'other' })).toBeUndefined()
  })
})
