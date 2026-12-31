import { beforeAll, beforeEach, describe, expect, it, mock } from 'bun:test'

type StateSetter<T> = (value: T | ((previous: T) => T)) => void

type HookOptions = {
  agentId: string
  conversationId?: string
  variables?: Record<string, unknown>
  onConversationChange?: (id: string) => void
  onError?: (error: { code?: number; message: string }) => void
  onStreamStart?: () => void
  onStreamEnd?: () => void
  api?: import('./use-chat').ChatStreamApi
  initialMessages?: ChatMessage[]
}

type HookResult = ReturnType<typeof import('./use-chat').useChat>
type ChatMessage = HookResult['messages'][number]

let stateSlots: unknown[] = []
let refSlots: Array<{ current: unknown }> = []
let stateIndex = 0
let refIndex = 0
let options: HookOptions
let result: HookResult
let useChat: typeof import('./use-chat').useChat
let messagePartsFromRunSnapshot: typeof import('./use-chat').messagePartsFromRunSnapshot
let renderScheduled = false
let renderWaiters: Array<() => void> = []
type StreamEvent = { event: string; data: unknown }
type StreamEventSource = StreamEvent | Promise<StreamEvent> | (() => Promise<StreamEvent>)
let streamEvents: StreamEventSource[] = []

const chatStream = mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
const editMessageStream = mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
const regenerateStream = mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
const getConversation = mock(() => Promise.resolve({ messages: [] }))
const getMessageVersions = mock(() => Promise.resolve<Array<{ id: string }>>([]))
const switchMessageVersion = mock(() => Promise.resolve())
const getRunStatus = mock(() => Promise.resolve())
const getRunSnapshot = mock(() => Promise.resolve(undefined))
const getRunEvents = mock(() => Promise.resolve([]))
const streamRun = mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
const postRunInput = mock(() => Promise.resolve())
const postRunAnswer = mock(() => Promise.resolve({ status: 'queued' }))
const stopRun = mock(() => Promise.resolve())
const agentsApi = {
  chatStream,
  startRun: undefined,
  streamRun,
  editMessageStream,
  regenerateStream,
  getConversation,
  getMessageVersions,
  switchMessageVersion,
  getRunStatus,
  getRunSnapshot,
  getRunEvents,
  postRunInput,
  postRunAnswer,
  stopRun,
}

mock.module('@/lib/api', () => ({
  agentsApi,
  publicAgentsApi: agentsApi,
  async *parseSSEStream() {
    for (const event of streamEvents) {
      yield await (typeof event === 'function' ? event() : event)
    }
  },
}))

mock.module('@/lib/api/client', () => ({
  getErrorMessage: (key: string) => `api.${key}`,
}))

mock.module('@/lib/utils/message-converter', () => ({
  convertBackendMessages: (messages: ChatMessage[]) => messages,
}))

mock.module('@/lib/utils/tool-result', () => ({
  parseToolResultOutput: (output: unknown) => output,
  extractToolCitationSources: (toolName: string, output: unknown) => {
    const results = toolName === 'web_search' && output && typeof output === 'object' && 'results' in output && Array.isArray(output.results)
      ? output.results
      : []
    return results.flatMap((result) => (
      result && typeof result === 'object' && 'citation_id' in result && typeof result.citation_id === 'string'
        ? [{
            type: 'url' as const,
            citationId: result.citation_id,
            title: 'title' in result && typeof result.title === 'string' ? result.title : undefined,
            content: 'content' in result && typeof result.content === 'string' ? result.content : undefined,
            url: 'url' in result && typeof result.url === 'string' ? result.url : undefined,
          }]
        : []
    ))
  },
  shouldDisplayMediaResultInBody: () => true,
}))

function renderHookHarness() {
  stateIndex = 0
  refIndex = 0
  // This deliberately drives the mocked React dispatcher rather than rendering a component.
  // eslint-disable-next-line react-hooks/rules-of-hooks
  result = useChat(options)
}

function scheduleRender() {
  if (renderScheduled) return
  renderScheduled = true
  queueMicrotask(() => {
    renderScheduled = false
    renderHookHarness()
    const waiters = renderWaiters
    renderWaiters = []
    for (const resolve of waiters) resolve()
  })
}

const reactInternals = { H: null, A: null, T: null, S: null, V: null, recentlyCreatedOwnerStacks: 0 }
const reactHelpers = {
  __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: reactInternals,
  createElement: () => null,
  act: (callback: () => unknown) => callback(),
  createContext: () => ({ Provider: () => null, Consumer: () => null }),
  forwardRef: (component: unknown) => component,
  memo: (component: unknown) => component,
  useContext: () => ({}),
  useEffect: () => undefined,
  useLayoutEffect: () => undefined,
  useMemo: <T>(factory: () => T) => factory(),
}

mock.module('react', () => ({
  default: reactHelpers,
  ...reactHelpers,
  useState<T>(initial: T): [T, StateSetter<T>] {
    const index = stateIndex++
    if (stateSlots.length <= index) stateSlots[index] = initial
    return [
      stateSlots[index] as T,
      (value) => {
        const previous = stateSlots[index] as T
        stateSlots[index] = typeof value === 'function'
          ? (value as (current: T) => T)(previous)
          : value
        scheduleRender()
      },
    ]
  },
  useRef<T>(initial: T) {
    const index = refIndex++
    if (!refSlots[index]) refSlots[index] = { current: initial }
    return refSlots[index] as { current: T }
  },
  useCallback<T>(callback: T) {
    return callback
  },
}))

mock.module('@/lib/i18n', () => ({
  useTranslations: (namespace: string) => (key: string) => `${namespace}.${key}`,
}))

beforeAll(async () => {
  ;({ useChat, messagePartsFromRunSnapshot } = await import('./use-chat'))
})

beforeEach(() => {
  stateSlots = []
  refSlots = []
  renderWaiters = []
  for (const apiMock of [
    chatStream,
    editMessageStream,
    regenerateStream,
    getConversation,
    getMessageVersions,
    switchMessageVersion,
    getRunStatus,
    getRunSnapshot,
    getRunEvents,
    streamRun,
    postRunInput,
    postRunAnswer,
    stopRun,
  ]) apiMock.mockReset()

  getConversation.mockResolvedValue({ messages: [] })
  getMessageVersions.mockResolvedValue([])
  switchMessageVersion.mockResolvedValue()
  getRunEvents.mockResolvedValue([])
  postRunInput.mockResolvedValue({ status: 'running' })
  postRunAnswer.mockResolvedValue({ status: 'queued' })
  stopRun.mockResolvedValue({ status: 'stopping' })
  streamEvents = []
  options = { agentId: 'agent-1' }
  renderHookHarness()
})

function deferred<T>() {
  return Promise.withResolvers<T>()
}

async function flush() {
  await Promise.resolve()
  await Promise.resolve()
}

function waitForRender(): Promise<void> {
  const waiter = Promise.withResolvers<void>()
  renderWaiters.push(waiter.resolve)
  return waiter.promise
}

async function waitForParts(predicate: (parts: ChatMessage['parts']) => boolean) {
  while (!predicate(result.messages[1]?.parts ?? [])) {
    await waitForRender()
  }
}

