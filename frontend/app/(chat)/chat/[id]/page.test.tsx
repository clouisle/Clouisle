import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { MemoryRouter, Route, Routes, useLocation, useNavigate, useParams, useSearchParams as useRouteSearchParams } from 'react-router-dom'
import { act, create, type ReactTestRenderer } from '../../../../test-utils/rtl-renderer'

const push = mock()
const replace = mock()
const getPublicAgent = mock()
const getConversations = mock()
const getConversation = mock()
const getRunStatus = mock()
const getConversationState = mock()
let feedEvents: Array<{ event: string; data: unknown }> = []
let feedError: Error | null = null
const streamConversationFeed = mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() }))
const refreshConversationState = mock()
const primeConversationState = mock()
const deleteConversation = mock()
const updateConversation = mock()
const uploadFileWithProgress = mock()
const getStoredRunSnapshot = mock(() => null as { runId: string; lastSequence: number } | null)
const convertBackendMessages = mock((messages: unknown[]) => messages.map((message, index) => ({ id: `converted-${index}`, role: 'user', content: String(message) })))
const sendMessage = mock()
const regenerate = mock()
const editMessage = mock()
const switchVersion = mock()
const stop = mock()
const resetChat = mock()
const setMessages = mock()
const setConversationId = mock()
const toastError = mock()
const disconnect = mock()
const observe = mock()
const clearInterval = mock()
const clearTimeoutMock = mock()
let timeoutCallbacks: Array<() => void> = []
const setTimeoutMock = mock((callback: () => void) => {
  timeoutCallbacks.push(callback)
  return 0
})
const setIntervalMock = mock((callback: () => void) => {
  intervalCallbacks.push(callback)
  return 0
})
let intervalCallbacks: Array<() => void> = []
let token: string | null = 'token'
let query = new URLSearchParams()
let useRealNavigation = false
let chatState = {
  messages: [] as Array<Record<string, unknown>>,
  isLoading: false,
  isStreaming: false,
  conversationId: null as string | null,
  runStatus: null as string | null,
  pendingAskUserToolCallId: null as string | null,
  submitAskUser: undefined as ((toolCallId: string, answer: { answers: Record<string, unknown>; skipped?: boolean }) => Promise<void>) | undefined,
}
let chatOptions: {
  onConversationChange?: (conversationId: string) => void
  onStreamEnd?: () => void
} = {}
let chatContainerProps: Record<string, unknown> = {}
let chatInputProps: Record<string, unknown> = {}
let intersectionCallback: ((entries: Array<{ isIntersecting: boolean }>) => void) | undefined
let conversationPanelResizeHandler: ((panelSize: { inPixels: number }) => void) | undefined
let previewCanvasIsResizing = false
let pendingAskUserFormProps: Record<string, unknown> = {}
let faviconHref: string | null = null
const router = { push, replace }
const searchParams = { get: (key: string) => query.get(key), toString: () => query.toString() }
const translate = (key: string, values?: Record<string, unknown>) => values ? `${key}:${JSON.stringify(values)}` : key

class ApiError extends Error {
  constructor(public code: number, message = 'request failed', public data?: unknown) {
    super(message)
  }
}

mock.module('@/lib/navigation', () => ({
  useParams,
  useRouter: () => {
    const navigate = useNavigate()
    return React.useMemo(() => useRealNavigation ? {
      push: (href: string) => navigate(href),
      replace: (href: string) => navigate(href, { replace: true }),
    } : router, [navigate])
  },
  useSearchParams: () => {
    const [params] = useRouteSearchParams()
    return useRealNavigation ? params : searchParams
  },
}))
mock.module('@/lib/link', () => ({ default: ({ children, href }: React.PropsWithChildren<{ href: string }>) => <a href={href}>{children}</a> }))
mock.module('@/lib/image', () => ({ default: ({ alt, src }: { alt: string; src: string }) => <img alt={alt} src={src} /> }))
mock.module('@/lib/i18n', () => ({ useTranslations: () => translate }))
mock.module('sonner', () => ({ toast: { error: toastError } }))
mock.module('@/lib/api', () => ({
  ApiError,
  parseSSEStream: async function* () {
    for (const event of feedEvents) yield event
    if (feedError) throw feedError
    await new Promise(() => {})
  },
  agentsApi: {
    streamConversationFeed,
    getConversationState,
    chatStream: mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() })),
    getConversation: mock(() => Promise.resolve({ messages: [] })),
    editMessageStream: mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() })),
    regenerateStream: mock(() => ({ stream: Promise.resolve(new Response()), abort: mock() })),
    getMessageVersions: mock(() => Promise.resolve([])),
    switchMessageVersion: mock(() => Promise.resolve()),
  },
  publicAgentsApi: { getPublicAgent, getConversations, getConversation, getRunStatus, deleteConversation, updateConversation },
  uploadApi: { uploadFileWithProgress },
  toolExecutionsApi: { get: mock(async () => ({ status: 'awaiting_approval', operation: 'run', parameters_preview: {} })) },
  runInteractionsApi: {
    list: mock(async () => ({ items: [], total: 0, page: 1, page_size: 20 })),
    respond: mock(async () => ({ outcome: 'accept' })),
  },
  getElicitationUrl: () => null,
}))
mock.module('@/lib/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }))
mock.module('@/lib/utils/message-converter', () => ({ convertBackendMessages }))
const removeRunSnapshot = mock(() => {})
mock.module('@/hooks/use-chat', () => ({
  getStoredRunSnapshot,
  removeRunSnapshot,
  useChat: (options: { onConversationChange?: (conversationId: string) => void }) => {
    chatOptions = options
    return {
      ...chatState, sendMessage, regenerate, editMessage, switchVersion, stop, reset: resetChat, refreshConversationState, primeConversationState,
      setMessages, setConversationId,
    }
  },
}))

function element(tag: keyof React.JSX.IntrinsicElements) {
  return function MockElement({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) {
    return React.createElement(tag, props, children)
  }
}
const passthrough = ({ children }: React.PropsWithChildren) => <>{children}</>
function mockResizablePanel({ children, onResize }: React.PropsWithChildren<Record<string, unknown>>) {
  if (typeof onResize === 'function') {
    conversationPanelResizeHandler = onResize as (panelSize: { inPixels: number }) => void
  }
  return <>{children}</>
}

const conditional = ({ children, open = true }: React.PropsWithChildren<{ open?: boolean }>) => open ? <>{children}</> : null
mock.module('lucide-react', () => ({
  Loader2: element('i'), LogIn: element('i'), ArrowLeft: element('i'), AlertCircle: element('i'),
  SquarePen: element('i'), PanelLeftClose: element('i'), PanelLeft: element('i'), MessageSquare: element('i'),
  Trash2: element('i'), MoreHorizontal: element('i'), Sparkles: element('i'), Pencil: element('i'),
  ChevronDown: element('i'), ChevronUp: element('i'), RefreshCw: element('i'),
  ShieldCheck: element('i'), AlertTriangle: element('i'), ExternalLink: element('i'), ServerCog: element('i'),
}))
mock.module('@/components/ui/button', () => ({ Button: element('button') }))
mock.module('@/components/ui/input', () => ({ Input: element('input') }))
mock.module('@/components/ui/label', () => ({ Label: element('label') }))
mock.module('@/components/ui/alert', () => ({ Alert: element('section'), AlertDescription: element('p'), AlertTitle: element('h1') }))
mock.module('@/components/ui/dialog', () => ({
  Dialog: conditional, DialogContent: passthrough, DialogDescription: element('p'), DialogFooter: passthrough,
  DialogHeader: passthrough, DialogTitle: element('h2'),
}))
mock.module('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: passthrough, DropdownMenuContent: passthrough, DropdownMenuItem: element('button'), DropdownMenuTrigger: element('button'),
}))
mock.module('@/components/ui/resizable', () => ({ ResizableHandle: element('div'), ResizablePanel: mockResizablePanel, ResizablePanelGroup: passthrough }))
mock.module('@/components/ui/collapsible', () => ({ Collapsible: passthrough, CollapsibleContent: passthrough, CollapsibleTrigger: element('button') }))
mock.module('@/components/chat/code-preview-canvas', () => ({
  CodePreviewCanvas: ({ onClose, isResizing }: { onClose: () => void; isResizing?: boolean }) => {
    previewCanvasIsResizing = Boolean(isResizing)
    return <button data-preview data-resizing={String(Boolean(isResizing))} onClick={onClose}>preview</button>
  },
}))
mock.module('@/components/chat', () => ({
  ChatContainer: (props: Record<string, unknown>) => {
    chatContainerProps = props
    return <div data-chat-container>{props.messages instanceof Array && props.messages.length > 0 ? 'messages' : props.emptyState as React.ReactNode}</div>
  },
  ChatInput: (props: Record<string, unknown>) => {
    chatInputProps = props
    return <button data-chat-input onClick={() => (props.onSubmit as (message: string) => void)('typed message')}>input</button>
  },
  PendingAskUserForm: (props: Record<string, unknown>) => {
    pendingAskUserFormProps = props
    return <div data-pending-ask-user-form />
  },
}))

mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TooltipContent: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  TooltipTrigger: ({ render, children, ...props }: { render?: React.ReactElement } & Record<string, unknown>) =>
    render ? React.cloneElement(render, { ...props, ...(children !== undefined ? { children } : {}) }) : <button {...props}>{children}</button>,
}))

const { default: PublicChatPage } = await import('./page')
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const agent = {
  id: 'agent-1', name: 'Safe Agent', description: 'Helpful description', opening_message: '',
  icon: '', avatar_url: '', suggested_questions: ['First question', 'Second question'], variables: [],
 enable_attachments: false, attachment_config: undefined, hide_tool_calls: false, hide_message_actions: false, hide_reasoning: false,
 input_modalities: ['text', 'image'],
 enable_citations: false,
  hide_artifact_list: true,
  created_by: { username: 'owner' },
}
const conversations = [
  { id: 'conv-1', title: 'First chat' },
  { id: 'conv-2', title: null },
]
let renderer: ReactTestRenderer | undefined

function chatRoute(agentId: string) {
  return (
    <MemoryRouter initialEntries={[`/chat/${agentId}`]}>
      <Routes><Route path="/chat/:id" element={<PublicChatPage />} /></Routes>
    </MemoryRouter>
  )
}

function render(agentId = 'agent-1') {
  act(() => { renderer = create(chatRoute(agentId), { createNodeMock: () => ({}) }) })
  return renderer!
}
async function flush() {
  await act(async () => { for (let index = 0; index < 8; index++) await Promise.resolve() })
}

function output() { return JSON.stringify(renderer!.toJSON()) }
function nodeText(node: ReactTestRenderer['root']): string {
  return node.children.map((child) => typeof child === 'string' ? child : nodeText(child)).join('')
}
function buttons(text: string) {
  return renderer!.root.findAllByType('button').filter((node) => nodeText(node) === text)
}
async function click(text: string, index = 0) {
  await act(async () => { await buttons(text)[index].props.onClick({ stopPropagation: mock() }) })
}

beforeEach(() => {
  token = 'token'
  query = new URLSearchParams()
  useRealNavigation = false
  chatState = {
    messages: [], isLoading: false, isStreaming: false, conversationId: null, runStatus: null,
    pendingAskUserToolCallId: null, submitAskUser: undefined,
  }
   chatContainerProps = {}
  intersectionCallback = undefined
  pendingAskUserFormProps = {}
  previewCanvasIsResizing = false
  conversationPanelResizeHandler = undefined
  faviconHref = null
  for (const fn of [push, replace, getPublicAgent, getConversations, getConversation, getRunStatus, deleteConversation, updateConversation, uploadFileWithProgress, getStoredRunSnapshot, removeRunSnapshot, convertBackendMessages, sendMessage, regenerate, editMessage, switchVersion, stop, resetChat, setMessages, setConversationId, toastError, disconnect, observe, clearInterval, clearTimeoutMock, setTimeoutMock, setIntervalMock]) fn.mockReset()
  feedEvents = []
  feedError = null
  streamConversationFeed.mockClear()
  refreshConversationState.mockClear()
  primeConversationState.mockClear()
  timeoutCallbacks = []
  intervalCallbacks = []
  setTimeoutMock.mockImplementation((callback: () => void) => {
    timeoutCallbacks.push(callback)
    return 0
  })
  setIntervalMock.mockImplementation((callback: () => void) => {
    intervalCallbacks.push(callback)
    return 0
  })
  getStoredRunSnapshot.mockImplementation(() => null)
  getConversationState.mockReset()
  getConversationState.mockResolvedValue({ active_run_id: null })
  convertBackendMessages.mockImplementation((messages: unknown[]) => messages.map((message, index) => ({ id: `converted-${index}`, role: 'user', content: String(message) })))
  getPublicAgent.mockResolvedValue(agent)
  getConversations.mockResolvedValue({ items: conversations, total: 2 })
  getConversation.mockResolvedValue({ messages: ['backend message'] })
  deleteConversation.mockResolvedValue(undefined)
  updateConversation.mockResolvedValue(undefined)
  sendMessage.mockResolvedValue(undefined)
  uploadFileWithProgress.mockResolvedValue({ url: 'https://files.example.test/safe.pdf' })

  Object.defineProperties(globalThis, {
    setInterval: { configurable: true, value: setIntervalMock },
    setTimeout: { configurable: true, value: setTimeoutMock },
    clearInterval: { configurable: true, value: clearInterval },
    clearTimeout: { configurable: true, value: clearTimeoutMock },
  })
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: mock(() => token) } })
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: { innerWidth: 1024 },
  })
  Object.defineProperty(globalThis, 'document', {
    configurable: true,
    value: {
      title: '',
      head: {
        appendChild: (node: { href?: string }) => { if (node?.href) faviconHref = node.href },
      },
      createElement: (tag: string) => tag === 'link' ? { rel: '', href: '', remove: () => { faviconHref = null } } : {},
      querySelectorAll: () => [] as Array<{ remove(): void }>,
    },
  })
  Object.defineProperty(globalThis, 'IntersectionObserver', {
    configurable: true,
    value: class {
      constructor(callback: (entries: Array<{ isIntersecting: boolean }>) => void) {
        intersectionCallback = callback
      }
      observe = (target: unknown) => observe(target)
      disconnect = disconnect
    },
  })
})
afterEach(() => {
  if (renderer) act(() => renderer!.unmount())
  renderer = undefined
})

