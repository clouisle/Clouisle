import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const importUrl = mock(async () => ({ id: 'doc-1' }))
const push = mock(() => {})
const toastSuccess = mock(() => {})

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('@/lib/navigation', () => ({ useRouter: () => ({ push }) }))
mock.module('lucide-react', () => ({ Link: () => null, Loader2: () => null }))
mock.module('sonner', () => ({ toast: { success: toastSuccess } }))
mock.module('@/lib/api', () => ({ adminKnowledgeBasesApi: { importUrl } }))
mock.module('@/lib/validation', () => ({
  clearValidationError: (errors: Record<string, string>, field: string) => {
    const next = { ...errors }
    delete next[field]
    return next
  },
  getValidationSummaryEntries: (errors: Record<string, string>, fields: string[]) =>
    Object.entries(errors).filter(([field]) => !fields.includes(field)),
  normalizeValidationErrors: () => ({}),
  formatValidationSummaryMessage: (field: string, message: string) => `${field}: ${message}`,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/ui/input', () => ({
  Input: (props: React.InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}))
mock.module('@/components/ui/label', () => ({
  Label: ({ children, ...props }: React.PropsWithChildren<React.LabelHTMLAttributes<HTMLLabelElement>>) => (
    <label {...props}>{children}</label>
  ),
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogContent: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
    <div {...props}>{children}</div>
  ),
  DialogDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>,
  DialogFooter: ({ children }: React.PropsWithChildren) => <footer>{children}</footer>,
  DialogHeader: ({ children }: React.PropsWithChildren) => <header>{children}</header>,
  DialogTitle: ({ children }: React.PropsWithChildren) => <h1>{children}</h1>,
}))
mock.module('@/components/ui/field', () => ({
  Field: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  FieldError: ({ children }: React.PropsWithChildren) => <p data-field-error>{children}</p>,
}))

// Dynamic import is required: mock.module must be registered before the dialog
// module binds its API, router, and UI imports.
const { ImportUrlDialog } = await import('./import-url-dialog')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  importUrl.mockClear()
  push.mockClear()
  toastSuccess.mockClear()
})

function render(onOpenChange = mock(() => {}), onSuccess = mock(() => {})) {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <ImportUrlDialog
        open
        onOpenChange={onOpenChange}
        knowledgeBaseId="kb-1"
        onSuccess={onSuccess}
      />
    )
  })
  renderers.push(renderer)
  return { renderer, onOpenChange, onSuccess }
}

async function submit(renderer: ReactTestRenderer) {
  await act(async () => {
    await renderer.root.findByType('form').props.onSubmit({ preventDefault() {} })
  })
}

function inputById(renderer: ReactTestRenderer, id: string) {
  return renderer.root.findAllByType('input').find(input => input.props.id === id)
}

function text(renderer: ReactTestRenderer) {
  return JSON.stringify(renderer.toJSON())
}

test('edits fields, cancels, and rejects missing or malformed URLs', async () => {
  const { renderer, onOpenChange } = render()
  const url = inputById(renderer, 'url')
  const name = inputById(renderer, 'name')

  act(() => {
    url?.props.onChange({ target: { value: 'https://example.com/page' } })
    name?.props.onChange({ target: { value: 'Page' } })
  })
  expect(inputById(renderer, 'url')?.props.value).toBe('https://example.com/page')
  expect(inputById(renderer, 'name')?.props.value).toBe('Page')

  const cancel = renderer.root.findAllByType('button').find(button => button.children.includes('cancel'))
  act(() => cancel?.props.onClick())
  expect(onOpenChange).toHaveBeenCalledWith(false)

  const empty = render().renderer
  await submit(empty)
  expect(text(empty)).toContain('urlRequired')

  const invalid = render().renderer
  act(() => inputById(invalid, 'url')?.props.onChange({ target: { value: 'not a url' } }))
  await submit(invalid)
  expect(text(invalid)).toContain('urlInvalid')
  expect(importUrl).not.toHaveBeenCalled()
})

test('imports a URL and opens the preview page', async () => {
  const { renderer, onOpenChange, onSuccess } = render()
  act(() => inputById(renderer, 'url')?.props.onChange({ target: { value: ' https://example.com/page ' } }))
  act(() => inputById(renderer, 'name')?.props.onChange({ target: { value: 'Page' } }))

  await submit(renderer)

  expect(importUrl).toHaveBeenCalledWith('kb-1', 'https://example.com/page', 'Page')
  expect(toastSuccess).toHaveBeenCalledWith('urlImported')
  expect(onOpenChange).toHaveBeenCalledWith(false)
  expect(onSuccess).toHaveBeenCalled()
  expect(push).toHaveBeenCalledWith('/knowledge-bases/kb-1/documents/preview?docs=doc-1')
})

test('keeps the dialog usable when the import request fails', async () => {
  importUrl.mockRejectedValueOnce(new Error('offline') as never)
  const { renderer } = render()
  act(() => inputById(renderer, 'url')?.props.onChange({ target: { value: 'https://example.com/page' } }))
  await submit(renderer)

  expect(push).not.toHaveBeenCalled()
  expect(renderer.root.findAllByType('button').find(button => button.props.type === 'submit')?.props.disabled).toBe(false)
})
