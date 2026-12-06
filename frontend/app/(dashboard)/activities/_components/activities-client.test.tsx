import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const replace = mock(() => {})
let searchParamsValue = new URLSearchParams('tab=workflows')
const getStats = mock(async () => ({ total_conversations: 12, active_users: 3 }))
const getWorkflowRunStats = mock(async () => ({ total_runs: 5 }))
const consoleError = mock(() => {})

mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ replace }),
  usePathname: () => '/dashboard/activities',
  useSearchParams: () => searchParamsValue,
}))
mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('lucide-react', () => ({
  Activity: () => null,
  MessageSquare: () => null,
  Users: () => null,
  Workflow: () => null,
}))
mock.module('@/components/dashboard/stat-card', () => ({
  StatCard: ({ title, value }: { title: string, value: number }) => (
    <div data-stat={title}>{value}</div>
  ),
}))
mock.module('@/components/ui/tabs', () => ({
  Tabs: ({ children, onValueChange }: React.PropsWithChildren<{ onValueChange?: (tab: string) => void }>) => (
    <div>
      <button data-tab="conversations" onClick={() => onValueChange?.('conversations')}>conversations</button>
      <button data-tab="workflows" onClick={() => onValueChange?.('workflows')}>workflows</button>
      {children}
    </div>
  ),
  TabsList: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  TabsTrigger: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  TabsContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
}))
mock.module('./conversations-table', () => ({
  ConversationsTable: () => <div data-table="conversations" />,
}))
mock.module('./workflow-runs-table', () => ({
  WorkflowRunsTable: () => <div data-table="workflows" />,
}))
mock.module('@/lib/api/admin/conversations', () => ({ conversationsApi: { getStats } }))
mock.module('@/lib/api', () => ({ workflowsApi: { getWorkflowRunStats } }))

// Dynamic import is required: mock.module must be registered before the client
// module binds its API and UI imports.
const { ActivitiesClient } = await import('./activities-client')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const originalConsoleError = console.error

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  console.error = originalConsoleError
  replace.mockClear()
  getStats.mockClear()
  getWorkflowRunStats.mockClear()
})

async function render() {
  console.error = consoleError
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<ActivitiesClient />)
  })
  renderers.push(renderer)
  return renderer
}

test('loads statistics and derives the initial tab from the URL', async () => {
  searchParamsValue = new URLSearchParams('tab=workflows')
  const renderer = await render()

  expect(getStats).toHaveBeenCalled()
  expect(getWorkflowRunStats).toHaveBeenCalled()
  expect(renderer.root.findByProps({ 'data-stat': 'stats.totalConversations' }).props.children).toBe(12)
  expect(renderer.root.findByProps({ 'data-stat': 'stats.totalWorkflowRuns' }).props.children).toBe(5)
  expect(renderer.root.findByProps({ 'data-stat': 'stats.activeUsers' }).props.children).toBe(3)
})

test('writes the selected tab into the URL and clears it for conversations', async () => {
  searchParamsValue = new URLSearchParams('tab=workflows')
  const renderer = await render()

  act(() => renderer.root.findAllByProps({ 'data-tab': 'conversations' })[0].props.onClick())
  expect(replace).toHaveBeenLastCalledWith('/dashboard/activities', { scroll: false })

  act(() => renderer.root.findAllByProps({ 'data-tab': 'workflows' })[0].props.onClick())
  expect(replace).toHaveBeenLastCalledWith('/dashboard/activities?tab=workflows', { scroll: false })
})

test('falls back to zero statistics when both requests fail', async () => {
  getStats.mockRejectedValueOnce(new Error('conversations offline') as never)
  getWorkflowRunStats.mockRejectedValueOnce(new Error('workflows offline') as never)
  const renderer = await render()

  expect(consoleError).toHaveBeenCalled()
  expect(renderer.root.findByProps({ 'data-stat': 'stats.totalConversations' }).props.children).toBe(0)
  expect(renderer.root.findByProps({ 'data-stat': 'stats.totalWorkflowRuns' }).props.children).toBe(0)
})
