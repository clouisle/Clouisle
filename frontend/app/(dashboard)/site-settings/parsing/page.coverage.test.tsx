import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const imageSettings = {
  kb_image_understanding_enabled: false,
  kb_image_understanding_model_id: '',
  kb_image_ocr_model_id: '',
  kb_image_understanding_allow_external: false,
  kb_image_understanding_max_images: 8,
  kb_image_understanding_max_image_bytes: 10485760,
  kb_image_understanding_max_image_pixels: 20000000,
  kb_image_understanding_concurrency: 2,
}
const getKnowledgeBaseImages = mock(async () => imageSettings)
const updateKnowledgeBaseImages = mock(async () => undefined)
const getModels = mock(async () => ({
  items: [
    {
      id: 'vision-1',
      name: 'Vision Chat',
      provider: 'openai',
      provider_display_name: 'Acme',
      model_type: 'chat',
      is_enabled: true,
      capabilities: { input_modalities: ['text', 'image'] },
    },
  ],
  total: 1,
  page: 1,
  pageSize: 100,
}))
const getModel = mock(async (id: string) => ({
  id,
  name: 'Saved Model',
  provider: 'openai',
  provider_display_name: 'Acme',
  model_type: 'chat',
  is_enabled: true,
  capabilities: { input_modalities: ['text', 'image'] },
}))
const toastSuccess = mock(() => {})
const toastError = mock(() => {})
const consoleError = mock(() => {})

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('sonner', () => ({ toast: { success: toastSuccess, error: toastError } }))
mock.module('lucide-react', () => ({ Loader2: () => null, Image: () => null, ImageIcon: () => null }))
mock.module('@/components/ui/card', () => ({
  Card: ({ children }: React.PropsWithChildren) => <section>{children}</section>,
  CardContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  CardDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>,
  CardHeader: ({ children }: React.PropsWithChildren) => <header>{children}</header>,
  CardTitle: ({ children }: React.PropsWithChildren) => <h2>{children}</h2>,
}))
mock.module('@/components/ui/switch', () => ({
  Switch: ({ onCheckedChange, checked, id, disabled }: {
    onCheckedChange?: (checked: boolean) => void
    checked?: boolean
    id?: string
    disabled?: boolean
  }) => (
    <input
      id={id}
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
      <button data-select="model" disabled={disabled} onClick={() => onValueChange?.('vision-1')}>
        choose-model
      </button>
      <button data-select="none" disabled={disabled} onClick={() => onValueChange?.('__none__')}>
        choose-none
      </button>
      {children}
    </div>
  ),
  SelectContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectItem: ({ children, value }: React.PropsWithChildren<{ value: string }>) => <div data-value={value}>{children}</div>,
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
  Label: ({ children, ...props }: React.PropsWithChildren<React.LabelHTMLAttributes<HTMLLabelElement>>) => (
    <label {...props}>{children}</label>
  ),
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/ui/skeleton', () => ({ Skeleton: () => <div /> }))
mock.module('@/components/ui/field', () => ({
  FieldError: ({ children }: React.PropsWithChildren) => <p data-field-error>{children}</p>,
}))
mock.module('@/lib/api/admin/site-settings', () => ({
  siteSettingsApi: { getKnowledgeBaseImages, updateKnowledgeBaseImages },
}))
mock.module('@/lib/api/admin/models', () => ({ modelsApi: { getModels, getModel } }))
mock.module('@/components/permission-guard', () => ({ useCanPerform: () => ({ canPerform: () => true }) }))

// Dynamic import is required: mock.module must be registered before the page
// module binds its API and UI imports.
const { default: Page } = await import('./page')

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
  getKnowledgeBaseImages.mockClear()
  updateKnowledgeBaseImages.mockClear()
  getModels.mockClear()
  getModel.mockClear()
})

async function render() {
  console.error = consoleError
  let next!: ReactTestRenderer
  await act(async () => { next = create(<Page />) })
  renderer = next
  return next
}

function saveButton(current: ReactTestRenderer) {
  return current.root.findAllByType('button').find(button => button.children.includes('saveChanges'))
}

test('edits every setting control and saves the changed values', async () => {
  const current = await render()

  const switches = current.root.findAllByType('input').filter(input => input.props.type === 'checkbox')
  await act(async () => {
    switches[0].props.onChange({ currentTarget: { checked: true } })
    switches[1].props.onChange({ currentTarget: { checked: true } })
  })

  const numbers = current.root.findAllByType('input').filter(input => input.props.type !== 'checkbox')
  await act(async () => {
    numbers[0].props.onChange({ currentTarget: { value: '12' } })
    numbers[1].props.onChange({ currentTarget: { value: '' } })
  })

  const selectButtons = current.root.findAllByType('button').filter(button => button.props['data-select'])
  await act(async () => {
    selectButtons[1].props.onClick()
    selectButtons[2].props.onClick()
  })

  await act(async () => saveButton(current)?.props.onClick())
  expect(updateKnowledgeBaseImages).toHaveBeenCalledWith(expect.objectContaining({
    kb_image_understanding_enabled: true,
    kb_image_understanding_allow_external: true,
    kb_image_understanding_max_images: 12,
    kb_image_understanding_max_image_bytes: 10485760,
    kb_image_understanding_model_id: '',
    kb_image_ocr_model_id: 'vision-1',
  }))
  expect(toastSuccess).toHaveBeenCalledWith('saveSuccess')
})

test('requires a model before enabling image understanding', async () => {
  getKnowledgeBaseImages.mockResolvedValueOnce({ ...imageSettings, kb_image_understanding_enabled: true })
  const current = await render()

  await act(async () => saveButton(current)?.props.onClick())

  expect(updateKnowledgeBaseImages).not.toHaveBeenCalled()
  const errors = current.root.findAll(node => typeof node.type === 'string' && node.props['data-field-error'])
  expect(JSON.stringify(current.toJSON())).toContain('parsingSettings.modelRequired')
  expect(errors.length).toBeGreaterThan(0)
})

test('reports a save failure and clears the saving state', async () => {
  updateKnowledgeBaseImages.mockRejectedValueOnce(new Error('save exploded') as never)
  const current = await render()

  await act(async () => saveButton(current)?.props.onClick())
  expect(toastError).toHaveBeenCalledWith('save exploded')
  expect(saveButton(current)?.props.disabled).toBe(false)
})

test('retries loading after the settings request fails', async () => {
  getKnowledgeBaseImages.mockRejectedValueOnce(new Error('offline') as never)
  const current = await render()

  const retry = current.root.findAllByType('button').find(button => button.children.includes('retry'))
  expect(retry).toBeDefined()

  getKnowledgeBaseImages.mockResolvedValueOnce({ ...imageSettings, kb_image_understanding_model_id: 'vision-1' })
  await act(async () => retry?.props.onClick())
  expect(getKnowledgeBaseImages).toHaveBeenCalledTimes(2)
  expect(saveButton(current)).toBeDefined()
})

test('still renders saved settings when the model list fails', async () => {
  getModels.mockRejectedValueOnce(new Error('models offline') as never)
  const current = await render()

  expect(consoleError).toHaveBeenCalled()
  expect(saveButton(current)).toBeDefined()
})
