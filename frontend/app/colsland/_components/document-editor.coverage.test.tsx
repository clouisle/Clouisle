import { afterEach, beforeEach, expect, mock, spyOn, test } from 'bun:test'
import { Window } from 'happy-dom'
import React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { colslandApi, type ProjectDetail } from '@/lib/api'

const browser = new Window({ url: 'https://example.test/colsland/projects/p1/documents/d1' })
globalThis.window = browser as unknown as Window & typeof globalThis
globalThis.document = browser.document as unknown as Document
globalThis.navigator = browser.navigator as unknown as Navigator
globalThis.HTMLElement = browser.HTMLElement as unknown as typeof HTMLElement
globalThis.Element = browser.Element as unknown as typeof Element
globalThis.Node = browser.Node as unknown as typeof Node
globalThis.MutationObserver = browser.MutationObserver as unknown as typeof MutationObserver
globalThis.CustomEvent = browser.CustomEvent as unknown as typeof CustomEvent
globalThis.Event = browser.Event as unknown as typeof Event
globalThis.KeyboardEvent = browser.KeyboardEvent as unknown as typeof KeyboardEvent
globalThis.MouseEvent = browser.MouseEvent as unknown as typeof MouseEvent
globalThis.IS_REACT_ACT_ENVIRONMENT = true
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {}
}

type Content = Record<string, unknown>[]
type CollaborationState = {
  ydoc: object | null
  provider: object | null
  status: 'connecting' | 'connected' | 'disconnected'
  synced: boolean
  canEdit: boolean
  users: Array<{ id: string; name: string; color: string }>
  title: string
  error: null | 'unavailable' | 'failed' | 'unsupported' | 'upgrade-required'
  unsupportedBlocks: string[]
  setTitle: (title: string) => void
  endLocalTransactionGroup: () => void
  deliverMention: () => void
  mentionBarrier: () => void
}

let collab: CollaborationState
let project: ProjectDetail
let fileTree: Record<string, unknown>
let currentUser: { id: string; username: string } | null
let searchParams = new URLSearchParams()
const routerPush = mock(() => {})
const toastError = mock(() => {})
const rememberDocument = mock(() => {})
const collectExternalMediaUrls = mock(() => [] as string[])
const setMediaOpenListener = mock(() => {})
const refreshFileTree = mock(async () => {})
const historyOpen = mock(() => {})
const updateBlock = mock(() => {})
const fakeEditor = { document: [] as Content, updateBlock }
let richEditorProps: Record<string, unknown> = {}
let presenceProps: Record<string, unknown> = {}
let panelProps: Record<string, unknown> = {}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) =>
    values ? `${key}:${JSON.stringify(values)}` : key,
}))
mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ push: routerPush }),
  useSearchParams: () => searchParams,
}))
mock.module('sonner', () => ({ toast: { error: toastError } }))
mock.module('@/hooks/use-permissions', () => ({
  usePermissions: () => ({ user: currentUser }),
}))
mock.module('@/lib/colsland-recent', () => ({
  rememberColslandDocument: rememberDocument,
}))
mock.module('@/lib/collab/use-collaborative-document', () => ({
  useCollaborativeDocument: () => collab,
}))
mock.module('@/lib/collab/presence', () => ({
  colorForUser: (id: string) => `color-${id}`,
}))
mock.module('@/lib/collab/media', () => ({
  collectExternalMediaUrls,
}))
mock.module('@/lib/collab/media-preview', () => ({
  setMediaOpenListener,
}))
mock.module('./workspace-context', () => ({
  useWorkspace: () => ({
    projectId: 'p1',
    project,
    fileTree,
    refreshFileTree,
  }),
}))
mock.module('@/components/ui/button', () => ({
  Button: (input: React.ButtonHTMLAttributes<HTMLButtonElement>) => {
    const props = { ...input }
    delete (props as Record<string, unknown>).variant
    delete (props as Record<string, unknown>).size
    return React.createElement('button', props)
  },
}))
mock.module('@/components/ui/input', () => ({
  Input: (props: React.InputHTMLAttributes<HTMLInputElement>) =>
    React.createElement('input', props),
}))
mock.module('./presence-bar', () => ({
  PresenceBar: (props: Record<string, unknown>) => {
    presenceProps = props
    return React.createElement('div', { 'data-testid': 'presence-bar' })
  },
}))
mock.module('./rich-editor', () => ({
  RichEditor: (props: Record<string, unknown>) => {
    richEditorProps = props
    React.useEffect(() => {
      ;(props.onEditorReady as (editor: unknown) => void)(fakeEditor)
    })
    React.useEffect(() => {
      ;(props.onHistoryAction as (open: (() => void) | null) => void)(historyOpen)
      return () =>
        (props.onHistoryAction as (open: (() => void) | null) => void)(null)
    })
    return React.createElement(
      'div',
      { 'data-testid': 'rich-editor' },
      React.createElement('button', {
        type: 'button',
        'data-testid': 'emit-change',
        onClick: () => (props.onChange as (content: Content) => void)(nextContent),
      }),
      React.createElement('button', {
        type: 'button',
        'data-testid': 'upload-asset',
        onClick: () => (props.onAssetUploaded as () => void)(),
      }),
    )
  },
}))
mock.module('./document-agent-chat-panel', () => ({
  DocumentAgentChatPanel: (props: Record<string, unknown>) => {
    panelProps = props
    const target = props.target as {
      taskId: string
      blockId: string
      agentName: string
    }
    return React.createElement(
      'div',
      {
        'data-testid': 'agent-panel',
        'data-task': target.taskId,
        'data-block': target.blockId,
        'data-agent': target.agentName,
      },
      React.createElement('button', {
        type: 'button',
        'data-testid': 'close-panel',
        onClick: props.onClose as () => void,
      }),
      React.createElement('button', {
        type: 'button',
        'data-testid': 'locate-block',
        onClick: () => (props.onLocateBlock as (id: string) => void)(target.blockId),
      }),
    )
  },
}))

