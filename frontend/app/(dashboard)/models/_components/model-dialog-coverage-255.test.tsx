import { afterEach, describe, expect, mock, test } from 'bun:test'
import React from 'react'
import { ApiError } from '@/lib/api/client'

import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const createModel = mock(async () => ({}))
const updateModel = mock(async () => ({}))
const testModelConfig = mock(async () => ({ success: true, message: 'Connected', latency_ms: 12 }))
const testConnection = mock(async () => ({ success: true, message: 'Connected', latency_ms: 12 }))
const discoverModels = mock(async () => ({ success: true, message: '2 models found', models: [] }))
const toastSuccess = mock(() => {})
const toastError = mock(() => {})

mock.module('@/lib/i18n', () => ({
  useTranslations: () => {
    const translate = (key: string) => key
    translate.has = () => true
    return translate
  },
}))

mock.module('sonner', () => ({ toast: { success: toastSuccess, error: toastError } }))
mock.module('@/lib/api/admin/models', () => ({
  modelsApi: { createModel, updateModel, testConnection, testModelConfig, discoverModels },
}))
mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogDescription: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogFooter: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogHeader: ({ children }: React.PropsWithChildren) => <>{children}</>,
  DialogTitle: ({ children }: React.PropsWithChildren) => <>{children}</>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => <button {...props}>{children}</button>,
}))
mock.module('@/components/ui/input', () => ({ Input: (props: Record<string, unknown>) => <input {...props} /> }))
mock.module('@/components/ui/label', () => ({ Label: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => <label {...props}>{children}</label> }))
mock.module('@/components/ui/textarea', () => ({ Textarea: (props: Record<string, unknown>) => <textarea {...props} /> }))
mock.module('@/components/ui/field', () => ({ FieldError: ({ children }: React.PropsWithChildren) => children ? <span role="alert">{children}</span> : null }))
mock.module('@/components/ui/select', () => ({
  Select: ({ children, value, onValueChange, disabled }: React.PropsWithChildren<{ value: string; onValueChange: (value: string) => void; disabled?: boolean }>) => <select value={value} disabled={disabled} onChange={(event) => onValueChange(event.target.value)}>{children}</select>,
  SelectContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
  SelectItem: ({ children, value }: React.PropsWithChildren<{ value: string }>) => <option value={value}>{children}</option>,
  SelectTrigger: ({ children }: React.PropsWithChildren) => <>{children}</>,
  SelectValue: ({ children }: React.PropsWithChildren) => <>{children}</>,
}))
mock.module('@/components/ui/combobox', () => {
  const ComboboxInput = () => null
  const Combobox = ({
    children,
    items = [],
    value,
    inputValue = '',
    filter,
    onInputValueChange,
    onValueChange,
  }: React.PropsWithChildren<{
    items?: string[]
    value?: string | null
    inputValue?: string
    filter?: (value: string, query: string) => boolean
    onInputValueChange: (value: string, details: { reason: string }) => void
    onValueChange: (value: string | null) => void
  }>) => {
    const inputElement = React.Children.toArray(children).find(
      (child) => React.isValidElement(child) && child.type === ComboboxInput,
    ) as React.ReactElement<Record<string, unknown>> | undefined
    const visibleItems = items.filter((item) => !filter || filter(item, inputValue))
    return (
      <>
        <input
          {...inputElement?.props}
          role="combobox"
          aria-expanded={items.length > 0}
          aria-controls="model-id-options"
          value={inputValue}
          onChange={(event) => onInputValueChange(event.target.value, { reason: 'input-change' })}
        />
        {items.length > 0 && (
          <select
            data-testid="model-id-options"
            value={value || ''}
            onChange={(event) => onValueChange(event.target.value || null)}
          >
            <option value="" />
            {visibleItems.map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
        )}
        {React.Children.toArray(children).filter(
          (child) => React.isValidElement(child) && child.type !== ComboboxInput,
        )}
      </>
    )
  }
  return {
    Combobox,
    ComboboxInput,
    ComboboxContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
    ComboboxEmpty: () => null,
    ComboboxItem: () => null,
    ComboboxList: ({ children }: { children: (value: string) => React.ReactNode }) => <>{children('gpt-4o')}</>,
  }
})
mock.module('@/components/ui/checkbox', () => ({ Checkbox: ({ checked, disabled, onCheckedChange }: { checked: boolean; disabled?: boolean; onCheckedChange: (checked: boolean) => void }) => <input type="checkbox" data-modality checked={checked} disabled={disabled} onChange={(event) => onCheckedChange(event.target.checked)} /> }))
mock.module('@/components/ui/switch', () => ({ Switch: ({ checked, onCheckedChange }: { checked: boolean; onCheckedChange: (checked: boolean) => void }) => <input type="checkbox" checked={checked} onChange={(event) => onCheckedChange(event.target.checked)} /> }))
mock.module('@/components/ui/tabs', () => ({
  Tabs: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TabsContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TabsList: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TabsTrigger: ({ children }: React.PropsWithChildren) => <>{children}</>,
}))
mock.module('@/components/ui/popover', () => ({
  Popover: ({ children }: React.PropsWithChildren) => <>{children}</>,
  PopoverContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
  PopoverTrigger: ({ render }: { render: (props: Record<string, unknown>) => React.ReactNode }) => <>{render({})}</>,
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TooltipContent: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TooltipTrigger: ({ render }: { render: React.ReactNode | ((props: Record<string, unknown>) => React.ReactNode) }) => <>{typeof render === 'function' ? render({}) : render}</>,
}))

const { ModelDialog } = await import('./model-dialog')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const providers = [
  { code: 'openai', base_url: 'https://api.openai.test' },
  { code: 'openai_responses', base_url: 'https://api.openai.test' },
  { code: 'xai', base_url: 'https://api.xai.test' },
  { code: 'deepseek', base_url: 'https://api.deepseek.test' },
  { code: 'moonshot', base_url: 'https://api.moonshot.test' },
  { code: 'minimax', base_url: 'https://api.minimax.test' },
  { code: 'anthropic', base_url: 'https://api.anthropic.test' },
  { code: 'google', base_url: 'https://api.google.test' },
  { code: 'azure_openai', base_url: 'https://azure.test' },
  { code: 'volcengine', base_url: 'https://volcengine.test' },
  { code: 'stability', base_url: 'https://stability.test' },
  { code: 'pika', base_url: 'https://api.dev.pika.art/v1' },
  { code: 'ollama', base_url: 'http://ollama.test' },
  { code: 'custom', base_url: null },
] as React.ComponentProps<typeof ModelDialog>['providers']
const modelTypes = [
  { code: 'chat' },
  { code: 'embedding' },
  { code: 'text_to_image' },
  { code: 'text_to_video' },
  { code: 'tts' },
] as React.ComponentProps<typeof ModelDialog>['modelTypes']
const renderers: ReactTestRenderer[] = []

afterEach(() => {
  createModel.mockClear()
  updateModel.mockClear()
  testModelConfig.mockReset()
  testConnection.mockReset()
  testConnection.mockResolvedValue({ success: true, message: 'Connected', latency_ms: 12 })
  testModelConfig.mockResolvedValue({ success: true, message: 'Connected', latency_ms: 12 })
  discoverModels.mockReset()
  discoverModels.mockResolvedValue({ success: true, message: '2 models found', models: [] })
  toastSuccess.mockClear()
  toastError.mockClear()
  for (const renderer of renderers) act(() => renderer.unmount())
  renderers.length = 0
})

function render(props: Partial<React.ComponentProps<typeof ModelDialog>> = {}) {
  let renderer: ReactTestRenderer
  act(() => {
    renderer = create(<ModelDialog open onOpenChange={() => {}} onSuccess={() => {}} providers={providers} modelTypes={modelTypes} {...props} />)
  })
  renderers.push(renderer!)
  return renderer!
}

function input(renderer: ReactTestRenderer, id: string) {
  return renderer.root.findByProps({ id })
}

function change(renderer: ReactTestRenderer, id: string, value: string) {
  act(() => input(renderer, id).props.onChange({ target: { value } }))
}

function selects(renderer: ReactTestRenderer) {
  return renderer.root.findAllByType('select')
}

function modelTypeSelect(renderer: ReactTestRenderer) {
  return selects(renderer).find((select) => !select.props.disabled)!
}

function selectValue(renderer: ReactTestRenderer, value: string, occurrence = 0) {
  const select = selects(renderer).filter((candidate) =>
    candidate.findAllByType('option').some((option) => option.props.value === value),
  )[occurrence]!
  act(() => select.props.onChange({ target: { value } }))
}

function reasoningEffortSelect(renderer: ReactTestRenderer) {
  return selects(renderer).find((select) =>
    select.findAllByType('option').some((option) => option.props.value === 'default'),
  )!
}

function imageQualityOptions(renderer: ReactTestRenderer) {
  const select = selects(renderer).find((candidate) =>
    candidate.findAllByType('option').some((option) => option.props.value === 'auto'),
  )!
  return select.findAllByType('option').map((option) => option.props.value)
}

function switchValue(renderer: ReactTestRenderer, index: number, checked: boolean) {
  const switches = renderer.root
    .findAllByProps({ type: 'checkbox' })
    .filter((item) => item.props['data-modality'] === undefined)
  act(() => switches[index].props.onChange({ target: { checked } }))
}

function buttonWithText(renderer: ReactTestRenderer, text: string) {
  return renderer.root.findAllByType('button').find((button) =>
    button.findAll((node) => node.children.includes(text)).length > 0,
  )!
}

function selectProvider(renderer: ReactTestRenderer, code: string) {
  const button = renderer.root.findAllByType('button').find((candidate) =>
    candidate.findAllByType('span').some((span) => span.children.includes(`providers.${code}`)),
  )!
  act(() => button.props.onClick())
}

describe('model management dialog', () => {
  test('requires a model type before enabling provider selection, then applies the provider base URL', () => {
    const renderer = render()
    const provider = renderer.root.findAllByProps({ role: 'combobox' }).find(
      (candidate) => candidate.props.id !== 'modelId',
    )!

    expect(provider.props.disabled).toBe(true)
    expect(input(renderer, 'name').props['aria-invalid']).toBe(false)
    expect(JSON.stringify(renderer.toJSON())).toContain('selectModelTypeFirst')

    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    expect(
      renderer.root.findAllByProps({ role: 'combobox' }).find(
        (candidate) => candidate.props.id !== 'modelId',
      )?.props.disabled,
    ).toBe(false)

    selectProvider(renderer, 'openai')
    expect(input(renderer, 'baseUrl').props.value).toBe('https://api.openai.test')
  })

  test('uses xAI-specific reasoning labels and hints', () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'xai')


    const content = JSON.stringify(renderer.toJSON())
    expect(content).toContain('xaiReasoningEffort')
    expect(content).toContain('xaiReasoningEffortHint')
  })
  test('changes legacy DeepSeek disabled settings to a valid provider effort', async () => {
    const renderer = render({
      model: {
        id: 'deepseek-1', name: 'DeepSeek', provider: 'deepseek', model_id: 'deepseek-flash', model_type: 'chat',
        base_url: 'https://api.deepseek.test', is_enabled: true, is_default: false, has_api_key: true,
        default_params: { reasoning_effort: 'max' }, config: { thinking: { type: 'disabled' } },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    const effort = renderer.root.findAllByType('select').find((candidate) =>
      candidate.findAllByType('option').some((option) => option.props.value === 'max'),
    )!
    expect(effort.props.value).toBe('none')
    expect(effort.findAllByType('option').map((option) => option.props.value)).toEqual([
      'default', 'none', 'low', 'high', 'max',
    ])

    selectValue(renderer, 'low')
    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(updateModel).toHaveBeenCalledWith('deepseek-1', expect.objectContaining({
      default_params: { reasoning_effort: 'low' }, config: null,
    }))
  })
  test('reveals and edits the Anthropic thinking budget control', () => {
    const renderer = render({
      model: {
        id: 'model-1', name: 'Anthropic', provider: 'anthropic', model_id: 'claude', model_type: 'chat',
        base_url: 'https://api.anthropic.test', is_enabled: true, is_default: false, has_api_key: true,
        default_params: { thinking: { enabled: true, budget_tokens: 1024 } },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    expect(input(renderer, 'thinkingBudget').props.value).toBe('1024')
    change(renderer, 'thinkingBudget', '2048')
    expect(input(renderer, 'thinkingBudget').props.value).toBe('2048')
  })

  test('shows accessible validation errors without calling the create API', async () => {
    const renderer = render()
    const form = renderer.root.findByType('form')

    await act(async () => form.props.onSubmit({ preventDefault() {} }))

    expect(createModel).not.toHaveBeenCalled()
    expect(renderer.root.findAllByProps({ role: 'alert' }).map((node) => node.children.join(' '))).toContain('nameRequired')
    expect(input(renderer, 'name').props['aria-invalid']).toBe(true)
  })

  test('creates a selected enabled model and reports success', async () => {
    const onOpenChange = mock(() => {})
    const onSuccess = mock(() => {})
    const renderer = render({ onOpenChange, onSuccess })

    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'name', 'GPT test')
    change(renderer, 'modelId', 'gpt-test')
    change(renderer, 'apiKey', 'secret')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      name: 'GPT test', provider: 'openai', model_id: 'gpt-test', model_type: 'chat',
      base_url: 'https://api.openai.test', api_key: 'secret', is_enabled: true, is_default: false,
    }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(onSuccess).toHaveBeenCalledTimes(1)
  })

  test('persists a custom provider display name', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'custom')
    change(renderer, 'name', 'Gateway model')
    change(renderer, 'providerDisplayName', '  Acme Gateway  ')
    change(renderer, 'modelId', 'gpt-gateway')
    change(renderer, 'apiKey', 'secret')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'custom',
      provider_display_name: 'Acme Gateway',
    }))
  })

  test('prefills edit fields, locks provider identity, and sends editable changes to update', async () => {
    const onSuccess = mock(() => {})
    const renderer = render({
      onSuccess,
      model: {
        id: 'model-1', name: 'Existing', provider: 'openai', model_id: 'gpt-existing', model_type: 'chat',
        base_url: 'https://old.test', is_enabled: false, is_default: true, has_api_key: true,
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    expect(renderer.root.findAllByType('select').find((select) => select.props.disabled)?.props.disabled).toBe(true)
    expect(renderer.root.findByProps({ role: 'combobox' }).props.disabled).toBe(true)
    expect(input(renderer, 'modelId').props.disabled).toBe(true)
    expect(JSON.stringify(renderer.toJSON())).toContain('apiKeyConfigured')

    change(renderer, 'name', 'Renamed')
    change(renderer, 'baseUrl', 'https://new.test')
    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(updateModel).toHaveBeenCalledWith('model-1', expect.objectContaining({
      name: 'Renamed', base_url: 'https://new.test', is_enabled: false, is_default: true,
    }))
    expect(onSuccess).toHaveBeenCalledTimes(1)
  })

  test('tests an existing model with its stored API key when no replacement is entered', async () => {
    const renderer = render({
      model: {
        id: 'model-1', name: 'Existing', provider: 'openai', model_id: 'gpt-existing', model_type: 'chat',
        base_url: 'https://old.test', is_enabled: false, is_default: true, has_api_key: true,
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    const testButton = buttonWithText(renderer, 'testConnection')
    expect(testButton.props.disabled).toBe(false)

    await act(async () => testButton.props.onClick())

    expect(testConnection).toHaveBeenCalledWith('model-1')
    expect(testModelConfig).not.toHaveBeenCalled()
    expect(toastSuccess).toHaveBeenCalledWith('testSuccess')
  })

  test('searches discovered models in the model ID input and fills the selected model', async () => {
    const renderer = render()
    discoverModels.mockResolvedValue({
      success: true,
      message: '2 models found',
      models: [
        {
          id: 'gpt-4o',
          name: 'GPT-4o',
          context_length: 128000,
          max_output_tokens: 8192,
          capabilities: { vision: true, function_call: true, streaming: false, json_mode: true },
        },
        { id: 'gpt-4.1', name: 'GPT-4.1' },
      ],
    })
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'apiKey', 'secret')

    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 450)
      await promise
    })

    expect(discoverModels).toHaveBeenCalledWith({
      provider: 'openai',
      base_url: 'https://api.openai.test',
      api_key: 'secret',
    })
    expect(JSON.stringify(renderer.toJSON())).toContain('2 models found')

    expect(input(renderer, 'modelId').props.role).toBe('combobox')
    change(renderer, 'modelId', '4.1')
    expect(input(renderer, 'modelId').props.value).toBe('4.1')
    expect(
      renderer.root.findByProps({ 'data-testid': 'model-id-options' })
        .findAllByType('option')
        .map((option) => option.props.value),
    ).toEqual(['', 'gpt-4.1'])
    change(renderer, 'modelId', '')

    selectValue(renderer, 'gpt-4o')
    expect(input(renderer, 'modelId').props.value).toBe('gpt-4o')
    expect(input(renderer, 'name').props.value).toBe('GPT-4o')

    change(renderer, 'name', 'Custom label')
    change(renderer, 'modelId', '')
    selectValue(renderer, 'gpt-4.1')
    expect(input(renderer, 'name').props.value).toBe('Custom label')
    expect(input(renderer, 'contextLength').props.value).toBe('128000')
    expect(input(renderer, 'maxOutputTokens').props.value).toBe('8192')
  })

  test('maps discovery validation failures into base URL errors', async () => {
    const renderer = render()
    discoverModels.mockRejectedValueOnce(new ApiError(1001, 'Invalid', {
      errors: { base_url: ['Invalid URL'] },
    }))
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'apiKey', 'secret')

    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 450)
      await promise
    })

    expect(input(renderer, 'baseUrl').props['aria-invalid']).toBe(true)
    expect(JSON.stringify(renderer.toJSON())).toContain('modelDiscoveryFailed')
  })

  test('constructs a rich chat payload from parameters, capabilities, and extension JSON', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'name', '  Reasoning model  ')
    change(renderer, 'modelId', '  reasoning-1  ')
    change(renderer, 'apiKey', 'secret')
    change(renderer, 'contextLength', '128000')
    change(renderer, 'maxOutputTokens', '8192')
    change(renderer, 'inputPrice', '1.25')
    change(renderer, 'outputPrice', '5.5')
    change(renderer, 'temperature', '0.2')
    change(renderer, 'topP', '0.9')
    change(renderer, 'frequencyPenalty', '-0.1')
    change(renderer, 'presencePenalty', '0.3')
    change(renderer, 'maxTokens', '4096')
    change(renderer, 'extraBody', '{"metadata":{"tier":"gold"}}')
    change(renderer, 'defaultParamsExtension', '{"seed":7,"temperature":1.8}')
    change(renderer, 'configExtension', '{"region":"us-east"}')
    selectValue(renderer, 'high')
    switchValue(renderer, 0, false)
    switchValue(renderer, 1, true)
    switchValue(renderer, 2, true)
    switchValue(renderer, 3, false)
    switchValue(renderer, 4, true)

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith({
      name: 'Reasoning model', provider: 'openai', provider_display_name: null, model_id: 'reasoning-1', model_type: 'chat',
      base_url: 'https://api.openai.test', api_key: 'secret', context_length: 128000,
      max_output_tokens: 8192, input_price: 1.25, output_price: 5.5,
      default_params: {
        seed: 7, temperature: 0.2, top_p: 0.9, frequency_penalty: -0.1,
        presence_penalty: 0.3, max_tokens: 4096, reasoning_effort: 'high',
        extra_body: { metadata: { tier: 'gold' } },
      },
      capabilities: { input_modalities: ['text'], output_modalities: ['text'], function_call: true, streaming: false, json_mode: true },
      config: { region: 'us-east' }, is_enabled: false, is_default: true,
    })
  })

  test('blocks invalid extension JSON, clears the field error, and succeeds after correction', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'name', 'JSON recovery')
    change(renderer, 'modelId', 'json-recovery')
    change(renderer, 'apiKey', 'secret')
    change(renderer, 'defaultParamsExtension', '[]')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(createModel).not.toHaveBeenCalled()
    expect(input(renderer, 'defaultParamsExtension').props['aria-invalid']).toBe(true)

    change(renderer, 'defaultParamsExtension', '{"seed":42}')
    expect(input(renderer, 'defaultParamsExtension').props['aria-invalid']).toBe(false)
    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({ default_params: { seed: 42 } }))
  })

  test('blocks connection tests with invalid extension JSON', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'modelId', 'connection-json')
    change(renderer, 'apiKey', 'secret')
    change(renderer, 'extraBody', '{')

    await act(async () => buttonWithText(renderer, 'testConnection').props.onClick())

    expect(testModelConfig).not.toHaveBeenCalled()
    expect(input(renderer, 'extraBody').props['aria-invalid']).toBe(true)
  })

  test('recovers a failed connection test and reports the successful retry', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'modelId', 'connection-test')
    change(renderer, 'apiKey', 'secret')
    testModelConfig.mockRejectedValueOnce(new Error('Network unavailable'))

    await act(async () => buttonWithText(renderer, 'testConnection').props.onClick())
    expect(testModelConfig).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'openai', model_id: 'connection-test', api_key: 'secret',
    }))
    expect(JSON.stringify(renderer.toJSON())).toContain('testFailed')

    change(renderer, 'apiKey', 'replacement')
    await act(async () => buttonWithText(renderer, 'testConnection').props.onClick())

    expect(testModelConfig).toHaveBeenLastCalledWith(expect.objectContaining({ api_key: 'replacement' }))
    expect(JSON.stringify(renderer.toJSON())).toContain('Connected')
    expect(toastSuccess).toHaveBeenCalledWith('testSuccess')
  })

  test('constructs Google image parameters and keeps image capabilities null', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'text_to_image' } }))
    selectProvider(renderer, 'google')
    change(renderer, 'name', 'Image model')
    change(renderer, 'modelId', 'imagen-test')
    change(renderer, 'apiKey', 'secret')
    selectValue(renderer, '1024x1024')
    selectValue(renderer, 'vivid')
    selectValue(renderer, 'high')
    selectValue(renderer, '16:9')
    selectValue(renderer, '2K')
    selectValue(renderer, 'ALLOW_ADULT')
    selectValue(renderer, 'DONT_ALLOW', 1)
    selectValue(renderer, 'image/jpeg')
    change(renderer, 'googleOutputCompressionQuality', '88')
    change(renderer, 'defaultParamsExtensionImage', '{"seed":9}')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'google', model_type: 'text_to_image', capabilities: null,
      default_params: {
        seed: 9, default_width: 1024, default_height: 1024, style: 'vivid', quality: 'high',
        aspect_ratio: '16:9', image_size: '2K', person_generation: 'ALLOW_ADULT',
        prominent_people: 'DONT_ALLOW', output_mime_type: 'image/jpeg', output_compression_quality: 88,
      },
    }))
  })

  test('constructs OpenAI image output parameters', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'text_to_image' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'name', 'OpenAI image model')
    change(renderer, 'modelId', 'gpt-image-1')
    change(renderer, 'apiKey', 'secret')
    selectValue(renderer, '1024x1024')
    selectValue(renderer, 'vivid')
    selectValue(renderer, 'high')
    selectValue(renderer, 'transparent')
    selectValue(renderer, 'png')
    change(renderer, 'openaiImageOutputCompression', '80')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'openai',
      model_type: 'text_to_image',
      default_params: {
        default_width: 1024,
        default_height: 1024,
        style: 'vivid',
        quality: 'high',
        background: 'transparent',
        output_format: 'png',
        output_compression: 80,
      },
    }))
  })
  test('builds Volcengine TTS speaker parameters from the audio form', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'tts' } }))
    selectProvider(renderer, 'volcengine')
    change(renderer, 'name', 'Speech model')
    change(renderer, 'modelId', 'speech-resource')
    change(renderer, 'apiKey', 'secret')
    change(renderer, 'defaultVoice', 'speaker-123')
    change(renderer, 'speed', '1.25')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      provider: 'volcengine',
      model_type: 'tts',
      default_params: { speaker: 'speaker-123', speed: 1.25 },
    }))
  })

  test('offers the PDF modality only for Mistral OCR models', () => {
    const ocrProviders = [
      { code: 'mistral', base_url: 'https://api.mistral.test' },
      { code: 'qwen', base_url: 'https://dashscope.test' },
    ] as React.ComponentProps<typeof ModelDialog>['providers']
    const ocrModelTypes = [{ code: 'ocr' }] as React.ComponentProps<typeof ModelDialog>['modelTypes']
    const renderer = render({ providers: ocrProviders, modelTypes: ocrModelTypes })

    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'ocr' } }))

    // Mistral's document endpoint accepts a PDF alongside the image.
    selectProvider(renderer, 'mistral')
    expect(JSON.stringify(renderer.toJSON())).toContain('modality.file')

    // The OpenAI-compatible OCR endpoints take an image alone, so the PDF option
    // must disappear rather than save a modality the backend drops.
    selectProvider(renderer, 'qwen')
    expect(JSON.stringify(renderer.toJSON())).not.toContain('modality.file')
    expect(JSON.stringify(renderer.toJSON())).toContain('modality.image')
  })

  test('hides conversation-only capabilities for OCR models', () => {
    const providersOption = [
      { code: 'mistral', base_url: 'https://api.mistral.test' },
    ] as React.ComponentProps<typeof ModelDialog>['providers']
    const modelTypesOption = [{ code: 'ocr' }, { code: 'chat' }] as React.ComponentProps<typeof ModelDialog>['modelTypes']
    const renderer = render({ providers: providersOption, modelTypes: modelTypesOption })

    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'ocr' } }))
    selectProvider(renderer, 'mistral')

    // An OCR model is addressed with an image alone, so these switches are never
    // saved for it: showing them offered controls with no effect.
    const ocrTree = JSON.stringify(renderer.toJSON())
    expect(ocrTree).toContain('modality.image')
    expect(ocrTree).not.toContain('supportsFunctionCall')
    expect(ocrTree).not.toContain('supportsStreaming')
    expect(ocrTree).not.toContain('supportsJsonMode')

    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    const chatTree = JSON.stringify(renderer.toJSON())
    expect(chatTree).toContain('supportsFunctionCall')
    expect(chatTree).toContain('supportsStreaming')
    expect(chatTree).toContain('supportsJsonMode')
  })

  test('editing a saved OCR model never reintroduces a text input', async () => {
    const renderer = render({
      model: {
        id: 'ocr-1',
        name: 'Saved OCR',
        provider: 'mistral',
        model_id: 'mistral-ocr-latest',
        model_type: 'ocr',
        base_url: 'https://api.mistral.ai/v1',
        is_enabled: true,
        is_default: false,
        has_api_key: true,
        capabilities: { input_modalities: ['image', 'file'], output_modalities: ['text'] },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    const payload = updateModel.mock.calls.at(-1)?.[1] as {
      capabilities: { input_modalities: string[]; output_modalities: string[] }
    }
    // The API rejects a text input on an OCR model, and the dialog offers no way
    // to clear one, so editing must preserve exactly the declared modalities.
    expect(payload.capabilities.input_modalities).toEqual(['image', 'file'])
    expect(payload.capabilities.output_modalities).toEqual(['text'])
  })

  test('editing a saved OCR model keeps its generation settings', async () => {
    const renderer = render({
      model: {
        id: 'ocr-2',
        name: 'Saved OCR',
        provider: 'mistral',
        model_id: 'mistral-ocr-latest',
        model_type: 'ocr',
        base_url: 'https://api.mistral.ai/v1',
        is_enabled: true,
        is_default: false,
        has_api_key: true,
        default_params: { temperature: 0, max_tokens: 512 },
        capabilities: { input_modalities: ['image'], output_modalities: ['text'] },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))

    const payload = updateModel.mock.calls.at(-1)?.[1] as {
      default_params: Record<string, unknown>
    }
    // OCR renders no parameter inputs, so the values live in the extension JSON;
    // an edit must not drop the adapter's configured temperature or output cap.
    expect(payload.default_params).toMatchObject({ temperature: 0, max_tokens: 512 })
  })

  test('restores deepseek, moonshot, minimax, and openai_responses for embedding models', () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'embedding' } }))
    const spans = renderer.root.findAllByType('span')

    for (const code of ['deepseek', 'moonshot', 'minimax', 'openai_responses']) {
      expect(spans.some((span) => span.children.includes(`providers.${code}`))).toBe(true)
    }
  })

  test('clears unsupported reasoning effort when switching model id', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'google')
    change(renderer, 'name', 'Gemini')
    change(renderer, 'apiKey', 'secret')
    change(renderer, 'modelId', 'gemini-3-flash')

    selectValue(renderer, 'minimal')
    change(renderer, 'modelId', 'gemini-3.1-pro')

    const effortSelect = selects(renderer).find((candidate) =>
      candidate.findAllByType('option').some((option) => option.props.value === 'low'),
    )!
    expect(effortSelect.props.value).toBe('default')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      model_id: 'gemini-3.1-pro',
      config: null,
    }))
  })

  test('saves and tests a legacy model whose hidden reasoning effort has no options', async () => {
    const renderer = render({
      model: {
        id: 'legacy-1', name: 'Legacy', provider: 'custom', model_id: 'legacy-model', model_type: 'chat',
        base_url: 'https://gateway.example.test', is_enabled: true, is_default: false, has_api_key: true,
        default_params: { reasoning_effort: 'high' },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    expect(selects(renderer).some((select) =>
      select.findAllByType('option').some((option) => option.props.value === 'default'),
    )).toBe(false)

    const testButton = renderer.root.findByProps({ 'data-testid': 'admin-model-dialog-test-connection' })
    await act(async () => testButton.props.onClick())
    expect(testConnection).toHaveBeenCalledWith('legacy-1')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(updateModel).toHaveBeenCalledWith('legacy-1', expect.objectContaining({
      default_params: null,
      config: null,
    }))
  })

  test('keeps visible reasoning effort validation and its inline summary entry', async () => {
    const renderer = render({
      model: {
        id: 'google-1', name: 'Gemini', provider: 'google', model_id: 'gemini-3.1-pro', model_type: 'chat',
        base_url: 'https://api.google.test', is_enabled: true, is_default: false, has_api_key: true,
        default_params: { reasoning_effort: 'minimal' },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(updateModel).not.toHaveBeenCalled()
    const rendered = JSON.stringify(renderer.toJSON())
    expect(rendered).toContain('reasoningEffortUnsupported')
    expect(rendered.split('reasoningEffortUnsupported')).toHaveLength(2)

    await act(async () => buttonWithText(renderer, 'testConnection').props.onClick())
    expect(testConnection).not.toHaveBeenCalled()

    selectValue(renderer, 'low')
    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(updateModel).toHaveBeenCalledWith('google-1', expect.objectContaining({
      config: { thinking: { level: 'low' } },
    }))
  })

  test('uses discovered reasoning levels for the typed model id and clears unsupported effort', async () => {
    const renderer = render()
    discoverModels.mockResolvedValue({
      success: true,
      message: '2 models found',
      models: [
        { id: 'deepseek-flash', name: 'DeepSeek Flash', capabilities: { reasoning_effort_levels: ['low'] } },
        { id: 'deepseek-v4', name: 'DeepSeek V4', capabilities: { reasoning_effort_levels: ['high'] } },
      ],
    })
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'chat' } }))
    selectProvider(renderer, 'deepseek')
    change(renderer, 'apiKey', 'secret')

    await act(async () => {
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(() => resolve(), 450)
      await promise
    })

    change(renderer, 'modelId', 'deepseek-flash')
    expect(reasoningEffortSelect(renderer).findAllByType('option').map((option) => option.props.value))
      .toEqual(['default', 'none', 'low'])
    selectValue(renderer, 'low')
    expect(reasoningEffortSelect(renderer).props.value).toBe('low')

    change(renderer, 'modelId', 'deepseek-v4')
    expect(reasoningEffortSelect(renderer).findAllByType('option').map((option) => option.props.value))
      .toEqual(['default', 'none', 'high'])
    expect(reasoningEffortSelect(renderer).props.value).toBe('default')
  })

  test('uses saved model capabilities for reasoning levels when the current id matches', () => {
    const renderer = render({
      model: {
        id: 'deepseek-saved', name: 'Saved DeepSeek', provider: 'deepseek', model_id: 'deepseek-flash', model_type: 'chat',
        base_url: 'https://api.deepseek.test', is_enabled: true, is_default: false, has_api_key: true,
        default_params: { reasoning_effort: 'low' },
        capabilities: { reasoning_effort_levels: ['high'] },
      } as React.ComponentProps<typeof ModelDialog>['model'],
    })

    expect(reasoningEffortSelect(renderer).findAllByType('option').map((option) => option.props.value))
      .toEqual(['default', 'none', 'high'])
  })

  test('clears default base_url for pika text_to_video models', () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'text_to_video' } }))
    selectProvider(renderer, 'pika')

    expect(input(renderer, 'baseUrl').props.value).toBe('')
  })

  test('matches backend custom OpenAI image size support predicate', () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'text_to_image' } }))
    selectProvider(renderer, 'openai')

    for (const modelId of [
      'gpt-image-2',
      'gpt-image-2-preview',
      'gpt-image-2.5-preview',
      'gpt-image-2.6-sunburst',
    ]) {
      change(renderer, 'modelId', modelId)
      expect(renderer.root.findAll(
        (node) => node.type === 'input' && node.props.id === 'defaultImageSize',
      )).toHaveLength(1)
    }

    for (const modelId of [
      'gpt-image-2.5',
      'gpt-image-2.6',
      'gpt-image-2.7-preview',
      'gpt-image-1',
      'GPT-IMAGE-2',
    ]) {
      change(renderer, 'modelId', modelId)
      expect(renderer.root.findAll(
        (node) => node.type === 'input' && node.props.id === 'defaultImageSize',
      )).toHaveLength(0)
    }
  })

  test('gates extended OpenAI image quality per responses image_model rules', () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'text_to_image' } }))
    selectProvider(renderer, 'openai_responses')
    change(renderer, 'modelId', 'gpt-5')

    expect(imageQualityOptions(renderer)).toEqual(['low', 'medium', 'high', 'xhigh', 'max', 'auto'])

    change(renderer, 'defaultParamsExtensionImage', '{"image_model":"gpt-image-2.5-mini"}')
    expect(imageQualityOptions(renderer)).toEqual(['low', 'medium', 'high', 'xhigh', 'max', 'auto'])

    change(renderer, 'defaultParamsExtensionImage', '{"image_model":"gpt-image-2.6-flare"}')
    expect(imageQualityOptions(renderer)).toEqual(['low', 'medium', 'high', 'xhigh', 'max', 'auto'])

    change(renderer, 'defaultParamsExtensionImage', '{"image_model":"gpt-image-2.5"}')
    expect(imageQualityOptions(renderer)).toEqual(['low', 'medium', 'high', 'auto'])

    change(renderer, 'defaultParamsExtensionImage', '{"image_model":"gpt-image-1"}')
    expect(imageQualityOptions(renderer)).toEqual(['low', 'medium', 'high', 'auto'])
  })

  test('validates custom gpt-image-2 sizes on save and test connection', async () => {
    const renderer = render()
    act(() => modelTypeSelect(renderer).props.onChange({ target: { value: 'text_to_image' } }))
    selectProvider(renderer, 'openai')
    change(renderer, 'name', 'GPT Image 2')
    change(renderer, 'modelId', 'gpt-image-2.5-preview')
    change(renderer, 'apiKey', 'secret')
    change(renderer, 'defaultImageSize', '1000x1000')

    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(createModel).not.toHaveBeenCalled()
    expect(input(renderer, 'defaultImageSize').props['aria-invalid']).toBe(true)
    expect(JSON.stringify(renderer.toJSON())).toContain('invalidCustomImageSize')

    const testButton = renderer.root.findByProps({ 'data-testid': 'admin-model-dialog-test-connection' })
    await act(async () => testButton.props.onClick())
    expect(testModelConfig).not.toHaveBeenCalled()

    // Valid multiple-of-16 size within bounds clears error and saves cleanly
    change(renderer, 'defaultImageSize', '1536x1024')
    expect(input(renderer, 'defaultImageSize').props['aria-invalid']).toBe(false)
    await act(async () => renderer.root.findByType('form').props.onSubmit({ preventDefault() {} }))
    expect(createModel).toHaveBeenCalledWith(expect.objectContaining({
      default_params: { default_width: 1536, default_height: 1024 },
    }))
  })
})
