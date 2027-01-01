import { afterEach, expect, mock, test } from 'bun:test'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'

const defaultBotSettings = {
  bot_triggers_enabled: true,
  bot_trigger_max_active_per_user: 10,
  bot_trigger_min_interval_seconds: 900,
  bot_trigger_default_interval_seconds: 1800,
  bot_trigger_sweep_batch_size: 50,
  bot_trigger_sweep_concurrency: 5,
  bot_trigger_inactive_pause_days: 30,
  bot_trigger_inactive_grace_hours: 24,
  bot_trigger_scripts_enabled: true,
  bot_trigger_script_timeout_seconds: 10,
  bot_trigger_script_allow_network: false,
  bot_trigger_script_max_code_chars: 10000,
}
const getBot = mock(() => Promise.resolve(defaultBotSettings))
const updateBot = mock(() => Promise.resolve({}))
let canUpdate = true

mock.module('@/lib/i18n', () => ({ useTranslations: () => (key: string) => key }))
mock.module('sonner', () => ({ toast: { success: mock(() => {}), error: mock(() => {}) } }))
mock.module('lucide-react', () => ({
  Loader2: () => null,
  HelpCircle: () => null,
  Bot: () => null,
}))
mock.module('@/components/ui/card', () => ({
  Card: ({ children }: React.PropsWithChildren) => <section>{children}</section>,
  CardContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  CardDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>,
  CardHeader: ({ children }: React.PropsWithChildren) => <header>{children}</header>,
  CardTitle: ({ children }: React.PropsWithChildren) => <h2>{children}</h2>,
}))
type SwitchProps = React.InputHTMLAttributes<HTMLInputElement> & {
  onCheckedChange?: (checked: boolean) => void
}
mock.module('@/components/ui/switch', () => ({
  Switch: ({ onCheckedChange, ...props }: SwitchProps) => (
    <input
      {...props}
      type="checkbox"
      onChange={(event) => onCheckedChange?.(event.currentTarget.checked)}
    />
  ),
}))
mock.module('@/components/ui/number-input', () => ({
  NumberInput: ({ onChange, ...props }: { onChange?: (val: number | '') => void; [k: string]: unknown }) => (
    <input
      {...props}
      onChange={(event) => {
        const raw = (event.currentTarget as HTMLInputElement).value
        onChange?.(raw === '' ? '' : Number(raw))
      }}
    />
  ),
}))
mock.module('@/components/ui/label', () => ({
  Label: ({ children }: React.PropsWithChildren) => <label>{children}</label>,
}))
mock.module('@/components/ui/field', () => ({
  FieldError: ({ children }: React.PropsWithChildren) => (children ? <p role="alert">{children}</p> : null),
}))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  TooltipTrigger: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
  TooltipContent: ({ children }: React.PropsWithChildren) => <div data-tooltip>{children}</div>,
}))
mock.module('@/components/ui/button', () => ({
  Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
}))
mock.module('@/components/ui/skeleton', () => ({ Skeleton: () => <div /> }))
mock.module('@/lib/api/admin/site-settings', () => ({
  siteSettingsApi: {
    getBot,
    updateBot,
  },
}))
mock.module('@/components/permission-guard', () => ({
  useCanPerform: () => ({ canPerform: () => canUpdate }),
}))

const { default: SiteSettingsBotPage } = await import('./page')

async function flush() {
  await Promise.resolve()
  await Promise.resolve()
}

// oxlint-disable-next-line typescript/no-redundant-type-constituents
let renderer: ReactTestRenderer | undefined

afterEach(() => {
  if (renderer) {
    renderer.unmount()
    renderer = undefined
  }
  getBot.mockReset()
  updateBot.mockReset()
  getBot.mockImplementation(() => Promise.resolve(defaultBotSettings))
  updateBot.mockImplementation(() => Promise.resolve({}))
  canUpdate = true
})

test('loads bot settings and saves updated values', async () => {
  await act(async () => {
    renderer = create(<SiteSettingsBotPage />)
    await flush()
  })

  const maxActiveInput = renderer!.root.findByProps({ id: 'bot-max-active' })
  await act(async () => {
    maxActiveInput.props.onChange(20)
  })
  const saveButton = renderer!.root
    .findAllByType('button')
    .find((node) => node.children.includes('saveChanges'))!
  await act(async () => {
    await saveButton.props.onClick()
  })

  expect(getBot).toHaveBeenCalledTimes(1)
  expect(updateBot).toHaveBeenCalledWith({
    ...defaultBotSettings,
    bot_trigger_max_active_per_user: 20,
  })
  const tooltips = renderer!.root.findAllByProps({ 'data-tooltip': true })
  expect(tooltips).toHaveLength(12)
})

test('blocks save when default interval is below minimum interval', async () => {
  await act(async () => {
    renderer = create(<SiteSettingsBotPage />)
    await flush()
  })

  const defaultInput = renderer!.root.findByProps({ id: 'bot-default-interval' })
  await act(async () => {
    defaultInput.props.onChange(300)
  })
  const saveButton = renderer!.root
    .findAllByType('button')
    .find((node) => node.children.includes('saveChanges'))!
  await act(async () => {
    await saveButton.props.onClick()
  })

  expect(updateBot).not.toHaveBeenCalled()
  const alert = renderer!.root.findByProps({ role: 'alert' })
  expect(alert.children).toContain('botSettings.defaultBelowMin')
})

test('links hints to inputs and clears cross-field error when min changes', async () => {
  await act(async () => {
    renderer = create(<SiteSettingsBotPage />)
    await flush()
  })

  const minInput = renderer!.root.findByProps({ id: 'bot-min-interval' })
  expect(minInput.props['aria-describedby']).toBe('bot-min-interval-hint')
  expect(
    renderer!.root.findByProps({ id: 'bot-min-interval-hint' }).children.join(''),
  ).toBe('botSettings.minIntervalSecondsHint')

  const defaultInput = renderer!.root.findByProps({ id: 'bot-default-interval' })
  await act(async () => {
    defaultInput.props.onChange(300)
  })
  const saveButton = renderer!.root
    .findAllByType('button')
    .find((node) => node.children.includes('saveChanges'))!
  await act(async () => {
    await saveButton.props.onClick()
  })
  expect(renderer!.root.findByProps({ role: 'alert' }).children).toContain(
    'botSettings.defaultBelowMin',
  )

  await act(async () => {
    renderer!.root.findByProps({ id: 'bot-min-interval' }).props.onChange(200)
  })
  expect(renderer!.root.findAllByProps({ role: 'alert' })).toHaveLength(0)
})

test('hides save button without update permission', async () => {
  canUpdate = false
  await act(async () => {
    renderer = create(<SiteSettingsBotPage />)
    await flush()
  })

  expect(
    renderer!.root
      .findAllByType('button')
      .filter((node) => node.children.includes('saveChanges'))
  ).toHaveLength(0)
})