describe('useChat', () => {
  it('does not probe run state without an active conversation', () => {
    renderHookHarness()
    result.refreshConversationState()
    expect(getRunStatus).not.toHaveBeenCalled()
    expect(getConversation).not.toHaveBeenCalled()
  })

  it('converts a durable run snapshot into ordered display parts', () => {
    expect(messagePartsFromRunSnapshot({
      run_id: 'run-1',
      stream_epoch: 'epoch-1',
      through_sequence: 7,
      parts: [
        { type: 'text', text: 'answer' },
        { type: 'reasoning', text: 'reasoning', state: 'done' },
        {
          type: 'tool_call',
          payload: {
            tool_call_id: 'tool-1',
            tool_name: 'lookup',
            arguments: { q: 'x' },
          },
        },
        {
          type: 'tool_result',
          payload: {
            tool_call_id: 'tool-1',
            tool_name: 'lookup',
            result: { ok: true },
          },
        },
      ],
    })).toEqual([
      { type: 'text', text: 'answer' },
      { type: 'reasoning', text: 'reasoning', state: 'done' },
      {
        type: 'tool-call',
        toolCallId: 'tool-1',
        toolName: 'lookup',
        toolDisplayName: undefined,
        input: { q: 'x' },
        state: 'running',
      },
      {
        type: 'tool-result',
        toolCallId: 'tool-1',
        toolName: 'lookup',
        output: { ok: true },
        isError: false,
      },
    ])
  })

  it('rebuilds tool-derived citation sources when hydrating a run snapshot', () => {
    expect(messagePartsFromRunSnapshot({
      run_id: 'run-1',
      stream_epoch: 'epoch-1',
      through_sequence: 4,
      parts: [
        { type: 'text', text: 'answer ' },
        {
          type: 'tool_call',
          payload: {
            tool_call_id: 'tool-1',
            tool_name: 'web_search',
            arguments: { query: 'news' },
          },
        },
        {
          type: 'tool_result',
          payload: {
            tool_call_id: 'tool-1',
            tool_name: 'web_search',
            result: {
              results: [{
                citation_id: 'web-1',
                url: 'https://example.test/article',
                title: 'Article',
                content: 'snippet',
              }],
            },
          },
        },
        { type: 'text', text: '[citation:web-1]' },
      ],
    })).toEqual([
      { type: 'text', text: 'answer ' },
      {
        type: 'tool-call',
        toolCallId: 'tool-1',
        toolName: 'web_search',
        toolDisplayName: undefined,
        input: { query: 'news' },
        state: 'running',
      },
      {
        type: 'tool-result',
        toolCallId: 'tool-1',
        toolName: 'web_search',
        output: {
          results: [{
            citation_id: 'web-1',
            url: 'https://example.test/article',
            title: 'Article',
            content: 'snippet',
          }],
        },
        isError: false,
      },
      {
        type: 'source-url',
        sourceId: 'web-1',
        url: 'https://example.test/article',
        title: 'Article',
        snippet: 'snippet',
      },
      { type: 'text', text: '[citation:web-1]' },
    ])
  })

  it('does not duplicate snapshot citation sources already present as rag contexts', () => {
    const parts = messagePartsFromRunSnapshot({
      run_id: 'run-1',
      stream_epoch: 'epoch-1',
      through_sequence: 2,
      parts: [
        {
          type: 'rag_context',
          payload: {
            contexts: [{ citation_id: 'web-1', document_id: 'doc-1', document_name: 'Doc', content: 'text' }],
          },
        },
        {
          type: 'tool_result',
          payload: {
            tool_call_id: 'tool-1',
            tool_name: 'web_search',
            result: { results: [{ citation_id: 'web-1', url: 'https://example.test/article' }] },
          },
        },
      ],
    })

    expect(parts.filter((part) => part.type === 'source-document' || part.type === 'source-url'))
      .toEqual([{
        type: 'source-document',
        sourceId: 'web-1',
        documentId: 'doc-1',
        documentName: 'Doc',
        content: 'text',
      }])
  })

  it('merges a snapshot compression pair into one completed timeline task', () => {
    expect(messagePartsFromRunSnapshot({
      run_id: 'run-1',
      stream_epoch: 'epoch-1',
      through_sequence: 2,
      parts: [
        { type: 'compression_start', payload: { trigger: 'context_limit' } },
        { type: 'compression_end', payload: { tokens_saved: 120 } },
      ],
    })).toEqual([{
      type: 'task',
      taskType: 'compression',
      state: 'completed',
      info: { tokens_saved: 120 },
    }])
  })

  it('keeps RAG citation metadata when hydrating a run snapshot', () => {
    expect(messagePartsFromRunSnapshot({
      run_id: 'run-1',
      stream_epoch: 'epoch-1',
      through_sequence: 1,
      parts: [{
        type: 'rag_context',
        payload: {
          contexts: [{
            citation_id: 'cite-1',
            kb_id: 'kb-1',
            kb_name: 'Handbook',
            document_id: 'doc-1',
            document_name: 'Doc',
            content: 'text',
            score: 0.87,
          }],
        },
      }],
    })).toEqual([{
      type: 'source-document',
      sourceId: 'cite-1',
      documentId: 'doc-1',
      documentName: 'Doc',
      content: 'text',
      metadata: { kb_id: 'kb-1', kb_name: 'Handbook', score: 0.87 },
    }])
  })

  it('rebuilds a partial message from a stored cursor and follows later SSE events', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 3 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      const later = deferred<StreamEvent>()
      const envelope = (sequence: number, type: string, payload: Record<string, unknown>) => ({
        event: type,
        data: { run_id: 'run-1', sequence, timestamp: '2026-12-10T00:00:00Z', message_id: 'assistant-1', type, payload },
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({ messages: [], active_run_id: 'run-1' })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = [
        envelope(1, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
        envelope(2, 'content_delta', { delta: 'prefix ' }),
        later.promise,
      ]
      options = {
        agentId: 'agent-1',
        conversationId: 'conversation-1',
        initialMessages: [{ id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'prefix ' }] }],
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()
      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 0)
      later.resolve(envelope(3, 'content_delta', { delta: 'continued' }))
      await new Promise(resolve => setTimeout(resolve, 25))
      for (let i = 0; i < 5; i += 1) await flush()
      const assistants = result.messages.filter(message => message.role === 'assistant')
      expect(assistants).toHaveLength(1)
      expect(assistants[0].parts).toContainEqual({ type: 'text', text: 'prefix continued', state: 'streaming' })
      expect(result.runStatus).toBe('running')
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('keeps persisted earlier rounds once while replaying the active round', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 8 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      const hold = deferred<StreamEvent>()
      const event = (sequence: number, messageId: string, type: string, payload: Record<string, unknown>) => ({
        event: type,
        data: { run_id: 'run-1', sequence, timestamp: '2026-12-10T00:00:00Z', message_id: messageId, type, payload },
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-2' })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = [
        event(1, 'assistant-1', 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
        event(2, 'assistant-1', 'content_delta', { delta: 'first round' }),
        event(3, 'assistant-1', 'message_end', {}),
        event(4, 'assistant-2', 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-2' }),
        event(5, 'assistant-2', 'content_delta', { delta: 'second round' }),
        hold.promise,
      ]
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages: [
        { id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'first round' }] },
        { id: 'assistant-2', role: 'assistant', parts: [{ type: 'text', text: 'second round' }] },
      ] }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      await new Promise(resolve => setTimeout(resolve, 30))
      const assistants = result.messages.filter(message => message.role === 'assistant')
      expect(assistants).toHaveLength(2)
      expect(assistants[0].parts).toEqual([{ type: 'text', text: 'first round' }])
      expect(assistants[1].parts).toContainEqual({ type: 'text', text: 'second round', state: 'streaming' })
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('reports missing replay history instead of waiting indefinitely', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 8 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({ messages: [], active_run_id: 'run-1' })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = [{ event: 'resync_required', data: { reason: 'event_buffer_unavailable' } }]
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()
      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 0)
      expect(getConversation).toHaveBeenCalledWith('conversation-1')
      expect(result.status).toBe('idle')
      expect(result.messages.find(message => message.role === 'assistant')?.metadata).toMatchObject({
        isError: true,
        errorMessage: 'errors.runRecoveryUnavailable',
        isLoading: false,
      })
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('reconciles authoritative history when resync leaves no active run', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 8 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({
        messages: [{ id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'authoritative' }] }],
        active_run_id: null,
        updated_at: '2026-12-10T00:00:05Z',
      })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = [{ event: 'resync_required', data: { reason: 'event_buffer_unavailable' } }]
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 16; i += 1) await flush()

      expect(getConversation).toHaveBeenCalledWith('conversation-1')
      expect(result.status).toBe('idle')
      expect(result.runId).toBeNull()
      expect(result.error).toBeNull()
      expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({
        type: 'text', text: 'authoritative',
      })
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('keeps a run failure reported by authoritative history after a resync', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 8 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({
        messages: [{
          id: 'assistant-1',
          role: 'assistant',
          parts: [{ type: 'text', text: 'partial' }],
          metadata: { isError: true, errorMessage: 'provider exploded', runId: 'run-1' },
        }],
        active_run_id: null,
        updated_at: '2026-12-10T00:00:05Z',
      })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = [{ event: 'resync_required', data: { reason: 'event_buffer_unavailable' } }]
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 16; i += 1) await flush()

      expect(result.error).toBeNull()
      expect(result.messages.find((message) => message.id === 'assistant-1')?.metadata).toMatchObject({
        isError: true,
        errorMessage: 'provider exploded',
      })
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('does not let a stale resync detail replace a newer run', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    const staleDetail = deferred<{ messages: ChatMessage[]; active_run_id: null; updated_at: string }>()
    const hold = deferred<Response>()
    const startRun = mock(async () => ({
      run_id: 'run-2',
      conversation_id: 'conversation-1',
      user_message_id: 'user-2',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-2/stream',
    }))
    try {
      let streamCalls = 0
      streamRun.mockImplementation(() => {
        streamCalls += 1
        return streamCalls === 1
          ? { stream: Promise.resolve(new Response()), abort: mock() }
          : { stream: hold.promise, abort: mock() }
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockReturnValue(staleDetail.promise)
      streamEvents = [{ event: 'resync_required', data: { reason: 'event_buffer_unavailable' } }]
      options = {
        agentId: 'agent-1',
        conversationId: 'conversation-1',
        api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()
      expect(getConversation).toHaveBeenCalledWith('conversation-1')

      const sending = result.sendMessage('next')
      for (let i = 0; i < 8; i += 1) await flush()
      expect(result.runId).toBe('run-2')

      staleDetail.resolve({
        messages: [{
          id: 'assistant-old',
          role: 'assistant',
          parts: [{ type: 'text', text: 'old answer' }],
        }],
        active_run_id: null,
        updated_at: '2026-12-10T00:00:09Z',
      })
      for (let i = 0; i < 12; i += 1) await flush()

      expect(result.runId).toBe('run-2')
      expect(result.status).toBe('loading')
      expect(result.messages.some((message) => message.parts.some(
        (part) => part.type === 'text' && part.text === 'old answer',
      ))).toBe(false)
      void sending
    } finally {
      result.reset()
      hold.resolve(new Response())
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('reconciles history before advancing the snapshot cursor', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({
        runId: 'run-1', lastSequence: 5, streamEpoch: 'epoch-1',
      })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      const hang = deferred<Response>()
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 5,
        parts: [{ type: 'text', text: 'snapshot answer' }],
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({
        messages: [
          { id: 'user-accepted', role: 'user', parts: [{ type: 'text', text: 'steering round' }] },
          { id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'snapshot answer' }] },
        ],
      })
      streamRun.mockReturnValue({ stream: hang.promise, abort: mock() })
      streamEvents = []
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      expect(getConversation).toHaveBeenCalledWith('conversation-1')
      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 5, 5, 'epoch-1')
      expect(result.messages.some((message) => message.id === 'user-accepted')).toBe(true)
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('does not overlay a partial snapshot over the final reply from history', async () => {
    const originalWindow = globalThis.window
    const storageKey = 'clouisle:agent-run:agent-1:conversation-1'
    const storage = new Map<string, string>([
      [storageKey, JSON.stringify({ runId: 'run-1', lastSequence: 5, streamEpoch: 'epoch-1' })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 5,
        parts: [{ type: 'text', text: 'partial' }],
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'completed', canonical_message_id: 'assistant-1' })
      getConversation
        .mockResolvedValueOnce({
          messages: [{
            id: 'assistant-1',
            role: 'assistant',
            parts: [{ type: 'text', text: 'final' }],
            metadata: { roundStatus: 'completed' },
          }],
          updated_at: '2026-12-10T00:00:05Z',
        })
        .mockRejectedValue(new Error('history unavailable'))
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = []
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 16; i += 1) await flush()

      const assistant = result.messages.find((message) => message.id === 'assistant-1')
      expect(assistant?.parts).toContainEqual({ type: 'text', text: 'final' })
      expect(assistant?.metadata?.isLoading).not.toBe(true)
      // The failed final read keeps the run snapshot for a later retry.
      expect(result.runId).toBe('run-1')
      expect(storage.has(storageKey)).toBe(true)
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('sends a stored cursor only together with its stream epoch', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({
        runId: 'run-1', lastSequence: 8, streamEpoch: 'epoch-1',
      })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      const hang = deferred<Response>()
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running' })
      streamRun.mockReturnValue({ stream: hang.promise, abort: mock() })
      streamEvents = []
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 0, 8, 'epoch-1')
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('retries a hydrated run when the status read fails', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({
        runId: 'run-1', lastSequence: 3, streamEpoch: 'epoch-1',
      })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 3,
        parts: [{ type: 'text', text: 'partial' }],
      })
      getRunStatus
        .mockRejectedValueOnce(new Error('status unavailable'))
        .mockResolvedValueOnce({ id: 'run-1', status: 'completed', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({
        messages: [{ id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'final' }] }],
        updated_at: '2026-12-10T00:00:05Z',
      })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = []
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()
      expect(getRunStatus).toHaveBeenCalledTimes(1)
      expect(result.status).toBe('idle')

      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      expect(getRunStatus).toHaveBeenCalledTimes(2)
      expect(result.runId).toBeNull()
      expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({
        type: 'text', text: 'final',
      })
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('keeps the run and cursor while the closing history read retries', async () => {
    const originalWindow = globalThis.window
    const originalSetTimeout = globalThis.setTimeout
    const retryTimers: Array<() => void> = []
    globalThis.setTimeout = ((callback: () => void) => {
      retryTimers.push(callback)
      return 1
    }) as typeof setTimeout
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus
        .mockResolvedValueOnce({ id: 'run-1', status: 'running' })
        .mockResolvedValue({ id: 'run-1', status: 'completed' })
      getConversation
        .mockRejectedValueOnce(new Error('history unavailable'))
        .mockResolvedValue({
          messages: [{ id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'final' }] }],
          updated_at: '2026-12-10T00:00:05Z',
        })
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      streamEvents = []
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      expect(getConversation).toHaveBeenCalledTimes(1)
      expect(result.runId).toBe('run-1')
      expect(storage.has('clouisle:agent-run:agent-1:conversation-1')).toBe(true)

      expect(retryTimers).toHaveLength(1)
      retryTimers.shift()?.()
      for (let i = 0; i < 12; i += 1) await flush()

      expect(getConversation).toHaveBeenCalledTimes(2)
      expect(result.runId).toBeNull()
      expect(storage.has('clouisle:agent-run:agent-1:conversation-1')).toBe(false)
      expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({
        type: 'text', text: 'final',
      })
    } finally {
      result.reset()
      globalThis.setTimeout = originalSetTimeout
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('recovers acknowledged steering rounds before advancing the snapshot cursor', async () => {
    const originalWindow = globalThis.window
    const originalSetTimeout = globalThis.setTimeout
    globalThis.setTimeout = (() => 1) as unknown as typeof setTimeout
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    try {
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({ messages: [], updated_at: '2026-12-10T00:00:05Z' })
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 5,
        parts: [{ type: 'text', text: 'snapshot answer' }],
      })
      let steerRequestId = ''
      getRunEvents.mockImplementation(async () => (steerRequestId
        ? [{
            run_id: 'run-1',
            sequence: 3,
            timestamp: '2026-12-10T00:00:01Z',
            type: 'input_accepted',
            payload: {
              request_id: steerRequestId,
              content: 'steer',
              kind: 'steer',
              user_message_id: 'user-steer',
              message_id: 'assistant-1',
            },
          }]
        : []))
      options = {
        agentId: 'agent-1',
        api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      const sending = result.sendMessage('first')
      for (let i = 0; i < 16; i += 1) await flush()
      expect(result.status).toBe('streaming')

      await result.sendMessage('steer')
      steerRequestId = postRunInput.mock.calls[0]?.[2]?.request_id as string
      expect(steerRequestId).toBeTruthy()
      expect(result.pendingRunInputs).toHaveLength(1)

      result.reconnect()
      for (let i = 0; i < 20; i += 1) await flush()

      expect(getRunEvents).toHaveBeenCalledWith('agent-1', 'run-1', 0)
      expect(result.pendingRunInputs).toHaveLength(0)
      const recoveredIndices = result.messages
        .map((message, index) => message.id === 'user-steer' ? index : -1)
        .filter((index) => index >= 0)
      const assistantIndex = result.messages.findIndex((message) => message.id === 'assistant-1')
      expect(recoveredIndices).toHaveLength(1)
      expect(assistantIndex).toBeGreaterThan(0)
      expect(recoveredIndices[0]).toBe(assistantIndex - 1)
      expect(streamRun.mock.calls[streamRun.mock.calls.length - 1])
        .toEqual(['agent-1', 'run-1', 5, 5, 'epoch-1'])
      void sending
    } finally {
      result.reset()
      globalThis.setTimeout = originalSetTimeout
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('keeps the snapshot overlay for a running round whose persisted row is not finalized', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({
        runId: 'run-1', lastSequence: 5, streamEpoch: 'epoch-1',
      })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      const hang = deferred<Response>()
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 5,
        parts: [{ type: 'text', text: 'snapshot answer' }],
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({
        messages: [{
          id: 'assistant-1',
          role: 'assistant',
          parts: [{ type: 'text', text: 'partial from history' }],
        }],
        updated_at: '2026-12-10T00:00:05Z',
      })
      streamRun.mockReturnValue({ stream: hang.promise, abort: mock() })
      streamEvents = []
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      const assistant = result.messages.find((message) => message.id === 'assistant-1')
      expect(assistant?.parts.some((part) => part.type === 'text' && part.text === 'snapshot answer')).toBe(true)
      expect(assistant?.parts.some((part) => part.type === 'text' && part.text === 'partial from history')).toBe(false)
      expect(assistant?.metadata?.isLoading).toBe(true)
      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 5, 5, 'epoch-1')
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('does not apply recovered acknowledgments after switching conversations', async () => {
    const originalWindow = globalThis.window
    const originalSetTimeout = globalThis.setTimeout
    globalThis.setTimeout = (() => 1) as unknown as typeof setTimeout
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    const runEvents = deferred<Array<{
      run_id: string
      sequence: number
      timestamp: string
      type: string
      payload: Record<string, unknown>
    }>>()
    const eventsRequested = deferred<void>()
    try {
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({ messages: [], updated_at: '2026-12-10T00:00:05Z' })
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 5,
        parts: [{ type: 'text', text: 'snapshot answer' }],
      })
      getRunEvents.mockImplementation(() => {
        eventsRequested.resolve()
        return runEvents.promise
      })
      options = {
        agentId: 'agent-1',
        api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      const sending = result.sendMessage('first')
      for (let i = 0; i < 16; i += 1) await flush()

      await result.sendMessage('steer')
      const steerRequestId = postRunInput.mock.calls[0]?.[2]?.request_id as string
      expect(steerRequestId).toBeTruthy()
      expect(result.pendingRunInputs).toHaveLength(1)

      result.reconnect()
      await eventsRequested.promise
      result.setConversationId('conversation-2')
      for (let i = 0; i < 4; i += 1) await flush()

      runEvents.resolve([{
        run_id: 'run-1',
        sequence: 3,
        timestamp: '2026-12-10T00:00:01Z',
        type: 'input_accepted',
        payload: {
          request_id: steerRequestId,
          content: 'steer',
          kind: 'steer',
          user_message_id: 'user-steer',
        },
      }])
      for (let i = 0; i < 12; i += 1) await flush()

      expect(result.conversationId).toBe('conversation-2')
      expect(result.messages.some((message) => message.id === 'user-steer')).toBe(false)
      expect(result.pendingRunInputs).toHaveLength(1)
      void sending
    } finally {
      result.reset()
      globalThis.setTimeout = originalSetTimeout
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('keeps a queued steering round when its acknowledgment cannot be recovered', async () => {
    const originalWindow = globalThis.window
    const originalSetTimeout = globalThis.setTimeout
    globalThis.setTimeout = (() => 1) as unknown as typeof setTimeout
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    try {
      streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({ messages: [], updated_at: '2026-12-10T00:00:05Z' })
      getRunSnapshot.mockResolvedValue({
        run_id: 'run-1',
        message_id: 'assistant-1',
        stream_epoch: 'epoch-1',
        through_sequence: 5,
        parts: [{ type: 'text', text: 'snapshot answer' }],
      })
      getRunEvents.mockResolvedValue([])
      options = {
        agentId: 'agent-1',
        api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      const sending = result.sendMessage('first')
      for (let i = 0; i < 16; i += 1) await flush()

      await result.sendMessage('steer')
      expect(result.pendingRunInputs).toHaveLength(1)

      result.reconnect()
      for (let i = 0; i < 20; i += 1) await flush()

      expect(result.pendingRunInputs).toHaveLength(1)
      // Replay from zero so the skipped acknowledgment is delivered instead.
      expect(streamRun.mock.calls[streamRun.mock.calls.length - 1])
        .toEqual(['agent-1', 'run-1', 0, 5, 'epoch-1'])
      void sending
    } finally {
      result.reset()
      globalThis.setTimeout = originalSetTimeout
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('accepts the first epoch of a new run after the previous run ended', async () => {
    const userId = '11111111-1111-1111-1111-111111111111'
    const onError = mock()
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    const envelope = (
      runId: string,
      sequence: number,
      epoch: string,
      type: string,
      payload: Record<string, unknown>,
      messageId?: string,
    ) => ({
      event: type,
      data: {
        run_id: runId,
        sequence,
        timestamp: '2026-12-10T00:00:00Z',
        stream_epoch: epoch,
        ...(messageId ? { message_id: messageId } : {}),
        type,
        payload,
      },
    })
    options = {
      agentId: 'agent-1',
      initialMessages: [{ id: userId, role: 'user', parts: [{ type: 'text', text: 'first' }] }],
      api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
      onError,
    }
    stateSlots = []
    refSlots = []
    renderHookHarness()
    streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    streamEvents = [
      envelope('run-1', 1, 'epoch-a', 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }, 'assistant-1'),
      envelope('run-1', 2, 'epoch-a', 'content_delta', { delta: 'first answer' }, 'assistant-1'),
      envelope('run-1', 3, 'epoch-a', 'run_end', { status: 'completed', message_id: 'assistant-1' }, 'assistant-1'),
    ]
    await result.sendMessage('first')
    for (let i = 0; i < 6; i += 1) await flush()
    expect(result.runId).toBeNull()

    streamEvents = [
      envelope('run-2', 1, 'epoch-b', 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-2' }, 'assistant-2'),
      envelope('run-2', 2, 'epoch-b', 'content_delta', { delta: 'second answer' }, 'assistant-2'),
      envelope('run-2', 3, 'epoch-b', 'run_end', { status: 'completed', message_id: 'assistant-2' }, 'assistant-2'),
    ]
    getConversation.mockResolvedValue({
      messages: [
        { id: userId, role: 'user', parts: [{ type: 'text', text: 'edited' }] },
        { id: 'assistant-2', role: 'assistant', parts: [{ type: 'text', text: 'second answer' }] },
      ],
    })
    await result.editMessage(userId, 'edited')
    for (let i = 0; i < 6; i += 1) await flush()

    expect(onError).not.toHaveBeenCalled()
    expect(result.error).toBeNull()
    expect(result.messages.some((message) => (
      message.parts.some((part) => part.type === 'text' && part.text === 'second answer')
    ))).toBe(true)
  })

  it('moves through loading and streaming before finalizing the conversation', async () => {
    const response = deferred<Response>()
    const releaseStream = deferred<StreamEvent>()
    const onConversationChange = mock()
    const onStreamStart = mock()
    const onStreamEnd = mock()
    options = { agentId: 'agent-1', onConversationChange, onStreamStart, onStreamEnd }
    renderHookHarness()

    chatStream.mockReturnValue({
      stream: response.promise,
      abort: mock(),
    })

    const sending = result.sendMessage('  Hello  ')
    await flush()
    expect(result.status).toBe('loading')
    expect(result.isLoading).toBe(true)
    expect(result.messages.map((message) => message.role)).toEqual(['user', 'assistant'])
    expect(result.messages[0].parts[0]).toMatchObject({ type: 'text', text: 'Hello' })

    const terminalData = {
      version_number: 2,
      version_count: 3,
      usage: {
        prompt_tokens: 1200,
        completion_tokens: 34,
        total_tokens: 1234,
        cache_read_tokens: 900,
        cache_creation_tokens: 100,
      },
      timing: { first_token_ms: 250, duration_ms: 1234, tokens_per_second: 12.5 },
    }

    streamEvents = [
      { event: 'message_start', data: { conversation_id: 'conversation-1', message_id: 'message-1', user_message_id: 'user-message-1' } },
      { event: 'content_delta', data: { delta: 'Hi there' } },
      releaseStream.promise,
      { event: 'message_end', data: terminalData },
    ]
    response.resolve(new Response())
    await flush()

    expect(result.status).toBe('streaming')
    expect(result.isStreaming).toBe(true)
    expect(onStreamStart).toHaveBeenCalledTimes(1)

    releaseStream.resolve({ event: 'message_end', data: terminalData })
    await sending

    expect(result.status).toBe('idle')
    expect(result.conversationId).toBe('conversation-1')
    expect(onConversationChange).toHaveBeenCalledWith('conversation-1')
    expect(onStreamEnd).toHaveBeenCalledTimes(1)
    expect(result.messages[0].id).toBe('user-message-1')
    expect(result.messages[1]).toMatchObject({
      id: 'message-1',
      versionNumber: 2,
      versionCount: 3,
      metadata: {
        isLoading: false,
        isError: false,
        usage: terminalData.usage,
        timing: terminalData.timing,
      },
    })
    expect(result.messages[1].parts).toContainEqual({ type: 'text', text: 'Hi there', state: 'done' })
  })

  it('notifies stream end once when a steer opens a second round', async () => {
    const onStreamEnd = mock()
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    const envelope = (
      sequence: number,
      type: string,
      payload: Record<string, unknown>,
      messageId?: string,
    ) => ({
      event: type,
      data: {
        run_id: 'run-1',
        sequence,
        timestamp: '2026-12-10T00:00:00Z',
        type,
        payload,
        ...(messageId ? { message_id: messageId } : {}),
      },
    })
    options = {
      agentId: 'agent-1',
      onStreamEnd,
      api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
    }
    stateSlots = []
    refSlots = []
    renderHookHarness()
    streamRun.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    streamEvents = [
      envelope(1, 'message_start', { conversation_id: 'conversation-1' }, 'assistant-1'),
      envelope(2, 'content_delta', { delta: 'first round' }, 'assistant-1'),
      envelope(3, 'message_end', {}, 'assistant-1'),
      envelope(4, 'message_start', { conversation_id: 'conversation-1' }, 'assistant-2'),
      envelope(5, 'content_delta', { delta: 'steered round' }, 'assistant-2'),
      envelope(6, 'run_end', { status: 'completed' }, 'assistant-2'),
    ]

    await result.sendMessage('first')
    for (let i = 0; i < 8; i += 1) await flush()

    expect(onStreamEnd).toHaveBeenCalledTimes(1)
    expect(result.runId).toBeNull()
  })

  it('keeps the originating run stream live so no duplicate subscription opens', async () => {
    const hold = deferred<Response>()
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    options = {
      agentId: 'agent-1',
      api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
    }
    stateSlots = []
    refSlots = []
    renderHookHarness()
    streamRun.mockReturnValue({ stream: hold.promise, abort: mock() })
    try {
      const sending = result.sendMessage('hello')
      for (let i = 0; i < 12; i += 1) await flush()
      expect(result.runId).toBe('run-1')

      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      expect(getRunSnapshot).not.toHaveBeenCalled()
      expect(streamRun).toHaveBeenCalledTimes(1)
      void sending
    } finally {
      result.reset()
      hold.resolve(new Response())
      for (let i = 0; i < 4; i += 1) await flush()
    }
  })

  it('does not let a superseded subscription clear the live run feed', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    const lingering = deferred<StreamEvent>()
    const hold = deferred<Response>()
    const startRun = mock(async () => ({
      run_id: 'run-2',
      conversation_id: 'conversation-1',
      user_message_id: 'user-2',
      status: 'running' as const,
      stream_url: '/agents/agent-1/chat/runs/run-2/stream',
    }))
    try {
      let streamCalls = 0
      streamRun.mockImplementation(() => {
        streamCalls += 1
        return streamCalls === 1
          ? { stream: Promise.resolve(new Response()), abort: mock() }
          : { stream: hold.promise, abort: mock() }
      })
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
      getConversation.mockResolvedValue({ messages: [], updated_at: '2026-12-10T00:00:05Z' })
      streamEvents = [
        { event: 'resync_required', data: { reason: 'event_buffer_unavailable' } },
        lingering.promise,
      ]
      options = {
        agentId: 'agent-1',
        conversationId: 'conversation-1',
        api: { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>,
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 16; i += 1) await flush()
      expect(result.runId).toBeNull()
      expect(result.status).toBe('idle')

      const sending = result.sendMessage('next')
      for (let i = 0; i < 12; i += 1) await flush()
      expect(result.runId).toBe('run-2')

      // The aborted subscription settles late, after the new run owns the feed.
      lingering.reject(new Error('socket closed'))
      for (let i = 0; i < 8; i += 1) await flush()

      const streamsAfterReplacement = streamRun.mock.calls.length
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()
      expect(streamRun.mock.calls.length).toBe(streamsAfterReplacement)
      void sending
    } finally {
      result.reset()
      hold.resolve(new Response())
      for (let i = 0; i < 4; i += 1) await flush()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('exposes the waiting ask_user interaction and resumes it with an explicit skip', async () => {
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>) => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', type, payload },
    })
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'queued' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    // The consumed stream resolves and replays the waiting events; the
    // hand-over subscription after the waiting status stays open (never
    // settles) so the hook keeps waiting for the resume instead of retrying.
    const hang = deferred<Response>()
    const streamRun = mock(() => {
      if (streamRun.mock.calls.length === 1) {
        return { stream: Promise.resolve(new Response()), abort: mock() }
      }
      return { stream: hang.promise, abort: mock() }
    })
    const durableApi = {
      ...agentsApi,
      startRun,
      streamRun,
    } as unknown as NonNullable<HookOptions['api']>
    options = { agentId: 'agent-1', api: durableApi }
    renderHookHarness()

    const questions = {
      questions: [
        { id: 'deploy_to', question: 'Where to deploy?', options: ['cloud', 'local'], required: true },
        { id: 'region', question: 'Which region?', required: false },
      ],
    }
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1', user_message_id: 'user-1' }),
      runEvent(3, 'tool_call', {
        tool_call_id: 'call-ask',
        tool_name: 'ask_user',
        tool_display_name: 'Ask user',
        arguments: questions,
      }),
      runEvent(4, 'run_status', {
        status: 'waiting',
        pending_tool_call_id: 'call-ask',
        pending_tool_name: 'ask_user',
        pending_tool_input: questions,
      }),
    ]

    const sending = result.sendMessage('deploy it')
    // Let the durable start, the consumed event stream, and the waiting
    // status settle before asserting the exposed interaction state.
    for (let i = 0; i < 20; i += 1) await flush()
    renderHookHarness()

    expect(result.runStatus).toBe('waiting')
    expect(result.pendingAskUserToolCallId).toBe('call-ask')
    expect(result.messages[1].parts).toContainEqual({
      type: 'tool-call',
      toolCallId: 'call-ask',
      toolName: 'ask_user',
      toolDisplayName: 'Ask user',
      input: questions,
      state: 'pending',
    })

    await result.submitAskUser('call-ask', { answers: {}, skipped: true })

    expect(postRunAnswer).toHaveBeenCalledWith('agent-1', 'run-1', {
      tool_call_id: 'call-ask',
      answers: {},
      skipped: true,
    })
    expect(result.pendingAskUserToolCallId).toBeNull()
    void sending
  })

  it('restores a waiting ask_user interaction from the persisted run snapshot', async () => {
    const storage = new Map<string, string>()
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      },
    })
    try {
      const hang = deferred<Response>()
      const streamRun = mock(() => ({ stream: hang.promise, abort: mock() }))
      const durableApi = {
        ...agentsApi,
        streamRun,
        getRunStatus,
      } as unknown as NonNullable<HookOptions['api']>
      const pendingInput = {
        questions: [{ id: 'target', question: 'Where?', options: ['cloud'], required: true }],
      }
      getRunStatus.mockResolvedValue({
        id: 'run-1',
        agent_id: 'agent-1',
        conversation_id: 'conversation-1',
        mode: 'send',
        status: 'waiting',
        pending_tool_call_id: 'call-ask',
        pending_tool_name: 'ask_user',
        pending_tool_input: pendingInput,
      })

      storage.set(
        'clouisle:agent-run:agent-1:conversation-1',
        JSON.stringify({ runId: 'run-1', lastSequence: 4 }),
      )
      options = { agentId: 'agent-1', conversationId: 'conversation-1', api: durableApi }
      renderHookHarness()
      result.setConversationId('conversation-1')
      await flush()

      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()

      expect(getRunStatus).toHaveBeenCalledWith('agent-1', 'run-1')
      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 0)
      expect(result.runStatus).toBe('waiting')
      expect(result.pendingAskUserToolCallId).toBe('call-ask')
      renderHookHarness()
      const assistant = result.messages.find((message) => message.role === 'assistant')
      expect(assistant).toMatchObject({
        id: 'assistant-run-run-1',
        metadata: { isLoading: true },
      })
      expect(assistant?.parts).toContainEqual({
        type: 'tool-call',
        toolCallId: 'call-ask',
        toolName: 'ask_user',
        toolDisplayName: 'ask_user',
        input: pendingInput,
        state: 'pending',
      })
    } finally {
      Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: originalWindow,
      })
    }
  })
  it('reuses an existing trailing loading placeholder message instead of appending a duplicate', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1',
        agent_id: 'agent-1',
        conversation_id: 'conversation-1',
        mode: 'send',
        status: 'running',
        canonical_message_id: 'canonical-msg-1',
      })
      const initialMessages = [
        { id: 'u1', role: 'user' as const, parts: [{ type: 'text' as const, text: 'hello' }] },
        { id: 'assistant-run-run-1', role: 'assistant' as const, parts: [], metadata: { isLoading: true } },
      ]
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()

      renderHookHarness()
      const assistantMessages = result.messages.filter((message) => message.role === 'assistant')
      expect(assistantMessages).toHaveLength(1)
      expect(assistantMessages[0].id).toBe('assistant-run-run-1')
    } finally {
      result.reset()

      Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: originalWindow,
      })
    }
  })
  it('replaces the previous version when reconnecting to a regeneration', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1', agent_id: 'agent-1', conversation_id: 'conversation-1',
        mode: 'regenerate', status: 'running', source_message_id: 'version-3',
        canonical_message_id: 'version-4',
        canonical_version_number: 5, canonical_version_count: 5,
      })
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages: [
        { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        { id: 'version-3', role: 'assistant', parts: [{ type: 'text', text: 'old answer' }], versionNumber: 3, versionCount: 4 },
      ] }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()
      renderHookHarness()
      const assistants = result.messages.filter((message) => message.role === 'assistant')
      expect(assistants).toHaveLength(1)
      expect(assistants[0].id).toBe('version-4')
      expect(assistants[0].parts).not.toContainEqual({ type: 'text', text: 'old answer' })
      expect(assistants[0].versionNumber).toBe(5)
      expect(assistants[0].versionCount).toBe(5)
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
  it('preserves canonical version metadata when a reconnected regeneration fails', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1', agent_id: 'agent-1', conversation_id: 'conversation-1',
        mode: 'regenerate', status: 'running', source_message_id: 'version-3',
        canonical_message_id: 'version-4',
        canonical_version_number: 5, canonical_version_count: 5,
      })
      streamEvents = [
        { event: 'error', data: { msg: 'Provider error' } },
        { event: 'run_end', data: { status: 'failed', msg: 'Provider error' } },
      ]
      streamRun.mockImplementation(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages: [
        { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        { id: 'version-3', role: 'assistant', parts: [{ type: 'text', text: 'old answer' }], versionNumber: 3, versionCount: 4 },
      ] }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 6; i += 1) await flush()
      renderHookHarness()
      const assistants = result.messages.filter((message) => message.role === 'assistant')
      expect(assistants).toHaveLength(1)
      expect(assistants[0].id).toBe('version-4')
      expect(assistants[0].metadata?.isError).toBe(true)
      expect(assistants[0].versionNumber).toBe(5)
      expect(assistants[0].versionCount).toBe(5)
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
  it('does not copy source version counts onto a new canonical message before message_start', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1', agent_id: 'agent-1', conversation_id: 'conversation-1',
        mode: 'regenerate', status: 'running', source_message_id: 'version-3',
        canonical_message_id: 'version-4',
      })
      streamEvents = [
        { event: 'error', data: { msg: 'Provider error' } },
        { event: 'run_end', data: { status: 'failed', msg: 'Provider error' } },
      ]
      streamRun.mockImplementation(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages: [
        { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        { id: 'version-3', role: 'assistant', parts: [{ type: 'text', text: 'old answer' }], versionNumber: 3, versionCount: 4 },
      ] }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 6; i += 1) await flush()
      renderHookHarness()
      const assistants = result.messages.filter((message) => message.role === 'assistant')
      expect(assistants).toHaveLength(1)
      expect(assistants[0].id).toBe('version-4')
      expect(assistants[0].versionNumber).toBeUndefined()
      expect(assistants[0].versionCount).toBeUndefined()
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
  it('updates version metadata from replayed message_start and preserves source versions for in-place retry', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: { sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      } },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1', agent_id: 'agent-1', conversation_id: 'conversation-1',
        mode: 'regenerate', status: 'running', source_message_id: 'version-3',
        canonical_message_id: 'version-3',
      })
      streamEvents = [
        {
          event: 'message_start',
          data: {
            conversation_id: 'conversation-1',
            message_id: 'version-3',
            version_number: 3,
            version_count: 4,
          },
        },
        { event: 'error', data: { msg: 'Provider error' } },
        { event: 'run_end', data: { status: 'failed', msg: 'Provider error' } },
      ]
      streamRun.mockImplementation(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages: [
        { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        { id: 'version-3', role: 'assistant', parts: [{ type: 'text', text: 'errored answer' }], versionNumber: 3, versionCount: 4 },
      ] }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 6; i += 1) await flush()
      renderHookHarness()
      const assistants = result.messages.filter((message) => message.role === 'assistant')
      expect(assistants).toHaveLength(1)
      expect(assistants[0].id).toBe('version-3')
      expect(assistants[0].versionNumber).toBe(3)
      expect(assistants[0].versionCount).toBe(4)
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
  it('continues streaming incoming events on reconnected session', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1',
        agent_id: 'agent-1',
        conversation_id: 'conversation-1',
        mode: 'send',
        status: 'running',
        canonical_message_id: 'canonical-msg-1',
      })
      const initialMessages = [
        { id: 'u1', role: 'user' as const, parts: [{ type: 'text' as const, text: 'hello' }] },
        { id: 'canonical-msg-1', role: 'assistant' as const, parts: [{ type: 'text' as const, text: 'Initial ' }], metadata: { isLoading: true } },
      ]
      streamRun.mockImplementation(() => ({
        stream: Promise.resolve({
          ok: true,
          status: 200,
          headers: new Headers(),
        } as unknown as Response),
        abort: mock(() => {}),
      }))
      options = { agentId: 'agent-1', conversationId: 'conversation-1', initialMessages }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()

      expect(streamRun).toHaveBeenCalledWith('agent-1', 'run-1', 0)
    } finally {
      result.reset()

      Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: originalWindow,
      })
    }
  })
  it('ignores a terminal history reload after switching conversations', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    const reload = deferred<{ messages: ChatMessage[] }>()
    const reloadStarted = deferred<void>()
    const staleMessages = [{ id: 'stale-assistant', role: 'assistant' as const, parts: [{ type: 'text' as const, text: 'stale' }] }]
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1',
        agent_id: 'agent-1',
        conversation_id: 'conversation-1',
        mode: 'send',
        status: 'running',
        canonical_message_id: 'canonical-msg-1',
      })
      getConversation.mockImplementation((conversationId: string) => {
        if (conversationId === 'conversation-1') {
          reloadStarted.resolve()
          return reload.promise
        }
        return Promise.resolve({ messages: [] })
      })
      streamRun.mockImplementation(() => ({
        stream: Promise.resolve(new Response()),
        abort: mock(() => {}),
      }))
      streamEvents = [{ event: 'run_end', data: { status: 'completed' } }]
      options = {
        agentId: 'agent-1',
        conversationId: 'conversation-1',
        initialMessages: [
          { id: 'u-current', role: 'user' as const, parts: [{ type: 'text' as const, text: 'current' }] },
          { id: 'canonical-msg-1', role: 'assistant' as const, parts: [], metadata: { isLoading: true } },
        ],
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      await reloadStarted.promise

      result.setConversationId('conversation-2')
      await flush()
      reload.resolve({ messages: staleMessages })
      await flush()
      renderHookHarness()

      expect(result.conversationId).toBe('conversation-2')
      expect(result.messages).not.toEqual(staleMessages)
      expect(result.messages[0]?.id).toBe('u-current')
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: originalWindow,
      })
    }
  })
  it('ignores a stale run-status response after switching conversations', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-a', JSON.stringify({ runId: 'run-a', lastSequence: 2 })],
      ['clouisle:agent-run:agent-1:conversation-b', JSON.stringify({ runId: 'run-b', lastSequence: 5 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    try {
      const statusA = deferred<{ status: 'completed' }>()
      const statusB = deferred<{
        status: 'waiting'
        pending_tool_call_id: string
        pending_tool_name: string
        pending_tool_input: Record<string, unknown>
      }>()
      getRunStatus.mockImplementation((_agentId: string, runId: string) => (
        runId === 'run-a' ? statusA.promise : statusB.promise
      ))
      const streamRun = mock(() => ({ stream: new Promise<Response>(() => undefined), abort: mock() }))
      const durableApi = { ...agentsApi, streamRun, getRunStatus } as unknown as NonNullable<HookOptions['api']>
      options = { agentId: 'agent-1', conversationId: 'conversation-a', api: durableApi }
      renderHookHarness()
      result.setConversationId('conversation-a')
      await flush()
      result.reconnect()
      await flush()
      result.setConversationId('conversation-b')
      result.reconnect()
      await flush()
      expect(getRunStatus).toHaveBeenNthCalledWith(1, 'agent-1', 'run-a')
      expect(getRunStatus).toHaveBeenNthCalledWith(2, 'agent-1', 'run-b')

      statusB.resolve({
        status: 'waiting',
        pending_tool_call_id: 'call-b',
        pending_tool_name: 'ask_user',
        pending_tool_input: { questions: [{ id: 'target', question: 'Where?' }] },
      })
      for (let i = 0; i < 8; i += 1) await flush()
      expect(result.conversationId).toBe('conversation-b')
      expect(result.runId).toBe('run-b')
      expect(result.runStatus).toBe('waiting')
      expect(result.pendingAskUserToolCallId).toBe('call-b')

      statusA.resolve({ status: 'completed' })
      for (let i = 0; i < 8; i += 1) await flush()
      expect(result.conversationId).toBe('conversation-b')
      expect(result.runId).toBe('run-b')
      expect(result.runStatus).toBe('waiting')
      expect(result.pendingAskUserToolCallId).toBe('call-b')
      expect(getConversation).not.toHaveBeenCalled()
    } finally {
      Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: originalWindow,
      })
    }
  })

  it('persists the durable run snapshot before the first stream event', async () => {
    const storage = new Map<string, string>()
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    try {
      const stream = deferred<Response>()
      const startRun = mock(async () => ({
        run_id: 'run-1',
        conversation_id: 'conversation-1',

        user_message_id: 'user-1',
        status: 'queued' as const,
        stream_url: '/agents/agent-1/chat/runs/run-1/stream',
      }))
      const streamRun = mock(() => ({ stream: stream.promise, abort: mock() }))
      const durableApi = { ...agentsApi, startRun, streamRun } as unknown as NonNullable<HookOptions['api']>
      options = { agentId: 'agent-1', api: durableApi }
      renderHookHarness()

      const sending = result.sendMessage('hello')
      for (let i = 0; i < 5; i += 1) await flush()

      expect(storage.get('clouisle:agent-run:agent-1:conversation-1')).toBe(
        JSON.stringify({ runId: 'run-1', lastSequence: 0 }),
      )
      void sending
    } finally {
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
  it('reloads authoritative history when refresh finds a terminal run', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 4 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    try {
      const finalMessages = [{
        id: 'assistant-final',
        role: 'assistant' as const,
        parts: [{ type: 'text' as const, text: 'done' }],
      }]
      getRunStatus.mockResolvedValue({
        id: 'run-1',
        agent_id: 'agent-1',
        conversation_id: 'conversation-1',
        mode: 'send',
        status: 'completed',
      })
      getConversation.mockResolvedValue({ messages: finalMessages })
      const durableApi = { ...agentsApi, getRunStatus, getConversation } as unknown as NonNullable<HookOptions['api']>
      options = { agentId: 'agent-1', conversationId: 'conversation-1', api: durableApi }
      renderHookHarness()

      result.setConversationId('conversation-1')
      await flush()
      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()
      renderHookHarness()

      expect(getConversation).toHaveBeenCalledWith('conversation-1')
      expect(result.messages).toEqual(finalMessages)
      expect(storage.has('clouisle:agent-run:agent-1:conversation-1')).toBe(false)
    } finally {
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('shows a failed run error when reconnecting after the error event was missed', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 4 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', { configurable: true, value: {
      sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      },
    } })
    try {
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'failed', canonical_message_id: 'assistant-failed', error_message: 'Invalid API key' })
      getConversation.mockResolvedValue({ messages: [] })
      options = { agentId: 'agent-1', conversationId: 'conversation-1' }
      renderHookHarness()
      result.setConversationId('conversation-1')
      await flush()
      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()
      renderHookHarness()
      expect(result.messages.find((message) => message.id === 'assistant-failed')?.metadata).toMatchObject({
        isError: true,
        errorMessage: 'Invalid API key',
      })
      expect(result.isStreaming).toBe(false)
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('keeps a failed assistant message when reconnect reload omits it', async () => {
    const assistantId = '11111111-1111-4111-8111-111111111111'
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([{ id: assistantId, role: 'assistant', parts: [{ type: 'text', text: 'Invalid API key' }], createdAt: new Date(), metadata: { isError: true, errorMessage: 'Invalid API key' } }])
    await flush()
    getConversation.mockResolvedValue({ messages: [] })
    result.reconnect()
    for (let i = 0; i < 5; i += 1) await flush()
    expect(result.messages.find((message) => message.id === assistantId)?.metadata?.errorMessage).toBe('Invalid API key')
  })

  it('discovers an active run from the state endpoint without refetching history', async () => {
    const getConversationState = mock(async () => ({ updated_at: '2026-12-10T10:00:00Z', active_run_id: 'run-1' }))
    getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running', canonical_message_id: 'assistant-1' })
    const durableApi = { ...agentsApi, getConversationState, getRunStatus } as unknown as NonNullable<HookOptions['api']>
    // The chat page does not pass the conversation as an initial option: the
    // page owns the history request, so discovery must stay state-only.
    options = {
      agentId: 'agent-1',
      initialMessages: [{ id: 'assistant-1', role: 'assistant', parts: [] }],
      api: durableApi,
    }
    stateSlots = []
    refSlots = []
    renderHookHarness()
    result.setConversationId('conversation-1')
    await flush()
    result.reconnect()
    for (let i = 0; i < 10; i += 1) await flush()

    expect(getConversationState).toHaveBeenCalledWith('conversation-1')
    expect(getRunStatus).toHaveBeenCalledWith('agent-1', 'run-1')
    // The page already owns the history request; discovery must not repeat it.
    expect(getConversation).not.toHaveBeenCalled()
  })

  it('does not reload primed history when the state endpoint reports no change', async () => {
    const getConversationState = mock(async () => ({ updated_at: '2026-12-10T10:00:00Z', active_run_id: null }))
    const durableApi = { ...agentsApi, getConversationState } as unknown as NonNullable<HookOptions['api']>
    options = { agentId: 'agent-1', conversationId: 'conversation-1', api: durableApi }
    stateSlots = []
    refSlots = []
    renderHookHarness()
    await flush()
    result.primeConversationState('conversation-1', {
      messages: [],
      updatedAt: '2026-12-10T10:00:00Z',
      activeRunId: null,
    })
    result.refreshConversationState()
    for (let i = 0; i < 6; i += 1) await flush()

    expect(getConversationState).toHaveBeenCalled()
    expect(getConversation).not.toHaveBeenCalled()
  })

  it('reconciles missed terminal output when the feed reports a newer history', async () => {
    const getConversationState = mock(async () => ({ updated_at: '2026-12-10T10:00:05Z', active_run_id: null }))
    const durableApi = { ...agentsApi, getConversationState } as unknown as NonNullable<HookOptions['api']>
    getConversation.mockResolvedValue({
      messages: [{ id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'finished' }] }],
      updatedAt: '2026-12-10T10:00:05Z',
    })
    options = { agentId: 'agent-1', conversationId: 'conversation-1', api: durableApi }
    stateSlots = []
    refSlots = []
    renderHookHarness()
    await flush()
    result.primeConversationState('conversation-1', {
      messages: [],
      updatedAt: '2026-12-10T10:00:00Z',
      activeRunId: null,
    })
    result.refreshConversationState()
    for (let i = 0; i < 8; i += 1) await flush()

    expect(getConversation).toHaveBeenCalledWith('conversation-1')
    expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({
      type: 'text', text: 'finished',
    })
  })

  it('keeps a failed synthetic run message on reload only for its conversation and active branch', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 4 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', { configurable: true, value: {
      sessionStorage: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => storage.set(key, value),
        removeItem: (key: string) => storage.delete(key),
      },
    } })
    try {
      getRunStatus.mockResolvedValue({ id: 'run-1', status: 'failed', error_message: 'Invalid API key' })
      getConversation.mockResolvedValue({ messages: [
        { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
      ] })
      renderHookHarness()
      result.setConversationId('conversation-1')
      result.reconnect()
      for (let i = 0; i < 5; i += 1) await flush()
      renderHookHarness()
      const failed = result.messages.find((message) => message.id === 'assistant-run-run-1')
      expect(failed?.metadata).toMatchObject({ isError: true, errorMessage: 'Invalid API key' })

      getConversation.mockResolvedValueOnce({ messages: [
        { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
      ] })
      result.reconnect()
      await flush()
      expect(result.messages.map((message) => message.id)).toContain('assistant-run-run-1')

      result.setConversationId('conversation-2')
      await flush()
      getConversation.mockResolvedValueOnce({ messages: [] })
      result.reconnect()
      await flush()
      expect(result.messages.map((message) => message.id)).not.toContain('assistant-run-run-1')

      result.setConversationId('conversation-1')
      await flush()
      const branchMessage = { id: 'assistant-branch', role: 'assistant' as const, parts: [{ type: 'text' as const, text: 'new branch' }] }
      result.setMessages([
        { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        branchMessage,
        failed!,
      ])
      await flush()
      getConversation.mockResolvedValueOnce({ messages: [
        { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        branchMessage,
      ] })
      result.reconnect()
      await flush()
      expect(result.messages.map((message) => message.id)).not.toContain('assistant-run-run-1')
    } finally {
      result.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  it('reconciles the optimistic user ID from durable start before message_start', async () => {
    const userMessageId = '11111111-1111-1111-1111-111111111111'
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>) => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', type, payload },
    })
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: userMessageId,
      status: 'queued' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    const streamRun = mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
    const durableApi = {
      ...agentsApi,
      startRun,
      streamRun,
    } as unknown as NonNullable<HookOptions['api']>
    options = { agentId: 'agent-1', api: durableApi }
    renderHookHarness()
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'run_end', { status: 'completed' }),
    ]

    await result.sendMessage('question')

    expect(startRun).toHaveBeenCalledWith('agent-1', expect.objectContaining({ message: 'question' }))
    expect(result.messages[0]).toMatchObject({ id: userMessageId, role: 'user' })
    expect(result.messages[0].metadata?.pendingPersistence).toBeUndefined()
  })


  it('stops an active stream, aborts it, and preserves partial output as stopped', async () => {
    const blocked = deferred<void>()
    const abortError = new Error('aborted')
    abortError.name = 'AbortError'
    const abort = mock(() => blocked.reject(abortError))
    const onStreamEnd = mock()
    options = { agentId: 'agent-1', onStreamEnd }
    renderHookHarness()
    streamEvents = [
      { event: 'content_delta', data: { delta: 'partial' } },
      blocked.promise.then(() => ({ event: 'message_end', data: {} })),
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort })

    const sending = result.sendMessage('question')
    await flush()
    await new Promise((resolve) => setTimeout(resolve, 0))
    void result.stop()
    await sending

    expect(abort).toHaveBeenCalledTimes(1)
    expect(result.status).toBe('idle')
    expect(onStreamEnd).toHaveBeenCalledTimes(1)
    expect(result.messages[1].metadata).toMatchObject({ isLoading: false, isManuallyStopped: true })
    expect(result.messages[1].parts).toContainEqual({ type: 'text', text: 'partial', state: 'done' })
    expect(result.messages[1].parts).toContainEqual({ type: 'stopped' })
  })

  it('reset aborts active work and clears messages, conversation, and status', async () => {
    const blocked = deferred<void>()
    const abortError = new Error('aborted')
    abortError.name = 'AbortError'
    const abort = mock(() => blocked.reject(abortError))
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    await flush()
    streamEvents = [blocked.promise.then(() => ({ event: 'message_end', data: {} }))]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort })

    const sending = result.sendMessage('question')
    await flush()
    result.reset()
    await sending

    expect(abort).toHaveBeenCalledTimes(1)
    expect(result.messages).toEqual([])
    expect(result.conversationId).toBeNull()
    expect(result.status).toBe('idle')
    expect(result.error).toBeNull()
  })

  it('surfaces HTTP failures through the callback and assistant message boundary', async () => {
    const onError = mock()
    options = { agentId: 'agent-1', onError }
    renderHookHarness()
    chatStream.mockReturnValue({
      stream: Promise.resolve(new Response('{}', { status: 503 })),
      abort: mock(),
    })

    await result.sendMessage('question')

    expect(result.status).toBe('idle')
    expect(onError).toHaveBeenCalledWith({ message: 'errors.serverErrorDescription' })
    expect(result.messages[1]).toMatchObject({
      role: 'assistant',
      metadata: {
        isLoading: false,
        isError: true,
        errorMessage: 'errors.unknown',
        preservedPartialProgress: false,
      },
    })
    expect(result.messages[1].parts).toEqual([
      { type: 'text', text: 'errors.unknown', state: 'done' },
    ])
  })

  it('keeps streamed progress when the agent reports an error', async () => {
    const onError = mock()
    options = { agentId: 'agent-1', onError }
    renderHookHarness()
    streamEvents = [
      { event: 'content_delta', data: { delta: 'partial answer' } },
      { event: 'error', data: { code: 6103, msg: 'quota exhausted', quota_type: 'output' } },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    expect(onError).toHaveBeenCalledWith({ code: 6103, message: 'quota exhausted', quotaType: 'output' })
    expect(result.messages[1].metadata).toMatchObject({
      isError: true,
      errorMessage: 'errors.quotaExceeded',
      preservedPartialProgress: true,
    })
    expect(result.messages[1].parts).toContainEqual({ type: 'text', text: 'partial answer', state: 'done' })
    expect(result.messages[1].parts).toContainEqual({ type: 'task', taskType: 'generating', state: 'completed' })
  })

  it('renders tool status before slow arguments and result arrive', async () => {
    const releaseArguments = deferred<StreamEvent>()
    const releaseResult = deferred<StreamEvent>()
    streamEvents = [
      {
        event: 'tool_call',
        data: {
          tool_call_id: 'tool-1',
          tool_name: 'write',
          tool_display_name: 'Write',
          arguments: {},
        },
      },
      releaseArguments.promise,
      {
        event: 'tool_call',
        data: {
          tool_call_id: 'tool-1',
          tool_name: 'write',
          tool_display_name: 'Write',
          arguments: { path: 'notes.txt', content: 'hello' },
        },
      },
      releaseResult.promise,
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    const sending = result.sendMessage('write the file')
    await waitForParts((parts) => parts.some((part) => (
      part.type === 'tool-call'
      && part.toolCallId === 'tool-1'
      && part.state === 'running'
      && Object.keys(part.input).length === 0
    )))

    expect(result.messages[1].parts).toContainEqual({
      type: 'tool-call',
      toolCallId: 'tool-1',
      toolName: 'write',
      toolDisplayName: 'Write',
      input: {},
      state: 'running',
    })

    releaseArguments.resolve({
      event: 'tool_call',
      data: {
        tool_call_id: 'tool-1',
        tool_name: 'write',
        tool_display_name: 'Write',
        arguments: { path: 'notes.txt', content: 'hello' },
      },
    })
    await waitForParts((parts) => parts.some((part) => (
      part.type === 'tool-call'
      && part.toolCallId === 'tool-1'
      && part.state === 'running'
      && part.input.path === 'notes.txt'
    )))

    expect(result.messages[1].parts).toContainEqual({
      type: 'tool-call',
      toolCallId: 'tool-1',
      toolName: 'write',
      toolDisplayName: 'Write',
      input: { path: 'notes.txt', content: 'hello' },
      state: 'running',
    })

    releaseResult.resolve({
      event: 'tool_result',
      data: {
        tool_call_id: 'tool-1',
        tool_name: 'write',
        tool_display_name: 'Write',
        result: 'written',
        is_error: false,
      },
    })
    await sending

    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({
      type: 'tool-call',
      toolCallId: 'tool-1',
      input: { path: 'notes.txt', content: 'hello' },
      state: 'done',
    }))
    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({
      type: 'tool-result',
      toolCallId: 'tool-1',
      output: 'written',
    }))
  })

  it('keeps alternating reasoning, text, and tool occurrences in stream order', async () => {
    const releaseAfterFirstTool = deferred<StreamEvent>()
    streamEvents = [
      { event: 'reasoning_start', data: {} },
      { event: 'reasoning_delta', data: { delta: 'Reasoning A' } },
      { event: 'reasoning_end', data: {} },
      { event: 'content_delta', data: { delta: 'Answer A' } },
      { event: 'tool_call', data: { tool_call_id: 'tool-a', tool_name: 'lookup', tool_display_name: 'Lookup A', arguments: { q: 'a' } } },
      releaseAfterFirstTool.promise,
      { event: 'tool_result', data: { tool_call_id: 'tool-a', tool_name: 'lookup', tool_display_name: 'Lookup A', result: 'Result A', is_error: false } },
      { event: 'reasoning_start', data: {} },
      { event: 'reasoning_delta', data: { delta: 'Reasoning B' } },
      { event: 'reasoning_end', data: {} },
      { event: 'content_delta', data: { delta: 'Answer B' } },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    const sending = result.sendMessage('question')
    await waitForParts((parts) => parts.map((part) => part.type).join(',') === 'reasoning,task,text,tool-call')

    expect(result.messages[1].parts.map((part) => part.type)).toEqual([
      'reasoning',
      'task',
      'text',
      'tool-call',
    ])
    expect(result.messages[1].parts[0]).toMatchObject({ type: 'reasoning', text: 'Reasoning A' })
    expect(result.messages[1].parts[2]).toMatchObject({ type: 'text', text: 'Answer A' })

    releaseAfterFirstTool.resolve({ event: 'stream_pause', data: {} })
    await sending

    const parts = result.messages[1].parts
    expect(parts.map((part) => part.type)).toEqual([
      'reasoning',
      'task',
      'text',
      'tool-call',
      'tool-result',
      'reasoning',
      'text',
    ])
    expect(parts.filter((part) => part.type === 'reasoning').map((part) => part.text)).toEqual([
      'Reasoning A',
      'Reasoning B',
    ])
    expect(parts.filter((part) => part.type === 'text').map((part) => part.text)).toEqual([
      'Answer A',
      'Answer B',
    ])
    expect(parts.filter((part) => part.type === 'tool-call').map((part) => part.toolCallId)).toEqual(['tool-a'])
    expect(parts.find((part) => part.type === 'tool-call')).toMatchObject({ state: 'done' })
  })
  it('keeps late and orphan tool results without dropping their occurrences', async () => {
    streamEvents = [
      { event: 'tool_call', data: { tool_call_id: 'late-tool', tool_name: 'lookup', arguments: {} } },
      { event: 'content_delta', data: { delta: 'Text between call and result' } },
      { event: 'tool_result', data: { tool_call_id: 'late-tool', tool_name: 'lookup', result: 'late result', is_error: false } },
      { event: 'tool_result', data: { tool_call_id: 'orphan-tool', tool_name: 'lookup', result: 'orphan result', is_error: true } },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    const parts = result.messages[1].parts
    expect(parts.map((part) => part.type)).toEqual([
      'tool-call',
      'tool-result',
      'task',
      'text',
      'tool-result',
    ])
    expect(parts[0]).toMatchObject({ type: 'tool-call', toolCallId: 'late-tool', state: 'done' })
    expect(parts[1]).toMatchObject({ type: 'tool-result', toolCallId: 'late-tool', output: 'late result' })
    expect(parts[4]).toMatchObject({ type: 'tool-result', toolCallId: 'orphan-tool', isError: true })
  })


  it('renders reasoning, RAG, compression, tools, media, truncation, and iteration markers', async () => {
    streamEvents = [
      { event: 'rag_start', data: {} },
      { event: 'reasoning_start', data: {} },
      { event: 'reasoning_delta', data: { delta: 'think' } },
      { event: 'reasoning_end', data: {} },
      { event: 'rag_context', data: { contexts: [{ citation_id: 'rag_doc_1', document_id: 'doc-1', document_name: 'Doc', content: 'chunk', kb_id: 'kb-1', kb_name: 'KB', score: 0.8 }] } },
      { event: 'compression_start', data: {} },
      { event: 'compression_end', data: { before_tokens: 20, after_tokens: 10 } },
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'web', tool_display_name: 'web', arguments: {} } },
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'web_search', tool_display_name: 'Search', arguments: { q: 'coverage' } } },
      { event: 'tool_call', data: { tool_call_id: 'tool-2', tool_name: 'lookup', tool_display_name: 'Lookup', arguments: {} } },
      { event: 'tool_result', data: { tool_call_id: 'tool-1', tool_name: 'web_search', tool_display_name: 'Search', result: { success: true, results: [{ citation_id: 'web_result_1', title: 'Result', url: 'https://example.test/result', content: 'Web excerpt' }] }, is_error: false } },
      { event: 'tool_result', data: { tool_call_id: 'tool-2', tool_name: 'lookup', tool_display_name: 'Lookup', result: 'failed', is_error: true } },
      { event: 'media_result', data: { kind: 'image', url: '/cat.png' } },
      { event: 'output_truncated', data: {} },
      { event: 'iteration_cap_reached', data: { content: 'Reached limit' } },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    const parts = result.messages[1].parts
    expect(parts.map((part) => part.type)).toContain('reasoning')
    expect(parts).toContainEqual(expect.objectContaining({ type: 'source-document', documentId: 'doc-1' }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'source-document', sourceId: 'rag_doc_1' }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'source-url', sourceId: 'web_result_1', url: 'https://example.test/result' }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'task', taskType: 'compression', state: 'completed' }))
    const reasoningIndex = parts.findIndex((part) => part.type === 'reasoning')
    const compressionIndex = parts.findIndex((part) => part.type === 'task' && part.taskType === 'compression')
    const toolIndex = parts.findIndex((part) => part.type === 'tool-call')
    expect(reasoningIndex).toBeLessThan(compressionIndex)
    expect(compressionIndex).toBeLessThan(toolIndex)
    expect(parts).toContainEqual(expect.objectContaining({ type: 'tool-call', toolCallId: 'tool-1', state: 'done' }))
    expect(parts.filter((part) => part.type === 'tool-call' && part.toolCallId === 'tool-1')).toHaveLength(1)
    expect(parts).toContainEqual(expect.objectContaining({
      type: 'tool-call',
      toolCallId: 'tool-1',
      toolName: 'web_search',
      input: { q: 'coverage' },
    }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'tool-call', toolCallId: 'tool-2', state: 'error' }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'tool-result', toolCallId: 'tool-2', isError: true }))
    expect(parts).toContainEqual(expect.objectContaining({ type: 'media-result' }))
    expect(parts).toContainEqual({ type: 'truncated' })
    expect(parts).toContainEqual({ type: 'iteration-cap-reached' })
    expect(parts).not.toContainEqual({ type: 'text', text: 'Reached limit', state: 'done' })
  })
  it('preserves defined tool-call fields when a duplicate tool_call omits them', async () => {
    streamEvents = [
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', tool_display_name: 'Search', arguments: { q: 'a' } } },
      // Duplicate tool_call omits tool_display_name -> must not clobber the existing value
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', arguments: { q: 'b' } } },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    const parts = result.messages[1].parts
    expect(parts.filter((part) => part.type === 'tool-call' && part.toolCallId === 'tool-1')).toHaveLength(1)
    expect(parts).toContainEqual(expect.objectContaining({
      type: 'tool-call',
      toolCallId: 'tool-1',
      toolDisplayName: 'Search',
      input: { q: 'b' },
      state: 'done',
    }))
  })

  it('preserves a terminal tool-call state when a duplicate tool_call arrives after the result', async () => {
    streamEvents = [
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', tool_display_name: 'Search', arguments: {} } },
      { event: 'tool_result', data: { tool_call_id: 'tool-1', tool_name: 'search', result: 'boom', is_error: true } },
      // Duplicate tool_call carries state 'running' -> must not regress the terminal 'error' state
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', arguments: {} } },
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    const parts = result.messages[1].parts
    expect(parts.filter((part) => part.type === 'tool-call' && part.toolCallId === 'tool-1')).toHaveLength(1)
    expect(parts).toContainEqual(expect.objectContaining({
      type: 'tool-call',
      toolCallId: 'tool-1',
      state: 'error',
    }))
  })

  it('finalizes a stream that closes without a terminal event', async () => {
    streamEvents = [
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', tool_display_name: 'Search', arguments: {} } },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    expect(result.status).toBe('idle')
    expect(result.messages[1].metadata).toMatchObject({ isLoading: false, isManuallyStopped: false })
    expect(result.messages[1].parts).toContainEqual({
      type: 'tool-call',
      toolCallId: 'tool-1',
      toolName: 'search',
      toolDisplayName: 'Search',
      input: {},
      state: 'done',
    })
  })

  it('sends image and file attachments in the request and user message', async () => {
    streamEvents = [{ event: 'message_end', data: {} }]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage(
      'with attachments',
      [{ url: '/image.png' }],
      [{ filename: 'notes.txt', url: '/notes.txt', size: 12, mime_type: 'text/plain' }]
    )

    expect(chatStream).toHaveBeenCalledWith('agent-1', expect.objectContaining({
      message: 'with attachments',
      images: [{ url: '/image.png' }],
      file_urls: [{ filename: 'notes.txt', url: '/notes.txt', size: 12, mime_type: 'text/plain' }],
    }))
    expect(result.messages[0].parts).toEqual([
      { type: 'text', text: 'with attachments' },
      { type: 'image', url: '/image.png' },
      { type: 'file', filename: 'notes.txt', url: '/notes.txt', mimeType: 'text/plain', size: 12 },
    ])
  })

  it('ignores blank messages and concurrent sends before invoking the API', async () => {
    const pending = deferred<Response>()
    chatStream.mockReturnValue({ stream: pending.promise, abort: mock() })

    await result.sendMessage('   ')
    expect(chatStream).not.toHaveBeenCalled()

    const sending = result.sendMessage('first')
    await flush()
    await result.sendMessage('second')
    expect(chatStream).toHaveBeenCalledTimes(1)

    pending.reject(new Error('network unavailable'))
    await sending
  })

  it('constructs requests with conversation context and variable and workflow assets', async () => {
    options = { agentId: 'agent-1', conversationId: 'conversation-1', variables: { locale: 'en' } }
    renderHookHarness()
    result.setConversationId('conversation-1')
    await flush()
    streamEvents = [{ event: 'message_end', data: {} }]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    const workflowAssetRefs = [{ workflow_run_id: 'workflow-run-1', ref: 'a1b2' }]
    await result.sendMessage('  contextual question  ', undefined, undefined, ['asset-variable-1'], workflowAssetRefs)

    expect(chatStream).toHaveBeenCalledWith('agent-1', {
      message: 'contextual question',
      images: undefined,
      file_urls: undefined,
      conversation_id: 'conversation-1',
      variable_asset_ids: ['asset-variable-1'],
      variables: { locale: 'en' },
      workflow_asset_refs: workflowAssetRefs,
    })
  })

  it('switches a valid message version and reloads the conversation', async () => {
    const messageId = '11111111-1111-1111-1111-111111111111'
    const reloaded = [{ id: 'version-2', role: 'assistant', parts: [{ type: 'text', text: 'new' }] }] as ChatMessage[]
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    await flush()
    result.setMessages([{ id: messageId, role: 'assistant', parts: [] }] as ChatMessage[])
    await flush()
    getMessageVersions.mockResolvedValue([{ id: 'version-1' }, { id: 'version-2' }])
    getConversation.mockResolvedValue({ messages: reloaded })

    await result.switchVersion(messageId, 4)
    expect(switchMessageVersion).not.toHaveBeenCalled()

    await result.switchVersion(messageId, 1)

    expect(switchMessageVersion).toHaveBeenCalledWith('agent-1', messageId, 'version-2')
    expect(getConversation).toHaveBeenCalledWith('conversation-1')
    expect(result.messages).toEqual(reloaded)

    await result.switchVersion('missing', 0)
    expect(switchMessageVersion).toHaveBeenCalledTimes(1)
  })
  it('does not preserve stale errored messages when switching versions', async () => {
    const failedMessageId = '11111111-1111-1111-1111-111111111111'
    const switchedMessageId = '22222222-2222-2222-2222-222222222222'
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([
      {
        id: failedMessageId,
        role: 'assistant',
        parts: [{ type: 'text', text: 'old failure' }],
        metadata: { isError: true, errorMessage: 'old failure' },
      },
      { id: switchedMessageId, role: 'assistant', parts: [{ type: 'text', text: 'old version' }] },
    ] as ChatMessage[])
    await flush()
    getMessageVersions.mockResolvedValue([{ id: 'version-2' }])
    switchMessageVersion.mockResolvedValue(undefined)
    getConversation.mockResolvedValue({
      messages: [{
        id: switchedMessageId,
        role: 'assistant',
        parts: [{ type: 'text', text: 'new version' }],
      } as ChatMessage],
    })

    await result.switchVersion(switchedMessageId, 0)
    await flush()

    expect(result.messages.map((message) => message.id)).toEqual([switchedMessageId])
    expect(result.messages[0].parts).toEqual([{ type: 'text', text: 'new version' }])
  })

  it('does not apply a version-switch reload after changing conversations', async () => {
    const messageId = '11111111-1111-1111-1111-111111111111'
    const history = Promise.withResolvers<{ messages: ChatMessage[] }>()
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([{ id: messageId, role: 'assistant', parts: [{ type: 'text', text: 'old' }] }] as ChatMessage[])
    await flush()
    getMessageVersions.mockResolvedValue([{ id: 'version-2' }])
    switchMessageVersion.mockResolvedValue(undefined)
    getConversation.mockReturnValue(history.promise)

    const switching = result.switchVersion(messageId, 0)
    await flush()
    result.setConversationId('conversation-2')
    const currentMessages = [{ id: 'current', role: 'assistant', parts: [{ type: 'text', text: 'current conversation' }] }] as ChatMessage[]
    result.setMessages(currentMessages)
    await flush()
    history.resolve({ messages: [{ id: 'stale', role: 'assistant', parts: [{ type: 'text', text: 'stale history' }] }] as ChatMessage[] })
    await switching
    await flush()

    expect(result.messages).toEqual(currentMessages)
  })

  it('edits a user message, streams its replacement, and reloads authoritative history', async () => {
    const userId = '11111111-1111-1111-1111-111111111111'
    const onStreamStart = mock()
    const onStreamEnd = mock()
    const reloaded = [
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'edited' }], versionNumber: 2 },
      { id: 'assistant-2', role: 'assistant', parts: [{ type: 'text', text: 'replacement' }] },
    ] as ChatMessage[]
    options = { agentId: 'agent-1', conversationId: 'conversation-1', onStreamStart, onStreamEnd }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
      { id: 'assistant-old', role: 'assistant', parts: [{ type: 'text', text: 'stale' }] },
    ] as ChatMessage[])
    await flush()
    streamEvents = [
      { event: 'message_start', data: { message_id: 'assistant-2', edited_message_id: userId, edited_version_number: 2, edited_version_count: 2 } },
      { event: 'content_delta', data: { delta: 'replace' } },
      { event: 'content_delta', data: { delta: 'ment' } },
      { event: 'message_end', data: {} },
    ]
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    getConversation.mockResolvedValue({ messages: reloaded })

    await result.editMessage(userId, 'edited')

    expect(editMessageStream).toHaveBeenCalledWith('agent-1', userId, 'edited')
    expect(onStreamStart).toHaveBeenCalledTimes(1)
    expect(onStreamEnd).toHaveBeenCalledTimes(1)
    expect(result.messages).toEqual(reloaded)
    expect(result.status).toBe('idle')

    await result.editMessage('temporary-id', 'ignored')
    await result.editMessage('assistant-2', 'ignored')
    expect(editMessageStream).toHaveBeenCalledTimes(1)
  })
  it('does not route an unsaved user message to the UUID-only edit endpoint', async () => {
    result.setMessages([
      {
        id: 'user-pending',
        role: 'user',
        parts: [{ type: 'text', text: 'original' }],
        metadata: { pendingPersistence: true },
      },
    ] as ChatMessage[])
    await flush()

    await result.editMessage('user-pending', 'updated')

    expect(editMessageStream).not.toHaveBeenCalled()
    expect(result.messages).toHaveLength(1)
    expect(result.messages[0].parts).toEqual([{ type: 'text', text: 'original' }])
  })


  it('renders the complete assistant stream while an edited response is in progress', async () => {
    const userId = '11111111-1111-1111-1111-111111111111'
    const reload = deferred<{ messages: ChatMessage[] }>()
    const messageEnd = deferred<StreamEvent>()
    const messageEndRequested = deferred<void>()
    const reloadStarted = deferred<void>()
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
      { id: 'assistant-old', role: 'assistant', parts: [{ type: 'text', text: 'stale' }] },
    ] as ChatMessage[])
    await flush()

    streamEvents = [
      { event: 'message_start', data: { message_id: 'assistant-edited', edited_message_id: userId } },
      { event: 'rag_start', data: {} },
      { event: 'reasoning_start', data: {} },
      { event: 'reasoning_delta', data: { delta: 'reconsidering' } },
      { event: 'reasoning_end', data: {} },
      { event: 'rag_context', data: { contexts: [{ document_id: 'doc-1', document_name: 'Doc', content: 'chunk', kb_id: 'kb-1', kb_name: 'KB', score: 0.8 }] } },
      { event: 'compression_start', data: {} },
      { event: 'compression_end', data: { before_tokens: 20, after_tokens: 10 } },
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'search', tool_display_name: 'Search', arguments: { q: 'edited' } } },
      { event: 'tool_result', data: { tool_call_id: 'tool-1', tool_name: 'search', tool_display_name: 'Search', result: { ok: true }, is_error: false } },
      { event: 'media_result', data: { kind: 'image', url: '/edited.png' } },
      { event: 'content_delta', data: { delta: 'updated answer' } },
      { event: 'output_truncated', data: {} },
      { event: 'iteration_cap_reached', data: { content: 'Reached limit' } },
      () => {
        messageEndRequested.resolve()
        return messageEnd.promise
      },
    ]
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    getConversation.mockImplementation(() => {
      reloadStarted.resolve()
      return reload.promise
    })

    const editing = result.editMessage(userId, 'edited')
    await messageEndRequested.promise

    let assistant = result.messages.find(message => message.id === 'assistant-edited')
    expect(result.status).toBe('streaming')
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'reasoning', text: 'reconsidering', state: 'done' }))
    expect(assistant?.parts).toContainEqual({ type: 'text', text: 'updated answer', state: 'streaming' })
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'tool-call', toolCallId: 'tool-1', state: 'done' }))

    messageEnd.resolve({ event: 'message_end', data: { usage: { total_tokens: 30 }, timing: { duration_ms: 50 } } })
    await reloadStarted.promise
    await flush()
    assistant = result.messages.find(message => message.id === 'assistant-edited')
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'reasoning', text: 'reconsidering', state: 'done' }))
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'source-document', documentId: 'doc-1' }))
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'task', taskType: 'compression', state: 'completed' }))
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'tool-call', toolCallId: 'tool-1', state: 'done' }))
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'tool-result', toolCallId: 'tool-1' }))
    expect(assistant?.parts).toContainEqual(expect.objectContaining({ type: 'media-result' }))
    expect(assistant?.parts).toContainEqual({ type: 'text', text: 'updated answer', state: 'done' })
    expect(assistant?.parts).toContainEqual({ type: 'truncated' })
    expect(assistant?.parts).toContainEqual({ type: 'iteration-cap-reached' })
    expect(assistant?.metadata).toMatchObject({
      isLoading: false,
      usage: { total_tokens: 30 },
      timing: { duration_ms: 50 },
    })

    reload.resolve({ messages: result.messages })
    await editing
  })

  it('recovers authoritative messages after an edit stream error', async () => {
    const userId = '11111111-1111-1111-1111-111111111111'
    const onError = mock()
    const recovered = [{ id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] }] as ChatMessage[]
    options = { agentId: 'agent-1', conversationId: 'conversation-1', onError }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages(recovered)
    await flush()
    streamEvents = [{ event: 'error', data: { code: 429, msg: 'try later', quota_type: 'usage' } }]
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    getConversation.mockResolvedValue({ messages: recovered })

    await result.editMessage(userId, 'edited')

    expect(onError).toHaveBeenCalledWith({ code: 429, message: 'try later', quotaType: 'usage' })
    expect(getConversation).toHaveBeenCalledWith('conversation-1')
    expect(result.messages).toEqual(recovered)
    expect(result.status).toBe('idle')
  })

  it('discards old-branch errors during an edit and after its terminal reload', async () => {
    const errorId = '22222222-2222-2222-2222-222222222222'
    const userId = '11111111-1111-1111-1111-111111111111'
    const terminal = deferred<StreamEvent>()
    const reloadStarted = deferred<void>()
    const reload = deferred<{ messages: ChatMessage[] }>()
    const failedMessage: ChatMessage = {
      id: errorId,
      role: 'assistant',
      parts: [{ type: 'text', text: 'request failed' }],
      metadata: { isError: true, errorMessage: 'request failed' },
    }
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
      failedMessage,
    ])
    await flush()
    streamEvents = [
      { event: 'message_start', data: { message_id: '33333333-3333-3333-3333-333333333333', edited_message_id: userId } },
      { event: 'content_delta', data: { delta: 'updated' } },
      terminal.promise,
    ]
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    getConversation.mockImplementation(() => {
      reloadStarted.resolve()
      return reload.promise
    })

    const editing = result.editMessage(userId, 'edited')
    await flush()
    expect(result.messages.map((message) => message.id)).not.toContain(errorId)

    terminal.resolve({ event: 'message_end', data: {} })
    await reloadStarted.promise
    reload.resolve({
      messages: [
        { id: userId, role: 'user', parts: [{ type: 'text', text: 'edited' }] },
        { id: '33333333-3333-3333-3333-333333333333', role: 'assistant', parts: [{ type: 'text', text: 'updated' }] },
      ] as ChatMessage[],
    })
    await editing

    expect(result.messages.map((message) => message.id)).not.toContain(errorId)
    expect(result.messages.find((message) => message.id === '33333333-3333-3333-3333-333333333333')?.parts).toContainEqual({ type: 'text', text: 'updated' })
    expect(result.status).toBe('idle')
  })
  it('preserves errored messages during an ordinary history refresh', async () => {
    const errorId = '22222222-2222-2222-2222-222222222222'
    const userId = '11111111-1111-1111-1111-111111111111'
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    const failedMessage: ChatMessage = {
      id: errorId,
      role: 'assistant',
      parts: [{ type: 'text', text: 'request failed' }],
      metadata: { isError: true, errorMessage: 'request failed' },
    }
    result.setMessages([
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
      failedMessage,
    ])
    await flush()
    getConversation.mockResolvedValue({
      messages: [
        { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
        { id: '33333333-3333-3333-3333-333333333333', role: 'assistant', parts: [{ type: 'text', text: 'server update' }] },
      ] as ChatMessage[],
    })

    result.reconnect()
    await flush()

    expect(getConversation).toHaveBeenCalledWith('conversation-1')
    expect(result.messages.find((message) => message.id === '33333333-3333-3333-3333-333333333333')?.parts).toContainEqual({ type: 'text', text: 'server update' })
    expect(result.messages.map((message) => message.id)).toContain(errorId)
    expect(result.messages.find((message) => message.id === errorId)).toBe(failedMessage)
  })

  it('preserves existing message references during history reload to prevent UI flicker', async () => {
    const msgId = '11111111-1111-1111-1111-111111111111'
    const msg1: ChatMessage = { id: msgId, role: 'user', parts: [{ type: 'text', text: 'hello' }] }
    const msg2: ChatMessage = {
      id: '22222222-2222-2222-2222-222222222222',
      role: 'assistant',
      parts: [{ type: 'text', text: 'hi there' }],
      metadata: { usage: { prompt_tokens: 10, total_tokens: 30 }, timing: { duration_ms: 50 } },
    }
    const initial = [msg1, msg2]
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages(initial)
    await flush()

    // Server returns identical messages and equivalent usage/timing metadata in freshly constructed objects
    const freshServerObjects: ChatMessage[] = [
      { id: msgId, role: 'user', parts: [{ type: 'text', text: 'hello' }] },
      {
        id: '22222222-2222-2222-2222-222222222222',
        role: 'assistant',
        parts: [{ type: 'text', text: 'hi there' }],
        metadata: { usage: { prompt_tokens: 10, total_tokens: 30 }, timing: { duration_ms: 50 } },
      },
    ]
    getConversation.mockResolvedValue({ messages: freshServerObjects })
    getMessageVersions.mockResolvedValueOnce([{ id: 'v1' }])
    switchMessageVersion.mockResolvedValue(undefined)

    // Trigger a history reload via switchVersion
    await result.switchVersion?.(msgId, 0)
    await flush()

    expect(getMessageVersions).toHaveBeenCalledWith('agent-1', msgId)
    expect(switchMessageVersion).toHaveBeenCalledWith('agent-1', msgId, 'v1')
    expect(getConversation).toHaveBeenCalledWith('conversation-1')

    // The message references must be preserved exactly
    expect(result.messages[0]).toBe(msg1)
    expect(result.messages[1]).toBe(msg2)
  })

  it('marks edit-stream compression as errored when the stream fails', async () => {
    const userId = '11111111-1111-1111-1111-111111111111'
    const reloadStarted = deferred<void>()
    const reload = deferred<{ messages: ChatMessage[] }>()
    const reloaded = [{ id: userId, role: 'user', parts: [{ type: 'text', text: 'edited' }] }] as ChatMessage[]
    options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
    ] as ChatMessage[])
    await flush()
    streamEvents = [
      { event: 'message_start', data: { message_id: 'assistant-failed', edited_message_id: userId } },
      { event: 'compression_start', data: {} },
      { event: 'error', data: { code: 429, msg: 'try later', quota_type: 'usage' } },
    ]
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    getConversation.mockImplementation(() => {
      reloadStarted.resolve()
      return reload.promise
    })

    const editing = result.editMessage(userId, 'edited')
    await reloadStarted.promise
    await flush()

    const failed = result.messages.find((message) => message.id === 'assistant-failed')
    expect(failed?.parts).toContainEqual({ type: 'task', taskType: 'compression', state: 'error' })

    reload.resolve({ messages: reloaded })
    await editing
  })

  it('retains compression stage metadata when the stream fails', async () => {
    const onError = mock()
    options = { agentId: 'agent-1', onError }
    renderHookHarness()
    streamEvents = [
      { event: 'compression_start', data: { stage: 'micro', trigger: 'context_limit' } },
      { event: 'error', data: { code: 6103, msg: 'quota exhausted', quota_type: 'output' } },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    expect(onError).toHaveBeenCalledWith({ code: 6103, message: 'quota exhausted', quotaType: 'output' })
    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({
      type: 'task',
      taskType: 'compression',
      state: 'error',
      info: { stage: 'micro', trigger: 'context_limit' },
    }))
  })

  it('preserves the edit-stream error code across the history reload', async () => {
    const userId = '11111111-1111-1111-1111-111111111111'
    const onError = mock()
    // The backend persisted the failed edit round (empty assistant message),
    // but BackendMessage conversion does not carry the SSE error code.
    const reloaded = [
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'edited' }] },
      { id: 'assistant-failed', role: 'assistant', parts: [], metadata: { isError: true } },
    ] as ChatMessage[]
    options = { agentId: 'agent-1', conversationId: 'conversation-1', onError }
    renderHookHarness()
    result.setConversationId('conversation-1')
    result.setMessages([
      { id: userId, role: 'user', parts: [{ type: 'text', text: 'original' }] },
    ] as ChatMessage[])
    await flush()
    streamEvents = [
      { event: 'message_start', data: { message_id: 'assistant-failed', edited_message_id: userId } },
      { event: 'error', data: { code: 429, msg: 'try later', quota_type: 'usage' } },
    ]
    editMessageStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    getConversation.mockResolvedValue({ messages: reloaded })

    await result.editMessage(userId, 'edited')

    expect(onError).toHaveBeenCalledWith({ code: 429, message: 'try later', quotaType: 'usage' })
    expect(getConversation).toHaveBeenCalledWith('conversation-1')
    const failed = result.messages.find((message) => message.id === 'assistant-failed')
    expect(failed?.metadata).toMatchObject({ isError: true, errorCode: 429 })
    expect(result.status).toBe('idle')
  })

  it('resends text and images when regenerating an unsaved assistant', async () => {
    result.setMessages([
      {
        id: 'user-temporary',
        role: 'user',
        parts: [{ type: 'text', text: 'retry me' }, { type: 'image', url: '/dummy.png' }],
      },
      { id: 'assistant-temporary', role: 'assistant', parts: [] },
    ] as ChatMessage[])
    await flush()
    streamEvents = [{ event: 'message_end', data: {} }]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.regenerate('assistant-temporary')

    expect(regenerateStream).not.toHaveBeenCalled()
    expect(chatStream).toHaveBeenCalledWith('agent-1', expect.objectContaining({
      message: 'retry me',
      images: [{ type: 'image_url', url: '/dummy.png' }],
    }))
  })

  it('preserves partial regeneration progress when the stream reports an error', async () => {
    const messageId = '22222222-2222-2222-2222-222222222222'
    const onError = mock()
    options = { agentId: 'agent-1', onError }
    renderHookHarness()
    result.setMessages([{ id: messageId, role: 'assistant', parts: [{ type: 'text', text: 'old' }] }] as ChatMessage[])
    await flush()
    streamEvents = [
      { event: 'content_delta', data: { delta: 'partial retry' } },
      { event: 'error', data: { code: 6105, msg: 'vision unavailable' } },
    ]
    regenerateStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.regenerate(messageId)

    expect(onError).toHaveBeenCalledWith({ code: 6105, message: 'vision unavailable', quotaType: undefined })
    expect(result.messages[0].metadata).toMatchObject({
      isLoading: false,
      isError: true,
      errorMessage: 'errors.modelVisionNotSupported',
      preservedPartialProgress: true,
    })
    expect(result.messages[0].parts).toContainEqual({ type: 'text', text: 'partial retry', state: 'done' })
  })

  it('regenerates a saved assistant across message, tool, media, and version boundaries', async () => {
    const messageId = '22222222-2222-2222-2222-222222222222'
    const onStreamStart = mock()
    const onStreamEnd = mock()
    options = { agentId: 'agent-1', onStreamStart, onStreamEnd }
    renderHookHarness()
    result.setMessages([
      { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'question' }] },
      { id: messageId, role: 'assistant', parts: [{ type: 'text', text: 'old' }], metadata: { isError: true } },
      { id: 'descendant', role: 'user', parts: [{ type: 'text', text: 'stale branch' }] },
    ] as ChatMessage[])
    await flush()
    streamEvents = [
      { event: 'message_start', data: { message_id: 'version-2', version_number: 2, version_count: 2 } },
      { event: 'content_delta', data: { delta: 'new answer' } },
      { event: 'tool_call', data: { tool_call_id: 'tool-1', tool_name: 'lookup', arguments: { q: 'safe dummy' } } },
      { event: 'tool_result', data: { tool_call_id: 'tool-1', tool_name: 'lookup', result: { ok: true }, is_error: false } },
      { event: 'media_result', data: { kind: 'image', url: '/dummy.png' } },
      { event: 'message_end', data: { version_number: 3, version_count: 3, usage: { total_tokens: 4 } } },
    ]
    regenerateStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.regenerate(messageId)

    expect(regenerateStream).toHaveBeenCalledWith('agent-1', messageId, {})
    expect(onStreamStart).toHaveBeenCalledTimes(1)
    expect(onStreamEnd).toHaveBeenCalledTimes(1)
    expect(result.messages).toHaveLength(2)
    expect(result.messages[1]).toMatchObject({
      id: 'version-2',
      versionNumber: 3,
      versionCount: 3,
      metadata: { isLoading: false, isError: false, usage: { total_tokens: 4 } },
    })
    expect(result.messages[1].parts).toContainEqual({ type: 'text', text: 'new answer', state: 'done' })
    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({ type: 'tool-call', state: 'done' }))
    expect(result.messages[1].parts).toContainEqual(expect.objectContaining({ type: 'media-result' }))
  })

  it('restores the active assistant when a history refresh replaces its placeholder', async () => {
    const release = deferred<StreamEvent>()
    streamEvents = [
      { event: 'message_start', data: { message_id: 'assistant-live', conversation_id: 'conversation-1' } },
      release.promise,
      { event: 'message_end', data: {} },
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })
    const sending = result.sendMessage('initial')
    await flush()
    result.setMessages([{ id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'initial' }] }])
    await flush()
    release.resolve({ event: 'tool_call', data: { tool_call_id: 'call-1', tool_name: 'search', arguments: {} } })
    await sending
    expect(result.messages.find((item) => item.id === 'assistant-live')?.parts).toContainEqual(
      expect.objectContaining({ type: 'tool-call', toolCallId: 'call-1' }),
    )
  })

  it('submits steering to the active run and commits a new user + assistant round', async () => {
    const releaseEnd = deferred<StreamEvent>()
    const releaseAccepted = deferred<StreamEvent>()
    const releaseStart = deferred<StreamEvent>()
    const releaseDelta = deferred<StreamEvent>()
    const releaseFinalEnd = deferred<StreamEvent>()
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>, messageId = 'assistant-1') => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', message_id: messageId, type, payload },
    })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      releaseEnd.promise,
      releaseAccepted.promise,
      releaseStart.promise,
      releaseDelta.promise,
      releaseFinalEnd.promise,
      runEvent(8, 'run_end', { status: 'completed', message_id: 'assistant-2' }, 'assistant-2'),
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    const sending = result.sendMessage('initial')
    await flush()
    await result.sendMessage('steer this run')
    expect(result.pendingRunInputs).toEqual([
      expect.objectContaining({ content: 'steer this run' }),
    ])

    releaseEnd.resolve(runEvent(3, 'message_end', { usage: {} }, 'assistant-1'))
    releaseAccepted.resolve(runEvent(4, 'input_accepted', {
      kind: 'steer',
      content: 'steer this run',
      sequence: 1,
      user_message_id: 'user-steer-1',
      message_id: 'assistant-2',
      created_at: '2026-08-31T00:00:01Z',
    }, 'assistant-2'))
    releaseStart.resolve(runEvent(5, 'message_start', {
      conversation_id: 'conversation-1',
      message_id: 'assistant-2',
      user_message_id: 'user-steer-1',
    }, 'assistant-2'))
    releaseDelta.resolve(runEvent(6, 'content_delta', { delta: 'steered reply' }, 'assistant-2'))
    releaseFinalEnd.resolve(runEvent(7, 'message_end', { usage: {} }, 'assistant-2'))
    await sending

    expect(postRunInput).toHaveBeenCalledWith('agent-1', 'run-1', expect.objectContaining({
      delivery: 'steer',
      content: 'steer this run',
    }))
    expect(result.pendingRunInputs).toEqual([])
    expect(result.messages.map((m) => [m.id, m.role])).toEqual([
      [expect.any(String), 'user'],
      ['assistant-1', 'assistant'],
      ['user-steer-1', 'user'],
      ['assistant-2', 'assistant'],
    ])
    expect(result.messages[2].parts).toEqual([{ type: 'text', text: 'steer this run' }])
    expect(result.messages[3].parts).toEqual([
      { type: 'task', taskType: 'generating', state: 'completed' },
      { type: 'text', text: 'steered reply', state: 'done' },
    ])
  })
  it('clears every pending input acknowledged by a combined input_accepted event', async () => {
    const releaseEnd = deferred<StreamEvent>()
    const releaseAccepted = deferred<StreamEvent>()
    const releaseStart = deferred<StreamEvent>()
    const releaseFinalEnd = deferred<StreamEvent>()
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>, messageId = 'assistant-1') => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', message_id: messageId, type, payload },
    })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      releaseEnd.promise,
      releaseAccepted.promise,
      releaseStart.promise,
      releaseFinalEnd.promise,
      runEvent(7, 'run_end', { status: 'completed', message_id: 'assistant-2' }, 'assistant-2'),
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    const sending = result.sendMessage('initial')
    await flush()
    await result.sendMessage('first steer')
    await flush()
    await result.sendMessage('second steer')
    await flush()
    const requestIds = result.pendingRunInputs.map((input) => input.requestId)
    expect(result.pendingRunInputs.map((input) => input.content)).toEqual(['first steer', 'second steer'])

    releaseEnd.resolve(runEvent(3, 'message_end', { usage: {} }, 'assistant-1'))
    releaseAccepted.resolve(runEvent(4, 'input_accepted', {
      kind: 'steer',
      content: 'first steer\n\nsecond steer',
      sequence: 2,
      request_id: requestIds[1],
      request_ids: requestIds,
      user_message_id: 'user-steer-combined',
      message_id: 'assistant-2',
      created_at: '2026-08-31T00:00:01Z',
    }, 'assistant-2'))
    releaseStart.resolve(runEvent(5, 'message_start', {
      conversation_id: 'conversation-1',
      message_id: 'assistant-2',
      user_message_id: 'user-steer-combined',
    }, 'assistant-2'))
    releaseFinalEnd.resolve(runEvent(6, 'message_end', { usage: {} }, 'assistant-2'))
    await sending

    expect(result.pendingRunInputs).toEqual([])
    expect(result.messages.find((message) => message.id === 'user-steer-combined')?.parts).toEqual([
      { type: 'text', text: 'first steer\n\nsecond steer' },
    ])
  })
  it('inserts a canonical user message idempotently when replaying input_accepted without local pending row', async () => {
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>, messageId = 'assistant-1') => ({
      event: type,
      data: {
        run_id: 'run-1',
        sequence,
        timestamp: '2026-08-31T00:00:00Z',
        message_id: messageId,
        type,
        payload,
      },
    })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      runEvent(3, 'message_end', { usage: {} }, 'assistant-1'),
      runEvent(4, 'input_accepted', {
        kind: 'steer',
        content: 'replayed instruction',
        sequence: 1,
        user_message_id: 'user-steer-replayed',
        message_id: 'assistant-2',
        created_at: '2026-08-31T00:00:01Z',
      }, 'assistant-2'),
      runEvent(5, 'message_start', {
        conversation_id: 'conversation-1',
        message_id: 'assistant-2',
        user_message_id: 'user-steer-replayed',
      }, 'assistant-2'),
      runEvent(6, 'run_end', { status: 'completed', message_id: 'assistant-2' }, 'assistant-2'),
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    const steeredUsers = result.messages.filter((message) => message.id === 'user-steer-replayed')
    expect(steeredUsers).toHaveLength(1)
    expect(steeredUsers[0].role).toBe('user')
    expect(steeredUsers[0].parts).toEqual([{ type: 'text', text: 'replayed instruction' }])
    expect(result.messages.some((message) => message.id === 'assistant-2')).toBe(true)
    expect(result.messages.find((message) => message.id === 'assistant-1')?.metadata).not.toHaveProperty('runInputState')
  })


  it('deduplicates replayed run envelopes before assistant parts and message end effects', async () => {
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>) => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', type, payload },
    })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      runEvent(3, 'content_delta', { delta: 'once' }),
      runEvent(3, 'content_delta', { delta: 'once' }),
      runEvent(4, 'tool_call', { tool_call_id: 'tool-1', tool_name: 'lookup', arguments: {} }),
      runEvent(4, 'tool_call', { tool_call_id: 'tool-1', tool_name: 'lookup', arguments: {} }),
      runEvent(5, 'tool_result', { tool_call_id: 'tool-1', tool_name: 'lookup', result: 'done', is_error: false }),
      runEvent(5, 'tool_result', { tool_call_id: 'tool-1', tool_name: 'lookup', result: 'done', is_error: false }),
      runEvent(6, 'message_end', {}),
      runEvent(6, 'message_end', {}),
      runEvent(7, 'run_end', { status: 'completed', message_id: 'assistant-1' }),
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    await result.sendMessage('question')

    const assistant = result.messages.find((message) => message.id === 'assistant-1')!
    expect(assistant.parts.filter((part) => part.type === 'text' && part.text === 'once')).toHaveLength(1)
    expect(assistant.parts.filter((part) => part.type === 'tool-call' && part.toolCallId === 'tool-1')).toHaveLength(1)
    expect(assistant.parts.filter((part) => part.type === 'tool-result' && part.toolCallId === 'tool-1')).toHaveLength(1)
    expect(assistant.metadata).toMatchObject({ isLoading: false, isError: false })
  })

  it('waits for server run_end before completing a durable stop', async () => {
    const release = deferred<StreamEvent>()
    const abort = mock()
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>) => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', type, payload },
    })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      runEvent(3, 'content_delta', { delta: 'partial' }),
      release.promise,
    ]
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort })

    const sending = result.sendMessage('question')
    await flush()
    const stopping = result.stop()
    await flush()

    expect(stopRun).toHaveBeenCalledWith('agent-1', 'run-1')
    expect(result.runStatus).toBe('stopping')
    expect(result.status).toBe('streaming')
    expect(abort).not.toHaveBeenCalled()

    release.resolve(runEvent(4, 'run_end', { status: 'stopped', message_id: 'assistant-1' }))
    await stopping
    await sending

    expect(result.runStatus).toBe('stopped')
    expect(result.status).toBe('idle')
    expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({ type: 'stopped' })
  })
  it('finalizes a durable stop immediately when the API reports stopped', async () => {
    const release = deferred<StreamEvent>()
    const abort = mock()
    const onStreamEnd = mock()
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>) => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', type, payload },
    })
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'queued' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    const streamRun = mock(() => ({ stream: Promise.resolve(new Response()), abort }))
    const durableApi = { ...agentsApi, startRun, streamRun } as unknown as NonNullable<HookOptions['api']>
    options = { agentId: 'agent-1', api: durableApi, onStreamEnd }
    renderHookHarness()
    stopRun.mockResolvedValue({ status: 'stopped' })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      runEvent(3, 'content_delta', { delta: 'partial' }),
      release.promise,
    ]

    const sending = result.sendMessage('question')
    for (let i = 0; i < 8; i += 1) await flush()
    const stopping = result.stop()
    await stopping

    expect(stopRun).toHaveBeenCalledWith('agent-1', 'run-1')
    expect(abort).toHaveBeenCalledTimes(1)
    expect(result.runStatus).toBe('stopped')
    expect(result.status).toBe('idle')
    expect(onStreamEnd).toHaveBeenCalledTimes(1)
    expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({ type: 'stopped' })

    release.resolve({ event: 'content_delta', data: { delta: 'late' } })
    await sending
    expect(result.messages.find((message) => message.id === 'assistant-1')?.parts).not.toContainEqual({
      type: 'text',
      text: 'late',
    })
  })
  it('clears pendingRunInputs when stop is called', async () => {
    const startRun = mock(async () => ({
      run_id: 'run-1',
      conversation_id: 'conversation-1',
      user_message_id: 'user-1',
      status: 'queued' as const,
      stream_url: '/agents/agent-1/chat/runs/run-1/stream',
    }))
    const durableApi = { ...agentsApi, startRun } as unknown as NonNullable<HookOptions['api']>
    options = { agentId: 'agent-1', api: durableApi }
    renderHookHarness()
    stopRun.mockResolvedValue({ status: 'stopped' })

    // Send message and simulate pendingRunInput
    const sending = result.sendMessage('hello')
    await flush()
    await result.stop()
    expect(result.pendingRunInputs).toEqual([])
    await sending
  })
  it('removes a failed steering message and reports the API error', async () => {
    const onError = mock()
    options = { agentId: 'agent-1', onError }
    renderHookHarness()
    const release = deferred<StreamEvent>()
    const runEvent = (sequence: number, type: string, payload: Record<string, unknown>) => ({
      event: type,
      data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', type, payload },
    })
    streamEvents = [
      runEvent(1, 'run_start', { status: 'running', run_id: 'run-1' }),
      runEvent(2, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }),
      release.promise,
    ]
    postRunInput.mockRejectedValue(new Error('Run input was rejected'))
    chatStream.mockReturnValue({ stream: Promise.resolve(new Response()), abort: mock() })

    const sending = result.sendMessage('initial')
    for (let attempt = 0; attempt < 10 && result.runId !== 'run-1'; attempt += 1) await flush()
    await result.sendMessage('steer this run')
    for (let attempt = 0; attempt < 10 && result.pendingRunInputs.length > 0; attempt += 1) await flush()

    expect(postRunInput).toHaveBeenCalledWith('agent-1', 'run-1', expect.objectContaining({ content: 'steer this run' }))
    expect(result.pendingRunInputs).toEqual([])
    expect(onError).toHaveBeenCalledWith({ message: 'Run input was rejected' })
    release.resolve(runEvent(3, 'run_end', { status: 'completed', message_id: 'assistant-1' }))
    await sending
  })

  it('skips replayed finished round messages and inserts input_accepted before existing next placeholder', async () => {
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    })
    const onStreamEnd = mock()
    try {
      getRunStatus.mockResolvedValue({
        id: 'run-1',
        agent_id: 'agent-1',
        conversation_id: 'conversation-1',
        mode: 'send',
        status: 'running',
        canonical_message_id: 'assistant-2',
      })
      const release = deferred<StreamEvent>()
      const runEvent = (sequence: number, type: string, payload: Record<string, unknown>, messageId = 'assistant-1') => ({
        event: type,
        data: { run_id: 'run-1', sequence, timestamp: '2026-08-31T00:00:00Z', message_id: messageId, type, payload },
      })
      streamEvents = [
        runEvent(1, 'message_start', { conversation_id: 'conversation-1', message_id: 'assistant-1' }, 'assistant-1'),
        runEvent(2, 'content_delta', { delta: 'should skip' }, 'assistant-1'),
        runEvent(3, 'message_end', { usage: {} }, 'assistant-1'),
        runEvent(4, 'input_accepted', {
          kind: 'steer',
          content: 'inserted before round 2 placeholder',
          sequence: 1,
          user_message_id: 'user-2',
          message_id: 'assistant-2',
          created_at: '2026-08-31T00:00:02Z',
        }, 'assistant-2'),
        runEvent(5, 'message_start', {
          conversation_id: 'conversation-1',
          message_id: 'assistant-2',
          user_message_id: 'user-2',
        }, 'assistant-2'),
        release.promise,
        runEvent(7, 'message_end', { usage: {} }, 'assistant-2'),
      ]

      streamRun.mockReturnValue({
        stream: Promise.resolve(new Response()),
        abort: mock(() => {}),
      })
      options = {
        agentId: 'agent-1',
        conversationId: 'conversation-1',
        initialMessages: [
          { id: 'user-1', role: 'user', parts: [{ type: 'text', text: 'first' }] },
          { id: 'assistant-1', role: 'assistant', parts: [{ type: 'text', text: 'done round 1', state: 'done' }] },
          {
            id: 'assistant-2',
            role: 'assistant',
            parts: [{ type: 'task', taskType: 'generating', state: 'active' }],
            metadata: { isLoading: true },
          },
        ],
        onStreamEnd,
      }
      stateSlots = []
      refSlots = []
      renderHookHarness()
      result.reconnect()
      for (let i = 0; i < 12; i += 1) await flush()

      release.resolve(runEvent(6, 'content_delta', { delta: 'round 2 answer' }, 'assistant-2'))
      for (let i = 0; i < 8; i += 1) await flush()

      expect(result.messages.find((m) => m.id === 'assistant-1')?.parts).toEqual([
        { type: 'text', text: 'done round 1', state: 'done' },
      ])
      const user2Idx = result.messages.findIndex((m) => m.id === 'user-2')
      const assistant2Idx = result.messages.findIndex((m) => m.id === 'assistant-2')
      expect(user2Idx).toBeGreaterThan(-1)
      expect(assistant2Idx).toBe(user2Idx + 1)
      expect(result.messages[assistant2Idx].parts.some((p) => p.type === 'text' && p.text.includes('round 2 answer'))).toBe(true)
    } finally {
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
})