// Static import is impossible: collaborators, editors and the API surface are mocked first.
const { DocumentEditor } = await import('./document-editor')

let nextContent: Content = []
let root: Root | undefined

function makeCollab(overrides: Partial<CollaborationState> = {}): CollaborationState {
  return {
    ydoc: { name: 'ydoc' },
    provider: { name: 'provider' },
    status: 'connected',
    synced: true,
    canEdit: true,
    users: [{ id: 'u2', name: 'Bea', color: '#222222' }],
    title: '',
    error: null,
    unsupportedBlocks: [],
    setTitle: mock(() => {}),
    endLocalTransactionGroup: mock(() => {}),
    deliverMention: mock(() => {}),
    mentionBarrier: mock(() => {}),
    ...overrides,
  }
}

function makeProject(): ProjectDetail {
  return {
    id: 'p1',
    team: { id: 't1', name: 'Design' },
    name: 'Launch',
    description: null,
    my_role: 'owner',
    member_count: 2,
    agent_count: 0,
    document_count: 1,
    asset_count: 1,
    can_manage_trash: true,
    members: [
      {
        id: 'm1',
        user_id: 'u1',
        username: 'Ada',
        email: 'ada@example.test',
        role: 'owner',
        joined_at: '2026-01-01T00:00:00Z',
      },
    ],
    agents: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function documentRecord(overrides: Record<string, unknown> = {}) {
  return {
    id: 'd1',
    project_id: 'p1',
    folder_id: 'f1',
    title: 'Spec',
    revision: 1,
    content: [{ type: 'image', props: { url: 'https://cdn.test/pic.png' } }],
    content_version: 1,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

async function settle(times = 4) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 0)
      await promise
    })
  }
}

function mount() {
  const container = document.createElement('div')
  document.body.append(container)
  root = createRoot(container)
  act(() => root!.render(<DocumentEditor documentId="d1" />))
}

function rerender(documentId = 'd1') {
  act(() => root!.render(<DocumentEditor documentId={documentId} />))
}

async function unmount() {
  if (!root) return
  await act(async () => root!.unmount())
  root = undefined
  document.body.replaceChildren()
}

function section() {
  return document.querySelector('section')!
}

function reactProps(element: Element): Record<string, unknown> {
  const key = Object.keys(element).find(name => name.startsWith('__reactProps$'))
  return key
    ? (element as unknown as Record<string, Record<string, unknown>>)[key]
    : {}
}

function addTarget(html: string) {
  const host = document.createElement('div')
  host.innerHTML = html
  section().append(host)
  return host.firstElementChild as HTMLElement
}

