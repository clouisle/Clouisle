import { afterAll, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'
import { MessageCenterLauncher } from './message-center-launcher'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

// react-test-renderer does not install a DOM; the launcher subscribes to a
// window event, so the test supplies the two listener APIs it uses.
const originalWindow = Object.getOwnPropertyDescriptor(globalThis, 'window')
Object.defineProperty(globalThis, 'window', {
  configurable: true,
  value: {
    addEventListener: mock(() => {}),
    removeEventListener: mock(() => {}),
  },
})
afterAll(() => {
  if (originalWindow) Object.defineProperty(globalThis, 'window', originalWindow)
  else Reflect.deleteProperty(globalThis, 'window')
})

const routerPush = mock(() => {})
mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
  useLocale: () => 'zh',
}))
mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ push: routerPush, replace: mock(() => {}) }),
}))
const element = ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
  <div {...props}>{children}</div>
)
mock.module('@/components/ui/dialog', () => ({
  Dialog: element,
  DialogContent: element,
  DialogHeader: element,
  DialogTitle: element,
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TooltipTrigger: ({ render }: { render?: React.ReactNode }) => render ?? null,
  TooltipContent: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
}))
mock.module('@/contexts/team-context', () => ({
  useTeam: () => ({ currentTeam: { id: 'team-1', name: 'Team' } }),
}))
mock.module('@/lib/api', () => ({
  authApi: {
    getCurrentUser: mock(async () => ({ id: 'user-alice', username: 'alice' })),
  },
  imApi: {
    getUnreadCount: mock(async () => ({ total: 7 })),
    listConversations: mock(async () => []),
    getMessages: mock(async () => ({ messages: [], has_more: false })),
    sendMessage: mock(async () => ({})),
    markRead: mock(async () => ({ cleared: 0 })),
    searchMessages: mock(async () => []),
    listContacts: mock(async () => []),
    subscribeEvents: mock(() => () => {}),
    createDirectConversation: mock(async () => null),
  },
}))

test('launcher waits for the user, shows unread count and opens the modal', async () => {
  routerPush.mockClear()
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<MessageCenterLauncher />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const buttons = () =>
    renderer.root.findAll(
      (node) => node.type === 'button' && node.props['aria-label'] === 'title'
    )
  expect(buttons().length).toBe(1)
  expect(JSON.stringify(renderer.toJSON())).toContain('"7"')

  await act(async () => {
    buttons()[0].props.onClick()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  const { imApi } = await import('@/lib/api')
  expect(imApi.listConversations).toHaveBeenCalled()
  expect(renderer.root.findByProps({ 'data-testid': 'message-center-dialog' }).props.open).toBe(true)
  expect(routerPush).not.toHaveBeenCalledWith('/app/messages')
})

test('launcher supports ghost variant for inline toolbars', async () => {
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<MessageCenterLauncher variant="ghost" />)
    await new Promise((resolve) => setTimeout(resolve, 0))
  })

  const button = renderer.root.findByProps({ 'aria-label': 'title' })
  expect(button.props.className).toBe('relative')
})
