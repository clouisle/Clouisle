import { Window } from 'happy-dom'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, jest, mock, spyOn, test } from 'bun:test'
import * as React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

import { colslandApi, type DocumentAgentTask } from '@/lib/api/colsland'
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
let setAgentTaskContext: (
  next: { projectId: string; documentId: string; canEdit: boolean } | null,
) => void
let refreshAgentTask: (projectId: string, documentId: string, taskId: string) => void

const getTask = mock<(projectId: string, documentId: string, taskId: string) => Promise<DocumentAgentTask>>()
const originalGetAssetMediaUrl = colslandApi.getAssetMediaUrl
let getAssetMediaUrl: (projectId: string, assetId: string) => Promise<{ url: string; expires_at: number }>

let container: HTMLDivElement
let root: Root

beforeAll(async () => {
  // The block module evaluates BlockNote specs and CSS imports, so it must be
  // loaded after the happy-dom globals above exist; a static import would hoist.
  const taskModule = await import('./agent-task')
  AgentTaskView = taskModule.AgentTaskView as unknown as AgentTaskViewComponent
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
  colslandApi.getAssetMediaUrl = originalGetAssetMediaUrl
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
    setTimeout(resolve, 5)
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
    expect(container.querySelector('[aria-label="Copy result"]')).not.toBeNull()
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
    expect(container.querySelector('[aria-label="Delete block"]')).not.toBeNull()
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
      const followUpBtn = container.querySelector<HTMLButtonElement>('[aria-label="Follow up"]')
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

      const openChatBtn = container.querySelector<HTMLButtonElement>('[aria-label="Open chat"]')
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

      const openChatBtn = container.querySelector<HTMLButtonElement>('[aria-label="Open chat"]')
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
    expect(container.querySelector('[aria-label="Copy result"]')).not.toBeNull()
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
    setTimeout(resolve, 20)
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
