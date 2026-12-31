import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const memorySettings = {
  memory_async_extraction_enabled: true,
  memory_extraction_model_id: 'model-1',
  memory_extraction_cooldown_seconds: 180,
  memory_extraction_max_pending_turns: 6,
}
const getMemory = mock(async () => memorySettings)
const updateMemory = mock(async () => undefined)
const getModels = mock(async () => ({
  items: [{ id: 'model-1', name: 'GPT-4o Mini', provider: 'openai', provider_display_name: 'Acme AI' }],
  total: 1,
  page: 1,
  pageSize: 100,
}))
const toastSuccess = mock(() => {})
const toastError = mock(() => {})
const consoleError = mock(() => {})

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('sonner', () => ({ toast: { success: toastSuccess, error: toastError } }))
mock.module('lucide-react', () => ({ Loader2: () => null, Brain: () => null }))
mock.module('@/components/ui/card', () => ({
  Card: ({ children }: React.PropsWithChildren) => <section>{children}</section>,
  CardContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  CardDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>,
  CardHeader: ({ children }: React.PropsWithChildren) => <header>{children}</header>,
  CardTitle: ({ children }: React.PropsWithChildren) => <h2>{children}</h2>,
}))
mock.module('@/components/ui/switch', () => ({
  Switch: ({ onCheckedChange, checked, disabled }: {
    onCheckedChange?: (checked: boolean) => void
    checked?: boolean
    disabled?: boolean
  }) => (
    <input
      type="checkbox"
      checked={checked}
      disabled={disabled}
      onChange={(event) => onCheckedChange?.(event.currentTarget.checked)}
    />
  ),
}))
mock.module('@/components/ui/select', () => ({
  Select: ({ children, onValueChange, disabled }: React.PropsWithChildren<{
    onValueChange?: (value: string) => void
    disabled?: boolean
  }>) => (
    <div>
      <button data-select="model" disabled={disabled} onClick={() => onValueChange?.('model-2')}>
        choose-model
      </button>
      <button data-select="auto" disabled={disabled} onClick={() => onValueChange?.('__auto__')}>
        choose-auto
      </button>
      {children}
    </div>
  ),
  SelectContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectItem: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectTrigger: ({ children }: React.PropsWithChildren) => <button>{children}</button>,
  SelectValue: ({ children }: React.PropsWithChildren) => <>{children}</>,
}))
mock.module('@/components/ui/number-input', () => ({
  NumberInput: ({ onChange, ...props }: {
    onChange?: (value: number | '') => void
  } & Record<string, unknown>) => (
    <input
      {...props}
      onChange={(event) => onChange?.(event.currentTarget.value === '' ? '' : Number(event.currentTarget.value))}
    />
  ),
}))
mock.module('@/components/ui/label', () => ({
  Label: ({ children }: React.PropsWithChildren) => <label>{children}</label>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/ui/skeleton', () => ({ Skeleton: () => <div /> }))
mock.module('@/lib/api/admin/site-settings', () => ({
  siteSettingsApi: { getMemory, updateMemory },
}))
mock.module('@/lib/api/admin/models', () => ({ modelsApi: { getModels } }))
mock.module('@/components/permission-guard', () => ({
  useCanPerform: () => ({ canPerform: () => true }),
}))

// Dynamic import is required: mock.module must be registered before the page
// module binds its API and UI imports.
const { default: SiteSettingsMemoryPage } = await import('./page')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const originalConsoleError = console.error

// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | null = null

afterEach(() => {
  if (renderer) {
    act(() => renderer!.unmount())
    renderer = null
  }
  console.error = originalConsoleError
  toastSuccess.mockClear()
  toastError.mockClear()
  getMemory.mockClear()
  updateMemory.mockClear()
})

async function render() {
  console.error = consoleError
  let next!: ReactTestRenderer
  await act(async () => { next = create(<SiteSettingsMemoryPage />) })
  renderer = next
  return next
}

function saveButton(current: ReactTestRenderer) {
  return current.root.findAllByType('button').find(button => button.children.includes('saveChanges'))
}

test('edits the toggle, model and numeric limits and saves them', async () => {
  const current = await render()

  const toggle = current.root.findByType('input')
  await act(async () => toggle.props.onChange({ currentTarget: { checked: false } }))

  const selectButtons = current.root.findAllByType('button').filter(button => button.props['data-select'])
  await act(async () => selectButtons[0].props.onClick())
  const numbers = current.root.findAllByType('input').filter(input => input.props.type !== 'checkbox')
  await act(async () => {
    numbers[0].props.onChange({ currentTarget: { value: '240' } })
    numbers[1].props.onChange({ currentTarget: { value: '' } })
  })

  await act(async () => saveButton(current)?.props.onClick())
  expect(updateMemory).toHaveBeenCalledWith({
    memory_async_extraction_enabled: false,
    memory_extraction_model_id: 'model-2',
    memory_extraction_cooldown_seconds: 240,
    memory_extraction_max_pending_turns: 6,
  })
  expect(toastSuccess).toHaveBeenCalledWith('saveSuccess')
})

test('resets the model to automatic and reports a save failure', async () => {
  updateMemory.mockRejectedValueOnce(new Error('save failed') as never)
  const current = await render()

  const selectButtons = current.root.findAllByType('button').filter(button => button.props['data-select'])
  await act(async () => selectButtons[1].props.onClick())

  await act(async () => saveButton(current)?.props.onClick())
  expect(updateMemory).toHaveBeenCalledWith(expect.objectContaining({ memory_extraction_model_id: '' }))
  expect(toastError).toHaveBeenCalledWith('save failed')
  expect(saveButton(current)?.props.disabled).toBe(false)
})

test('retries loading when memory settings fail and renders when models fail', async () => {
  getMemory.mockRejectedValueOnce(new Error('offline') as never)
  const current = await render()

  const retry = current.root.findAllByType('button').find(button => button.children.includes('retry'))
  expect(retry).toBeDefined()

  getMemory.mockResolvedValueOnce(memorySettings)
  await act(async () => retry?.props.onClick())
  expect(getMemory).toHaveBeenCalledTimes(2)
  expect(saveButton(current)).toBeDefined()
})

test('keeps the form available when the model list fails', async () => {
  getModels.mockRejectedValueOnce(new Error('models offline') as never)
  const current = await render()

  expect(consoleError).toHaveBeenCalled()
  expect(saveButton(current)).toBeDefined()
})
