import { afterEach, beforeEach, describe, expect, mock, test } from 'bun:test'
import type { ReactNode } from 'react'

class MockApiError extends Error {
  code: number
  constructor(code: number, message: string) {
    super(message)
    this.code = code
  }
  isValidationError() { return this.code === 1001 }
}

const push = mock()
const toast = { success: mock(), error: mock(), warning: mock(), loading: mock(() => 'toast-1') }
const api = {
  getKnowledgeBase: mock(),
  getDocument: mock(),
  previewChunks: mock(),
  processDocumentWithChunks: mock(),
  getDocumentFile: mock(),
}

let state: unknown[] = []
let stateIndex = 0
let refs: Array<{ current: unknown }> = []
let refIndex = 0
let effects: Array<() => void | (() => void)> = []

mock.module('react/jsx-dev-runtime', () => ({
  Fragment: 'fragment',
  jsxDEV: (type: unknown, props: Record<string, unknown>) => ({ type, props }),
}))
mock.module('react/jsx-runtime', () => ({
  jsx: (type: unknown, props: Record<string, unknown>) => ({ type, props }),
  jsxs: (type: unknown, props: Record<string, unknown>) => ({ type, props }),
  Fragment: 'fragment',
}))
const ActualReact = await import('react')
mock.module('react', () => ({
  ...ActualReact,
  useCallback: <T,>(callback: T) => callback,
  useEffect: (effect: () => void | (() => void)) => effects.push(effect),
  useRef: <T,>(initial: T) => {
    const index = refIndex++
    refs[index] ??= { current: initial }
    return refs[index] as { current: T }
  },
  useState: <T,>(initial: T) => {
    const index = stateIndex++
    state[index] ??= initial
    return [state[index] as T, (value: T | ((previous: T) => T)) => {
      state[index] = typeof value === 'function'
        ? (value as (previous: T) => T)(state[index] as T)
        : value
    }] as const
  },
}))
mock.module('@/lib/navigation', () => ({ useRouter: () => ({ push }) }))
mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => (key: string, values?: Record<string, unknown>) =>
    values ? `${key}:${JSON.stringify(values)}` : key,
}))
mock.module('sonner', () => ({ toast }))
mock.module('@/lib/api', () => ({ ApiError: MockApiError, knowledgeBasesApi: api }))
mock.module('@/components/file-preview', () => ({
  FilePreviewPanel: (props: Record<string, unknown>) => ({ type: 'file-preview-panel', props }),
  getDocumentMimeType: () => 'text/plain',
}))
mock.module('@/lib/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }))

const element = (tag: string) => ({ children, ...props }: { children?: ReactNode }) => ({
  type: tag,
  props: { ...props, children },
})
mock.module('@/components/ui/button', () => ({ Button: element('button') }))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: element('tooltip'),
  TooltipContent: element('tooltip-content'),
  TooltipTrigger: ({ render, children, ...props }: Record<string, unknown>) => {
    const target = render as { type?: unknown; props?: Record<string, unknown> } | undefined
    return target
      ? { type: target.type, props: { ...target.props, ...props, ...(children !== undefined ? { children } : {}) } }
      : element('button')(props)
  },
}))
mock.module('@/components/ui/badge', () => ({ Badge: element('span') }))
mock.module('@/components/ui/input', () => ({ Input: element('input') }))
mock.module('@/components/ui/label', () => ({ Label: element('label') }))
mock.module('@/components/ui/textarea', () => ({ Textarea: element('textarea') }))
mock.module('@/components/ui/switch', () => ({
  Switch: ({ checked, onCheckedChange, ...props }: { checked: boolean; onCheckedChange: (value: boolean) => void }) => ({
    type: 'button',
    props: { ...props, role: 'switch', 'aria-checked': checked, checked, onCheckedChange: () => onCheckedChange(!checked), onChange: () => onCheckedChange(!checked), onClick: () => onCheckedChange(!checked) },
  }),
}))

