/* eslint-disable react-hooks/rules-of-hooks */
import { beforeEach, describe, expect, mock, test } from 'bun:test'

let stateIndex = 0
let states: unknown[] = []
let refs: unknown[] = []
let refIndex = 0
let effects: Array<() => void | (() => void)> = []

const reactInternals = {
  H: null,
  A: null,
  T: null,
  S: null,
  V: null,
  recentlyCreatedOwnerStacks: 0,
}

mock.module('react', () => ({
  default: { __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: reactInternals },
  __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: reactInternals,
  useCallback: (fn: unknown) => fn,
  act: (callback: () => unknown) => callback(),
  useMemo: (fn: () => unknown) => fn(),
  useEffect: (effect: () => void | (() => void)) => effects.push(effect),
  useRef: (initialValue: unknown) => refs[refIndex++] ??= { current: initialValue },
  useState: (initialValue: unknown) => {
    const index = stateIndex++
    if (states[index] === undefined) states[index] = initialValue
    const setState = (value: unknown) => {
      states[index] = typeof value === 'function' ? (value as (current: unknown) => unknown)(states[index]) : value
    }
    return [states[index], setState]
  },
}))

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))

mock.module('@/lib/api', () => {
  const agentsApi = {
    chatStream: mock(),
    startRun: undefined,
    streamRun: undefined,
    getConversation: mock(),
    getRunStatus: mock(),
    getRunEvents: mock(),
    postRunInput: mock(),
    stopRun: mock(),
  }
  return {
    agentsApi,
    publicAgentsApi: agentsApi,
    parseSSEStream: mock(),
  }
})

mock.module('@/lib/api/client', () => ({
  getErrorMessage: (error: unknown) => error instanceof Error ? error.message : 'api-error',
}))

mock.module('@/lib/utils/tool-result', () => ({
  parseToolResultOutput: (output: unknown) => output,
  extractToolCitationSources: () => [],
  shouldDisplayMediaResultInBody: () => true,
}))
mock.module('@/lib/utils/message-converter', () => ({
  convertBackendMessages: () => [],
}))

const { agentsApi, parseSSEStream } = await import('@/lib/api')
const { useChat } = await import('./use-chat')

const chatStream = agentsApi.chatStream as ReturnType<typeof mock>
const parseStream = parseSSEStream as ReturnType<typeof mock>
const getConversation = agentsApi.getConversation as ReturnType<typeof mock>
const getRunStatus = agentsApi.getRunStatus as typeof chatStream
const getRunEvents = agentsApi.getRunEvents as typeof chatStream
const stopRun = agentsApi.stopRun as typeof chatStream

function useRenderedChat(options: Parameters<typeof useChat>[0]) {
  stateIndex = 0
  refIndex = 0
  return useChat(options)
}

function rerender(options: Parameters<typeof useChat>[0]) {
  return useRenderedChat(options)
}

function resetHookStorage() {
  stateIndex = 0
  refIndex = 0
  states = []
  refs = []
}

function runEffects() {
  const pending = effects
  effects = []
  pending.forEach((effect) => { effect() })
}

function okResponse() {
  return { ok: true, json: async () => ({}) } as Response
}

async function* events(items: Array<{ event: string; data: unknown }>) {
  for (const item of items) yield item
}

