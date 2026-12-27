import { expect, mock, test } from 'bun:test'
import * as React from 'react'
import { act, create, type ReactTestRenderer } from 'react-test-renderer'
import { MessageCenterDialog } from './message-center-dialog'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const routerPush = mock(() => {})

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('@/lib/navigation', () => ({
  useRouter: () => ({ push: routerPush, replace: mock(() => {}) }),
}))
const element = ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
  <div {...props}>{children}</div>
)
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ open, children }: React.PropsWithChildren<{ open: boolean }>) =>
    open ? <div>{children}</div> : null,
  DialogContent: element,
  DialogHeader: element,
  DialogTitle: element,
}))
mock.module('./message-center-content', () => ({
  MessageCenterContent: ({
    onSelectedConversationChange,
    onRequestClose,
  }: {
    onSelectedConversationChange?: (id: string | null) => void
    onRequestClose?: () => void
  }) => {
    React.useEffect(() => {
      onSelectedConversationChange?.('conv-42')
    }, [onSelectedConversationChange])
    return (
      <div data-testid="mock-message-center-content">
        <button
          type="button"
          data-testid="mock-request-close"
          onClick={() => onRequestClose?.()}
        />
      </div>
    )
  },
}))

test('opens fullscreen with active conversation and closes the modal', async () => {
  routerPush.mockClear()
  const onOpenChange = mock(() => {})
  let renderer!: ReactTestRenderer

  await act(async () => {
    renderer = create(
      <MessageCenterDialog
        open={true}
        onOpenChange={onOpenChange}
        currentUserId="user-1"
      />,
    )
  })

  expect(renderer.root.findByProps({ 'data-testid': 'mock-message-center-content' })).toBeTruthy()

  await act(async () => {
    renderer.root.findByProps({ 'data-testid': 'message-center-fullscreen-button' }).props.onClick()
  })

  expect(onOpenChange).toHaveBeenCalledWith(false)
  expect(routerPush).toHaveBeenCalledWith('/app/messages?conversation=conv-42')

  await act(async () => {
    renderer.root.findByProps({ 'data-testid': 'message-center-close-button' }).props.onClick()
  })
  expect(onOpenChange).toHaveBeenCalledTimes(2)

  await act(async () => {
    renderer.root.findByProps({ 'data-testid': 'mock-request-close' }).props.onClick()
  })
  expect(onOpenChange).toHaveBeenCalledTimes(3)
  expect(onOpenChange).toHaveBeenLastCalledWith(false)
})