describe('PublicChatPage', () => {
  test('shows loading, login, and safe missing-agent states', async () => {
    const { promise, resolve } = Promise.withResolvers<typeof agent>()
    getPublicAgent.mockReturnValueOnce(promise)
    render('new-agent-id')
    expect(output()).toContain('thinking-loader')
    expect(getPublicAgent).toHaveBeenCalledWith('new-agent-id')
    await act(async () => { resolve(agent) })
    await flush()
    expect(output()).toContain('Safe Agent')

    act(() => renderer!.unmount())
    token = null
    render()
    await flush()
    expect(output()).toContain('loginRequired')
    expect(renderer!.root.findByType('a').props.href).toBe('/login?redirect=/chat/agent-1')
    expect(getPublicAgent).toHaveBeenCalledTimes(1)

    act(() => renderer!.unmount())
    token = 'token'
    getPublicAgent.mockRejectedValueOnce(new ApiError(404, 'secret upstream detail'))
    render()
    await flush()
    expect(output()).toContain('agentNotFound')
    expect(output()).not.toContain('secret upstream detail')
    await click('backToHome')
    expect(push).toHaveBeenCalledWith('/')
  })

  test('loads the agent and URL conversation and wires message actions', async () => {
    query = new URLSearchParams('conversation=conv-1&source=share')
    render()
    await flush()

    expect(getPublicAgent).toHaveBeenCalledWith('agent-1')
    expect(getConversations).toHaveBeenCalledWith('agent-1', { page: 1, pageSize: 15 })
    expect(getConversation).toHaveBeenCalledWith('conv-1')
    expect(convertBackendMessages).toHaveBeenCalledWith(['backend message'])
    expect(setMessages).toHaveBeenCalledWith([{ id: 'converted-0', role: 'user', content: 'backend message' }])
    expect(setConversationId).toHaveBeenCalledWith('conv-1')
    expect(document.title).toBe('Safe Agent')
    expect(chatContainerProps.onRegenerate).toBe(regenerate)
    expect(chatContainerProps.onEditMessage).toBe(editMessage)
    expect(chatContainerProps.onSwitchVersion).toBe(switchVersion)
    expect(chatContainerProps.showUserMessageScale).toBe(true)
    expect(chatContainerProps.hideArtifactList).toBe(true)
    expect(chatInputProps.onStop).toBe(stop)
  })
  test('aligns the conversation loading skeleton with message content', async () => {
    query = new URLSearchParams('conversation=conv-1')
    let resolveConversation!: (value: { messages: unknown[] }) => void
    getConversation.mockImplementationOnce(() => new Promise((resolve) => { resolveConversation = resolve }))

    render()
    await flush()

    const skeleton = renderer!.root.findByProps({ 'data-testid': 'chat-history-loading-skeleton' })
    const content = renderer!.root.findByProps({ 'data-testid': 'chat-history-loading-content' })
    expect(skeleton.props.className).toContain('pt-[76px]')
    expect(skeleton.props.className).not.toContain('px-4')
    expect(content.props.className).toContain('mx-auto max-w-3xl px-4')

    await act(async () => {
      resolveConversation({ messages: [] })
      await Promise.resolve()
    })
  })

  test('keeps the sidebar stable when an existing conversation stream ends', async () => {
    query = new URLSearchParams('conversation=conv-1')
    let resolveConversation!: (value: { messages: unknown[] }) => void
    getConversation.mockImplementationOnce(() => new Promise((resolve) => { resolveConversation = resolve }))

    render()
    await flush()

    // While initial conversation load is pending, skeleton is rendered and no empty-chat welcome state appears
    expect(renderer!.root.findAllByProps({ 'data-testid': 'chat-history-loading-skeleton' })).toHaveLength(1)
    expect(output()).not.toContain('welcomeMessage')

    // Resolve conversation load
    await act(async () => {
      resolveConversation({ messages: ['backend message'] })
      await Promise.resolve()
    })
    await flush()

    // ChatContainer is mounted with loaded messages and conversationId is updated
    expect(setConversationId).toHaveBeenCalledWith('conv-1')
    expect(setMessages).toHaveBeenCalledWith([{ id: 'converted-0', role: 'user', content: 'backend message' }])
    expect(renderer!.root.findAllByProps({ 'data-chat-container': true })).toHaveLength(1)
    expect(chatContainerProps.hideCitations).toBe(true)
    expect(output()).toContain('First chat')
    expect(output()).toContain('untitledChat')

    // Completing another reply in an existing conversation must not reload the sidebar.
    await act(async () => {
      chatOptions.onStreamEnd?.()
      await Promise.resolve()
    })
    await flush()

    expect(getConversations).toHaveBeenCalledTimes(1)
    expect(output()).toContain('First chat')
    expect(output()).toContain('untitledChat')
    expect(renderer!.root.findAllByProps({ 'data-chat-container': true })).toHaveLength(1)
  })
  test('clears a failed URL conversation and reports its load error', async () => {
    query = new URLSearchParams('conversation=missing-conversation')
    getConversation.mockRejectedValueOnce(new Error('conversation unavailable'))

    render()
    await flush()

    expect(getConversation).toHaveBeenCalledWith('missing-conversation')
    expect(replace).toHaveBeenCalledWith('/chat/agent-1', { scroll: false })
    expect(toastError).toHaveBeenCalledWith('conversation unavailable')
    expect(setMessages).not.toHaveBeenCalled()
  })

  test('loads the next conversation page when the history sentinel intersects', async () => {
    let resolveFirstPage!: (value: { items: Array<{ id: string; title: string | null }>; total: number }) => void
    getConversations.mockReset()
    getConversations.mockImplementationOnce(() => new Promise((resolve) => { resolveFirstPage = resolve }))
    getConversations.mockResolvedValueOnce({
      items: [{ id: 'conv-3', title: 'Third chat' }],
      total: 8,
    })

    render()
    await flush()
    expect(intersectionCallback).toBeUndefined()
    await act(async () => { resolveFirstPage({ items: conversations, total: 8 }); await Promise.resolve() })
    await flush()
    expect(intersectionCallback).toBeDefined()

    await act(async () => {
      intersectionCallback!([{ isIntersecting: true }])
      await Promise.resolve()
    })
    await flush()

    expect(getConversations).toHaveBeenNthCalledWith(2, 'agent-1', { page: 2, pageSize: 15 })
    expect(output()).toContain('Third chat')
  })

  test('does not switch conversation or navigate when its history load fails', async () => {
    render()
    await flush()
    getConversation.mockRejectedValueOnce(new Error('history temporarily unavailable'))

    const target = renderer!.root.findAllByType('div').find((node) => nodeText(node).includes('First chat') && node.props.onClick)!
    await act(async () => target.props.onClick())
    await flush()

    expect(getConversation).toHaveBeenCalledWith('conv-1')
    expect(toastError).toHaveBeenCalledWith('history temporarily unavailable')
    expect(setConversationId).not.toHaveBeenCalled()
    expect(push).not.toHaveBeenCalled()
  })

  test('uploads document attachments before forwarding their metadata with the message', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    uploadFileWithProgress.mockResolvedValueOnce({ asset_id: 'asset-doc', url: 'https://files.example.test/doc.pdf' })
    render()
    await flush()
    const document = {
      id: 'doc', name: 'doc.pdf', size: 12, type: 'application/pdf',
      file: new File(['document'], 'doc.pdf', { type: 'application/pdf' }), isDocument: true,
    }

    await act(async () => {
      await (chatInputProps.onSubmit as (message: string, files: unknown[]) => Promise<void>)('summarize', [document])
    })

    expect(uploadFileWithProgress).toHaveBeenCalledWith(document.file, 'documents', expect.any(Function))
    expect(sendMessage).toHaveBeenCalledWith('summarize', undefined, [{
      asset_id: 'asset-doc', filename: 'doc.pdf', url: 'https://files.example.test/doc.pdf',
      size: 12, mime_type: 'application/pdf',
    }])
  })

  test('delays one title refresh for a newly created conversation', async () => {
    render()
    await flush()

    await act(async () => {
      chatOptions.onConversationChange?.('conv-new')
      await Promise.resolve()
    })
    await flush()
    expect(getConversations).toHaveBeenCalledTimes(2)

    await act(async () => {
      chatOptions.onStreamEnd?.()
      await Promise.resolve()
    })
    expect(setTimeoutMock).toHaveBeenCalledTimes(1)
    expect(getConversations).toHaveBeenCalledTimes(2)

    await act(async () => {
      timeoutCallbacks[0]!()
      await Promise.resolve()
    })
    await flush()
    expect(getConversations).toHaveBeenCalledTimes(3)

    await act(async () => chatOptions.onStreamEnd?.())
    expect(setTimeoutMock).toHaveBeenCalledTimes(1)
  })

  test('clears the delayed title refresh when the page unmounts', async () => {
    render()
    await flush()

    await act(async () => {
      chatOptions.onConversationChange?.('conv-new')
      await Promise.resolve()
      chatOptions.onStreamEnd?.()
    })

    expect(setTimeoutMock).toHaveBeenCalledTimes(1)
    act(() => renderer!.unmount())

    expect(clearTimeoutMock).toHaveBeenCalledWith(0)
    renderer = undefined
  })

  test('places the queued label in the conversation instead of below the composer', async () => {
    chatState.messages = [{ id: 'assistant-loading', role: 'assistant', parts: [], metadata: { isLoading: true } }]
    chatState.isLoading = true
    chatState.runStatus = 'queued'
    render()
    await flush()

    expect(chatContainerProps.loadingLabel).toBe('runStatusQueued')
    expect(output()).not.toContain('runStatusQueued')
  })
  test('places the waiting label in the conversation while answers are pending', async () => {
    chatState.messages = [{ id: 'assistant-waiting', role: 'assistant', parts: [], metadata: { isLoading: true } }]
    chatState.runStatus = 'waiting'
    render()
    await flush()

    expect(chatContainerProps.loadingLabel).toBe('runStatusWaiting')
    expect(chatInputProps.disabled).toBe(true)
    expect(chatInputProps.isLoading).toBe(true)
    expect(chatContainerProps.isStreaming).toBe(true)
    expect(output()).not.toContain('runStatusWaiting')
  })

  test('renders active background runs from the status feed without per-run polling', async () => {
    feedEvents = [{ event: 'snapshot', data: { items: [
      { conversation_id: 'conv-1', run_id: 'run-1', status: 'running' },
      { conversation_id: 'conv-2', run_id: 'run-2', status: 'waiting' },
    ], changed: false } }]
    render()
    await flush()

    expect(streamConversationFeed).toHaveBeenCalledWith('agent-1')
    expect(getRunStatus).not.toHaveBeenCalled()
    const loaders = renderer!.root.findAllByType('i').filter((node) => node.props.className?.includes('group-hover:opacity-0'))
    expect(loaders).toHaveLength(1)
    expect(loaders[0].props['aria-label']).toBe('loading')
  })

  test('refreshes the sidebar but not an unrelated conversation after a feed change', async () => {
    feedEvents = [
      { event: 'snapshot', data: { items: [{ conversation_id: 'conv-1', run_id: 'run-1', status: 'running' }], changed: false } },
      { event: 'snapshot', data: { items: [], changed: true, conversations_changed: true } },
    ]
    render()
    await flush()
    expect(renderer!.root.findAllByType('i').filter((node) => node.props.className?.includes('group-hover:opacity-0'))).toHaveLength(0)
    await act(async () => { timeoutCallbacks.at(-1)?.(); await Promise.resolve() })
    // No conversation is open, so a background run must not reload any history.
    expect(refreshConversationState).not.toHaveBeenCalled()
    expect(getConversations).toHaveBeenCalledTimes(2)
  })

  test('keeps a pending transcript refresh when an unrelated snapshot arrives', async () => {
    chatState.conversationId = 'conv-1'
    const backgroundRun = { conversation_id: 'conv-2', run_id: 'run-2', status: 'running' }
    const openRun = { conversation_id: 'conv-1', run_id: 'run-1', status: 'running' }
    feedEvents = [
      { event: 'snapshot', data: { items: [backgroundRun], changed: true } },
      { event: 'snapshot', data: { items: [backgroundRun, openRun], changed: true } },
      // The open conversation's status is unchanged here, so this snapshot
      // must not drop the refresh that the previous snapshot queued for it.
      { event: 'snapshot', data: { items: [backgroundRun, openRun], changed: true } },
    ]
    render()
    await flush()

    await act(async () => { timeoutCallbacks.at(-1)?.(); await Promise.resolve() })

    expect(refreshConversationState).toHaveBeenCalledTimes(1)
  })

  test('reconciles the open conversation when a feed reconnect looks unchanged', async () => {
    chatState.conversationId = 'conv-1'
    const snapshot = { event: 'snapshot', data: { items: [{ conversation_id: 'conv-2', run_id: 'run-2', status: 'running' }], changed: false } }
    // A run for conv-1 starts and finishes while the feed is down, so both the
    // last snapshot and the reconnect snapshot omit it.
    feedEvents = [snapshot]
    feedError = new Error('offline')
    render()
    await flush()

    feedError = null
    feedEvents = [snapshot]
    // The retry timer reconnects before the scheduled refresh for the outage.
    await act(async () => { timeoutCallbacks.at(-1)?.(); await Promise.resolve() })
    await flush()
    await act(async () => { timeoutCallbacks.at(-1)?.(); await Promise.resolve() })

    expect(streamConversationFeed).toHaveBeenCalledTimes(2)
    expect(refreshConversationState).toHaveBeenCalledTimes(1)
  })

  test('discovers cross-tab background runs during a feed outage', async () => {
    streamConversationFeed.mockReturnValueOnce({ stream: Promise.reject(new Error('offline')), abort: mock() })
    getConversationState.mockImplementation(async (id: string) => ({ active_run_id: id === 'conv-2' ? 'remote-run' : null }))
    getRunStatus.mockResolvedValue({ status: 'running' })
    render()
    await flush()
    expect(getConversationState).toHaveBeenCalledWith('conv-2')
    expect(getRunStatus).toHaveBeenCalledWith('agent-1', 'remote-run')
    expect(renderer!.root.findAllByType('i').filter((node) => node.props.className?.includes('group-hover:opacity-0'))).toHaveLength(1)
  })

  test('places pending ask_user above the composer and forwards final answers', async () => {
    const submitAskUser = mock(async () => undefined)
    chatState.messages = [{
      id: 'm1',
      role: 'assistant',
      parts: [{
        type: 'tool-call',
        toolCallId: 'call-ask',
        toolName: 'ask_user',
        input: { questions: [{ id: 'target', question: 'Where?', options: ['cloud'] }] },
        state: 'pending',
      }],
    }]
    chatState.pendingAskUserToolCallId = 'call-ask'
    chatState.submitAskUser = submitAskUser
    render()
    await flush()

    expect(chatContainerProps.pendingAskUserToolCallId).toBeUndefined()
    expect(chatContainerProps.onSubmitAskUser).toBeUndefined()
    expect(pendingAskUserFormProps).toMatchObject({
      messages: chatState.messages,
      pendingToolCallId: 'call-ask',
      onSubmit: submitAskUser,
    })

    await (pendingAskUserFormProps.onSubmit as (toolCallId: string, answer: { answers: Record<string, unknown>; skipped?: boolean }) => Promise<void>)('call-ask', { answers: { target: 'cloud' } })
    expect(submitAskUser).toHaveBeenCalledWith('call-ask', { answers: { target: 'cloud' } })
  })
  test('renders the agent-powered footer text and hides it when unset', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, powered_by_text: 'Acme Inc' })
    render()
    await flush()
    expect(nodeText(renderer!.root)).toContain('Acme Inc')

    act(() => renderer!.unmount())
    getPublicAgent.mockResolvedValueOnce({ ...agent, powered_by_text: null })
    render()
    await flush()
    expect(nodeText(renderer!.root)).not.toContain('Acme Inc')
  })

  test('pins the composer below the messages once the conversation has content', async () => {
    chatState.messages = [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: 'hello' }], createdAt: new Date() }]
    render()
    await flush()

    // Message rows render instead of the centered welcome column...
    expect(nodeText(renderer!.root)).toContain('messages')
    // ...the welcome empty state is gone...
    expect(nodeText(renderer!.root)).not.toContain('welcomeMessage')
    // ...and exactly one composer is rendered (pinned below the messages).
    expect(renderer!.root.findAllByProps({ 'data-chat-input': true })).toHaveLength(1)
  })

  test('sets the tab favicon to the agent logo only when it is an image URL', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, avatar_url: '/api/v1/upload/files/logo.png' })
    render()
    await flush()

    expect(faviconHref?.startsWith('/api/v1/upload/files/logo.png?v=')).toBe(true)
  })

  test('prefers avatar_url over a non-image icon for the favicon', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, icon: '🤖', avatar_url: '/api/v1/upload/files/logo.png' })
    render()
    await flush()

    expect(faviconHref?.startsWith('/api/v1/upload/files/logo.png?v=')).toBe(true)
  })

  test('keeps the default favicon when the agent has no image logo', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, icon: '🤖' })
    render()
    await flush()

    expect(faviconHref).toBeNull()
  })

  test('selects, refreshes, renames, deletes, and resets conversations', async () => {
    getConversations
      .mockResolvedValueOnce({ items: Array.from({ length: 5 }, (_, index) => ({ id: `conv-${index + 1}`, title: `Chat ${index + 1}` })), total: 6 })
      .mockResolvedValueOnce({ items: [{ id: 'conv-6', title: 'Chat 6' }], total: 6 })
    render()
    await flush()

    const chat2 = renderer!.root.findAllByType('div').find((node) => nodeText(node).includes('Chat 2') && node.props.onClick)!
    await act(async () => chat2.props.onClick())
    expect(getConversation).toHaveBeenCalledWith('conv-2')
    expect(setConversationId).toHaveBeenCalledWith('conv-2')
    expect(push).toHaveBeenCalledWith('/chat/agent-1?conversation=conv-2', { scroll: false })


    await click('rename', 1)
    const titleInput = renderer!.root.findByProps({ id: 'title' })
    act(() => titleInput.props.onChange({ target: { value: ' Renamed chat ' } }))
    await click('save')
    expect(updateConversation).toHaveBeenCalledWith('conv-2', { title: 'Renamed chat' })
    expect(output()).toContain('Renamed chat')

    chatState.conversationId = 'conv-2'
    await click('delete', 1)
    await click('confirmDeleteConversation')
    expect(deleteConversation).toHaveBeenCalledWith('conv-2')

    await act(async () => chatOptions.onConversationChange?.('conv-2'))
    expect(getConversations).toHaveBeenCalledWith('agent-1', { page: 1, pageSize: 15 })
    const refreshCount = getConversations.mock.calls.length
    await act(async () => chatOptions.onStreamEnd?.())
    expect(getConversations).toHaveBeenCalledTimes(refreshCount)

    const newChat = renderer!.root.findAllByProps({ 'aria-label': 'newChat' })[0]
    act(() => newChat.props.onClick())
    expect(resetChat).toHaveBeenCalled()
    act(() => renderer!.unmount())
    renderer = undefined
  })

  test('renders each conversation row once when list pages overlap', async () => {
    const duplicate = { id: '8918da81-cc2a-4798-b01c-0eeb6efabcf4', title: 'Repeated chat' }
    getConversations.mockResolvedValueOnce({
      items: [duplicate, duplicate, { id: 'other-conversation', title: 'Other chat' }],
      total: 2,
    })
    render()
    await flush()

    expect(output().match(/Repeated chat/g)).toHaveLength(1)
    expect(output().match(/Other chat/g)).toHaveLength(1)
  })

  test('loads the next conversation page when the history sentinel becomes visible', async () => {
    let resolveFirstPage!: (value: { items: Array<{ id: string; title: string }>; total: number }) => void
    getConversations.mockReset()
    getConversations.mockImplementationOnce(() => new Promise((resolve) => { resolveFirstPage = resolve }))
    getConversations.mockResolvedValueOnce({
      items: [{ id: 'page-two-0', title: 'Page two conversation' }],
      total: 6,
    })
    render()
    await flush()
    expect(intersectionCallback).toBeUndefined()
    await act(async () => {
      resolveFirstPage({
        items: Array.from({ length: 5 }, (_, index) => ({ id: `page-one-${index}`, title: `Page one ${index}` })),
        total: 6,
      })
      await Promise.resolve()
    })
    await flush()
    expect(intersectionCallback).toBeDefined()
    expect(getConversations).toHaveBeenCalledWith('agent-1', { page: 1, pageSize: 15 })
    await act(async () => {
      intersectionCallback!([{ isIntersecting: true }])
      await Promise.resolve()
      await Promise.resolve()
    })

    expect(getConversations).toHaveBeenLastCalledWith('agent-1', { page: 2, pageSize: 15 })
    expect(output()).toContain('Page two conversation')
    expect(output()).toContain('Page one 0')
  })

  test('uses a retry notice for embedded truncation and errors only', async () => {
    chatState.messages = [
      { id: 'truncated', role: 'assistant', parts: [{ type: 'text', text: 'Partial answer' }, { type: 'truncated' }] },
      { id: 'failed', role: 'assistant', parts: [{ type: 'truncated' }], metadata: { isError: true, errorMessage: 'provider secret', errorCode: 500 } },
    ]
    act(() => {
      renderer = create(<MemoryRouter><PublicChatPage embedMode agentId="agent-1" /></MemoryRouter>, { createNodeMock: () => ({}) })
    })
    await flush()
    const shown = chatContainerProps.messages as typeof chatState.messages
    expect(shown[0].parts).toEqual([{ type: 'text', text: 'Partial answer' }, { type: 'text', text: 'embedRetryMessage' }])
    expect(shown[1].parts).toEqual([])
    expect(shown[1].metadata).toMatchObject({ isError: true, errorMessage: 'embedRetryMessage', errorCode: undefined })
    expect(chatState.messages[0].parts).toContainEqual({ type: 'truncated' })
  })

  test('loads the configured embed greeting and closes bubble mode on request', async () => {
    const onClose = mock()
    getPublicAgent.mockResolvedValueOnce({
      ...agent,
      embed_config: { bubble: { greeting: 'Welcome to this chat' } },
    })
    act(() => {
      renderer = create(
        <MemoryRouter><PublicChatPage embedMode agentId="agent-1" mode="bubble" onClose={onClose} /></MemoryRouter>,
        { createNodeMock: () => ({}) },
      )
    })
    await flush()

    expect(setMessages).toHaveBeenCalledWith([
      expect.objectContaining({
        id: 'greeting',
        role: 'assistant',
        parts: [{ type: 'text', text: 'Welcome to this chat' }],
      }),
    ])
    expect(getPublicAgent).toHaveBeenCalledWith('agent-1')
    const close = renderer!.root.findByProps({ 'aria-label': 'backToHome' })
    await act(async () => close.props.onClick())
    expect(onClose).toHaveBeenCalledTimes(1)
  })
  test('does not append an assistant loading placeholder when switching to a conversation with completed reasoning or tool output', async () => {
    getConversations.mockResolvedValueOnce({
      items: [
        { id: 'conv-1', title: 'Chat 1' },
        { id: 'conv-2', title: 'Chat 2' },
      ],
      total: 2,
    })
    getStoredRunSnapshot.mockImplementation((agentId: string, conversationId: string) => (
      agentId === 'agent-1' && conversationId === 'conv-2' ? { runId: 'run-completed', lastSequence: 0 } : null
    ))
    convertBackendMessages.mockImplementationOnce(() => [
      { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'solve problem' }] },
      { id: 'a1', role: 'assistant', parts: [{ type: 'reasoning', text: 'done thought', state: 'done' }] },
    ])
    getConversation.mockResolvedValueOnce({
      messages: ['raw backend messages'],
    })
    render()
    await flush()

    const chat2 = renderer!.root.findAllByType('div').find((node) => nodeText(node).includes('Chat 2') && node.props.onClick)!
    await act(async () => chat2.props.onClick())

    expect(setMessages).toHaveBeenCalledWith([
      { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'solve problem' }] },
      { id: 'a1', role: 'assistant', parts: [{ type: 'reasoning', text: 'done thought', state: 'done' }] },
    ])
  })
  test('does not carry generated image references into another conversation', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    render()
    await flush()

    act(() => {
      ;(chatContainerProps.onSelectImageReference as (image: { asset_ref: string; url: string }) => void)({
        asset_ref: 'generated-image',
        url: 'https://files.example.test/generated.png',
      })
    })
    const newChat = renderer!.root.findAllByProps({ 'aria-label': 'newChat' })[0]
    act(() => newChat.props.onClick())
    await act(async () => (chatInputProps.onSubmit as (message: string, files?: unknown[]) => Promise<void>)('after switch', []))

    expect(sendMessage).toHaveBeenCalledWith('after switch', undefined, undefined)
  })

  test('shows the new-chat control when embed history is disabled', async () => {
    // show_history: false keeps sidebarOpen true on desktop (no sidebar, no
    // toggle to close it), so the control must not depend on !sidebarOpen.
    getPublicAgent.mockResolvedValueOnce({
      ...agent,
      embed_config: { show_history: false, allow_new: true },
    })
    act(() => {
      renderer = create(
        <MemoryRouter><PublicChatPage embedMode agentId="agent-1" /></MemoryRouter>,
        { createNodeMock: () => ({}) },
      )
    })
    await flush()

    const newChat = renderer!.root.findAllByProps({ 'aria-label': 'newChat' })
    expect(newChat.length).toBeGreaterThan(0)
    act(() => newChat[0].props.onClick())
    expect(resetChat).toHaveBeenCalled()

    act(() => renderer!.unmount())
    renderer = undefined
  })

  test('waits for every upload to settle before aborting submission', async () => {
    const consoleError = console.error
    console.error = mock()
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    let rejectFirst!: (reason?: unknown) => void
    let resolveSecond!: (value: { asset_id: string; url: string }) => void
    uploadFileWithProgress
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectFirst = reject }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve }))
    render()
    await flush()
    const first = { id: 'first', name: 'first.pdf', size: 5, type: 'application/pdf', file: new File(['first'], 'first.pdf'), isDocument: true }
    const second = { id: 'second', name: 'second.pdf', size: 6, type: 'application/pdf', file: new File(['second'], 'second.pdf'), isDocument: true }

    let settled = false
    let submission!: Promise<void>
    await act(async () => {
      submission = (chatInputProps.onSubmit as (message: string, files?: unknown[]) => Promise<void>)('upload', [first, second])
      submission.then(() => { settled = true }, () => { settled = true })
      await Promise.resolve()
    })
    expect(uploadFileWithProgress).toHaveBeenCalledTimes(2)

    rejectFirst(new Error('first upload failed'))
    await Promise.resolve()
    expect(settled).toBe(false)

    resolveSecond({ asset_id: 'second-asset', url: 'https://files.example.test/second.pdf' })
    await act(async () => { await submission })
    expect(settled).toBe(true)
    expect(sendMessage).not.toHaveBeenCalled()
    console.error = consoleError
  })

  test('sends suggested messages and typed input', async () => {
    render()
    await flush()

    await click('First question')
    expect(sendMessage).toHaveBeenCalledTimes(1)

    await act(async () => (chatInputProps.onSubmit as (message: string) => Promise<void>)('typed message'))
    expect(sendMessage).toHaveBeenCalledTimes(2)
  })

  test('uploads image and document attachments with progress', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    render()
    await flush()

    const image = { id: 'image', name: 'safe.png', size: 4, type: 'image/png', file: new File(['safe'], 'safe.png', { type: 'image/png' }), isDocument: false }
    const documentFile = { id: 'doc', name: 'safe.pdf', size: 4, type: 'application/pdf', file: new File(['safe'], 'safe.pdf', { type: 'application/pdf' }), isDocument: true }
    uploadFileWithProgress.mockImplementation(async (file, category, onProgress) => {
      onProgress({ percent: 50 })
      return {
        asset_id: category === 'files' ? 'image-asset' : 'document-asset',
        url: `https://files.example.test/${file.name}`,
      }
    })
    act(() => (chatInputProps.onFilesChange as (files: unknown[]) => void)([image, documentFile]))
    await act(async () => (chatInputProps.onSubmit as (message: string) => Promise<void>)('with files'))

    expect(uploadFileWithProgress).toHaveBeenCalledTimes(2)
    expect(uploadFileWithProgress.mock.calls[0][0]).toBe(image.file)
    expect(uploadFileWithProgress.mock.calls[0][1]).toBe('files')
    expect(uploadFileWithProgress.mock.calls[1][0]).toBe(documentFile.file)
    expect(uploadFileWithProgress.mock.calls[1][1]).toBe('documents')
    expect(sendMessage).toHaveBeenCalledWith(
      'with files',
      undefined,
      [
        { asset_id: 'image-asset', filename: 'safe.png', url: 'https://files.example.test/safe.png', size: 4, mime_type: 'image/png' },
        { asset_id: 'document-asset', filename: 'safe.pdf', url: 'https://files.example.test/safe.pdf', size: 4, mime_type: 'application/pdf' },
      ],
    )
  })

  test('reports allowed upload types and aborts submission without leaking upload failures', async () => {
    const consoleError = console.error
    console.error = mock()
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    uploadFileWithProgress.mockRejectedValueOnce(new ApiError(1001, 'private storage failure', { allowed: ['pdf', 'txt'] }))
    render()
    await flush()
    const documentFile = { id: 'doc', name: 'bad.exe', size: 4, type: 'application/octet-stream', file: new File(['bad'], 'bad.exe'), isDocument: true }

    await act(async () => (chatInputProps.onSubmit as (message: string, files: unknown[]) => Promise<void>)('upload', [documentFile]))
    expect(toastError).toHaveBeenCalledWith('invalidFileTypeWithAllowed:{"allowed":"pdf, txt"}')
    expect(sendMessage).not.toHaveBeenCalled()
    expect(output()).not.toContain('private storage failure')
    console.error = consoleError
  })

  test('blocks attachment submission while a chat run is loading', async () => {
    const consoleError = console.error
    console.error = mock()
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    chatState.isLoading = true
    render()
    await flush()

    const image = { id: 'image', name: 'photo.png', size: 4, type: 'image/png', file: new File(['photo'], 'photo.png'), isDocument: false }
    await act(async () => {
      await (chatInputProps.onSubmit as (message: string, files: unknown[]) => Promise<void>)('add this image', [image])
    })

    expect(toastError).toHaveBeenCalledWith('attachmentsDisabledDuringRun')
    expect(uploadFileWithProgress).not.toHaveBeenCalled()
    expect(sendMessage).not.toHaveBeenCalled()
    console.error = consoleError
  })

  test('includes a selected generated image once when submitting a message', async () => {
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    render()
    await flush()

    const imageReference = { asset_ref: 'generated-image', url: 'https://files.example.test/generated.png' }
    act(() => {
      ;(chatContainerProps.onSelectImageReference as (image: typeof imageReference) => void)(imageReference)
      ;(chatContainerProps.onSelectImageReference as (image: typeof imageReference) => void)(imageReference)
    })
    expect(chatInputProps.imageReferences).toEqual([imageReference])

    act(() => {
      ;(chatInputProps.onRemoveImageReference as (assetRef: string) => void)('generated-image')
    })
    expect(chatInputProps.imageReferences).toEqual([])

    act(() => {
      ;(chatContainerProps.onSelectImageReference as (image: typeof imageReference) => void)(imageReference)
    })
    await act(async () => {
      await (chatInputProps.onSubmit as (message: string) => Promise<void>)('describe image')
    })

    expect(sendMessage).toHaveBeenCalledWith(
      'describe image',
      [{ asset_ref: 'generated-image', type: 'image_url', url: 'https://files.example.test/generated.png' }],
      undefined,
    )
  })

  test('clears invalid conversation queries and handles generic agent failures safely', async () => {
    query = new URLSearchParams('conversation=missing&source=share')
    getConversation.mockRejectedValueOnce(new Error('private conversation detail'))
    const consoleError = console.error
    console.error = mock()
    render()
    await flush()
    expect(replace).toHaveBeenCalledWith('/chat/agent-1?source=share', { scroll: false })
    expect(output()).not.toContain('private conversation detail')
    expect(toastError).toHaveBeenCalledWith('private conversation detail')
    act(() => renderer!.unmount())

    getPublicAgent.mockRejectedValueOnce(new Error('private agent detail'))
    render()
    await flush()
    expect(output()).toContain('loadError')
    expect(output()).not.toContain('private agent detail')
    console.error = consoleError
  })

  test('loads selected history once and reports conversation action failures', async () => {
    const consoleError = console.error
    console.error = mock()
    query = new URLSearchParams('conversation=conv-2')
    getConversation
      .mockResolvedValueOnce({ messages: [] })
      .mockRejectedValueOnce(new Error('select failed'))
    render()
    await flush()

    const firstChat = renderer!.root.findAllByType('div').find((node) => nodeText(node).includes('First chat') && node.props.onClick)!
    await act(async () => firstChat.props.onClick())
    expect(getConversation).toHaveBeenCalledWith('conv-1')
    expect(console.error).toHaveBeenCalledWith('Failed to load conversation:', expect.any(Error))
    expect(toastError).toHaveBeenCalledWith('select failed')
    getConversation.mockResolvedValueOnce({ messages: [] })
    await act(async () => firstChat.props.onClick())
    await flush()
    expect(getConversation).toHaveBeenCalledTimes(3)

    updateConversation.mockRejectedValueOnce(new Error('rename failed'))
    await click('rename')
    const titleInput = renderer!.root.findByProps({ id: 'title' })
    act(() => titleInput.props.onChange({ target: { value: 'Failure' } }))
    await act(async () => titleInput.props.onKeyDown({ key: 'Enter', nativeEvent: { isComposing: false }, preventDefault: mock() }))
    expect(console.error).toHaveBeenCalledWith('Failed to rename conversation:', expect.any(Error))

    deleteConversation.mockRejectedValueOnce(new Error('delete failed'))
    await click('delete')
    await click('confirmDeleteConversation')
    expect(toastError).toHaveBeenCalledWith('deleteConversationFailed')
    console.error = consoleError
  })

  test('cleans delete selection when the dialog closes and ignores invalid upload types without allowed values', async () => {
    const consoleError = console.error
    console.error = mock()
    getPublicAgent.mockResolvedValueOnce({ ...agent, enable_attachments: true })
    uploadFileWithProgress.mockRejectedValueOnce(new ApiError(1001))
    render()
    await flush()

    await click('delete')
    const deleteDialog = renderer!.root.findAll((node) => node.props.open === true && node.props.onOpenChange)[0]
    act(() => deleteDialog.props.onOpenChange(false))
    expect(buttons('confirmDeleteConversation')).toHaveLength(0)

    const documentFile = { id: 'doc', name: 'bad.exe', size: 3, type: 'application/octet-stream', file: new File(['bad'], 'bad.exe'), isDocument: true }
    await act(async () => (chatInputProps.onSubmit as (message: string, files: unknown[]) => Promise<void>)('upload', [documentFile]))
    expect(toastError).toHaveBeenCalledWith('invalidFileType')
    console.error = consoleError
  })
  test('shows preview content when opened and hides it when closed', async () => {
    render()
    await flush()

    act(() => (chatContainerProps.onOpenCodePreview as (payload: unknown) => void)({ id: 'preview-1', language: 'python', code: 'print(1)', kind: 'source' }))
    expect(output()).toContain('data-preview')

    await click('preview')
    expect(output()).not.toContain('data-preview')
  })
  test('hides chat history only when the conversation panel reaches its minimum width', async () => {
    const minimumPanelWidth = 400
    render()
    await flush()

    act(() => (chatContainerProps.onOpenCodePreview as (payload: unknown) => void)({ id: 'preview-1', language: 'python', code: 'print(1)', kind: 'source' }))
    expect(previewCanvasIsResizing).toBe(false)
    expect(output()).toContain('data-preview')

    const openSidebar = renderer!.root.findAllByType('div').find((node) => {
      const className = String(node.props.className)
      return className.includes('border-r') && className.includes('w-64')
    })
    expect(openSidebar).toBeDefined()
    expect(conversationPanelResizeHandler).toBeDefined()

    const resizeHandle = renderer!.root.findAllByType('div').find((node) => typeof node.props.onPointerDown === 'function')
    expect(resizeHandle).toBeDefined()
    act(() => resizeHandle!.props.onPointerDown())

    expect(previewCanvasIsResizing).toBe(true)
    expect(output()).toContain('data-preview')
    const sidebarDuringDrag = renderer!.root.findAllByType('div').find((node) => {
      const className = String(node.props.className)
      return className.includes('border-r') && className.includes('w-64')
    })
    expect(sidebarDuringDrag).toBeDefined()
    expect(String(sidebarDuringDrag?.props.className)).toContain('transition-none')

    act(() => conversationPanelResizeHandler?.({ inPixels: minimumPanelWidth + 1 }))
    const sidebarAboveMin = renderer!.root.findAllByType('div').find((node) => {
      const className = String(node.props.className)
      return className.includes('border-r') && className.includes('w-64')
    })
    expect(sidebarAboveMin).toBeDefined()

    act(() => conversationPanelResizeHandler?.({ inPixels: minimumPanelWidth }))
    const collapsedSidebar = renderer!.root.findAllByType('div').find((node) => {
      const className = String(node.props.className)
      return className.includes('border-r') && className.includes('w-0')
    })
    expect(collapsedSidebar).toBeDefined()

    act(() => resizeHandle!.props.onPointerUp())
    expect(previewCanvasIsResizing).toBe(false)
    expect(output()).toContain('data-preview')
  })


  test('loads the selected conversation when going back and forward through chat history', async () => {
    useRealNavigation = true
    function ChatWithHistory() {
      const navigate = useNavigate()
      const { search } = useLocation()
      return <><output>{search}</output><button onClick={() => navigate(-1)}>Back</button><button onClick={() => navigate(1)}>Forward</button><PublicChatPage /></>
    }
    setConversationId.mockImplementation((id: string | null) => { chatState.conversationId = id })
    resetChat.mockImplementation(() => { chatState.conversationId = null })
    getConversation.mockImplementation(async (id: string) => ({ messages: [id] }))
    act(() => {
      renderer = create(<MemoryRouter initialEntries={['/chat/agent-1?source=share']}>
        <Routes><Route path="/chat/:id" element={<ChatWithHistory />} /></Routes>
      </MemoryRouter>, { createNodeMock: () => ({}) })
    })
    await flush()

    for (const title of ['First chat', 'untitledChat']) {
      const row = renderer!.root.findAllByType('div').find((node) => nodeText(node).includes(title) && node.props.onClick)!
      await act(async () => row.props.onClick())
    }
    expect(nodeText(renderer!.root.findByType('output'))).toBe('?source=share&conversation=conv-2')
    expect(getConversation.mock.calls).toEqual([['conv-1'], ['conv-2']])

    await click('Back')
    expect(chatState.conversationId).toBe('conv-1')
    expect(setMessages.mock.lastCall?.[0]).toMatchObject([{ content: 'conv-1' }])
    await click('Back')
    expect(nodeText(renderer!.root.findByType('output'))).toBe('?source=share')
    expect(chatState.conversationId).toBeNull()
    await click('Forward')
    expect(chatState.conversationId).toBe('conv-1')
    await click('Forward')
    expect(chatState.conversationId).toBe('conv-2')
    expect(setMessages.mock.lastCall?.[0]).toMatchObject([{ content: 'conv-2' }])

    const late = Promise.withResolvers<{ messages: string[] }>()
    getConversation.mockReturnValueOnce(late.promise)
    await click('Back')
    await click('Forward')
    await act(async () => late.resolve({ messages: ['stale conv-1'] }))
    expect(chatState.conversationId).toBe('conv-2')
    expect(setMessages.mock.lastCall?.[0]).toMatchObject([{ content: 'conv-2' }])
  })

  test('clears the active preview when navigating back/forward to a different conversation', async () => {
    query = new URLSearchParams('conversation=conv-1')
    render()
    await flush()

    // A code preview is open for the current conversation
    act(() => (chatContainerProps.onOpenCodePreview as (payload: unknown) => void)({ id: 'preview-1', language: 'python', code: 'print(1)', kind: 'code' }))
    expect(output()).toContain('data-preview')

    // Simulate browser back/forward: conv-1 is now the active conversation and the
    // URL changes to conv-2, re-triggering the URL-driven loadConversationFromUrl.
    chatState.conversationId = 'conv-1'
    query = new URLSearchParams('conversation=conv-2')
    act(() => renderer!.update(chatRoute('agent-1')))
    await flush()

    expect(getConversation).toHaveBeenCalledWith('conv-2')
    expect(output()).not.toContain('data-preview')
  })

  test('renders queued input indicator with +N badge when multiple inputs are queued', async () => {
    chatState.messages = [{ id: 'm-1', role: 'user', parts: [{ type: 'text', text: 'hi' }] }]
    chatState.pendingRunInputs = [
      { content: 'First steer instruction', requestId: 'req-1' },
      { content: 'Second steer instruction', requestId: 'req-2' },
      { content: 'Third steer instruction', requestId: 'req-3' },
    ]
    render()
    await flush()

    const rendered = output()
    expect(rendered).toContain('queuedInputs')
    expect(rendered).toContain('First steer instruction')
    expect(rendered).toContain('+2')
  })

  test('supports explicit agentId, basePath, and backHref for Colsland Bot reuse', async () => {
    getConversations.mockResolvedValueOnce({
      items: [{ id: 'conv-bot-1', title: 'Bot chat' }],
      total: 1,
    })
    act(() => {
      renderer = create(
        <MemoryRouter initialEntries={['/colsland/bot']}>
          <Routes>
            <Route
              path="/colsland/bot"
              element={
                <PublicChatPage
                  agentId="agent-bot-1"
                  basePath="/colsland/bot"
                  backHref="/colsland"
                  backLabel="Back to Colsland"
                />
              }
            />
          </Routes>
        </MemoryRouter>,
      )
    })
    await flush()

    expect(getPublicAgent).toHaveBeenCalledWith('agent-bot-1')
    expect(renderer!.root.findAllByType('a').some((link) => link.props.href === '/colsland')).toBe(true)

    const chatItem = renderer!.root.findAllByType('div').find((node) => nodeText(node).includes('Bot chat') && node.props.onClick)!
    await act(async () => chatItem.props.onClick())
    expect(push).toHaveBeenCalledWith('/colsland/bot?conversation=conv-bot-1', { scroll: false })
  })
})