describe('useChat', () => {
  beforeEach(() => {
    resetHookStorage()
    effects = []
    chatStream.mockReset()
    parseStream.mockReset()
    getConversation.mockReset()
    getRunStatus.mockReset()
    getRunEvents.mockReset()
    stopRun.mockReset()
  })

  test('sends trimmed text with attachments and stores streamed reply', async () => {
    const abort = mock()
    const onConversationChange = mock()
    const onStreamStart = mock()
    const onStreamEnd = mock()
    chatStream.mockReturnValue({ stream: Promise.resolve(okResponse()), abort })
    parseStream.mockReturnValue(events([
      { event: 'message_start', data: { conversation_id: 'conversation-2', message_id: 'assistant-db' } },
      { event: 'content_delta', data: { delta: 'Hello' } },
      { event: 'message_end', data: { version_number: 2, version_count: 3 } },
    ]))

    const options = {
      agentId: 'agent-1',
      conversationId: 'conversation-1',
      variables: { locale: 'en' },
      onConversationChange,
      onStreamStart,
      onStreamEnd,
    }
    await useRenderedChat(options).sendMessage(
      '  Hi  ',
      [{ type: 'image_url', url: 'https://example.test/image.png' }],
      [{ id: 'file-1', filename: 'notes.txt', size: 12 }]
    )
    const hook = rerender(options)

    expect(chatStream).toHaveBeenCalledWith('agent-1', {
      message: 'Hi',
      images: [{ type: 'image_url', url: 'https://example.test/image.png' }],
      file_urls: [{ id: 'file-1', filename: 'notes.txt', size: 12 }],
      conversation_id: 'conversation-1',
      variables: { locale: 'en' },
    })
    expect(onConversationChange).toHaveBeenCalledWith('conversation-2')
    expect(onStreamStart).toHaveBeenCalled()
    expect(onStreamEnd).toHaveBeenCalled()
    expect(hook.conversationId).toBe('conversation-2')
    expect(hook.status).toBe('idle')
    expect(hook.messages).toHaveLength(2)
    expect(hook.messages[0].parts).toMatchObject([
      { type: 'text', text: 'Hi' },
      { type: 'image', url: 'https://example.test/image.png' },
      { type: 'file', filename: 'notes.txt', size: 12 },
    ])
    expect(hook.messages[1]).toMatchObject({
      id: 'assistant-db',
      role: 'assistant',
      versionNumber: 2,
      versionCount: 3,
      metadata: { isLoading: false, isError: false },
    })
    expect(hook.messages[1].parts).toContainEqual({ type: 'text', text: 'Hello', state: 'done' })
  })

  test('ignores blank messages', async () => {
    await useRenderedChat({ agentId: 'agent-1' }).sendMessage('   ')

    expect(chatStream).not.toHaveBeenCalled()
    expect(rerender({ agentId: 'agent-1' }).messages).toEqual([])
  })

  test('marks streaming message as manually stopped', async () => {
    let rejectStream!: (error: Error) => void
    const abortError = new Error('aborted')
    abortError.name = 'AbortError'
    const abort = mock(() => rejectStream(abortError))
    chatStream.mockReturnValue({
      stream: new Promise<Response>((_, reject) => { rejectStream = reject }),
      abort,
    })
    parseStream.mockReturnValue(events([]))

    const options = { agentId: 'agent-1' }
    const sendPromise = useRenderedChat(options).sendMessage('stop me')
    const loadingHook = rerender(options)
    expect(loadingHook.status).toBe('loading')

    void loadingHook.stop()
    await sendPromise
    const hook = rerender(options)

    expect(abort).toHaveBeenCalled()
    expect(hook.status).toBe('idle')
    expect(hook.messages[1].metadata).toMatchObject({
      isLoading: false,
      isManuallyStopped: true,
    })
    expect(hook.messages[1].parts.at(-1)).toMatchObject({ type: 'stopped' })
  })

  test('reset clears messages, conversation, and previous errors', async () => {
    chatStream.mockReturnValue({ stream: Promise.resolve({ ok: false, status: 429, json: async () => ({}) } as Response), abort: mock() })
    parseStream.mockReturnValue(events([]))
    const onError = mock()
    const options = { agentId: 'agent-1', conversationId: 'conversation-1', onError }

    await useRenderedChat(options).sendMessage('fail')
    expect(onError).toHaveBeenCalled()
    expect(rerender(options).messages[1].metadata?.isError).toBe(true)

    useRenderedChat(options).reset()
    const hook = rerender(options)

    expect(hook.messages).toEqual([])
    expect(hook.conversationId).toBeNull()
    expect(hook.error).toBeNull()
    expect(hook.status).toBe('idle')
  })

  test('clears the previous conversation approval and restores it on return', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
        addEventListener: () => {},
        removeEventListener: () => {},
      },
    })
    getRunStatus.mockResolvedValue({
      id: 'run-1', status: 'waiting', pending_tool_call_id: 'call-1',
      pending_tool_name: 'tool:delete',
      pending_tool_input: { interaction_kind: 'tool_approval', execution_id: 'execution-1', tool_description: 'Delete the selected event' },
    })
    getRunEvents.mockResolvedValue([])
    const options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    let hook = useRenderedChat(options)
    try {
      runEffects()
      await Promise.resolve()
      await Promise.resolve()
      hook = rerender(options)
      expect(hook.pendingToolApproval?.executionId).toBe('execution-1')
      const assistantId = '11111111-1111-4111-8111-111111111111'
      const userId = '22222222-2222-4222-8222-222222222222'
      hook.setMessages([
        { id: userId, role: 'user', parts: [{ type: 'text', text: 'hello' }] },
        { id: assistantId, role: 'assistant', parts: [{ type: 'text', text: 'waiting' }] },
      ])
      hook = rerender(options)
      await hook.regenerate(assistantId)
      await hook.editMessage(userId, 'changed')
      await hook.switchVersion(assistantId, 0)
      expect(chatStream).not.toHaveBeenCalled()
      expect(hook.messages[1].id).toBe(assistantId)

      hook.setConversationId('conversation-2')
      hook = rerender(options)
      runEffects()
      hook = rerender(options)
      expect(hook.pendingToolApproval).toBeNull()
      expect(hook.runStatus).toBeNull()

      hook.setConversationId('conversation-1')
      hook = rerender(options)
      runEffects()
      await Promise.resolve()
      await Promise.resolve()
      hook = rerender(options)
      expect(hook.pendingToolApproval?.executionId).toBe('execution-1')
      expect(hook.pendingToolApproval?.toolDescription).toBe('Delete the selected event')
      expect(stopRun).not.toHaveBeenCalled()
    } finally {
      hook.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  test('stops only the local subscription on conversation switch and reconnects from the saved sequence', async () => {
    const originalWindow = globalThis.window
    const storage = new Map<string, string>([
      ['clouisle:agent-run:agent-1:conversation-1', JSON.stringify({ runId: 'run-1', lastSequence: 0 })],
    ])
    const listeners = new Map<string, () => void>()
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
        addEventListener: (type: string, listener: () => void) => listeners.set(type, listener),
        removeEventListener: (type: string) => listeners.delete(type),
      },
    })
    getRunStatus.mockResolvedValue({ id: 'run-1', status: 'running' })
    getRunEvents
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([
        { run_id: 'run-1', sequence: 1, timestamp: '2026-08-31T00:00:00Z', type: 'run_start', payload: { status: 'running', run_id: 'run-1' } },
        { run_id: 'run-1', sequence: 2, timestamp: '2026-08-31T00:00:00Z', type: 'message_start', message_id: 'assistant-1', payload: { conversation_id: 'conversation-1', message_id: 'assistant-1' } },
        { run_id: 'run-1', sequence: 3, timestamp: '2026-08-31T00:00:00Z', type: 'content_delta', payload: { delta: 'reconnected' } },
        { run_id: 'run-1', sequence: 4, timestamp: '2026-08-31T00:00:00Z', type: 'message_end', payload: {} },
        { run_id: 'run-1', sequence: 5, timestamp: '2026-08-31T00:00:00Z', type: 'run_end', message_id: 'assistant-1', payload: { status: 'completed', message_id: 'assistant-1' } },
      ])

    const options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    let hook = useRenderedChat(options)
    runEffects()
    await Promise.resolve()
    await Promise.resolve()
    hook = rerender(options)
    expect(getRunEvents).toHaveBeenCalledWith('agent-1', 'run-1', 0)

    hook.setConversationId('conversation-2')
    hook = rerender(options)
    runEffects()
    await Promise.resolve()
    expect(stopRun).not.toHaveBeenCalled()

    hook.setConversationId('conversation-1')
    hook = rerender(options)
    runEffects()
    await Promise.resolve()
    await Promise.resolve()
    hook = rerender(options)

    expect(getRunEvents).toHaveBeenCalledTimes(2)
    expect(stopRun).not.toHaveBeenCalled()
    expect(hook.messages.find((message) => message.id === 'assistant-1')?.parts).toContainEqual({
      type: 'text', text: 'reconnected', state: 'done',
    })
    expect(hook.runStatus).toBe('completed')
    Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
  })

  test('restores a waiting ask_user run from the URL-opened conversation without a local snapshot', async () => {
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: () => null,
          setItem: () => undefined,
          removeItem: () => undefined,
        },
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      },
    })
    getConversation.mockResolvedValue({
      messages: [],
      active_run_id: 'run-1',
    })
    getRunStatus.mockResolvedValue({
      id: 'run-1',
      agent_id: 'agent-1',
      conversation_id: 'conversation-1',
      mode: 'send',
      status: 'waiting',
      pending_tool_call_id: 'call-ask',
      pending_tool_name: 'ask_user',
      pending_tool_input: {
        questions: [
          { id: 'target', question: 'Where?', options: ['cloud'], required: true },
        ],
      },
    })
    getRunEvents.mockResolvedValue([])

    const options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    let hook = useRenderedChat(options)
    try {
      runEffects()
      for (let step = 0; step < 12; step += 1) await Promise.resolve()
      await new Promise(resolve => setTimeout(resolve, 0))
      for (let step = 0; step < 12; step += 1) await Promise.resolve()
      hook = rerender(options)

      // A fresh browser has no local run snapshot: the conversation detail's
      // active_run_id is the only way back to the waiting interaction.
      expect(getConversation).toHaveBeenCalledWith('conversation-1')
      expect(getRunStatus).toHaveBeenCalledWith('agent-1', 'run-1')
      expect(hook.runStatus).toBe('waiting')
      expect(hook.pendingAskUserToolCallId).toBe('call-ask')
      expect(hook.pendingToolApproval).toBeNull()
    } finally {
      hook.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })

  test('restores a pending tool approval from the URL-opened conversation without a local snapshot', async () => {
    const originalWindow = globalThis.window
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        sessionStorage: {
          getItem: () => null,
          setItem: () => undefined,
          removeItem: () => undefined,
        },
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      },
    })
    getConversation.mockResolvedValue({ messages: [], active_run_id: 'run-1' })
    getRunStatus.mockResolvedValue({
      id: 'run-1',
      agent_id: 'agent-1',
      conversation_id: 'conversation-1',
      mode: 'send',
      status: 'waiting',
      pending_tool_call_id: 'call-1',
      pending_tool_name: 'tool:delete',
      pending_tool_input: {
        interaction_kind: 'tool_approval',
        execution_id: 'execution-1',
        tool_description: 'Delete the selected event',
      },
    })
    getRunEvents.mockResolvedValue([])

    const options = { agentId: 'agent-1', conversationId: 'conversation-1' }
    let hook = useRenderedChat(options)
    try {
      runEffects()
      for (let step = 0; step < 12; step += 1) await Promise.resolve()
      await new Promise(resolve => setTimeout(resolve, 0))
      for (let step = 0; step < 12; step += 1) await Promise.resolve()
      hook = rerender(options)

      expect(getRunStatus).toHaveBeenCalledWith('agent-1', 'run-1')
      expect(hook.runStatus).toBe('waiting')
      expect(hook.pendingToolApproval?.executionId).toBe('execution-1')
      expect(hook.pendingAskUserToolCallId).toBeNull()
    } finally {
      hook.reset()
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
    }
  })
})
