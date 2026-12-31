import { Window } from 'happy-dom'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, jest, mock, spyOn, test } from 'bun:test'
import * as React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

import { ApiError } from '@/lib/api/client'
import { colslandApi, type DocumentAgentTask } from '../api/colsland'
import { useLocale, useTranslations } from '@/lib/i18n'
import { revokeAllMediaUrls, setMediaContext } from './media'
import { setMediaOpenListener, type MediaOpenRequest } from './media-preview'
import { setMediaUploadListener } from './media-upload'

const window = new Window({ url: 'https://example.test/colsland' })
globalThis.window = window as unknown as Window & typeof globalThis
globalThis.document = window.document as unknown as Document
globalThis.navigator = window.navigator as unknown as Navigator
globalThis.CustomEvent = window.CustomEvent as unknown as typeof CustomEvent
globalThis.Element = window.Element as unknown as typeof Element
globalThis.HTMLElement = window.HTMLElement as unknown as typeof HTMLElement
globalThis.Node = window.Node as unknown as typeof Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.requestAnimationFrame = window.requestAnimationFrame.bind(window)
globalThis.cancelAnimationFrame = window.cancelAnimationFrame.bind(window)
globalThis.getComputedStyle = window.getComputedStyle.bind(window) as typeof getComputedStyle
globalThis.ResizeObserver = window.ResizeObserver as unknown as typeof ResizeObserver
globalThis.MutationObserver = window.MutationObserver as unknown as typeof MutationObserver
globalThis.DOMRect = window.DOMRect as unknown as typeof DOMRect

interface FakeEditor {
  isEditable: boolean
  removeBlocks: (blocks: unknown[]) => void
  insertBlocks: (blocks: unknown[], reference: unknown, placement: 'after') => unknown
  tryParseMarkdownToBlocks: (markdown: string) => unknown[]
}

type AgentTaskViewComponent = React.ComponentType<{
  taskId: string
  editor: FakeEditor | null
  blockId: string
}>

const fakeEditor: FakeEditor = {
  isEditable: true,
  removeBlocks: () => undefined,
  insertBlocks: () => undefined,
  tryParseMarkdownToBlocks: () => [],
}

let AgentTaskView: AgentTaskViewComponent
let agentTaskStatusLabel: (status: DocumentAgentTask['status']) => string
let agentTaskBlockSpec: {
  implementation: {
    render: (
      this: { blockContentDOMAttributes?: Record<string, string> },
      block: { id: string; props: { taskId?: string } },
      editor: unknown,
    ) => { dom: HTMLElement; destroy: () => void }
    parse: () => undefined
    toExternalHTML: (block: { type: string; props: object }, editor: unknown) => { dom: HTMLElement }
    parse: (element: unknown, editor: unknown) => undefined
  }
}
let ensureAgentTaskLoaded: (
  projectId: string,
  documentId: string,
  taskId: string,
) => Promise<DocumentAgentTask | null>
let setAgentTaskContext: (
  next: { projectId: string; documentId: string; canEdit: boolean } | null,
) => void
let refreshAgentTask: (projectId: string, documentId: string, taskId: string) => void

const getTask = mock<(projectId: string, documentId: string, taskId: string) => Promise<DocumentAgentTask>>()
const originalGetAssetMediaUrl = Object.getOwnPropertyDescriptor(colslandApi, 'getAssetMediaUrl')
let getAssetMediaUrl: (projectId: string, assetId: string) => Promise<{ url: string; expires_at: number }>
const LOCALE_PROBE_TEXT = '请查看 [外部链接](https://example.com/doc)。'

let container: HTMLDivElement
let root: Root

beforeAll(async () => {
  // The block module evaluates BlockNote specs and CSS imports, so it must be
  // loaded after the happy-dom globals above exist; a static import would hoist.
  // Capture the real renderer before the test-only locale probe replaces it.
  const messageModule = await import('@/components/chat/message')
  const RealTextWithCitations = messageModule.TextWithCitations
  function LocaleProbe() {
    const locale = useLocale()
    const t = useTranslations('chat.message')
    return React.createElement(
      'span',
      { 'data-agent-task-locale-probe': true },
      `${locale}:${t('linkSafetyTitle')}`,
    )
  }
  function TextWithCitationsHarness(props: React.ComponentProps<typeof RealTextWithCitations>) {
    if (props.text === LOCALE_PROBE_TEXT) return React.createElement(LocaleProbe)
    return React.createElement(RealTextWithCitations, props)
  }
  mock.module('@/components/chat/message', () => ({
    ...messageModule,
    TextWithCitations: TextWithCitationsHarness,
  }))
  const taskModule = await import('./agent-task')
  AgentTaskView = taskModule.AgentTaskView as unknown as AgentTaskViewComponent
  agentTaskStatusLabel = taskModule.agentTaskStatusLabel
  agentTaskBlockSpec = taskModule.agentTaskBlockSpec as unknown as typeof agentTaskBlockSpec
  ensureAgentTaskLoaded = taskModule.ensureAgentTaskLoaded
  setAgentTaskContext = taskModule.setAgentTaskContext
  refreshAgentTask = taskModule.refreshAgentTask
  spyOn(colslandApi, 'getDocumentAgentTask').mockImplementation(
    (projectId, documentId, taskId) => getTask(projectId, documentId, taskId),
  )
  colslandApi.getAssetMediaUrl = (projectId, assetId) =>
    getAssetMediaUrl(projectId, assetId)
})

