import { beforeEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const deleteAPIKey = mock(() => Promise.resolve())
const success = mock()
const onOpenChange = mock()
const onSuccess = mock()

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('sonner', () => ({ toast: { success } }))
mock.module('@/lib/api', () => ({ apiKeysApi: { deleteAPIKey } }))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  DialogDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>,
  DialogFooter: ({ children }: React.PropsWithChildren) => <footer>{children}</footer>,
  DialogHeader: ({ children }: React.PropsWithChildren) => <header>{children}</header>,
  DialogTitle: ({ children }: React.PropsWithChildren) => <h1>{children}</h1>,
}))

// Dynamic import is required: mock.module must be registered before the dialog
// module binds its API and UI imports.
const { DeleteAPIKeyDialog } = await import('./delete-api-key-dialog')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

beforeEach(() => {
  deleteAPIKey.mockClear()
  success.mockClear()
  onOpenChange.mockClear()
  onSuccess.mockClear()
})

function render(apiKey: unknown) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <DeleteAPIKeyDialog
        open
        onOpenChange={onOpenChange}
        apiKey={apiKey as never}
        onSuccess={onSuccess}
      />
    )
  })
  return renderer
}

test('cancels without deleting and disables actions while the request is pending', async () => {
  const { promise: pending, resolve: resolveDelete } = Promise.withResolvers<void>()
  deleteAPIKey.mockReturnValueOnce(pending as never)
  const renderer = render({ id: 'key-1', name: 'Key' })

  const [cancel, confirm] = renderer.root.findAllByType('button')
  act(() => cancel.props.onClick())
  expect(onOpenChange).toHaveBeenCalledWith(false)
  expect(deleteAPIKey).not.toHaveBeenCalled()

  let confirmation!: Promise<void>
  act(() => { confirmation = confirm.props.onClick() as Promise<void> })
  expect(deleteAPIKey).toHaveBeenCalledWith('key-1')
  const buttons = renderer.root.findAllByType('button')
  expect(buttons[0].props.disabled).toBe(true)
  expect(buttons[1].props.disabled).toBe(true)
  expect(JSON.stringify(renderer.toJSON())).toContain('loading')

  resolveDelete()
  await act(async () => { await confirmation })
  expect(success).toHaveBeenCalledWith('keyDeleted')
  expect(renderer.root.findAllByType('button')[0].props.disabled).toBe(false)
})

test('restores the actions when deletion fails', async () => {
  deleteAPIKey.mockRejectedValueOnce(new Error('forbidden') as never)
  const renderer = render({ id: 'key-1', name: 'Key' })

  await act(async () => {
    await renderer.root.findAllByType('button')[1].props.onClick()
  })

  expect(success).not.toHaveBeenCalled()
  expect(onOpenChange).not.toHaveBeenCalled()
  expect(renderer.root.findAllByType('button')[1].props.disabled).toBe(false)
})
