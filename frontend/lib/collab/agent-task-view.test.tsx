import { Window } from 'happy-dom'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import * as React from 'react'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

import { colslandApi, type DocumentAgentTask } from '@/lib/api/colsland'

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

const getTask = mock<(projectId: string, documentId: string, taskId: string) => Promise<DocumentAgentTask>>()

let container: HTMLDivElement
let root: Root

beforeAll(async () => {
  // The block module evaluates BlockNote specs and CSS imports, so it must be
  // loaded after the happy-dom globals above exist; a static import would hoist.
  const taskModule = await import('./agent-task')
  AgentTaskView = taskModule.AgentTaskView as unknown as AgentTaskViewComponent
  setAgentTaskContext = taskModule.setAgentTaskContext
  spyOn(colslandApi, 'getDocumentAgentTask').mockImplementation(
    (projectId, documentId, taskId) => getTask(projectId, documentId, taskId),
  )
})

beforeEach(() => {
  getTask.mockReset()
  setAgentTaskContext({ projectId: 'project-1', documentId: 'document-1', canEdit: true })
})

afterEach(() => {
  act(() => root?.unmount())
  container?.remove()
})

afterAll(() => {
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

async function waitForText(text: string): Promise<void> {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (container.textContent?.includes(text)) return
    const { promise, resolve } = Promise.withResolvers<void>()
    setTimeout(resolve, 5)
    await act(async () => {
      await promise
    })
  }
  throw new Error(`Expected "${text}" in ${container.textContent ?? ''}`)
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
})