beforeEach(() => {
  getTask.mockReset()
  getAssetMediaUrl = async (_projectId, assetId) => ({
    url: `/signed/${assetId}?sig=x`,
    expires_at: Math.floor(Date.now() / 1000) + 3600,
  })
  setMediaContext({ projectId: 'project-1', canEdit: true })
  setAgentTaskContext({ projectId: 'project-1', documentId: 'document-1', canEdit: true })
})

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
  setMediaOpenListener(null)
  setMediaUploadListener(null)
  setMediaContext(null)
  revokeAllMediaUrls()
})

afterAll(() => {
  if (originalGetAssetMediaUrl) Object.defineProperty(colslandApi, 'getAssetMediaUrl', originalGetAssetMediaUrl)
  setAgentTaskContext(null)
})

function renderView(taskId: string) {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  act(() => {
    root.render(
      React.createElement(AgentTaskView, {
        taskId,
        editor: fakeEditor,
        blockId: 'result-block',
      }),
    )
  })
}

async function waitFor(predicate: () => boolean): Promise<void> {
  for (let attempt = 0; attempt < 80; attempt += 1) {
    if (predicate()) return
    const { promise, resolve } = Promise.withResolvers<void>()
    setTimeout(() => resolve(), 5)
    await act(async () => {
      await promise
    })
  }
  throw new Error('Condition was not met')
}

async function waitForText(text: string): Promise<void> {
  await waitFor(() => Boolean(container.textContent?.includes(text)))
}

async function waitForElement<T extends Element>(selector: string): Promise<T> {
  await waitFor(() => Boolean(container.querySelector(selector)))
  const element = container.querySelector<T>(selector)
  if (!element) throw new Error(`Expected element ${selector}`)
  return element
}

const completedTask: DocumentAgentTask = {
  id: 'task-completed',
  status: 'completed',
  agent_id: 'agent-1',
  agent_name: 'Writer',
  initiator_username: 'alice',
  initiator_id: 'user-alice',
  result: { text: 'The final answer.', format: 'text' },
  can_view_chat: false,
  can_manage: false,
}