beforeEach(async () => {
  searchParams = new URLSearchParams()
  window.location.hash = ''
  nextContent = [{ type: 'paragraph', props: {} }]
  collab = makeCollab()
  project = makeProject()
  currentUser = { id: 'u1', username: 'Ada' }
  fileTree = {
    folders: [
      {
        id: 'f1',
        name: 'Specs',
        parent_id: null,
        asset_count: 0,
        document_count: 1,
        assets: [],
        documents: [
          { id: 'd1', project_id: 'p1', folder_id: 'f1', title: 'Spec' },
        ],
        children: [],
      },
    ],
    root: {
      assets: [
        {
          id: 'asset-1',
          asset_id: 'a1',
          url: 'https://cdn.test/asset-1.png',
          original_name: 'asset.png',
          content_type: 'image/png',
          size: 1,
        },
      ],
      documents: [],
    },
    total_assets: 1,
    total_documents: 1,
  }
  fakeEditor.document = []
  richEditorProps = {}
  presenceProps = {}
  panelProps = {}
  collectExternalMediaUrls.mockImplementation(() => [])
  spyOn(colslandApi, 'getDocument').mockResolvedValue(documentRecord() as never)
  spyOn(colslandApi, 'saveDocumentSnapshot').mockResolvedValue(undefined as never)
  spyOn(colslandApi, 'importAssetFromUrl').mockResolvedValue({
    url: 'https://cdn.test/imported.png',
    asset_id: 'asset-new',
  } as never)
  mock.clearAllMocks()
})

afterEach(async () => {
  await unmount()
  mock.restore()
})

test('shows a skeleton while loading and a failure state when the document is missing', async () => {
  const getDocument = spyOn(colslandApi, 'getDocument')
  const pending = Promise.withResolvers<never>()
  getDocument.mockReturnValue(pending.promise)
  mount()

  expect(document.querySelector('[data-slot="skeleton"]')).not.toBeNull()

  pending.reject(new Error('missing'))
  await settle()
  expect(document.body.textContent).toContain('documentUnavailable')

  await unmount()

  spyOn(colslandApi, 'getDocument').mockResolvedValue(documentRecord() as never)
  collab = makeCollab({ error: 'unavailable' })
  mount()
  await settle()
  expect(document.body.textContent).toContain('documentUnavailable')
})

test('renders collaboration error states and the opening state', async () => {
  mount()
  await settle()
  expect(document.querySelector('[data-testid="rich-editor"]')).not.toBeNull()

  collab = makeCollab({ error: 'unsupported', unsupportedBlocks: ['math', 'chart'] })
  rerender()
  expect(document.body.textContent).toContain('collabUnsupportedTitle')
  expect(document.body.textContent).toContain(
    'collabUnsupportedDescription:{"types":"math, chart"}',
  )

  collab = makeCollab({ error: 'upgrade-required' })
  rerender()
  expect(document.body.textContent).toContain('collabUpgradeRequired')

  collab = makeCollab({ error: 'failed' })
  rerender()
  expect(document.body.textContent).toContain('collabLoadFailed')

  collab = makeCollab({ ydoc: null })
  rerender()
  expect(document.body.textContent).toContain('openingDocument')

  collab = makeCollab({ provider: null })
  rerender()
  expect(document.body.textContent).toContain('openingDocument')

  currentUser = null
  collab = makeCollab()
  rerender()
  expect(document.body.textContent).toContain('openingDocument')
  currentUser = { id: 'u1', username: 'Ada' }
})

test('does not remember a route document with the previously loaded title', async () => {
  const getDocument = spyOn(colslandApi, 'getDocument')
  const pending = Promise.withResolvers<never>()
  getDocument
    .mockResolvedValueOnce(documentRecord() as never)
    .mockReturnValueOnce(pending.promise)
  mount()
  await settle()
  expect(rememberDocument).toHaveBeenCalledWith({
    projectId: 'p1',
    projectName: 'Launch',
    documentId: 'd1',
    title: 'Spec',
  })

  rememberDocument.mockClear()
  rerender('d2')
  await settle(1)
  expect(rememberDocument).not.toHaveBeenCalled()

  await act(async () => {
    pending.resolve(documentRecord({ id: 'd2', title: 'Second' }) as never)
    await pending.promise
  })
  await settle()
  expect(rememberDocument).toHaveBeenCalledTimes(1)
  expect(rememberDocument).toHaveBeenCalledWith({
    projectId: 'p1',
    projectName: 'Launch',
    documentId: 'd2',
    title: 'Second',
  })
})

