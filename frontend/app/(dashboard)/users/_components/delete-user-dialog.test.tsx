import { beforeEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const deleteUser = mock(async (id: string) => ({ id, username: 'ada' }))
const success = mock()
const onOpenChange = mock()
const onSuccess = mock()

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))
mock.module('sonner', () => ({ toast: { success } }))
mock.module('@/lib/api/admin/users', () => ({ usersApi: { deleteUser } }))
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
const { DeleteUserDialog } = await import('./delete-user-dialog')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

beforeEach(() => {
  deleteUser.mockClear()
  success.mockClear()
  onOpenChange.mockClear()
  onSuccess.mockClear()
})

function render(user: unknown) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <DeleteUserDialog
        open
        onOpenChange={onOpenChange}
        user={user as never}
        onSuccess={onSuccess}
      />
    )
  })
  return renderer
}

test('deletes the selected user and reports the deleted account', async () => {
  const renderer = render({ id: 'user-1', username: 'ada' })

  await act(async () => {
    renderer.root.findAllByType('button')[1].props.onClick()
  })

  expect(deleteUser).toHaveBeenCalledWith('user-1')
  expect(success).toHaveBeenCalledWith('userDeleted')
  expect(onSuccess).toHaveBeenCalledWith({ id: 'user-1', username: 'ada' })
  expect(onOpenChange).toHaveBeenCalledWith(false)
  expect(renderer.root.findAllByType('button')[1].props.disabled).toBe(false)
})

test('cancels without deleting and ignores confirmation without a user', async () => {
  const renderer = render({ id: 'user-1', username: 'ada' })
  act(() => renderer.root.findAllByType('button')[0].props.onClick())
  expect(onOpenChange).toHaveBeenCalledWith(false)
  expect(deleteUser).not.toHaveBeenCalled()

  const empty = render(null)
  await act(async () => {
    empty.root.findAllByType('button')[1].props.onClick()
  })
  expect(deleteUser).not.toHaveBeenCalled()
})

test('restores the actions when deletion fails', async () => {
  deleteUser.mockRejectedValueOnce(new Error('forbidden') as never)
  const renderer = render({ id: 'user-1', username: 'ada' })

  await act(async () => {
    await renderer.root.findAllByType('button')[1].props.onClick()
  })

  expect(success).not.toHaveBeenCalled()
  expect(onOpenChange).not.toHaveBeenCalled()
  expect(renderer.root.findAllByType('button')[1].props.disabled).toBe(false)
})