describe('AgentTaskView', () => {
  test('shows the reply and caller identity without instruction or reading details', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      // Legacy projection fields must not leak into the simplified view.
      instruction: 'Summarize the whole document.',
    } as DocumentAgentTask)
    renderView(completedTask.id)

    await waitForText('The final answer.')

    expect(container.textContent).toContain('Writer')
    expect(container.textContent).toContain('Started by alice')
    expect(await actionByLabel('Copy result')).not.toBeNull()
    expect(container.querySelector('[data-user-id="user-alice"]')?.textContent).toContain('alice')
    expect(container.textContent).not.toContain('Summarize the whole document.')
    expect(container.textContent).not.toContain('Read 3 blocks')
    expect(container.textContent).not.toContain('Read locations')
    expect(container.textContent).not.toContain('Instruction')
  })

  test('uses the localized fallback when the caller is unknown', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-unknown-initiator',
      initiator_username: null,
    })
    renderView('task-unknown-initiator')

    await waitForText('Started by unknown user')
  })

  test('keeps running status, cancel and delete actions', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-running',
      status: 'running',
      result: null,
      can_manage: true,
    })
    renderView('task-running')

    await waitForText('Cancel task')

    expect(container.textContent).toContain('Running')
    expect(await actionByLabel('Delete block')).not.toBeNull()
    expect(container.textContent).not.toContain('The final answer.')
    expect(container.textContent).not.toContain('Follow up')
  })

  test('shows continued badge and dispatches follow-up event for completed tasks', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-followup',
      parent_task_id: 'task-parent',
    })
    const events: CustomEvent[] = []
    const onFollowUp = (event: Event) => {
      events.push(event as CustomEvent)
    }
    window.addEventListener('colsland-agent-task-followup', onFollowUp)
    try {
      renderView('task-followup')
      await waitForText('Continued')

      expect(container.textContent).toContain('Continued')
      const followUpBtn = await actionByLabel('Follow up')
      expect(followUpBtn).toBeDefined()
      act(() => {
        followUpBtn!.click()
      })
      expect(events).toHaveLength(1)
      expect(events[0]?.detail).toEqual({
        blockId: 'result-block',
        taskId: 'task-followup',
        agentId: 'agent-1',
        agentName: 'Writer',
      })
    } finally {
      window.removeEventListener('colsland-agent-task-followup', onFollowUp)
    }
  })

  test('dispatches open-chat event when can_view_chat is true', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-view-chat',
      can_view_chat: true,
      conversation_id: 'conv-123',
    })
    const events: CustomEvent[] = []
    const onOpenChat = (event: Event) => {
      events.push(event as CustomEvent)
    }
    window.addEventListener('colsland-agent-task-open-chat', onOpenChat)
    try {
      renderView('task-view-chat')
      await waitForText('The final answer.')

      const openChatBtn = await actionByLabel('Open chat')
      expect(openChatBtn).toBeDefined()
      act(() => {
        openChatBtn!.click()
      })
      expect(events).toHaveLength(1)
      expect(events[0]?.detail).toEqual({
        blockId: 'result-block',
        taskId: 'task-view-chat',
        agentId: 'agent-1',
        agentName: 'Writer',
        conversationId: 'conv-123',
      })
    } finally {
      window.removeEventListener('colsland-agent-task-open-chat', onOpenChat)
    }
  })

  test('dispatches open-chat event with null conversationId for completed public thread when can_view_chat is false', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-public-thread',
      can_view_chat: false,
      conversation_id: null,
    })
    const events: CustomEvent[] = []
    const onOpenChat = (event: Event) => {
      events.push(event as CustomEvent)
    }
    window.addEventListener('colsland-agent-task-open-chat', onOpenChat)
    try {
      renderView('task-public-thread')
      await waitForText('The final answer.')

      const openChatBtn = await actionByLabel('Open chat')
      expect(openChatBtn).toBeDefined()
      act(() => {
        openChatBtn!.click()
      })
      expect(events).toHaveLength(1)
      expect(events[0]?.detail).toEqual({
        blockId: 'result-block',
        taskId: 'task-public-thread',
        agentId: 'agent-1',
        agentName: 'Writer',
        conversationId: null,
      })
    } finally {
      window.removeEventListener('colsland-agent-task-open-chat', onOpenChat)
    }
  })

  test('keeps result text alongside generated artifacts', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-artifact-with-text',
      result: {
        text: 'See the attached report.',
        format: 'markdown',
        artifacts: [
          { asset_id: 'asset-with-text', name: 'report.csv', content_type: 'text/csv', size: 12 },
        ],
      },
    })
    renderView('task-artifact-with-text')

    await waitForText('See the attached report.')
    expect(container.querySelector('[data-agent-task-artifacts]')).not.toBeNull()
    expect(container.querySelector('[aria-label="Preview report.csv"]')).not.toBeNull()
    expect(await actionByLabel('Copy result')).not.toBeNull()
  })

  test('renders math in a completed document agent result without changing code', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-math-result',
      result: {
        text: '精度约为 $1\\times10^{-6}$ rad，能量 $1.5\\times10^{4}$ 倍。 `代码 $x$`',
        format: 'markdown',
      },
    })
    renderView('task-math-result')

    await waitFor(() => container.querySelectorAll('.katex').length === 2)
    expect(container.querySelector('code')?.textContent).toBe('代码 $x$')
    expect(container.querySelector('.colsland-agent-task-result')?.textContent).toContain('精度约为')
  })

  test('copies selected result formulas as LaTeX Markdown', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-math-copy',
      result: {
        text: '精度约为 $1\\times10^{-6}$ rad。\n\n$$\nE=mc^2\n$$',
        format: 'markdown',
      },
    })
    renderView('task-math-copy')

    await waitFor(() => container.querySelectorAll('.katex').length === 2)
    const result = container.querySelector<HTMLElement>('.colsland-agent-task-result')!
    const range = document.createRange()
    range.selectNodeContents(result)
    const selection = window.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)
    const copied: Record<string, string> = {}
    const copyEvent = new window.Event('copy', { bubbles: true, cancelable: true })
    Object.defineProperty(copyEvent, 'clipboardData', {
      value: {
        setData: (type: string, value: string) => { copied[type] = value },
      },
    })
    await act(async () => { result.dispatchEvent(copyEvent) })
    selection.removeAllRanges()

    expect(copyEvent.defaultPrevented).toBe(true)
    expect(copied['text/plain']).toContain('$1\\times10^{-6}$')
    expect(copied['text/plain']).toContain('$$E=mc^2$$')
  })

  test('keeps literal citation examples in completed markdown results', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-citation-example',
      result: {
        text: 'Use `[[cite:example]]` literally.',
        format: 'markdown',
      },
    })
    renderView('task-citation-example')

    const code = await waitForElement<HTMLElement>('.colsland-agent-task-result code')
    expect(code.textContent).toBe('[[cite:example]]')
    expect(container.textContent).toContain('[[cite:example]]')
  })

  test('renders completed result tables with the same Markdown controls as chat', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-table-result',
      result: {
        text: '| 对象 | 特征尺度 |\n| --- | --- |\n| 癌细胞 | $10^9$ |',
        format: 'markdown',
      },
    })
    renderView('task-table-result')
    const table = await waitForElement<HTMLTableElement>('.colsland-agent-task-result table')
    expect(table.querySelector('th')?.textContent).toBe('对象')
    expect(table.querySelector('.katex')).not.toBeNull()
    expect(container.querySelector('[data-streamdown="table-wrapper"]')).not.toBeNull()
  })

  test('renders an artifact-only result with inline image, video and file link', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-artifact-only',
      result: {
        text: '',
        format: 'markdown',
        artifacts: [
          { asset_id: 'asset-image', name: 'chart.png', content_type: 'image/png', size: 2048 },
          { asset_id: 'asset-video', name: 'demo.mp4', content_type: 'video/mp4', size: 4096 },
          { asset_id: 'asset-file', name: 'report.pdf', content_type: 'application/pdf', size: 1536 },
        ],
      },
    })
    renderView('task-artifact-only')

    await waitFor(() => Boolean(container.querySelector('[data-agent-task-artifacts]')))
    expect(container.textContent).toContain('Artifacts')
    expect(container.textContent).toContain('report.pdf')
    expect(container.textContent).toContain('1.5 KB')
    expect(container.querySelector('[aria-label="Copy result"]')).toBeNull()

    const image = await waitForElement<HTMLImageElement>('.colsland-agent-task-artifact img')
    expect(image.getAttribute('alt')).toBe('chart.png')
    await waitFor(() => Boolean(image.src.includes('/signed/asset-image')))

    const video = await waitForElement<HTMLVideoElement>('.colsland-agent-task-artifact video')
    expect(video.getAttribute('aria-label')).toBe('demo.mp4')
    await waitFor(() => Boolean(video.src.includes('/signed/asset-video')))
    expect(container.querySelector('[aria-label="Play"]')).not.toBeNull()

    expect(container.querySelector('[aria-label="Preview report.pdf"]')).not.toBeNull()
    expect(container.querySelector('[aria-label="Download report.pdf"]')).not.toBeNull()
  })

  test('opens a generated file through the project asset preview channel', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-artifact-file',
      result: {
        text: '',
        artifacts: [
          { asset_id: 'asset-file', name: 'report.pdf', content_type: 'application/pdf', size: 1536 },
        ],
      },
    })
    const requests: MediaOpenRequest[] = []
    setMediaOpenListener(request => requests.push(request))
    renderView('task-artifact-file')

    await waitFor(() => Boolean(container.querySelector('[aria-label="Preview report.pdf"]')))
    const open = container.querySelector<HTMLButtonElement>('[aria-label="Preview report.pdf"]')
    act(() => {
      open!.click()
    })

    expect(requests).toEqual([
      {
        url: '',
        name: 'report.pdf',
        mime: 'application/pdf',
        assetId: 'asset-file',
      },
    ])
  })

  test('shows a loading state until protected media is authorized', async () => {
    let resolveSigned!: (value: { url: string; expires_at: number }) => void
    getAssetMediaUrl = () => {
      const deferred = Promise.withResolvers<{ url: string; expires_at: number }>()
      resolveSigned = deferred.resolve
      return deferred.promise
    }
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-artifact-loading',
      result: {
        text: '',
        artifacts: [
          { asset_id: 'asset-loading', name: 'slow.png', content_type: 'image/png', size: 10 },
        ],
      },
    })
    renderView('task-artifact-loading')

    await waitFor(() => Boolean(container.querySelector('[role="status"]')))
    expect(container.querySelector('[role="status"]')?.getAttribute('aria-busy')).toBe('true')
    await waitFor(() => Boolean(resolveSigned))

    act(() => {
      resolveSigned({
        url: '/signed/asset-loading',
        expires_at: Math.floor(Date.now() / 1000) + 3600,
      })
    })
    await waitFor(() => Boolean(
      container.querySelector<HTMLImageElement>('.colsland-agent-task-artifact img')
        ?.src.includes('/signed/asset-loading'),
    ))
  })

  test('reports unavailable protected media without breaking the result block', async () => {
    getAssetMediaUrl = async () => {
      throw new Error('asset_deleted')
    }
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-artifact-missing',
      result: {
        text: '',
        artifacts: [
          { asset_id: 'asset-missing', name: 'gone.png', content_type: 'image/png', size: 10 },
        ],
      },
    })
    renderView('task-artifact-missing')

    await waitForText('Media unavailable')
    expect(container.querySelector('[role="alert"]')).not.toBeNull()
    expect(container.querySelector('[data-agent-task-id="task-artifact-missing"]')).not.toBeNull()
  })

  test('refreshes the project tree once when a completed task gains artifacts', async () => {
    setAgentTaskContext({ projectId: 'project-1', documentId: 'document-1', canEdit: false })
    const onUploaded = mock(() => undefined)
    setMediaUploadListener(onUploaded)
    getTask.mockResolvedValueOnce({
      ...completedTask,
      id: 'task-artifact-refresh',
      status: 'running',
      result: null,
    })
    getTask.mockImplementation(async () => ({
      ...completedTask,
      id: 'task-artifact-refresh',
      result: {
        text: '',
        artifacts: [
          { asset_id: 'asset-refresh', name: 'new.png', content_type: 'image/png', size: 10 },
        ],
      },
    }))
    renderView('task-artifact-refresh')

    await waitForText('Running')
    expect(onUploaded).toHaveBeenCalledTimes(0)

    refreshAgentTask('project-1', 'document-1', 'task-artifact-refresh')
    await waitFor(() => onUploaded.mock.calls.length === 1)
    expect(container.querySelector('[data-agent-task-artifacts]')).not.toBeNull()

    // A repeated snapshot with the same artifact set must not refresh again.
    refreshAgentTask('project-1', 'document-1', 'task-artifact-refresh')
    await waitFor(() => getTask.mock.calls.length >= 3)
    const { promise, resolve } = Promise.withResolvers<void>()
    setTimeout(() => resolve(), 20)
    await act(async () => {
      await promise
    })
    expect(onUploaded).toHaveBeenCalledTimes(1)
  })

  test('renders pending and failed videos for a pending-only completed result', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-pending-videos',
      result: {
        text: '',
        format: 'markdown',
        artifacts: [],
        pending_videos: [
          { id: 'video-pending', status: 'pending', error: null },
          { id: 'video-failed', status: 'failed', error: 'Generation timed out.' },
        ],
      },
    })
    renderView('task-pending-videos')

    await waitForElement('[data-agent-task-pending-videos]')
    await waitForText('Generating video…')

    const items = container.querySelectorAll('[data-agent-task-pending-video-status]')
    expect(items).toHaveLength(2)
    expect(items[0]?.getAttribute('data-agent-task-pending-video-status')).toBe('pending')
    expect(items[1]?.getAttribute('data-agent-task-pending-video-status')).toBe('failed')
    expect(container.textContent).toContain('Videos')
    expect(container.textContent).toContain('Video generation failed.')
    expect(container.textContent).toContain('Generation timed out.')
    // A pending-only result has no text to copy or insert.
    expect(container.querySelector('[aria-label="Copy result"]')).toBeNull()
    expect(container.querySelector('[aria-label="Insert into document"]')).toBeNull()
  })

  test('keeps polling across completion while a video is pending and refreshes the tree once it arrives', async () => {
    jest.useFakeTimers()
    try {
      const onUploaded = mock(() => undefined)
      setMediaUploadListener(onUploaded)
      getTask.mockImplementationOnce(async () => ({
        ...completedTask,
        id: 'task-video-transition',
        status: 'running' as const,
        result: null,
      }))
      getTask.mockImplementationOnce(async () => ({
        ...completedTask,
        id: 'task-video-transition',
        result: {
          text: '',
          format: 'markdown',
          artifacts: [],
          pending_videos: [
            { id: 'video-1', status: 'pending' as const, error: null },
            { id: 'video-2', status: 'failed' as const, error: 'Generation timed out.' },
          ],
        },
      }))
      getTask.mockResolvedValue({
        ...completedTask,
        id: 'task-video-transition',
        result: {
          text: '',
          artifacts: [
            { asset_id: 'asset-promoted', name: 'promoted.mp4', content_type: 'video/mp4', size: 2048 },
          ],
          pending_videos: [],
        },
      })

      const settle = async () => {
        await act(async () => {
          for (let attempt = 0; attempt < 8; attempt += 1) await Promise.resolve()
        })
      }

      renderView('task-video-transition')
      await settle()
      expect(container.textContent).toContain('Running')
      expect(getTask).toHaveBeenCalledTimes(1)

      // The run finishes with an unfinished provider video: polling must not
      // stop just because the task status is now terminal.
      await act(async () => {
        jest.advanceTimersByTime(2500)
        for (let attempt = 0; attempt < 8; attempt += 1) await Promise.resolve()
      })
      expect(getTask).toHaveBeenCalledTimes(2)
      expect(container.textContent).toContain('Generating video…')
      expect(container.querySelector('[data-agent-task-pending-videos]')).not.toBeNull()
      expect(onUploaded).toHaveBeenCalledTimes(0)

      // The provider finishes; the server promotes the video and the project
      // tree is refreshed exactly once as the artifact appears.
      await act(async () => {
        jest.advanceTimersByTime(2500)
        for (let attempt = 0; attempt < 8; attempt += 1) await Promise.resolve()
      })
      expect(getTask).toHaveBeenCalledTimes(3)
      expect(container.textContent).not.toContain('Generating video…')
      expect(container.querySelector('[data-agent-task-pending-videos]')).toBeNull()
      expect(container.querySelector('[data-agent-task-artifacts]')).not.toBeNull()
      expect(onUploaded).toHaveBeenCalledTimes(1)

      // Once no pending entry remains, the poll loop stops.
      await act(async () => {
        jest.advanceTimersByTime(5000)
        for (let attempt = 0; attempt < 8; attempt += 1) await Promise.resolve()
      })
      expect(getTask).toHaveBeenCalledTimes(3)
    } finally {
      jest.useRealTimers()
    }
  })
})