test('renders document chrome, remembers it and edits the title', async () => {
  const getDocument = spyOn(colslandApi, 'getDocument').mockResolvedValue(
    documentRecord() as never,
  )
  mount()
  await settle()

  expect(getDocument).toHaveBeenCalledWith('p1', 'd1')
  expect(rememberDocument).toHaveBeenCalledWith({
    projectId: 'p1',
    projectName: 'Launch',
    documentId: 'd1',
    title: 'Spec',
  })
  expect(document.title).toBe('Spec · Launch')
  expect(document.body.textContent).toContain('Launch')
  expect(document.body.textContent).toContain('Specs')
  expect(document.body.textContent).toContain('collabSynced')

  expect(presenceProps.users).toEqual(collab.users)
  expect(presenceProps.projectTeamId).toBe('t1')
  expect(presenceProps.teamName).toBe('Design')
  expect(presenceProps.currentUserId).toBe('u1')

  expect(richEditorProps.documentId).toBe('d1')
  expect(richEditorProps.title).toBe('Spec')
  expect(richEditorProps.editable).toBe(true)
  expect(richEditorProps.projectTeamId).toBe('t1')
  expect(richEditorProps.currentUserId).toBe('u1')
  const collaboration = richEditorProps.collaboration as Record<string, unknown>
  expect(collaboration.ydoc).toBe(collab.ydoc)
  expect(collaboration.provider).toBe(collab.provider)
  expect(collaboration.user).toEqual({ name: 'Ada', color: 'color-u1' })
  expect(collaboration.synced).toBe(true)

  act(() => {
    Array.from(document.querySelectorAll('button'))
      .find(button => button.textContent === 'Spec')!
      .click()
  })
  const input = document.querySelector<HTMLInputElement>(
    'input[aria-label="documentTitle"]',
  )!
  expect(input.value).toBe('Spec')
  const inputProps = reactProps(input)
  act(() => {
    ;(inputProps.onChange as (event: { target: { value: string } }) => void)({
      target: { value: 'Renamed' },
    })
  })
  expect(collab.setTitle).toHaveBeenCalledWith('Renamed')
  expect(input.value).toBe('Renamed')

  act(() => {
    ;(inputProps.onKeyDown as (event: {
      key: string
      currentTarget: { blur: () => void }
    }) => void)({ key: 'Escape', currentTarget: { blur: () => {} } })
  })
  expect(document.querySelector('input[aria-label="documentTitle"]')).toBeNull()
  expect(document.body.textContent).toContain('Renamed')

  act(() => {
    const titleButton = Array.from(document.querySelectorAll('button')).find(
      button => button.textContent === 'Renamed',
    )!
    titleButton.click()
  })
  const enterInput = document.querySelector<HTMLInputElement>(
    'input[aria-label="documentTitle"]',
  )!
  const enterProps = reactProps(enterInput)
  const blur = mock(() => {})
  act(() => {
    ;(enterProps.onKeyDown as (event: {
      key: string
      currentTarget: { blur: () => void }
    }) => void)({ key: 'Enter', currentTarget: { blur } })
  })
  expect(blur).toHaveBeenCalledTimes(1)
  act(() => {
    ;(enterProps.onBlur as () => void)()
  })
  expect(document.querySelector('input[aria-label="documentTitle"]')).toBeNull()

  expect(historyOpen).not.toHaveBeenCalled()
  act(() => {
    document.querySelector<HTMLButtonElement>('button[aria-label="history"]')!.click()
  })
  expect(historyOpen).toHaveBeenCalledTimes(1)

  collab = makeCollab({ title: 'Collab title' })
  rerender()
  expect(document.title).toBe('Collab title · Launch')
  expect(document.body.textContent).toContain('Collab title')
})

test('renders read-only chrome and connection status variants', async () => {
  collab = makeCollab({ canEdit: false, status: 'disconnected' })
  mount()
  await settle()

  expect(document.body.textContent).toContain('readOnly')
  expect(document.body.textContent).toContain('collabOffline')
  expect(
    Array.from(document.querySelectorAll('button')).find(
      button => button.textContent === 'Spec',
    )?.disabled,
  ).toBe(true)
  expect(richEditorProps.editable).toBe(false)

  collab = makeCollab({ synced: false, status: 'connected' })
  rerender()
  expect(document.body.textContent).toContain('collabConnecting')

  collab = makeCollab({ synced: false, status: 'connecting' })
  rerender()
  expect(document.body.textContent).toContain('collabReconnecting')
})

