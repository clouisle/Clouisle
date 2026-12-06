import { afterEach, describe, expect, mock, test } from 'bun:test'
import { Window } from 'happy-dom'
import React, { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'

const browser = new Window({ url: 'https://example.test/' })
Object.assign(globalThis, {
  window: browser,
  document: browser.document,
  navigator: browser.navigator,
  HTMLElement: browser.HTMLElement,
  Element: browser.Element,
  Node: browser.Node,
  Event: browser.Event,
  KeyboardEvent: browser.KeyboardEvent,
})
;(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true

mock.module('@/lib/i18n', () => ({
  useTranslations: () => (key: string) => key,
}))

type ChildrenProps = { children?: React.ReactNode }

mock.module('@/components/ui/alert-dialog', () => ({
  AlertDialog: ({
    open,
    onOpenChange,
    children,
  }: ChildrenProps & {
    open: boolean
    onOpenChange: (open: boolean) => void
  }) => (
    <div data-testid="alert-root" data-open={String(open)}>
      <button data-testid="dismiss" onClick={() => onOpenChange(false)}>
        dismiss
      </button>
      {open ? children : null}
    </div>
  ),
  AlertDialogContent: ({ children }: ChildrenProps) => (
    <div data-testid="alert-content">{children}</div>
  ),
  AlertDialogHeader: ({ children }: ChildrenProps) => <div>{children}</div>,
  AlertDialogTitle: ({ children }: ChildrenProps) => <h2>{children}</h2>,
  AlertDialogDescription: ({ children }: ChildrenProps) => (
    <p data-testid="alert-description">{children}</p>
  ),
  AlertDialogFooter: ({ children }: ChildrenProps) => <div>{children}</div>,
  AlertDialogCancel: ({
    disabled,
    children,
  }: ChildrenProps & { disabled?: boolean }) => (
    <button data-testid="cancel" disabled={disabled}>
      {children}
    </button>
  ),
  AlertDialogAction: ({
    variant,
    disabled,
    onClick,
    children,
  }: ChildrenProps & {
    variant?: string
    disabled?: boolean
    onClick?: React.MouseEventHandler<HTMLButtonElement>
  }) => (
    <button
      data-testid="confirm"
      data-variant={variant}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  ),
}))

// Static import cannot run after mock.module registrations for the UI locale.
const { ConfirmDialog } = await import('./confirm-dialog')

const roots: Root[] = []

afterEach(() => {
  for (const root of roots.splice(0)) act(() => root.unmount())
  document.body.replaceChildren()
})

function render(element: React.ReactElement) {
  const container = document.body.appendChild(document.createElement('div'))
  const root = createRoot(container)
  roots.push(root)
  act(() => root.render(element))
  return { container, root }
}

async function flush() {
  await act(async () => {
    await Bun.sleep(0)
  })
}

const baseProps = {
  title: 'Delete project',
  description: 'This cannot be undone.',
  confirmLabel: 'Delete',
}

describe('ConfirmDialog', () => {
  test('runs the confirmation, then closes and re-enables the actions', async () => {
    const onConfirm = mock(() => Promise.resolve())
    const onOpenChange = mock(() => undefined)
    const { container } = render(
      <ConfirmDialog
        {...baseProps}
        open
        onOpenChange={onOpenChange}
        onConfirm={onConfirm}
      />,
    )

    expect(container.textContent).toContain('Delete project')
    expect(container.textContent).toContain('This cannot be undone.')
    expect(container.querySelector('[data-testid="confirm"]')?.textContent).toBe('Delete')
    expect(container.querySelector('[data-testid="cancel"]')?.textContent).toBe('cancel')

    const confirm = container.querySelector<HTMLButtonElement>('[data-testid="confirm"]')!
    expect(confirm.disabled).toBe(false)
    act(() => confirm.click())

    await flush()
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(onOpenChange).toHaveBeenCalledTimes(1)
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(confirm.disabled).toBe(false)
  })

  test('disables both actions while the confirmation is in flight', async () => {
    const pending = Promise.withResolvers<void>()
    const onConfirm = mock(() => pending.promise)
    const onOpenChange = mock(() => undefined)
    const { container } = render(
      <ConfirmDialog
        {...baseProps}
        open
        onOpenChange={onOpenChange}
        onConfirm={onConfirm}
      />,
    )

    const confirm = container.querySelector<HTMLButtonElement>('[data-testid="confirm"]')!
    const cancel = container.querySelector<HTMLButtonElement>('[data-testid="cancel"]')!
    act(() => confirm.click())

    expect(confirm.disabled).toBe(true)
    expect(cancel.disabled).toBe(true)
    expect(onOpenChange).not.toHaveBeenCalled()

    await act(async () => {
      pending.resolve()
      await Bun.sleep(0)
    })
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(confirm.disabled).toBe(false)
  })

  test('clears a stuck busy state when the dialog closes before confirmation resolves', async () => {
    const pending = Promise.withResolvers<void>()
    const onConfirm = mock(() => pending.promise)
    const onOpenChange = mock(() => undefined)
    const { container, root } = render(
      <ConfirmDialog
        {...baseProps}
        open
        onOpenChange={onOpenChange}
        onConfirm={onConfirm}
      />,
    )

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="confirm"]')!.click(),
    )
    expect(container.querySelector<HTMLButtonElement>('[data-testid="confirm"]')!.disabled).toBe(true)

    act(() =>
      root.render(
        <ConfirmDialog
          {...baseProps}
          open={false}
          onOpenChange={onOpenChange}
          onConfirm={onConfirm}
        />,
      ),
    )
    expect(container.querySelector('[data-testid="alert-content"]')).toBeNull()

    act(() =>
      root.render(
        <ConfirmDialog
          {...baseProps}
          open
          onOpenChange={onOpenChange}
          onConfirm={onConfirm}
        />,
      ),
    )
    expect(container.querySelector<HTMLButtonElement>('[data-testid="confirm"]')!.disabled).toBe(false)

    await act(async () => {
      pending.resolve()
      await Bun.sleep(0)
    })
    expect(onOpenChange).toHaveBeenCalledTimes(1)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  test('forwards close requests from the alert dialog root', () => {
    const onOpenChange = mock(() => undefined)
    const { container } = render(
      <ConfirmDialog
        {...baseProps}
        open
        onOpenChange={onOpenChange}
        onConfirm={mock(() => undefined)}
      />,
    )

    act(() =>
      container.querySelector<HTMLButtonElement>('[data-testid="dismiss"]')!.click(),
    )
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })
})
