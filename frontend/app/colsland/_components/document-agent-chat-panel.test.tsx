import { Window } from 'happy-dom'
import { afterEach, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act } from 'react'
import { createRoot } from 'react-dom/client'

const browser = new Window({ url: 'https://example.test/' })
globalThis.window = browser as unknown as Window & typeof globalThis
globalThis.document = browser.document as unknown as Document
globalThis.navigator = browser.navigator as unknown as Navigator
globalThis.HTMLElement = browser.HTMLElement as unknown as typeof HTMLElement
globalThis.Element = browser.Element as unknown as typeof Element
globalThis.Node = browser.Node as unknown as typeof Node
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let notifyResize: (() => void) | undefined
globalThis.ResizeObserver = class {
  constructor(callback: ResizeObserverCallback) {
    notifyResize = () => callback([], this as unknown as ResizeObserver)
  }
  observe() {}
  disconnect() { notifyResize = undefined }
} as unknown as typeof ResizeObserver

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('@/lib/link', () => ({ default: ({ children }: { children: React.ReactNode }) => children }))
mock.module('@/components/chat/conversation-message-list', () => ({ ConversationMessageList: ({ messages }: { messages: Array<{ parts: Array<{ text?: string }> }> }) => <div>{messages.map(message => message.parts.map(part => part.text))}</div> }))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => children,
  TooltipTrigger: ({ render }: { render: React.ReactNode }) => render,
  TooltipContent: () => null,
}))
mock.module('@/lib/collab/agent-task', () => ({
  isActiveAgentTask: () => false,
  subscribeAgentTask: () => () => {},
}))
mock.module('@/lib/api/agents', () => ({
  agentsApi: {},
  publicAgentsApi: { getPublicAgent: async () => null },
}))
mock.module('@/lib/api/colsland', () => ({
  colslandApi: { listDocumentAgentTasks: async () => [{ id: 't', instruction: 'Question', result: { text: 'Answer' } }] },
}))
mock.module('@/lib/utils/message-converter', () => ({ convertBackendMessages: () => [] }))

// Load after installing DOM globals and module mocks.
const { DocumentAgentChatPanel } = await import('./document-agent-chat-panel')

afterEach(() => {
  browser.localStorage.clear()
  document.body.replaceChildren()
})

test('keeps document space when the workspace resizes and restores preferred panel width', async () => {
  browser.localStorage.setItem('colsland-agent-chat-panel-width', '680')
  const container = document.createElement('div')
  let width = 1400
  Object.defineProperty(container, 'clientWidth', { get: () => width })
  document.body.appendChild(container)
  const root = createRoot(container)
  const onClose = mock(() => {})
  const onLocateBlock = mock(() => {})
  await act(async () => {
    root.render(<DocumentAgentChatPanel projectId="p" documentId="d" target={{ taskId: 't', blockId: 'b', agentId: 'a', agentName: 'Agent', conversationId: null }} onClose={onClose} onLocateBlock={onLocateBlock} />)
  })
  const panel = container.querySelector('aside')!
  expect(panel.textContent).toContain('Question')
  expect(panel.textContent).toContain('Answer')
  expect(panel.querySelector('textarea, input, form')).toBeNull()
  expect(panel.textContent).not.toContain('Agent')
  expect(panel.textContent).not.toContain('agentChatPanelTitle')
  const locate = panel.querySelector<HTMLButtonElement>('[aria-label="agentChatPanelLocate"]')!
  const close = panel.querySelector<HTMLButtonElement>('[aria-label="agentChatPanelClose"]')!
  await act(async () => { locate.click(); close.click() })
  expect(onLocateBlock).toHaveBeenCalledWith('b')
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(panel.style.width).toBe('680px')
  expect(panel.className).toContain('sticky')

  await act(async () => { width = 1000; notifyResize?.() })
  expect(panel.style.width).toBe('480px')
  await act(async () => { width = 800; notifyResize?.() })
  expect(panel.style.width).toBe('')
  expect(panel.className).toContain('fixed')
  expect(panel.querySelector('[role="separator"]')).toBeNull()
  await act(async () => { width = 1400; notifyResize?.() })
  expect(panel.style.width).toBe('680px')
  await act(async () => root.unmount())
})
