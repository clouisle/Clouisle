import { afterEach, expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const routerReplace = mock(() => {})
let searchParams = new URLSearchParams()
const currentUser = {
  id: 'user-alice',
  username: 'alice',
  email: 'alice@example.com',
  avatar_url: null,
}

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/lib/navigation', () => ({
  useRouter: () => ({
    push: mock(() => {}),
    replace: routerReplace,
  }),
  useSearchParams: () => searchParams,
}))
mock.module('@/lib/api', () => ({
  authApi: { getCurrentUser: mock(async () => currentUser) },
}))
mock.module('@/components/im/message-center-content', () => ({
  MessageCenterContent: (props: {
    currentUserId: string
    initialConversationId?: string | null
    onInitialConversationHandled?: () => void
  }) => (
    <button
      data-testid="messages-page-content"
      data-user={props.currentUserId}
      data-conversation={props.initialConversationId ?? ''}
      onClick={() => props.onInitialConversationHandled?.()}
    />
  ),
}))

// Dynamic import resolves the modules mocked at the top of this test file.
const { default: MessagesPage } = await import('./page')

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  routerReplace.mockClear()
})

test('renders the message center page and consumes the conversation deep link', async () => {
  searchParams = new URLSearchParams('conversation=conv-2')
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<MessagesPage />)
    await Promise.resolve()
    await Promise.resolve()
  })
  renderers.push(renderer)

  let content = renderer.root.findByProps({ 'data-testid': 'messages-page-content' })
  expect(content.props['data-user']).toBe('user-alice')
  expect(content.props['data-conversation']).toBe('conv-2')

  await act(async () => {
    content.props.onClick()
  })

  expect(routerReplace).toHaveBeenCalledWith('/app/messages', { scroll: false })
  content = renderer.root.findByProps({ 'data-testid': 'messages-page-content' })
  expect(content.props['data-conversation']).toBe('')
})

test('passes a later conversation query change to the mounted content', async () => {
  searchParams = new URLSearchParams()
  let renderer!: ReactTestRenderer
  await act(async () => {
    renderer = create(<MessagesPage />)
    await Promise.resolve()
    await Promise.resolve()
  })
  renderers.push(renderer)

  expect(
    renderer.root.findByProps({ 'data-testid': 'messages-page-content' }).props[
      'data-conversation'
    ]
  ).toBe('')

  searchParams = new URLSearchParams('conversation=conv-9')
  await act(async () => {
    renderer.update(<MessagesPage />)
  })
  expect(
    renderer.root.findByProps({ 'data-testid': 'messages-page-content' }).props[
      'data-conversation'
    ]
  ).toBe('conv-9')
})