async function actionByLabel(label: string) {
  const trigger = container.querySelector<HTMLButtonElement>('[aria-label="Result actions"]')!
  if (trigger.getAttribute('aria-expanded') !== 'true') await act(async () => trigger.click())
  return [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    .find(item => item.textContent === label) ?? null
}

async function clickAction(label: string) {
  const item = await actionByLabel(label)
  act(() => item!.click())
}

describe('agent task actions and block spec', () => {

  async function settle() {
    await act(async () => {
      for (let attempt = 0; attempt < 6; attempt += 1) await Promise.resolve()
    })
  }

  test('localizes every task status', () => {
    expect(agentTaskStatusLabel('queued')).toBe('Queued')
    expect(agentTaskStatusLabel('running')).toBe('Running')
    expect(agentTaskStatusLabel('waiting_input')).toBe('Waiting for input')
    expect(agentTaskStatusLabel('waiting_approval')).toBe('Waiting for approval')
    expect(agentTaskStatusLabel('cancelling')).toBe('Cancelling')
    expect(agentTaskStatusLabel('completed')).toBe('Completed')
    expect(agentTaskStatusLabel('cancelled')).toBe('Cancelled')
    expect(agentTaskStatusLabel('interrupted')).toBe('Interrupted')
    expect(agentTaskStatusLabel('failed')).toBe('Failed')
  })

  test('copies the result text and reports success', async () => {
    getTask.mockResolvedValue(completedTask)
    const writeText = mock(async () => undefined)
    Object.defineProperty(window.navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
    renderView(completedTask.id)
    await waitForText('The final answer.')

    await clickAction('Copy result')
    expect(writeText).toHaveBeenCalledWith('The final answer.')
    await act(async () => {
      await Promise.resolve()
      await Promise.resolve()
    })
    expect(await actionByLabel('Copied')).not.toBeNull()
  })

  test('shows the full long reply inline and copies it', async () => {
    const text = 'Reply paragraph.\n'.repeat(20)
    getTask.mockResolvedValue({ ...completedTask, result: { text, format: 'text' } })
    const writeText = mock(async () => undefined)
    Object.defineProperty(window.navigator, 'clipboard', {
      value: { writeText }, configurable: true,
    })
    renderView(completedTask.id)
    const result = await waitForElement('.colsland-agent-task-result')
    expect(result.textContent).toBe(text)
    expect(result.closest('[inert]')).toBeNull()
    await clickAction('Copy result')
    expect(writeText).toHaveBeenCalledWith(text)
  })

  test('right-click offers selected text before the full reply', async () => {
    getTask.mockResolvedValue(completedTask)
    const writeText = mock(async (_text: string) => undefined)
    Object.defineProperty(window.navigator, 'clipboard', { value: { writeText }, configurable: true })
    renderView(completedTask.id)
    await waitForText('The final answer.')
    const result = container.querySelector('.colsland-agent-task-result')!
    const first = document.createElement('p')
    const second = document.createElement('p')
    first.textContent = 'The first'
    second.textContent = 'second answer.'
    result.replaceChildren(first, second)
    const range = document.createRange()
    range.setStart(first.firstChild!, 4)
    range.setEnd(second.firstChild!, 6)
    const selection = document.getSelection()!
    selection.removeAllRanges()
    selection.addRange(range)
    try {
      await act(async () => {
        result.dispatchEvent(new window.MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2 }))
      })
      const items = document.querySelectorAll<HTMLElement>('[role="menuitem"]')
      expect(items[0]?.textContent).toBe('Copy selected text')
      expect(items[1]?.textContent).toBe('Copy result')
      await act(async () => items[0]!.click())
      expect(writeText.mock.calls[0]?.[0]).toMatch(/^first\n+second$/)
    } finally {
      selection.removeAllRanges()
    }
  })

  test('survives a rejected clipboard write', async () => {
    getTask.mockResolvedValue(completedTask)
    const writeText = mock(async () => {
      throw new Error('denied')
    })
    Object.defineProperty(window.navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
    renderView(completedTask.id)
    await waitForText('The final answer.')
    await clickAction('Copy result')
    expect(writeText).toHaveBeenCalledTimes(1)
  })

  test('inserts the result as parsed blocks after the result block', async () => {
    getTask.mockResolvedValue(completedTask)
    const blocks = [{ type: 'paragraph', content: 'The final answer.' }]
    const insertBlocks = mock(() => undefined)
    const tryParse = mock(() => blocks)
    fakeEditor.insertBlocks = insertBlocks
    fakeEditor.tryParseMarkdownToBlocks = tryParse
    try {
      renderView(completedTask.id)
      await waitForText('The final answer.')
      await clickAction('Insert into document')
      expect(tryParse).toHaveBeenCalledWith('The final answer.')
      expect(insertBlocks).toHaveBeenCalledWith(blocks, 'result-block', 'after')
    } finally {
      fakeEditor.insertBlocks = () => undefined
      fakeEditor.tryParseMarkdownToBlocks = () => []
    }
  })

  test('reports a failed markdown insertion as a toast', async () => {
    getTask.mockResolvedValue(completedTask)
    fakeEditor.tryParseMarkdownToBlocks = () => []
    const toasts: CustomEvent[] = []
    const onToast = (event: Event) => toasts.push(event as CustomEvent)
    window.addEventListener('colsland-agent-task-toast', onToast)
    try {
      renderView(completedTask.id)
      await waitForText('The final answer.')
      await clickAction('Insert into document')
      expect(toasts).toHaveLength(1)
      expect(toasts[0]?.detail).toEqual({ message: 'Could not insert the result.' })
    } finally {
      window.removeEventListener('colsland-agent-task-toast', onToast)
      fakeEditor.tryParseMarkdownToBlocks = () => []
    }
  })

  test('inserts generated artifacts alongside markdown text into the document', async () => {
    const taskWithArtifacts: DocumentAgentTask = {
      ...completedTask,
      id: 'task-insert-artifacts',
      result: {
        text: 'Generated assets:',
        format: 'markdown',
        artifacts: [
          { asset_id: 'asset-img', name: 'cat.png', content_type: 'image/png', size: 120 },
          { asset_id: 'asset-vid', name: 'clip.mp4', content_type: 'video/mp4', size: 240 },
          { asset_id: 'asset-aud', name: 'voice.mp3', content_type: 'audio/mpeg', size: 360 },
          { asset_id: 'asset-pdf', name: 'report.pdf', content_type: 'application/pdf', size: 480 },
        ],
      },
    }
    getTask.mockResolvedValue(taskWithArtifacts)
    const textBlock = { type: 'paragraph', content: 'Generated assets:' }
    const insertBlocks = mock(() => undefined)
    const tryParse = mock(() => [textBlock])
    fakeEditor.insertBlocks = insertBlocks
    fakeEditor.tryParseMarkdownToBlocks = tryParse
    try {
      renderView(taskWithArtifacts.id)
      await waitForText('Generated assets:')
      await clickAction('Insert into document')
      expect(tryParse).toHaveBeenCalledWith('Generated assets:')
      expect(insertBlocks).toHaveBeenCalledWith(
        [
          textBlock,
          { type: 'image', props: { url: '', name: 'cat.png', assetId: 'asset-img' } },
          { type: 'video', props: { url: '', name: 'clip.mp4', assetId: 'asset-vid' } },
          { type: 'audio', props: { url: '', name: 'voice.mp3', assetId: 'asset-aud' } },
          { type: 'file', props: { url: '', name: 'report.pdf', assetId: 'asset-pdf' } },
        ],
        'result-block',
        'after',
      )
    } finally {
      fakeEditor.insertBlocks = () => undefined
      fakeEditor.tryParseMarkdownToBlocks = () => []
    }
  })

  test('allows inserting an artifact-only result without text copy action', async () => {
    const artifactOnlyTask: DocumentAgentTask = {
      ...completedTask,
      id: 'task-insert-artifact-only',
      result: {
        text: '',
        format: 'markdown',
        artifacts: [
          { asset_id: 'asset-only', name: 'poster.png', content_type: 'image/png', size: 120 },
        ],
      },
    }
    getTask.mockResolvedValue(artifactOnlyTask)
    const insertBlocks = mock(() => undefined)
    fakeEditor.insertBlocks = insertBlocks
    try {
      renderView(artifactOnlyTask.id)
      await waitForText('Completed')
      await clickAction('Insert into document')
      expect(insertBlocks).toHaveBeenCalledWith(
        [{ type: 'image', props: { url: '', name: 'poster.png', assetId: 'asset-only' } }],
        'result-block',
        'after',
      )
    } finally {
      fakeEditor.insertBlocks = () => undefined
    }
  })

  test('cancels a running task after an explicit confirmation', async () => {
    getTask.mockResolvedValue({ ...completedTask, id: 'task-cancel', status: 'running', result: null, can_manage: true })
    const original = Object.getOwnPropertyDescriptor(colslandApi, 'cancelDocumentAgentTask')
    const cancel = mock(async () => undefined)
    colslandApi.cancelDocumentAgentTask = cancel as typeof colslandApi.cancelDocumentAgentTask
    try {
      renderView('task-cancel')
      await waitForText('Cancel task')
      const cancelButton = () =>
        container.querySelector('.colsland-agent-task-action.is-manage') as HTMLButtonElement
      act(() => cancelButton().click())
      expect(container.textContent).toContain('Cancel this running task?')
      act(() => cancelButton().click())
      await settle()
      expect(cancel).toHaveBeenCalledWith('project-1', 'document-1', 'task-cancel')
    } finally {
      if (original) Object.defineProperty(colslandApi, 'cancelDocumentAgentTask', original)
    }
  })

  test('reports a failed cancellation as a toast', async () => {
    getTask.mockResolvedValue({ ...completedTask, id: 'task-cancel-fail', status: 'running', result: null, can_manage: true })
    const original = Object.getOwnPropertyDescriptor(colslandApi, 'cancelDocumentAgentTask')
    colslandApi.cancelDocumentAgentTask = mock(async () => {
      throw new Error('not allowed')
    }) as typeof colslandApi.cancelDocumentAgentTask
    const toasts: CustomEvent[] = []
    const onToast = (event: Event) => toasts.push(event as CustomEvent)
    window.addEventListener('colsland-agent-task-toast', onToast)
    try {
      renderView('task-cancel-fail')
      await waitForText('Cancel task')
      const cancelButton = () =>
        container.querySelector('.colsland-agent-task-action.is-manage') as HTMLButtonElement
      act(() => cancelButton().click())
      act(() => cancelButton().click())
      await settle()
      expect(toasts).toHaveLength(1)
      expect(toasts[0]?.detail).toEqual({ message: 'Could not cancel the task.' })
    } finally {
      window.removeEventListener('colsland-agent-task-toast', onToast)
      if (original) Object.defineProperty(colslandApi, 'cancelDocumentAgentTask', original)
    }
  })

  test('deletes a completed block only after confirmation', async () => {
    getTask.mockResolvedValue(completedTask)
    const removeBlocks = mock(() => undefined)
    fakeEditor.removeBlocks = removeBlocks
    try {
      renderView(completedTask.id)
      await waitForText('The final answer.')
      await clickAction('Delete block')
      expect(removeBlocks).not.toHaveBeenCalled()
      await clickAction('Delete this agent result block?')
      expect(removeBlocks).toHaveBeenCalledWith([{ id: 'result-block' }])
    } finally {
      fakeEditor.removeBlocks = () => undefined
    }
  })

  test('blocks deleting a running task the caller cannot manage', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-delete-blocked',
      status: 'running',
      result: null,
      can_manage: false,
    })
    const removeBlocks = mock(() => undefined)
    fakeEditor.removeBlocks = removeBlocks
    const toasts: CustomEvent[] = []
    const onToast = (event: Event) => toasts.push(event as CustomEvent)
    window.addEventListener('colsland-agent-task-toast', onToast)
    try {
      renderView('task-delete-blocked')
      await waitForText('Running')
      await clickAction('Delete block')
      await clickAction('This task is still running. Cancel it and delete the block?')
      expect(removeBlocks).not.toHaveBeenCalled()
      expect(toasts).toHaveLength(1)
    } finally {
      window.removeEventListener('colsland-agent-task-toast', onToast)
      fakeEditor.removeBlocks = () => undefined
    }
  })

  test('cancels then removes a running block owned by the caller', async () => {
    getTask.mockResolvedValue({ ...completedTask, id: 'task-delete-running', status: 'running', result: null, can_manage: true })
    const original = Object.getOwnPropertyDescriptor(colslandApi, 'cancelDocumentAgentTask')
    const cancel = mock(async () => undefined)
    colslandApi.cancelDocumentAgentTask = cancel as typeof colslandApi.cancelDocumentAgentTask
    const removeBlocks = mock(() => undefined)
    fakeEditor.removeBlocks = removeBlocks
    try {
      renderView('task-delete-running')
      await waitForText('Cancel task')
      await clickAction('Delete block')
      await clickAction('This task is still running. Cancel it and delete the block?')
      await settle()
      expect(removeBlocks).toHaveBeenCalledWith([{ id: 'result-block' }])
      expect(cancel).toHaveBeenCalledWith('project-1', 'document-1', 'task-delete-running')
    } finally {
      fakeEditor.removeBlocks = () => undefined
      if (original) Object.defineProperty(colslandApi, 'cancelDocumentAgentTask', original)
    }
  })

  test('keeps a running block when cancellation during delete fails', async () => {
    getTask.mockResolvedValue({ ...completedTask, id: 'task-delete-cancel-fail', status: 'running', result: null, can_manage: true })
    const original = Object.getOwnPropertyDescriptor(colslandApi, 'cancelDocumentAgentTask')
    colslandApi.cancelDocumentAgentTask = mock(async () => {
      throw new Error('denied')
    }) as typeof colslandApi.cancelDocumentAgentTask
    const removeBlocks = mock(() => undefined)
    fakeEditor.removeBlocks = removeBlocks
    const toasts: CustomEvent[] = []
    const onToast = (event: Event) => toasts.push(event as CustomEvent)
    window.addEventListener('colsland-agent-task-toast', onToast)
    try {
      renderView('task-delete-cancel-fail')
      await waitForText('Cancel task')
      await clickAction('Delete block')
      await clickAction('This task is still running. Cancel it and delete the block?')
      await settle()
      expect(removeBlocks).not.toHaveBeenCalled()
      expect(toasts).toHaveLength(1)
      expect(container.textContent).not.toContain('This task is still running')
    } finally {
      window.removeEventListener('colsland-agent-task-toast', onToast)
      fakeEditor.removeBlocks = () => undefined
      if (original) Object.defineProperty(colslandApi, 'cancelDocumentAgentTask', original)
    }
  })

  test('shows loading without project context and unavailable for a missing task', async () => {
    setAgentTaskContext(null)
    renderView('task-no-context')
    expect(container.textContent).toContain('Loading agent result…')
    act(() => root.unmount())
    container.remove()

    setAgentTaskContext({ projectId: 'project-1', documentId: 'document-1', canEdit: true })
    getTask.mockRejectedValue(new ApiError(404, 'missing'))
    renderView('task-missing')
    await waitForText('This agent result is unavailable.')

    act(() => root.unmount())
    container.remove()
    getTask.mockRejectedValue(new ApiError(403, 'forbidden'))
    renderView('task-forbidden')
    await waitForText('This agent result is unavailable.')
  })

  test('show failed, stopped and error-coded statuses', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-failed',
      status: 'failed',
      result: null,
      error_code: 'provider_error',
    })
    renderView('task-failed')
    await waitForText('Failed')
    expect(container.textContent).toContain('Failed')

    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-interrupted',
      status: 'interrupted',
      result: null,
    })
    act(() => root.unmount())
    container.remove()
    renderView('task-interrupted')
    await waitForText('Interrupted')
  })

  test('serializes the block as an inert marker', () => {
    expect(agentTaskBlockSpec.implementation.parse(document.createElement('div'), null)).toBeUndefined()
    const exported = agentTaskBlockSpec.implementation.toExternalHTML(
      { type: 'agentTask', props: {} },
      null,
    )
    expect(exported.dom.textContent).toBe('Agent task')
  })

  test('ensureAgentTaskLoaded returns cached results and null on failure', async () => {
    getTask.mockResolvedValue(completedTask)
    const first = await ensureAgentTaskLoaded('project-1', 'document-1', 'task-cache')
    expect(first?.id).toBe(completedTask.id)
    getTask.mockRejectedValue(new Error('offline'))
    const second = await ensureAgentTaskLoaded('project-1', 'document-1', 'task-uncached')
    expect(second).toBeNull()
  })

  test('passes Chinese intl messages to markdown results and falls back for unsupported locales', async () => {
    getTask.mockResolvedValue({
      ...completedTask,
      id: 'task-zh-messages',
      result: { text: LOCALE_PROBE_TEXT, format: 'markdown' },
    })
    setAgentTaskContext({
      projectId: 'project-1',
      documentId: 'document-1',
      locale: 'zh',
      canEdit: true,
    })
    renderView('task-zh-messages')
    const zhProbe = await waitForElement<HTMLElement>('[data-agent-task-locale-probe]')
    expect(zhProbe.textContent).toBe('zh:要打开链接吗？')

    act(() => setAgentTaskContext({
      projectId: 'project-1',
      documentId: 'document-1',
      locale: 'fr',
      canEdit: true,
    }))
    await waitFor(
      () => container.querySelector('[data-agent-task-locale-probe]')?.textContent === 'en:Open link?',
    )
    expect(container.querySelector('[data-agent-task-locale-probe]')?.textContent).toBe('en:Open link?')
  })
})