test('collects external media and imports a URL into the editor', async () => {
  collectExternalMediaUrls.mockReturnValue(['https://cdn.test/pic.png'])
  const importAsset = spyOn(colslandApi, 'importAssetFromUrl').mockResolvedValue({
    url: 'https://cdn.test/imported.png',
    asset_id: 'asset-new',
  } as never)
  fakeEditor.document = [
    {
      id: 'b1',
      props: { url: 'https://cdn.test/pic.png' },
      children: [
        { id: 'b2', props: { url: 'https://cdn.test/pic.png' } },
        { id: 'b3', props: { url: 'https://cdn.test/other.png' } },
      ],
    },
  ]

  mount()
  await settle()

  expect(collectExternalMediaUrls).toHaveBeenCalledWith([
    { type: 'image', props: { url: 'https://cdn.test/pic.png' } },
  ])
  expect(document.body.textContent).toContain('externalMediaTitle:{"count":1}')
  expect(document.body.textContent).toContain('https://cdn.test/pic.png')

  const importButton = Array.from(
    document.querySelectorAll<HTMLButtonElement>('button'),
  ).find(button => button.textContent === 'importMedia')!
  await act(async () => {
    importButton.click()
    await new Promise(resolve => setTimeout(resolve, 0))
  })

  expect(importAsset).toHaveBeenCalledWith('p1', 'https://cdn.test/pic.png')
  expect(updateBlock).toHaveBeenCalledWith('b1', {
    props: { url: 'https://cdn.test/imported.png', assetId: 'asset-new' },
  })
  expect(updateBlock).toHaveBeenCalledWith('b2', {
    props: { url: 'https://cdn.test/imported.png', assetId: 'asset-new' },
  })
  expect(updateBlock).toHaveBeenCalledTimes(2)
  expect(refreshFileTree).toHaveBeenCalled()
  expect(document.body.textContent).not.toContain('externalMediaTitle')
})

test('follows media-open requests to the matching file route only', async () => {
  mount()
  await settle()

  const listener = setMediaOpenListener.mock.calls.at(-1)?.[0] as (
    request: Record<string, unknown>,
  ) => void
  expect(typeof listener).toBe('function')

  listener({ assetId: 'asset-1', url: '', name: 'a', mime: 'image/png' })
  expect(routerPush).toHaveBeenLastCalledWith('/colsland/projects/p1/files/asset-1')

  listener({ assetId: 'missing', url: 'https://cdn.test/asset-1.png', name: 'a', mime: '' })
  expect(routerPush).toHaveBeenLastCalledWith('/colsland/projects/p1/files/asset-1')

  routerPush.mockClear()
  listener({ assetId: 'missing', url: 'https://cdn.test/unknown.png', name: 'a', mime: '' })
  expect(routerPush).not.toHaveBeenCalled()

  await unmount()
  expect(setMediaOpenListener).toHaveBeenCalledWith(null)
})

test('opens, locates and closes the agent chat panel from a chat event', async () => {
  mount()
  await settle()

  act(() => {
    window.dispatchEvent(
      new CustomEvent('colsland-agent-task-open-chat', {
        detail: { taskId: 'task-1' },
      }),
    )
  })
  expect(document.querySelector('[data-testid="agent-panel"]')).toBeNull()

  act(() => {
    window.dispatchEvent(
      new CustomEvent('colsland-agent-task-open-chat', {
        detail: {
          taskId: 'task-1',
          blockId: 'block-7',
          agentId: 'agent-1',
        },
      }),
    )
  })
  const panel = document.querySelector<HTMLElement>('[data-testid="agent-panel"]')!
  expect(panel.getAttribute('data-task')).toBe('task-1')
  expect(panel.getAttribute('data-block')).toBe('block-7')
  expect(panel.getAttribute('data-agent')).toBe('Agent')
  expect(panelProps.projectId).toBe('p1')
  expect(panelProps.documentId).toBe('d1')

  const target = addTarget(
    '<div data-node-type="blockContainer" data-id="block-7"></div>',
  )
  act(() => {
    document.querySelector<HTMLButtonElement>('[data-testid="locate-block"]')!.click()
  })
  expect(target.getAttribute('style')).toContain('outline-color: var(--primary)')
  expect(target.getAttribute('tabindex')).toBe('-1')

  act(() => {
    window.dispatchEvent(
      new CustomEvent('colsland-agent-task-open-chat', {
        detail: {
          taskId: 'task-2',
          blockId: 'block-8',
          agentId: 'agent-2',
          agentName: 'Researcher',
          conversationId: 'conversation-2',
        },
      }),
    )
  })
  expect(
    document.querySelector('[data-testid="agent-panel"]')?.getAttribute('data-agent'),
  ).toBe('Researcher')
  expect(
    (panelProps.target as Record<string, unknown>).conversationId,
  ).toBe('conversation-2')

  act(() => {
    document.querySelector<HTMLButtonElement>('[data-testid="close-panel"]')!.click()
  })
  expect(document.querySelector('[data-testid="agent-panel"]')).toBeNull()
})