const icons = ['ArrowLeft', 'ChevronLeft', 'ChevronRight', 'Play', 'FileText', 'FileType', 'FileAudio', 'FileCode', 'FileIcon', 'FileImage', 'FileVideo', 'Link', 'Loader2', 'Settings2', 'Eye', 'Layers', 'PanelRightClose', 'PanelRightOpen', 'AlertTriangle', 'CheckCircle2', 'X', 'Pencil', 'Check', 'Trash2', 'Plus', 'Download', 'Expand', 'ZoomIn', 'ZoomOut']
mock.module('lucide-react', () => Object.fromEntries(icons.map(name => [name, (props: Record<string, unknown>) => ({
  type: 'svg',
  props: { ...props, 'data-icon': name },
})])))

const { DocumentsPreviewClient } = await import('./documents-preview-client')

type Tree = { type: unknown; props: Record<string, unknown> }

function resolve(node: ReactNode): Tree | ReactNode {
  if (!node || typeof node !== 'object' || !('type' in node)) return node
  const tree = node as Tree
  return typeof tree.type === 'function'
    ? resolve((tree.type as (props: Record<string, unknown>) => ReactNode)(tree.props))
    : tree
}

function findAll(node: ReactNode, predicate: (tree: Tree) => boolean): Tree[] {
  if (Array.isArray(node)) return node.flatMap(child => findAll(child, predicate))
  const resolved = resolve(node)
  if (!resolved || typeof resolved !== 'object' || !('type' in resolved)) return []
  const tree = resolved as Tree
  const matches = predicate(tree) ? [tree] : []
  const children = tree.props.children
  for (const child of Array.isArray(children) ? children : [children]) {
    matches.push(...findAll(child as ReactNode, predicate))
  }
  return matches
}

function text(node: ReactNode): string {
  const resolved = resolve(node)
  if (resolved == null || typeof resolved === 'boolean') return ''
  if (typeof resolved === 'string' || typeof resolved === 'number') return String(resolved)
  if (Array.isArray(resolved)) return resolved.map(text).join('')
  if (typeof resolved === 'object' && 'props' in resolved) return text((resolved as Tree).props.children as ReactNode)
  return ''
}

function render(documentIds = ['doc-1']) {
  stateIndex = 0
  refIndex = 0
  effects = []
  return DocumentsPreviewClient({ knowledgeBaseId: 'kb-1', documentIds })
}

async function load(documentIds = ['doc-1']) {
  render(documentIds)
  const effect = effects[0]
  effect?.()
  for (let index = 0; index < 8; index++) await Promise.resolve()
  return render(documentIds)
}

function refOf(value: unknown) {
  if (!value || typeof value !== 'object' || !('current' in value)) {
    throw new Error('Expected a React ref object')
  }
  return value
}

function button(tree: ReactNode, name: string) {
  const match = findAll(tree, node => node.type === 'button' && text(node) === name)[0]
  if (!match) throw new Error(`Button not found: ${name}`)
  return match
}

function chunkAction(tree: ReactNode, index: number) {
  const match = findAll(tree, node => node.type === 'button' && node.props.className?.toString().startsWith('h-6 w-6'))[index]
  if (!match) throw new Error(`Chunk action not found: ${index}`)
  return match
}

const knowledgeBase = {
  id: 'kb-1',
  name: 'Product docs',
  settings: { chunk_size: 700, chunk_overlap: 70, separator: '\n\n' },
}
const document = {
  id: 'doc-1',
  name: 'Guide.pdf',
  status: 'pending',
}
const preview = {
  chunks: [
    { chunk_index: 0, content: 'Alpha beta', char_count: 10, token_count: 3, overlap_length: 0 },
    { chunk_index: 1, content: 'Beta gamma', char_count: 10, token_count: 3, overlap_length: 4 },
  ],
  total_chunks: 2,
  total_tokens: 6,
  total_chars: 20,
}

