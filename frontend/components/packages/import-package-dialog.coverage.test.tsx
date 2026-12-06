import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const previewApi = mock(async () => preview)
const installApi = mock(async () => ({ skipped: true, errors: [], warnings: [] }))
const toast = { error: mock(() => {}), success: mock(() => {}) }
const selectHandlers: Array<(value: string) => void> = []

mock.module('@/lib/i18n', () => ({
  useLocale: () => 'en',
  useTranslations: () => Object.assign(
    (key: string, values?: Record<string, unknown>) =>
      values ? `${key}:${Object.values(values).join(',')}` : key,
    { has: () => true },
  ),
}))
mock.module('sonner', () => ({ toast }))
mock.module('lucide-react', () => ({ Loader2: () => null }))
mock.module('@/lib/utils', () => ({ formatDateTime: () => '2026-01-01' }))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  DialogDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>,
  DialogFooter: ({ children }: React.PropsWithChildren) => <footer>{children}</footer>,
  DialogHeader: ({ children }: React.PropsWithChildren) => <header>{children}</header>,
  DialogTitle: ({ children }: React.PropsWithChildren) => <h1>{children}</h1>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/ui/input', () => ({
  Input: React.forwardRef(function Input(
    props: React.InputHTMLAttributes<HTMLInputElement>,
    ref: React.ForwardedRef<HTMLInputElement>
  ) {
    return <input ref={ref} {...props} />
  }),
}))
mock.module('@/components/ui/badge', () => ({
  Badge: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
}))
mock.module('@/components/ui/select', () => ({
  Select: ({ children, onValueChange, disabled }: React.PropsWithChildren<{
    onValueChange?: (value: string) => void
    disabled?: boolean
  }>) => {
    if (onValueChange) selectHandlers.push(onValueChange)
    return <div data-select-disabled={disabled}>{children}</div>
  },
  SelectContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
  SelectItem: ({ children }: React.PropsWithChildren) => <>{children}</>,
  SelectTrigger: ({ children }: React.PropsWithChildren) => <>{children}</>,
  SelectValue: ({ children }: React.PropsWithChildren) => <>{children}</>,
}))

const dependencies = [
  { type: 'agent', source_id: 'a-1', name: 'Agent one', status: 'resolved', required: true },
  { type: 'knowledge_base', source_id: 'kb-1', status: 'missing', required: true },
  { type: 'model', source_id: 'm-1', status: 'forbidden', required: false },
  { type: 'tool', source_id: 't-1', status: 'unsupported', required: false },
  { type: 'workflow', source_id: 'w-1', status: null, required: false },
  { type: 'unknown-type', source_id: 'u-1', status: null, required: false },
]

const preview = {
  session_id: 'session-1',
  package_id: 'package-1',
  resource_type: 'agent' as const,
  resource_name: 'Imported agent',
  source_resource_id: 'source-1',
  format_version: '1',
  app_version: '1',
  exported_at: '2026-01-01T00:00:00Z',
  valid: true,
  errors: ['broken.reference'],
  warnings: ['minor.warning'],
  dependencies,
  allowed_actions: ['install', 'rename', 'update', 'skip'] as const,
  default_action: 'install' as const,
  conflict: { type: 'name' as const, existing_name: 'Imported agent' },
}

// Dynamic import is required: mock.module must be registered before the dialog
// module binds its API and UI imports.
const { ImportPackageDialog } = await import('./import-package-dialog')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const renderers: ReactTestRenderer[] = []

afterEach(() => {
  for (const renderer of renderers.splice(0)) act(() => renderer.unmount())
  previewApi.mockClear()
  installApi.mockClear()
  toast.error.mockClear()
  toast.success.mockClear()
  selectHandlers.length = 0
})

function render() {
  let renderer!: ReactTestRenderer
  act(() => {
    renderer = create(
      <ImportPackageDialog
        open
        onOpenChange={mock(() => {})}
        teamId="team-1"
        api={{ preview: previewApi, install: installApi } as never}
      />
    )
  })
  renderers.push(renderer)
  return renderer
}

async function previewPackage(renderer: ReactTestRenderer) {
  const input = renderer.root.findByProps({ type: 'file' })
  await act(async () => {
    input.props.onChange({ target: { files: [new File(['package'], 'agent.clouisle')] } })
  })
  await act(async () => { await Promise.resolve() })
}

test('renders every dependency type, status, message and conflict action label', async () => {
  const renderer = render()
  await previewPackage(renderer)

  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('dependencyType.agent')
  expect(text).toContain('dependencyType.knowledge_base')
  expect(text).toContain('dependencyType.model')
  expect(text).toContain('dependencyType.tool')
  expect(text).toContain('dependencyType.workflow')
  expect(text).toContain('dependencyStatus.resolved')
  expect(text).toContain('dependencyStatus.missing')
  expect(text).toContain('dependencyStatus.forbidden')
  expect(text).toContain('dependencyStatus.unsupported')
  expect(text).toContain('conflictAction.install')
  expect(text).toContain('conflictAction.rename')
  expect(text).toContain('messages.broken.reference')
  expect(text).toContain('messages.minor.warning')
  expect(text).toContain('2026-01-01')
})

test('requires a distinct rename target and installs a skipped package', async () => {
  const renderer = render()
  await previewPackage(renderer)

  // The conflict Select is registered after the target-team Select.
  const chooseRename = selectHandlers[0]
  await act(async () => chooseRename('rename'))

  const install = renderer.root.findAllByType('button').find(button =>
    String(button.props.children).includes('install') && button.props.onClick
  )!
  expect(install.props.disabled).toBe(true)

  const renameInput = renderer.root.findAllByType('input').find(input => typeof input.props.value === 'string' && input.props.value === 'Imported agent')
  expect(renameInput).toBeDefined()
  act(() => renameInput!.props.onChange({ target: { value: 'Renamed agent' } }))

  await act(async () => {
    await install.props.onClick()
  })
  expect(installApi).toHaveBeenCalledWith('session-1', {
    action: 'rename',
    target_name: 'Renamed agent',
    dependency_mapping: {},
  })
  expect(toast.success).toHaveBeenCalledWith('importSkipped')
})