test('flushes debounced snapshots on unmount and ignores save failures', async () => {
  const save = spyOn(colslandApi, 'saveDocumentSnapshot').mockRejectedValue(
    new Error('offline'),
  )
  mount()
  await settle()

  nextContent = [{ type: 'paragraph', props: { text: 'draft' } }]
  act(() => {
    document.querySelector<HTMLButtonElement>('[data-testid="emit-change"]')!.click()
  })
  nextContent = [{ type: 'paragraph', props: { text: 'final' } }]
  act(() => {
    document.querySelector<HTMLButtonElement>('[data-testid="emit-change"]')!.click()
  })

  await unmount()
  expect(save).toHaveBeenCalledWith('p1', 'd1', [
    { type: 'paragraph', props: { text: 'final' } },
  ])
  expect(save).toHaveBeenCalledTimes(1)
})

test('refreshes the file tree after an asset upload and skips unchanged snapshots', async () => {
  mount()
  await settle()

  act(() => {
    document.querySelector<HTMLButtonElement>('[data-testid="upload-asset"]')!.click()
  })
  expect(refreshFileTree).toHaveBeenCalledTimes(1)

  await unmount()
  expect(colslandApi.saveDocumentSnapshot).not.toHaveBeenCalled()
})

test('reveals a mentioned node from the route and restores its styling', async () => {
  const mentionId = '11111111-2222-3333-4444-555555555555'
  searchParams = new URLSearchParams(`mention=${mentionId.toUpperCase()}`)
  mount()
  await settle()

  const node = addTarget(`<span data-mention-id="${mentionId}">Ada</span>`)
  await settle(2)

  expect(node.getAttribute('style')).toContain('outline-color: var(--primary)')
  expect(node.getAttribute('tabindex')).toBe('-1')

  await unmount()
  expect(node.getAttribute('style')).toBeNull()
  expect(node.hasAttribute('tabindex')).toBe(false)
})

test('reveals an agent block from the hash and follows hash changes', async () => {
  window.location.hash = '#block-hash-1'
  mount()
  await settle()

  const first = addTarget(
    '<div data-node-type="blockContainer" data-id="hash-1"></div>',
  )
  await settle(2)
  expect(first.getAttribute('style')).toContain('outline-color: var(--primary)')

  window.location.hash = '#block-hash-2'
  act(() => {
    window.dispatchEvent(new Event('hashchange'))
  })
  const second = addTarget(
    '<div data-node-type="blockContainer" data-id="hash-2"></div>',
  )
  await settle(2)
  expect(second.getAttribute('style')).toContain('outline-color: var(--primary)')
})

test('uses the query block parameter and ignores malformed ids', async () => {
  searchParams = new URLSearchParams('block=query-block')
  window.location.hash = '#block-not valid!'
  mount()
  await settle()

  const node = addTarget(
    '<div data-node-type="blockContainer" data-id="query-block"></div>',
  )
  await settle(2)
  expect(node.getAttribute('style')).toContain('outline-color: var(--primary)')
})

test('reports missing mention and block targets after the render timeout', async () => {
  const mentionId = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
  searchParams = new URLSearchParams(`mention=${mentionId}&block=missing-block`)
  mount()
  await settle()

  // A panel-driven highlight restores itself while the missing-target
  // timeouts are still pending, covering the highlight timer cleanup.
  act(() => {
    window.dispatchEvent(
      new CustomEvent('colsland-agent-task-open-chat', {
        detail: { taskId: 'task-1', blockId: 'highlight-target', agentId: 'a1' },
      }),
    )
  })
  const highlighted = addTarget(
    '<div data-node-type="blockContainer" data-id="highlight-target"></div>',
  )
  act(() => {
    document.querySelector<HTMLButtonElement>('[data-testid="locate-block"]')!.click()
  })
  expect(highlighted.getAttribute('style')).toContain('outline-color: var(--primary)')

  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 3_100))
  })

  expect(highlighted.getAttribute('style')).toBeNull()
  expect(toastError).toHaveBeenCalledWith('mentionNotFound')
  expect(toastError).toHaveBeenCalledWith('agentBlockNotFound')
}, 8_000)