beforeEach(() => {
  state = []
  refs = []
  effects = []
  Object.values(api).forEach(fn => fn.mockReset())
  toast.success.mockReset()
  toast.error.mockReset()
  toast.warning.mockReset()
  push.mockReset()
  api.getKnowledgeBase.mockResolvedValue(knowledgeBase)
  api.getDocument.mockResolvedValue(document)
  api.previewChunks.mockResolvedValue(preview)
  api.processDocumentWithChunks.mockResolvedValue({ ...document, status: 'processing' })
})

afterEach(() => {
  effects = []
})

describe('DocumentsPreviewClient', () => {
  test('shows loading, initializes settings, and keeps only documents that load', async () => {
    api.getDocument.mockImplementation((_kb: string, id: string) =>
      id === 'missing' ? Promise.reject(new Error('gone')) : Promise.resolve(document))

    const loading = render(['missing', 'doc-1'])
    expect(findAll(loading, node => node.props['aria-busy'] === 'true').length).toBeGreaterThan(0)
    expect(findAll(loading, node => node.props['data-slot'] === 'skeleton').length).toBeGreaterThan(0)

    const tree = await load(['missing', 'doc-1'])
    expect(text(tree)).not.toContain('batchPreviewTitle')
    expect(text(tree)).toContain('Product docs · 1 documentsCount')
    expect(text(tree)).toContain('Guide.pdf')
    expect(findAll(tree, node => node.props.id === 'chunk_size')[0].props.value).toBe(700)
    expect(findAll(tree, node => node.props.id === 'chunk_overlap')[0].props.value).toBe(70)
  })

  test('redirects on empty input or knowledge-base failure', async () => {
    await load([])
    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')

    state = []
    push.mockReset()
    api.getKnowledgeBase.mockRejectedValue(new Error('offline'))
    const tree = await load()
    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
    expect(text(tree)).toContain('noDocuments')
  })

  test('shows the empty boundary and its back action when all documents fail', async () => {
    api.getDocument.mockRejectedValue(new Error('missing'))
    const tree = await load()

    expect(text(tree)).toContain('noDocuments')
    ;(button(tree, 'backToKnowledgeBase').props.onClick as () => void)()
    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
  })

  test('previews chunks, edits content, deletes a chunk, and clears previews when settings change', async () => {
    let tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()

    expect(api.previewChunks).toHaveBeenCalledWith('kb-1', 'doc-1', {
      chunk_size: 700,
      chunk_overlap: 70,
      separator: '\n\n',
      clean_text: true,
    })
    expect(text(tree)).toContain('previewStats:{"chunks":2,"tokens":6}')
    expect(text(tree)).toContain('Alpha beta')
    expect(text(tree)).toContain('overlapChars:{"count":4}')

    ;(chunkAction(tree, 0).props.onClick as () => void)()
    tree = render()
    const textarea = findAll(tree, node => node.type === 'textarea')[0]
    ;(textarea.props.onChange as (event: { target: { value: string } }) => void)({ target: { value: '  Revised content  ' } })
    tree = render()
    ;(button(tree, 'save').props.onClick as () => void)()
    tree = render()
    expect(text(tree)).toContain('Revised content')

    ;(chunkAction(tree, 2).props.onClick as () => void)()
    tree = render()
    expect(text(tree)).toContain('#20 tokens · 0 chars')

    ;(chunkAction(tree, 1).props.onClick as () => void)()
    tree = render()
    expect(text(tree)).not.toContain('Revised content')

    const chunkSize = findAll(tree, node => node.props.id === 'chunk_size')[0]
    ;(chunkSize.props.onChange as (event: { target: { value: string } }) => void)({ target: { value: '' } })
    tree = render()
    expect(findAll(tree, node => node.props.id === 'chunk_size')[0].props.value).toBe(1000)
    expect(text(tree)).toContain('noPreviewYet')
  })

  test('shows preview errors, retries non-Error failures, and previews all eligible documents', async () => {
    api.previewChunks.mockRejectedValueOnce(new Error('preview unavailable')).mockRejectedValueOnce('bad response')
    let tree = await load()

    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()
    expect(text(tree)).toContain('preview unavailable')

    await (button(tree, 'retryPreview').props.onClick as () => Promise<void>)()
    tree = render()
    expect(text(tree)).toContain('previewFailed')

    api.previewChunks.mockResolvedValue(preview)
    await (button(tree, 'retryPreview').props.onClick as () => Promise<void>)()
    tree = render()
    await (button(tree, 'previewAll (1)').props.onClick as () => Promise<void>)()
    expect(toast.success).toHaveBeenCalledWith('batchPreviewGenerated')
  })

  test('processes previewed chunks and returns to the knowledge base', async () => {
    let tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()

    await (button(tree, 'startProcessingAll (1)').props.onClick as () => Promise<void>)()

    expect(api.processDocumentWithChunks).toHaveBeenCalledWith('kb-1', 'doc-1', [
      { content: 'Alpha beta', chunk_index: 0 },
      { content: 'Beta gamma', chunk_index: 1 },
    ], undefined, true, undefined, { silent: true })
    expect(toast.loading).toHaveBeenCalledWith('processing')
    expect(toast.success).toHaveBeenCalledWith('processStarted:{"count":1}', { id: 'toast-1' })
    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
  })

  test('shows the stale-preview rejection message', async () => {
    let tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()
    api.processDocumentWithChunks.mockRejectedValue(
      new MockApiError(1001, 'The preview is out of date.'),
    )
    await (button(tree, 'startProcessingAll (1)').props.onClick as () => Promise<void>)()
    expect(toast.error).toHaveBeenCalledWith('The preview is out of date.')
  })

  test('sends the preview version returned by the preview endpoint', async () => {
    api.previewChunks.mockResolvedValue({ ...preview, preview_version: 'pv-1' })
    let tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()
    await (button(tree, 'startProcessingAll (1)').props.onClick as () => Promise<void>)()
    expect(api.processDocumentWithChunks).toHaveBeenCalledWith(
      'kb-1',
      'doc-1',
      [
        { content: 'Alpha beta', chunk_index: 0 },
        { content: 'Beta gamma', chunk_index: 1 },
      ],
      undefined,
      true,
      'pv-1',
      { silent: true },
    )
  })

  test('reports processing errors from refreshed state and from a failed refresh', async () => {
    let tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()

    api.processDocumentWithChunks.mockRejectedValue(new Error('submit failed'))
    api.getDocument.mockResolvedValue({ ...document, status: 'error', error_message: 'parser failed' })
    await (button(tree, 'startProcessingAll (1)').props.onClick as () => Promise<void>)()
    expect(toast.error).toHaveBeenCalledWith('parser failed')

    state = []
    toast.error.mockReset()
    api.getDocument.mockResolvedValueOnce(document)
    tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()
    api.getDocument.mockRejectedValue(new Error('refresh failed'))
    await (button(tree, 'startProcessingAll (1)').props.onClick as () => Promise<void>)()
    expect(toast.error).toHaveBeenCalledWith('documentProcessFailed')
  })

  test('shows a loading state while chunk preview is pending', async () => {
    let resolvePreview!: (value: typeof preview) => void
    api.previewChunks.mockImplementation(() => new Promise(resolve => { resolvePreview = resolve }))
    let tree = await load()

    const previewAction = button(tree, 'previewChunks').props.onClick as () => Promise<void>
    const pending = previewAction()
    tree = render()
    expect(text(tree)).toContain('previewing')
    expect(findAll(tree, node => node.props.className?.toString().includes('animate-spin')).length).toBeGreaterThan(0)

    resolvePreview(preview)
    await pending
    expect(text(render())).toContain('Alpha beta')
  })

  test('switches the selected document and moves selection when its tab is removed', async () => {
    api.getDocument.mockImplementation((_kb: string, id: string) => Promise.resolve({
      ...document,
      id,
      name: id === 'doc-1' ? 'Guide.pdf' : 'Notes.txt',
    }))
    let tree = await load(['doc-1', 'doc-2'])

    const secondTab = findAll(tree, node => node.type === 'button' && text(node).includes('Notes.txt'))[0]
    expect(secondTab).toBeDefined()
    ;(secondTab.props.onClick as () => void)()
    tree = render(['doc-1', 'doc-2'])
    expect(text(tree)).toContain('Notes.txt')

    const tabs = findAll(tree, node => node.type === 'button' && node.props.role === undefined &&
      (text(node).includes('Guide.pdf') || text(node).includes('Notes.txt')))
    const selectedTab = tabs.find(tab => tab.props.className?.toString().includes('bg-background'))
    expect(text(selectedTab)).toContain('Notes.txt')

    const removeTab = findAll(tree, node => node.type === 'span' && node.props.role === 'button')[1]
    ;(removeTab.props.onClick as (event: { stopPropagation(): void }) => void)({ stopPropagation() {} })
    tree = render(['doc-1', 'doc-2'])
    expect(text(tree)).toContain('Guide.pdf')
    expect(text(tree)).not.toContain('Notes.txt')
    expect(findAll(tree, node => node.type === 'button' && text(node).includes('Guide.pdf'))[0]
      .props.className?.toString()).toContain('bg-background')
    expect(push).not.toHaveBeenCalled()
  })

  test('filters source-managed documents from the selectable preview tabs', async () => {
    api.getDocument.mockImplementation((_kb: string, id: string) => Promise.resolve({
      ...document,
      id,
      name: id,
      metadata: id === 'source' ? { feishu_source_id: 'source-1' } : {},
    }))
    const tree = await load(['source', 'doc-1'])

    expect(text(tree)).toContain('doc-1')
    expect(text(tree)).not.toContain('source')
    expect(api.getDocument).toHaveBeenCalledTimes(2)
  })

  test('redirects back when removing the only remaining eligible tab by click', async () => {
    const tree = await load()
    const remove = findAll(tree, node => node.type === 'span' && node.props.role === 'button')[0]
    ;(remove.props.onClick as (event: { stopPropagation(): void }) => void)({ stopPropagation() {} })

    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
  })

  test('removes tabs with keyboard and redirects after removing the final document', async () => {
    const tree = await load()
    const remove = findAll(tree, node => node.props.role === 'button' && node.type === 'span')[0]
    ;(remove.props.onKeyDown as (event: { key: string; stopPropagation(): void }) => void)({ key: 'Escape', stopPropagation() {} })
    expect(push).not.toHaveBeenCalled()
    ;(remove.props.onKeyDown as (event: { key: string; stopPropagation(): void }) => void)({ key: 'Enter', stopPropagation() {} })
    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
  })

  test('opens original preview and delegates to getDocumentFile', async () => {
    api.getDocumentFile.mockResolvedValueOnce(new Blob(['original preview blob'], { type: 'text/plain' }))
    let tree = await load()
    let previewBtn = findAll(tree, (node) => node.props?.['aria-label'] === 'previewOriginal')[0]
    expect(previewBtn).toBeDefined()
    expect(previewBtn.props['aria-pressed']).toBe(false)
    ;(previewBtn.props.onClick as () => void)()
    tree = render()
    previewBtn = findAll(tree, (node) => node.props?.['aria-label'] === 'previewOriginal')[0]
    expect(previewBtn.props['aria-pressed']).toBe(true)
    const filePreview = findAll(tree, (node) => typeof node.props?.loadFile === 'function')[0]
    expect(filePreview).toBeDefined()
    await (filePreview.props.loadFile as () => Promise<Blob>)()
    expect(api.getDocumentFile).toHaveBeenCalledWith('kb-1', 'doc-1')
    ;(previewBtn.props.onClick as () => void)()
    tree = render()
    expect(findAll(tree, (node) => typeof node.props?.loadFile === 'function')).toHaveLength(0)
    expect(findAll(tree, (node) => node.props?.['aria-label'] === 'previewOriginal')[0].props['aria-pressed']).toBe(false)
  })
  test('applies updated chunk settings to API preview and clears stale chunks', async () => {
    let tree = await load()
    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    tree = render()
    expect(text(tree)).toContain('Alpha beta')

    const control = (id: string) => findAll(tree, node => node.props.id === id)[0]
    ;(control('chunk_size').props.onChange as (event: { target: { value: string } }) => void)({ target: { value: '900' } })
    tree = render()
    ;(control('chunk_overlap').props.onChange as (event: { target: { value: string } }) => void)({ target: { value: '25' } })
    tree = render()
    ;(control('separator').props.onChange as (event: { target: { value: string } }) => void)({ target: { value: '---' } })
    tree = render()
    ;(control('clean_text').props.onClick as () => void)()
    tree = render()
    expect(text(tree)).toContain('noPreviewYet')
    expect(text(tree)).not.toContain('Alpha beta')

    await (button(tree, 'previewChunks').props.onClick as () => Promise<void>)()
    expect(api.previewChunks).toHaveBeenLastCalledWith('kb-1', 'doc-1', {
      chunk_size: 900,
      chunk_overlap: 25,
      separator: '---',
      clean_text: false,
    })
  })

  test('preview all skips documents already processing', async () => {
    api.getDocument.mockImplementation((_kb: string, id: string) => Promise.resolve({
      ...document,
      id,
      name: id,
      status: id === 'working' ? 'processing' : 'pending',
    }))
    const tree = await load(['working', 'waiting'])
    expect(button(tree, 'previewAll (1)')).toBeDefined()
    await (button(tree, 'previewAll (1)').props.onClick as () => Promise<void>)()

    expect(api.previewChunks).toHaveBeenCalledTimes(1)
    expect(api.previewChunks).toHaveBeenCalledWith('kb-1', 'waiting', {
      chunk_size: 700,
      chunk_overlap: 70,
      separator: '\n\n',
      clean_text: true,
    })
    expect(toast.success).toHaveBeenCalledWith('batchPreviewGenerated')
  })

  test('keeps original preview open when switching document tabs and requests the new file', async () => {
    api.getDocument.mockImplementation((_kb: string, id: string) => Promise.resolve({
      ...document,
      id,
      name: id === 'doc-1' ? 'Guide.pdf' : 'Notes.txt',
    }))
    let tree = await load(['doc-1', 'doc-2'])
    const previewBtn = findAll(tree, node => node.props['aria-label'] === 'previewOriginal')[0]
    ;(previewBtn.props.onClick as () => void)()
    tree = render(['doc-1', 'doc-2'])

    const secondTab = findAll(tree, node => node.type === 'button' && text(node).includes('Notes.txt'))[0]
    ;(secondTab.props.onClick as () => void)()
    const originalTree = render(['doc-1', 'doc-2'])
    const filePreview = findAll(originalTree, node => typeof node.props.loadFile === 'function')[0]
    expect(filePreview).toBeDefined()
    expect((filePreview.props.file as { filename: string }).filename).toBe('Notes.txt')

    await (filePreview.props.loadFile as () => Promise<Blob>)()
    expect(api.getDocumentFile).toHaveBeenCalledWith('kb-1', 'doc-2')
    ;(filePreview.props.onClose as () => void)()
    expect(findAll(render(['doc-1', 'doc-2']), node => typeof node.props.loadFile === 'function')).toHaveLength(0)
  })
  test('processes all previewed documents with shared batch metadata and visible progress', async () => {
    const randomUUID = mock(() => 'batch-123')
    const originalCrypto = globalThis.crypto
    Object.defineProperty(globalThis, 'crypto', { configurable: true, value: { randomUUID } })
    try {
      api.getDocument.mockImplementation((_kb: string, id: string) => Promise.resolve({
        ...document,
        id,
        name: id,
      }))
      let tree = await load(['doc-1', 'doc-2'])
      await (button(tree, 'previewAll (2)').props.onClick as () => Promise<void>)()
      tree = render(['doc-1', 'doc-2'])
      expect(text(tree)).toContain('Alpha beta')
      await (button(tree, 'startProcessingAll (2)').props.onClick as () => Promise<void>)()

      expect(api.processDocumentWithChunks).toHaveBeenCalledTimes(2)
      expect(api.processDocumentWithChunks).toHaveBeenCalledWith('kb-1', 'doc-1', [
        { content: 'Alpha beta', chunk_index: 0 },
        { content: 'Beta gamma', chunk_index: 1 },
      ], { batch_id: 'batch-123', batch_total: 2 }, true, undefined, { silent: true })
      expect(api.processDocumentWithChunks).toHaveBeenCalledWith('kb-1', 'doc-2', [
        { content: 'Alpha beta', chunk_index: 0 },
        { content: 'Beta gamma', chunk_index: 1 },
      ], { batch_id: 'batch-123', batch_total: 2 }, true, undefined, { silent: true })
      expect(toast.success).toHaveBeenCalledWith('processStarted:{"count":2}', { id: 'toast-1' })
      expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
    } finally {
      Object.defineProperty(globalThis, 'crypto', { configurable: true, value: originalCrypto })
    }
  })

  test('reports partial batch processing failures to the user', async () => {
    api.getDocument.mockImplementation((_kb: string, id: string) => Promise.resolve({ ...document, id, name: id }))
    let tree = await load(['doc-1', 'doc-2'])
    await (button(tree, 'previewAll (2)').props.onClick as () => Promise<void>)()
    tree = render(['doc-1', 'doc-2'])
    api.processDocumentWithChunks.mockImplementation((_kb: string, id: string) =>
      id === 'doc-1' ? Promise.resolve({ ...document, id, status: 'processing' }) : Promise.reject(new Error('failed')))

    await (button(tree, 'startProcessingAll (2)').props.onClick as () => Promise<void>)()

    expect(toast.warning).toHaveBeenCalledWith('processStarted:{"count":1} (processFailed:{"count":1})', { id: 'toast-1' })
    expect(push).toHaveBeenCalledWith('/app/kb/kb-1')
  })

  test('collapses and expands the chunk settings panel from the header', async () => {
    let tree = await load()
    const hiddenBefore = findAll(tree, node => node.props['aria-hidden'] === true)
    expect(hiddenBefore.some(node => node.props.className?.toString().includes('w-0'))).toBe(true)

    const collapseBtn = findAll(tree, node => node.props['aria-label'] === 'collapseChunkSettings')[0]
    expect(collapseBtn).toBeDefined()
    ;(collapseBtn.props.onClick as () => void)()

    tree = render()
    const collapsedPanel = findAll(tree, node =>
      node.props['aria-hidden'] === true && node.props.className?.toString().includes('w-0')
    )
    expect(collapsedPanel.length).toBeGreaterThan(0)
    const headerPreviewAll = findAll(tree, node => node.props['aria-label'] === 'previewAll (1)')[0]
    const headerProcessAll = findAll(tree, node => node.props['aria-label'] === 'startProcessingAll (0)')[0]
    expect(headerPreviewAll.props.tabIndex).toBe(0)
    expect(headerProcessAll.props.tabIndex).toBe(0)
    expect(headerProcessAll.props.disabled).toBe(true)
    const expandBtn = findAll(tree, node => node.props['aria-label'] === 'expandChunkSettings')[0]
    expect(expandBtn.props.tabIndex).toBe(0)
    ;(expandBtn.props.onClick as () => void)()

    tree = render()
    expect(findAll(tree, node => node.props['aria-label'] === 'previewAll (1)')[0].props.tabIndex).toBe(-1)
    expect(findAll(tree, node => node.props['aria-label'] === 'startProcessingAll (0)')[0].props.tabIndex).toBe(-1)
    expect(findAll(tree, node => node.props['aria-label'] === 'expandChunkSettings')[0].props.tabIndex).toBe(-1)
    expect(findAll(tree, node => {
      const cls = node.props.className?.toString() ?? ''
      return cls.includes('lg:w-80') && cls.includes('opacity-100')
    })).toHaveLength(1)
    expect(findAll(tree, node => node.props.className?.toString().includes('order-last'))
      .some(node => node.props.className?.toString().includes('w-full'))).toBe(true)
  })

  test('shows scroll arrow buttons when document tabs overflow and scrolls on click', async () => {
    const scrollBy = mock()
    const listeners = new Map<string, () => void>()
    const originalWindow = globalThis.window
    const originalResizeObserver = globalThis.ResizeObserver
    const disconnect = mock()
    const observe = mock()
    let observerCallback: (() => void) | undefined
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        addEventListener: (event: string, handler: () => void) => listeners.set(event, handler),
        removeEventListener: (event: string) => listeners.delete(event),
      },
    })
    Object.defineProperty(globalThis, 'ResizeObserver', {
      configurable: true,
      value: class {
        observe = observe
        disconnect = disconnect
        constructor(callback: () => void) {
          observerCallback = callback
        }
      },
    })
    try {
      let tree = await load()
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsLeft')).toHaveLength(0)
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsRight')).toHaveLength(0)

      const scrollFadeEl = findAll(tree, node => node.props['data-axis'] === 'x')[0]
      const scrollRef = refOf(scrollFadeEl.props.ref)
      expect(scrollRef).toBe(refs[0])
      const contentWrapper = findAll(tree, node => node.props.ref === refs[1])[0]
      expect(contentWrapper).toBeDefined()
      const contentRef = refOf(contentWrapper.props.ref)
      expect(contentRef).toBe(refs[1])

      const scrollEl = {
        scrollLeft: 40,
        clientWidth: 200,
        scrollWidth: 600,
        scrollBy,
      }
      const contentEl = {}
      scrollRef.current = scrollEl
      contentRef.current = contentEl

      const cleanup = effects[1]?.()
      expect(observe).toHaveBeenCalledWith(scrollEl)
      expect(observe).toHaveBeenCalledWith(contentEl)
      listeners.get('resize')?.()

      tree = render()
      const leftBtn = findAll(tree, node => node.props['aria-label'] === 'scrollTabsLeft')[0]
      const rightBtn = findAll(tree, node => node.props['aria-label'] === 'scrollTabsRight')[0]
      expect(leftBtn).toBeDefined()
      expect(rightBtn).toBeDefined()

      scrollEl.scrollWidth = 235
      observerCallback?.()
      tree = render()
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsRight')).toHaveLength(0)
      scrollEl.scrollWidth = 600
      observerCallback?.()
      tree = render()
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsRight')).toHaveLength(1)

      ;(leftBtn.props.onClick as () => void)()
      ;(rightBtn.props.onClick as () => void)()
      expect(scrollBy).toHaveBeenNthCalledWith(1, { left: -160, behavior: 'smooth' })
      expect(scrollBy).toHaveBeenNthCalledWith(2, { left: 160, behavior: 'smooth' })

      scrollEl.scrollLeft = 0
      const scrollFade = findAll(tree, node => node.props['data-axis'] === 'x')[0]
      ;(scrollFade.props.onScroll as () => void)()
      tree = render()
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsLeft')).toHaveLength(0)
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsRight')).toHaveLength(1)

      scrollRef.current = null
      ;(scrollFade.props.onScroll as () => void)()
      tree = render()
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsLeft')).toHaveLength(0)
      expect(findAll(tree, node => node.props['aria-label'] === 'scrollTabsRight')).toHaveLength(0)

      cleanup?.()
      expect(disconnect).toHaveBeenCalled()
    } finally {
      Object.defineProperty(globalThis, 'window', { configurable: true, value: originalWindow })
      Object.defineProperty(globalThis, 'ResizeObserver', { configurable: true, value: originalResizeObserver })
    }
  })
 })
