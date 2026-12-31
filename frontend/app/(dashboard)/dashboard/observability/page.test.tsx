import { afterEach, beforeEach, expect, mock, test } from 'bun:test'
import { setTimeout as scheduleTimeout, clearTimeout as cancelTimeout } from 'node:timers'
import React from 'react'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import { format } from 'date-fns'
import { enUS, zhCN } from 'date-fns/locale'
import type { DateRange } from 'react-day-picker'
import type { DependenciesResponse, InfrastructureResponse, SummaryResponse } from '@/lib/api/admin/observability'
import enDashboard from '@/i18n/en/dashboard.json'
import zhDashboard from '@/i18n/zh/dashboard.json'
const agentRunStatuses = ['queued', 'running', 'stopping', 'completing', 'completed', 'stopped', 'failed', 'interrupted', 'waiting'] as const
let instanceLocale: 'en' | 'zh' | null = null
let canManageObservability = true
const translate = Object.assign((key: string) => {
  if (instanceLocale && (key.startsWith('infrastructure.') || key.startsWith('periods.') || key.startsWith('customRange.') || key === 'status.stale' || key === 'status.offline' || key === 'status.healthy')) {
    const messages = instanceLocale === 'en' ? enDashboard : zhDashboard
    return key.split('.').reduce<unknown>((value, part) => (value as Record<string, unknown>)[part], messages.dashboard.observability) as string
  }
  return key
}, { has: (key: string) => key !== 'status.future_state' })

const meta: DependenciesResponse['meta'] = { window_start: '2026-10-08T10:00:00Z', window_end: '2026-10-08T11:00:00Z', sampled_at: '2026-10-08T11:00:00Z', period: '1h', state: 'fresh', sample_count: 4 }
const run = { run_id: 'failed-run', source: 'agent', resource_id: 'agent-1', resource_name: 'Support agent', team_id: 'team-1', team_name: 'Support', status: 'failed', submitted_at: '2026-10-08T10:30:00Z', started_at: '2026-10-08T10:30:01Z', message_started_at: null, worker_bootstrap_ms: null, finished_at: '2026-10-08T10:30:03Z', queue_duration_ms: 1000, execution_duration_ms: 2000, total_duration_ms: 3000, first_token_ms: null, total_tokens: 22, error_category: 'provider', error_code: 'UPSTREAM', trace_available: true, trace_complete: true }
const alert = { id: 'alert-1', rule_id: 'rule-1', kind: 'failure_rate', severity: 'critical', title: 'Failure rate elevated', detail: 'Agent failures exceeded threshold.', affected_count: 3, status: 'active', opened_at: '2026-10-08T10:45:00Z', resolved_at: null, acknowledged_at: null, silenced_until: null }
const getSummary = mock(async () => ({ meta, agents: { submitted: 4, completed: 3, failed: 1, success_rate: 0.75, p50_ms: 900, p95_ms: 1800, first_token_p95_ms: 400, tokens: 150 }, workflows: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, tokens: 0 }, trend: [{ bucket: '2026-10-08T10:30:00Z', submitted: 4, completed: 3, failed: 1, tokens: 150, p95_ms: 1800, first_token_p95_ms: 400 }], issues: [] }))
const getRuns = mock(async () => ({ items: [run], next_cursor: 'opaque-cursor', meta }))
const getDependencies = mock(async (): Promise<DependenciesResponse> => ({ meta, models: [{ id: 'model-1', name: 'gpt-test', provider: 'custom', provider_display_name: 'Test gateway', requests: 4, completed: 3, failed: 1, success_rate: 0.75, p50_ms: 500, p95_ms: 900, first_token_p95_ms: 250, tokens: 80, sample_count: 4 }], tools: [], retrieval: [] }))
const getQueues = mock(async () => ({ meta, workers: [{ worker_id: 'agent-worker-1', status: 'healthy', queues: ['agent', 'sandbox-1'], last_heartbeat: '2026-10-08T10:59:00Z', active_tasks: 1, reserved_tasks: null, scheduled_tasks: 0 }], queues: [{ name: 'agent', consumers: 1, pending: 2, oldest_wait_ms: 400, observed_at: '2026-10-08T11:00:00Z', state: 'healthy', trend: [{ bucket: '2026-10-08T10:59:00Z', pending: 1 }, { bucket: '2026-10-08T11:00:00Z', pending: 2 }] }] }))
const getInfrastructure = mock(async (): Promise<InfrastructureResponse> => ({ meta, instances: [{ instance_id: 'api-1', name: 'API east', role: 'api', metric_scope: 'host', cpu_percent: 27.5, memory_percent: null, observed_at: '2026-10-08T11:00:00Z', state: 'healthy' }], dependencies: [], slow_queries: { available: false, reset_at: null, items: [] } }))
const getAlerts = mock(async () => ({ items: [alert], next_cursor: null, meta }))
const getAlertRules = mock(async () => ([{ id: 'rule-1', name: 'Failure rate', threshold: 0.5, enabled: true, evaluation_window_seconds: 300, recovery_window_seconds: 600, updated_at: null }]))
const acknowledgeAlert = mock(async () => alert)
const silenceAlert = mock(async () => alert)
const updateAlertRule = mock(async () => ({ id: 'rule-1', name: 'Failure rate', threshold: 0.7, enabled: true, evaluation_window_seconds: 300, recovery_window_seconds: 600, updated_at: null }))
const replace = mock<(url: string, options: { scroll: boolean }) => void>(() => {})
const push = mock<(url: string) => void>(() => {})
let params = new URLSearchParams('tab=overview&keep=retained')

Object.assign(globalThis, {
  window: { setInterval: () => 1, clearInterval: () => {}, setTimeout: (callback: () => void, delay = 0) => scheduleTimeout(callback, delay), clearTimeout: (timer: NodeJS.Timeout) => cancelTimeout(timer) },
  document: { visibilityState: 'visible', addEventListener: () => {}, removeEventListener: () => {} },
})

mock.module('@/lib/i18n', () => ({ useLocale: () => instanceLocale ?? 'en', useTranslations: () => translate }))
mock.module('@/lib/navigation', () => ({ usePathname: () => '/dashboard/observability', useRouter: () => ({ replace, push }), useSearchParams: () => params }))
mock.module('lucide-react', () => {
  const Icon = () => null
  return { Activity: Icon, AlertTriangle: Icon, Bell: Icon, Boxes: Icon, CalendarIcon: Icon, Check: Icon, CheckCircle2: Icon, ChevronDown: Icon, ChevronRight: Icon, Clock3: Icon, Coins: Icon, Database: Icon, ExternalLink: Icon, Gauge: Icon, Loader2: Icon, RefreshCw: Icon, Search: Icon, Server: Icon, Workflow: Icon }
})
mock.module('recharts', () => {
  const Chart = ({ children }: React.PropsWithChildren) => <div>{children}</div>
  const Leaf = () => null
  return { Area: Leaf, AreaChart: Chart, Bar: Leaf, BarChart: Chart, CartesianGrid: Leaf, ComposedChart: Chart, Legend: Leaf, Line: Leaf, LineChart: Chart, ResponsiveContainer: Chart, Tooltip: Leaf, XAxis: Leaf, YAxis: Leaf }
})
mock.module('@/components/auth/permission-guard', () => ({ RoutePermissionGuard: ({ children }: React.PropsWithChildren) => <>{children}</> }))
mock.module('@/hooks/use-permissions', () => ({ usePermissions: () => ({ hasPermission: (permission: string) => permission === 'admin:observability:manage' && canManageObservability }) }))
mock.module('@/components/layout/header', () => ({ Header: () => <header /> }))
mock.module('@/components/ui/badge', () => ({ Badge: ({ children }: React.PropsWithChildren) => <span>{children}</span> }))
mock.module('@/components/ui/button', () => ({ Button: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => <button {...props}>{children}</button> }))
mock.module('@/components/ui/card', () => ({ Card: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>, CardContent: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>, CardDescription: ({ children }: React.PropsWithChildren) => <p>{children}</p>, CardHeader: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>, CardTitle: ({ children }: React.PropsWithChildren) => <h2>{children}</h2> }))
mock.module('@/components/ui/field', () => ({ Field: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div>, FieldLabel: ({ children, ...props }: React.LabelHTMLAttributes<HTMLLabelElement>) => <label {...props}>{children}</label> }))
mock.module('@/components/ui/data-table-faceted-filter', () => ({ DataTableFacetedFilter: ({ title, selectedValues, onSelectionChange }: { title: string; selectedValues: Set<string>; onSelectionChange: (values: Set<string>) => void }) => <button type="button" data-facet={title} data-selected={Array.from(selectedValues).join(',')} onSelectionChange={onSelectionChange}>{title}</button> }))
const RangePopoverContext = React.createContext<{ open: boolean; onOpenChange: (open: boolean) => void }>({ open: false, onOpenChange: () => {} })
mock.module('@/components/ui/popover', () => ({
  Popover: ({ children, open, onOpenChange }: React.PropsWithChildren<{ open: boolean; onOpenChange: (open: boolean) => void }>) => <RangePopoverContext.Provider value={{ open, onOpenChange }}>{children}</RangePopoverContext.Provider>,
  PopoverTrigger: ({ children, render }: React.PropsWithChildren<{ render: React.ReactElement<React.ButtonHTMLAttributes<HTMLButtonElement>> }>) => {
    const { open, onOpenChange } = React.useContext(RangePopoverContext)
    return React.cloneElement(render, { onClick: () => onOpenChange(!open) }, children)
  },
  PopoverContent: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => {
    const { open, onOpenChange } = React.useContext(RangePopoverContext)
    return open ? <div data-range-popover {...props}><button aria-label="dismiss-range" onClick={() => onOpenChange(false)} />{children}</div> : null
  },
}))
const MockCalendar: React.FC<{ selected?: DateRange; onSelect: (range?: DateRange) => void; defaultMonth?: Date; numberOfMonths: number; locale: { code?: string } }> = () => <div data-calendar-range />
mock.module('@/components/ui/calendar', () => ({ Calendar: MockCalendar }))
mock.module('@/components/ui/tabs', () => ({ Tabs: ({ children }: React.PropsWithChildren) => <div>{children}</div>, TabsList: ({ children }: React.PropsWithChildren) => <div>{children}</div>, TabsTrigger: ({ children }: React.PropsWithChildren<{ value: string }>) => <button>{children}</button> }))
mock.module('@/components/ui/tooltip', () => ({
  Tooltip: ({ children }: React.PropsWithChildren) => <>{children}</>,
  TooltipTrigger: ({ children, render }: React.PropsWithChildren<{ render?: React.ReactElement }>) =>
    render ? React.cloneElement(render, {}, children) : <span>{children}</span>,
  TooltipContent: ({ children }: React.PropsWithChildren) => <span>{children}</span>,
}))

mock.module('@/components/ui/input', () => ({
  Input: (props: React.InputHTMLAttributes<HTMLInputElement>) => <input {...props} />,
}))
mock.module('@/components/ui/select', () => ({
  Select: ({ children, value, onValueChange }: React.PropsWithChildren<{ value?: string | number | null; onValueChange?: (value: string) => void }>) => (
    <div data-select-root data-selected-value={value == null ? '' : String(value)} onValueChange={onValueChange}>{children}</div>
  ),
  SelectTrigger: ({ children, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button data-slot="select-trigger" {...props}>{children}</button>
  ),
  SelectValue: ({ children }: React.PropsWithChildren) => (
    <span data-slot="select-value">{children}</span>
  ),
  SelectContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectItem: ({ children, value, onClick }: React.PropsWithChildren<{ value: string; onClick?: () => void }>) => (
    <div role="option" aria-selected={false} data-value={value} onClick={onClick}>{children}</div>
  ),
}))
mock.module('@/lib/chart-theme', () => ({ CHART_AXIS_COLOR: '#666', CHART_COLOR_ORDER: ['#123', '#456'], CHART_GRID_COLOR: '#ddd', CHART_HOVER_CURSOR: {}, CHART_SEMANTIC_COLORS: { uncachedInput: '#123', cacheRead: '#10b981', completion: '#789', cacheHitRate: '#059669', latencyP95: '#f97316', latencyP50: '#38bdf8', firstToken: '#8b5cf6' }, CHART_TOOLTIP_STYLE: {} }))
mock.module('@/lib/utils', () => ({ formatTime: () => '11:00', cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }))
mock.module('@/lib/api/admin/observability', () => ({ observabilityApi: { getSummary, getRuns, getDependencies, getQueues, getInfrastructure, getAlerts, getAlertRules, acknowledgeAlert, silenceAlert, updateAlertRule } }))

// Import after registering mocks so the page exercises its real state and effects against deterministic service/UI boundaries.
const { default: ObservabilityPage } = await import('./page')
globalThis.IS_REACT_ACT_ENVIRONMENT = true

async function render() {
  let renderer: ReactTestRenderer
  await act(async () => { renderer = create(<ObservabilityPage />) })
  return renderer!
}

beforeEach(() => {
  params = new URLSearchParams('tab=overview&keep=retained')
  instanceLocale = null
  canManageObservability = true
})

afterEach(() => {
  mock.clearAllMocks()
})

test('localizes every persisted agent run status in both locales', () => {
  for (const status of agentRunStatuses) {
    expect(enDashboard.dashboard.observability.status[status]).toBeTruthy()
    expect(zhDashboard.dashboard.observability.status[status]).toBeTruthy()
  }
})

test('renders the completing label and falls back safely for an unknown status', async () => {
  params = new URLSearchParams('tab=runs&period=24h')
  getRuns.mockResolvedValueOnce({
    items: [{ ...run, status: 'completing' }, { ...run, run_id: 'future-run', status: 'future_state' }],
    next_cursor: null,
    meta,
  })
  const renderer = await render()
  const labels = renderer.root.findAllByType('span').map((node) => node.children.join(''))
  expect(labels).toContain('status.completing')
  expect(labels).toContain('future_state')
  act(() => renderer.unmount())
})


test('opens the labeled range field with current window dates and only three footer presets', async () => {
  const renderer = await render()
  expect(renderer.root.findAllByType('label').find((node) => node.props.htmlFor === 'obs-range')!.children).toContain('filters.period')
  expect(rangeTrigger(renderer).children).toContain('periods.1h')
  expect(renderer.root.findAllByProps({ 'aria-label': 'filters.period' })).toHaveLength(0)
  openRange(renderer)
  expect(calendar(renderer).props.selected.from.toISOString()).toBe(new Date(meta.window_start).toISOString())
  expect(calendar(renderer).props.selected.to.toISOString()).toBe(new Date(meta.window_end).toISOString())
  expect(calendar(renderer).props.defaultMonth.toISOString()).toBe(new Date(meta.window_start).toISOString())
  expect(calendar(renderer).props.numberOfMonths).toBe(2)
  expect(calendar(renderer).props.mode).toBe('range')
  const footer = rangePopover(renderer).findAllByType('div').find((node) => node.props.className === 'space-y-2 border-t p-4')!
  expect(footer.findAllByType('button').map((node) => node.children.join(''))).toEqual(['periods.15m', 'periods.1h', 'periods.24h'])
  expect(getSummary).toHaveBeenCalledTimes(1)
  expect(replace).not.toHaveBeenCalled()
  act(() => renderer.unmount())
})

test('applies team filter changes only on submit and preserves unrelated URL parameters', async () => {
  const renderer = await render()
  expect(getSummary).toHaveBeenCalledWith({ period: '1h', team_id: undefined })
  const teamInput = renderer.root.findByProps({ id: 'obs-team' })
  act(() => teamInput.props.onChange({ target: { value: 'team-2' } }))
  expect(replace).not.toHaveBeenCalled()
  expect(getSummary).toHaveBeenCalledTimes(1)
  const teamForm = renderer.root.findByType('form')
  await act(async () => { teamForm.props.onSubmit({ preventDefault: () => {} }); await Promise.resolve() })
  expect(replace).toHaveBeenCalledWith('/dashboard/observability?tab=overview&keep=retained&team_id=team-2', { scroll: false })
  act(() => renderer.unmount())
})


test('navigates to the direct run inspector route and keeps cursor paging on the list', async () => {
  params = new URLSearchParams('tab=runs&period=24h')
  getRuns.mockImplementationOnce(async () => ({ items: [run], next_cursor: 'opaque-cursor', meta }))
  getRuns.mockImplementationOnce(async () => ({ items: [], next_cursor: null, meta }))
  const renderer = await render()
  expect(getRuns).toHaveBeenCalledWith(expect.objectContaining({ period: '24h', cursor: undefined, limit: 25 }))
  const row = renderer.root.findAllByType('tr')[1]
  act(() => row.props.onClick())
  expect(push).toHaveBeenCalledWith('/dashboard/observability/runs/agent/failed-run?tab=runs&period=24h')
  const loadMore = renderer.root.findAllByType('button').find((button) => button.children.includes('actions.loadMore'))
  expect(loadMore).toBeDefined()
  await act(async () => { loadMore!.props.onClick(); await Promise.resolve() })
  expect(getRuns).toHaveBeenNthCalledWith(2, expect.objectContaining({ cursor: 'opaque-cursor', limit: 25 }))
  act(() => renderer.unmount())
})

test('acknowledges an active alert and reloads the event list', async () => {
  params = new URLSearchParams('tab=alerts')
  const renderer = await render()
  const acknowledge = renderer.root.findAllByType('button').find((button) => button.children.includes('alerts.acknowledge'))
  expect(acknowledge).toBeDefined()
  await act(async () => { acknowledge!.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(acknowledgeAlert).toHaveBeenCalledWith('alert-1')
  expect(getAlerts).toHaveBeenCalledTimes(2)
  act(() => renderer.unmount())
})

test('silences incidents and saves threshold plus evaluation and recovery windows', async () => {
  params = new URLSearchParams('tab=alerts')
  const renderer = await render()
  const silence = renderer.root.findAllByType('button').find((button) => button.children.includes('alerts.silence'))
  expect(silence).toBeDefined()
  await act(async () => { silence!.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(silenceAlert).toHaveBeenCalledWith('alert-1', 3600)

  const evaluation = renderer.root.findByProps({ 'aria-label': 'alerts.evaluationWindow' })
  const recovery = renderer.root.findByProps({ 'aria-label': 'alerts.recoveryWindow' })
  const threshold = renderer.root.findAllByType('input').find((input) => input.props.type === 'number' && input.props.min === '0')
  expect(threshold?.props.max).toBe('1')
  expect(evaluation.props.min).toBe('60')
  expect(evaluation.props.max).toBe('604800')
  expect(recovery.props.min).toBe('60')
  expect(recovery.props.max).toBe('604800')
  act(() => { evaluation.props.onChange({ target: { value: '600' } }); recovery.props.onChange({ target: { value: '900' } }) })
  const save = renderer.root.findAllByType('button').find((button) => button.children.includes('actions.save'))
  expect(save).toBeDefined()
  await act(async () => { save!.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(updateAlertRule).toHaveBeenCalledWith('rule-1', { threshold: 0.5, enabled: true, evaluation_window_seconds: 600, recovery_window_seconds: 900 })
  act(() => renderer.unmount())
})
test('hides alert mutation controls for read-only observers', async () => {
  params = new URLSearchParams('tab=alerts')
  canManageObservability = false
  const renderer = await render()
  expect(renderer.root.findAllByType('button').some((button) => button.children.includes('alerts.acknowledge'))).toBe(false)
  expect(renderer.root.findAllByType('button').some((button) => button.children.includes('alerts.silence'))).toBe(false)
  expect(renderer.root.findAllByProps({ 'aria-label': 'alerts.silenceDuration' })).toHaveLength(0)
  expect(renderer.root.findAllByProps({ 'aria-label': 'alerts.evaluationWindow' })).toHaveLength(0)
  act(() => renderer.unmount())
})


test('does not start a queued view request after unmount', async () => {
  const renderer = await render()
  const pending = Promise.withResolvers<Awaited<ReturnType<typeof getSummary>>>()
  getSummary.mockImplementationOnce(() => pending.promise)
  const refresh = renderer.root.findAllByType('button').find((button) => button.children.includes('actions.refresh'))

  act(() => refresh!.props.onClick())
  expect(getSummary).toHaveBeenCalledTimes(2)

  params = new URLSearchParams('tab=runs')
  act(() => renderer.update(<ObservabilityPage />))
  expect(getRuns).not.toHaveBeenCalled()
  act(() => renderer.unmount())

  const browserWindow = window as unknown as {
    setTimeout: (callback: () => void, delay?: number) => number
  }
  const originalSetTimeout = browserWindow.setTimeout
  let deferredReload: (() => void) | undefined
  browserWindow.setTimeout = (callback) => { deferredReload = callback; return 1 }
  try {
    pending.resolve({ meta, agents: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, first_token_p95_ms: null, tokens: 0 }, workflows: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, tokens: 0 }, trend: [], issues: [] })
    await Promise.resolve()
    await Promise.resolve()
    expect(deferredReload).toBeUndefined()
    expect(getRuns).not.toHaveBeenCalled()
  } finally {
    browserWindow.setTimeout = originalSetTimeout
  }

  expect(getRuns).not.toHaveBeenCalled()
})


test('marks unresolved model metadata unavailable instead of displaying its UUID', async () => {
  params = new URLSearchParams('tab=dependencies')
  const missingId = 'ab4d78cd-07c5-4e59-b33e-e0a28aba0417'
  getDependencies.mockResolvedValueOnce({
    meta,
    models: [{ id: missingId, name: '', provider: null, provider_display_name: null, requests: 4, completed: 3, failed: 1, success_rate: 0.75, p50_ms: 500, p95_ms: 900, first_token_p95_ms: 250, tokens: 80, sample_count: 4 }],
    tools: [], retrieval: [],
  })
  const renderer = await render()
  const labels = renderer.root.findAllByType('strong').map((node) => node.children.join(''))
  expect(labels).toContain('status.unavailable')
  expect(labels).not.toContain(missingId)
  act(() => renderer.unmount())
})

for (const locale of ['en', 'zh'] as const) {
  test(`shows multiple API instances and distinguishes retained host samples in ${locale}`, async () => {
    instanceLocale = locale
    params = new URLSearchParams('tab=infrastructure')
    const messages = (locale === 'en' ? enDashboard : zhDashboard).dashboard.observability
    const states = ['healthy', 'stale', 'offline'] as const
    getInfrastructure.mockResolvedValueOnce({
      meta,
      instances: states.map((state, index) => ({ instance_id: `api-${index}`, name: `API region ${index}`, role: 'api', metric_scope: 'host', cpu_percent: 27.5 + index, memory_percent: null, observed_at: `2026-10-08T10:5${index}:00Z`, state })),
      dependencies: [], slow_queries: { available: false, reset_at: null, items: [] },
    })
    const renderer = await render()
    for (const [index, state] of states.entries()) {
      const card = renderer.root.findAllByType('article').find((node) => node.props['aria-label'] === `API region ${index}`)!
      expect(card.findAllByType('span').some((node) => node.children.includes(`api-${index}`))).toBe(true)
      expect(card.findAllByType('span').some((node) => node.children.includes(messages.status[state]))).toBe(true)
      const paragraphs = card.findAllByType('p').map((node) => node.children.join(''))
      expect(paragraphs.some((text) => text.includes(messages.infrastructure.scope.host))).toBe(true)
      expect(paragraphs.some((text) => text.includes(messages.infrastructure.lastObservedAt))).toBe(true)
      expect(paragraphs.includes(messages.infrastructure.retainedSample)).toBe(state !== 'healthy')
      expect(card.findAllByType('span').some((node) => node.children.join('').includes(`${27.5 + index}%`))).toBe(true)
    }
    act(() => renderer.unmount())
  })
}
test('renders healthy and unavailable queues with worker fallbacks and pending trends', async () => {
  params = new URLSearchParams('tab=queues')
  getQueues.mockResolvedValueOnce({
    meta,
    workers: [
      { worker_id: 'worker-healthy', status: 'healthy', queues: ['agent', 'workflow'], last_heartbeat: '2026-10-08T10:59:00Z', active_tasks: 2, reserved_tasks: null, scheduled_tasks: 1 },
      { worker_id: 'worker-unavailable', status: 'offline', queues: [], last_heartbeat: null, active_tasks: null, reserved_tasks: 0, scheduled_tasks: null },
    ],
    queues: [
      { name: 'agent', consumers: 2, pending: 3, oldest_wait_ms: 1200, observed_at: '2026-10-08T11:00:00Z', state: 'healthy', trend: [{ bucket: '2026-10-08T10:59:00Z', pending: 1 }, { bucket: '2026-10-08T11:00:00Z', pending: 3 }] },
      { name: 'offline-queue', consumers: null, pending: null, oldest_wait_ms: null, observed_at: null, state: 'unavailable', trend: [] },
    ],
  })
  const renderer = await render()
  expect(getQueues).toHaveBeenCalledTimes(1)
  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('worker-healthy')
  expect(text).toContain('agent, workflow')
  expect(text).toContain('worker-unavailable')
  expect(text).toContain('offline')
  expect(text).toContain('queues.lastHeartbeat')
  expect(text).toContain('—')
  expect(text).toContain('status.healthy')
  expect(text).toContain('queues.consumers')
  expect(text).toContain('queues.pending')
  expect(text).toContain('queues.oldestWait')
  expect(text).toContain('queues.observedAt')
  expect(renderer.root.findAllByProps({ 'aria-label': 'queues.pendingTrend' })).toHaveLength(1)
  expect(text).toContain('states.noSamples')
  act(() => renderer.unmount())
})

test('renders dependency samples, provider labels, nullable metrics, and empty groups', async () => {
  params = new URLSearchParams('tab=dependencies')
  getDependencies.mockResolvedValueOnce({
    meta,
    models: [{ id: 'model-2', name: 'Model two', provider: 'custom', provider_display_name: 'Gateway North', requests: 4, completed: 3, failed: 1, success_rate: null, p50_ms: null, p95_ms: 900, first_token_p95_ms: null, tokens: 80, sample_count: null }],
    tools: [{ name: 'web-search', requests: 2, completed: 2, failed: 0, success_rate: 1, p50_ms: 10, p95_ms: 20, first_token_p95_ms: null, tokens: null, sample_count: 2 }],
    retrieval: [],
  })
  const renderer = await render()
  expect(getDependencies).toHaveBeenCalledWith({ period: '1h', team_id: undefined })
  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('Model two')
  expect(text).toContain('Gateway North')
  expect(text).toContain('dependencies.samples')
  expect(text).toContain('dependencies.successRate')
  expect(text).toContain('dependencies.p50')
  expect(text).toContain('dependencies.firstTokenP95')
  expect(text).toContain('—')
  expect(text).toContain('web-search')
  expect(text).toContain('dependencies.tokens')
  expect(text).toContain('dependencies.retrieval')
  expect(text).toContain('states.noSamples')
  act(() => renderer.unmount())
})

test('filters alert events, ignores an empty status selection, and reports mutation failures', async () => {
  params = new URLSearchParams('tab=alerts')
  const renderer = await render()
  const statusSelect = renderer.root.findAllByProps({ 'data-select-root': true }).find((node) => node.findAllByProps({ 'aria-label': 'filters.alertStatus' }).length > 0)!
  expect(statusSelect.props['data-selected-value']).toBe('active')
  act(() => statusSelect.props.onValueChange('resolved'))
  await act(async () => { await Promise.resolve() })
  expect(getAlerts).toHaveBeenLastCalledWith({ status: 'resolved', limit: 25, cursor: undefined })
  expect(renderer.root.findAllByType('strong').some((node) => node.children.includes('Failure rate elevated'))).toBe(true)

  const updatedStatusSelect = renderer.root.findAllByProps({ 'data-select-root': true }).find((node) => node.findAllByProps({ 'aria-label': 'filters.alertStatus' }).length > 0)!
  const requestCount = getAlerts.mock.calls.length
  act(() => updatedStatusSelect.props.onValueChange(''))
  act(() => updatedStatusSelect.props.onValueChange(null as unknown as string))
  expect(getAlerts).toHaveBeenCalledTimes(requestCount)

  acknowledgeAlert.mockRejectedValueOnce(new Error('acknowledge failed'))
  const acknowledge = renderer.root.findAllByType('button').find((button) => button.children.includes('alerts.acknowledge'))!
  await act(async () => { acknowledge.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(renderer.root.findByProps({ role: 'alert' }).findAllByType('span').some((node) => node.children.includes('states.errorDescription'))).toBe(true)
  act(() => renderer.unmount())
})

test('shows empty alerts for read-only users and surfaces rule-save failures for managers', async () => {
  params = new URLSearchParams('tab=alerts')
  canManageObservability = false
  getAlerts.mockResolvedValueOnce({ items: [], next_cursor: null, meta })
  const readOnly = await render()
  expect(getAlerts).toHaveBeenCalledWith({ status: 'active', limit: 25, cursor: undefined })
  expect(readOnly.root.findAll((node) => typeof node.type === 'string').some((node) => node.children.includes('alerts.noEvents'))).toBe(true)
  expect(readOnly.root.findAllByType('button').some((button) => button.children.includes('alerts.acknowledge') || button.children.includes('actions.save'))).toBe(false)
  act(() => readOnly.unmount())

  canManageObservability = true
  const manager = await render()
  updateAlertRule.mockRejectedValueOnce(new Error('save failed'))
  const evaluation = manager.root.findByProps({ 'aria-label': 'alerts.evaluationWindow' })
  act(() => evaluation.props.onChange({ target: { value: '600' } }))
  const save = manager.root.findAllByType('button').find((button) => button.children.includes('actions.save'))!
  await act(async () => { save.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(updateAlertRule).toHaveBeenCalledWith('rule-1', { threshold: 0.5, enabled: true, evaluation_window_seconds: 600, recovery_window_seconds: 600 })
  expect(manager.root.findByProps({ role: 'alert' }).findAllByType('span').some((node) => node.children.includes('states.errorDescription'))).toBe(true)
  act(() => manager.unmount())
})
test('loads another alert event page when the user requests more', async () => {
  params = new URLSearchParams('tab=alerts')
  getAlerts.mockImplementationOnce(async () => ({ items: [alert], next_cursor: 'alert-cursor', meta }))
  getAlerts.mockImplementationOnce(async () => ({ items: [{ ...alert, id: 'alert-2', title: 'Workflow failures elevated' }], next_cursor: null, meta }))
  const renderer = await render()
  const loadMore = renderer.root.findAllByType('button').find((button) => button.children.includes('actions.loadMore'))!
  expect(loadMore.props.disabled).toBe(false)
  await act(async () => { loadMore.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(getAlerts).toHaveBeenLastCalledWith({ status: 'active', limit: 25, cursor: 'alert-cursor' })
  const visibleTitles = renderer.root.findAllByType('strong').map((node) => node.children.join(''))
  expect(visibleTitles).toContain('Failure rate elevated')
  expect(visibleTitles).toContain('Workflow failures elevated')
  act(() => renderer.unmount())
})

test('shows acknowledgement and silence timestamps while hiding unavailable alert actions', async () => {
  params = new URLSearchParams('tab=alerts')
  getAlerts.mockResolvedValueOnce({
    items: [
      { ...alert, acknowledged_at: '2026-10-08T10:50:00Z', silenced_until: '2026-10-08T11:50:00Z' },
      { ...alert, id: 'resolved-alert', status: 'resolved', resolved_at: '2026-10-08T10:55:00Z' },
    ],
    next_cursor: null,
    meta,
  })
  const renderer = await render()
  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('alerts.silencedUntil')
  expect(renderer.root.findAllByType('button').filter((button) => button.children.includes('alerts.acknowledge'))).toHaveLength(0)
  expect(renderer.root.findAllByType('button').filter((button) => button.children.includes('alerts.silence'))).toHaveLength(1)
  act(() => renderer.unmount())
})

test('renders empty worker and queue states as unavailable instead of leaving blank panels', async () => {
  params = new URLSearchParams('tab=queues')
  getQueues.mockResolvedValueOnce({ meta, workers: [], queues: [] })
  const renderer = await render()
  expect(getQueues).toHaveBeenCalledTimes(1)
  expect(renderer.root.findAllByType('h2').map((node) => node.children.join(''))).toContain('queues.workers')
  expect(renderer.root.findAllByType('div').filter((node) => node.children.includes('states.unavailableDetail'))).toHaveLength(2)
  act(() => renderer.unmount())
})
test('labels unnamed dependency rows as unavailable and renders retrieval outcomes', async () => {
  params = new URLSearchParams('tab=dependencies')
  getDependencies.mockResolvedValueOnce({
    meta,
    models: [],
    tools: [{ name: '', requests: 1, completed: 0, failed: 1, success_rate: 0, p50_ms: 0, p95_ms: 0, first_token_p95_ms: null, tokens: null, sample_count: 1 }],
    retrieval: [{ name: 'knowledge-search', requests: 3, completed: 2, failed: 1, success_rate: 2 / 3, p50_ms: 120, p95_ms: 1500, first_token_p95_ms: null, tokens: null, sample_count: 3 }],
  })
  const renderer = await render()
  const names = renderer.root.findAllByType('strong').map((node) => node.children.join(''))
  expect(names).toContain('status.unavailable')
  expect(names).toContain('knowledge-search')
  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('dependencies.completedFailed')
  expect(text).toContain('120 ms')
  expect(text).toContain('1.50 s')
  act(() => renderer.unmount())
})

test('blocks out-of-range alert thresholds and persists rule enable transitions immediately', async () => {
  params = new URLSearchParams('tab=alerts')
  const renderer = await render()
  const threshold = renderer.root.findAllByType('input').find((input) => input.props.type === 'number' && input.props.min === '0')!
  act(() => threshold.props.onChange({ target: { value: '1.2' } }))
  const save = renderer.root.findAllByType('button').find((button) => button.children.includes('actions.save'))!
  expect(save.props.disabled).toBe(true)

  const enabled = renderer.root.findAllByType('input').find((input) => input.props.type === 'checkbox')!
  await act(async () => { enabled.props.onChange({ target: { checked: false } }); await Promise.resolve(); await Promise.resolve() })
  expect(updateAlertRule).toHaveBeenCalledWith('rule-1', {
    threshold: 0.5,
    enabled: false,
    evaluation_window_seconds: 300,
    recovery_window_seconds: 600,
  })
  expect(getAlerts).toHaveBeenCalledTimes(2)
  act(() => renderer.unmount())
})


test('shows dashboard load failures and retries the current view request', async () => {
  getSummary.mockRejectedValueOnce(new Error('summary unavailable'))
  const renderer = await render()
  expect(renderer.root.findByProps({ role: 'alert' }).findAllByType('span').some((node) => node.children.includes('states.errorDescription'))).toBe(true)
  expect(getSummary).toHaveBeenCalledTimes(1)
  getSummary.mockResolvedValueOnce({ meta, agents: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, first_token_p95_ms: null, tokens: 0 }, workflows: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, first_token_p95_ms: null, tokens: 0 }, trend: [], issues: [] })
  const retry = renderer.root.findAllByType('button').find((button) => button.children.includes('actions.retry'))!
  await act(async () => { retry.props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(getSummary).toHaveBeenCalledTimes(2)
  expect(renderer.root.findAllByProps({ role: 'alert' })).toHaveLength(0)
  act(() => renderer.unmount())
})

test('applies selected filters immediately but debounces run ID searches', async () => {
  params = new URLSearchParams('tab=runs&period=24h')
  getRuns.mockImplementationOnce(async () => ({ items: [run], next_cursor: 'old-cursor', meta }))
  const renderer = await render()
  const source = renderer.root.findByProps({ 'data-facet': 'filters.source' })
  await act(async () => { source.props.onSelectionChange(new Set(['workflow'])); await Promise.resolve(); await Promise.resolve() })
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ source: 'workflow', cursor: undefined }))
  await act(async () => { renderer.root.findByProps({ 'data-facet': 'filters.status' }).props.onSelectionChange(new Set(['failed'])); await Promise.resolve(); await Promise.resolve() })
  const requests = getRuns.mock.calls.length
  act(() => renderer.root.findByProps({ 'aria-label': 'filters.runId' }).props.onChange({ target: { value: 'run-9' } }))
  act(() => renderer.root.findByProps({ 'aria-label': 'filters.runId' }).props.onChange({ target: { value: 'run-99' } }))
  expect(renderer.root.findByProps({ 'aria-label': 'filters.runId' }).props.value).toBe('run-99')
  expect(getRuns).toHaveBeenCalledTimes(requests)
  await act(async () => {
    const { promise, resolve } = Promise.withResolvers<void>()
    scheduleTimeout(resolve, 350)
    await promise
  })
  expect(getRuns).toHaveBeenCalledTimes(requests + 1)
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ source: 'workflow', status: 'failed', run_id: 'run-99', cursor: undefined, limit: 25 }))
  act(() => renderer.unmount())
})

function rangeTrigger(renderer: ReactTestRenderer) {
  return renderer.root.findAllByType('button').find((node) => node.props.id === 'obs-range')!
}

function rangePopover(renderer: ReactTestRenderer) {
  return renderer.root.findByProps({ 'data-range-popover': true })
}

function calendar(renderer: ReactTestRenderer) {
  return renderer.root.findByType(MockCalendar)
}

function openRange(renderer: ReactTestRenderer) {
  act(() => rangeTrigger(renderer).props.onClick())
}

function selectRange(renderer: ReactTestRenderer, selected?: DateRange) {
  act(() => calendar(renderer).props.onSelect(selected))
}

function rangeButton(renderer: ReactTestRenderer, label: string) {
  return rangePopover(renderer).findAllByType('button').find((node) => node.children.includes(label))!
}

function appliedQuery() {
  return new URLSearchParams(String(replace.mock.calls.at(-1)![0]).split('?')[1])
}

async function navigate(renderer: ReactTestRenderer, query: URLSearchParams) {
  params = query
  await act(async () => { renderer.update(<ObservabilityPage />); await Promise.resolve() })
}

test('partial and invalid drafts block apply; cancel and dismiss preserve applied queries and reopen current dates', async () => {
  const renderer = await render()
  openRange(renderer)
  const from = new Date(2026, 9, 8), to = new Date(2026, 9, 10)
  for (const draft of [undefined, { from }, { from: new Date(NaN), to }, { from: to, to: from }]) {
    selectRange(renderer, draft)
    expect(rangeButton(renderer, 'actions.apply').props.disabled).toBe(true)
    act(() => rangeButton(renderer, 'actions.apply').props.onClick())
    expect(replace).not.toHaveBeenCalled()
  }
  selectRange(renderer, { from, to })
  expect(rangeButton(renderer, 'actions.apply').props.disabled).toBe(false)
  expect(getSummary).toHaveBeenCalledTimes(1)
  expect(replace).not.toHaveBeenCalled()
  act(() => rangeButton(renderer, 'customRange.cancel').props.onClick())
  expect(renderer.root.findAllByProps({ 'data-range-popover': true })).toHaveLength(0)
  openRange(renderer)
  expect(calendar(renderer).props.selected.from.toISOString()).toBe(new Date(meta.window_start).toISOString())
  expect(calendar(renderer).props.selected.to.toISOString()).toBe(new Date(meta.window_end).toISOString())
  selectRange(renderer, { from, to })
  act(() => renderer.root.findByProps({ 'aria-label': 'dismiss-range' }).props.onClick())
  expect(getSummary).toHaveBeenCalledTimes(1)
  expect(replace).not.toHaveBeenCalled()
  expect(params.toString()).toBe('tab=overview&keep=retained')
  openRange(renderer)
  expect(calendar(renderer).props.selected.from.toISOString()).toBe(new Date(meta.window_start).toISOString())
  act(() => renderer.unmount())
})

test('applies inclusive whole local days only after Apply and reopens the actual persisted bounds', async () => {
  const renderer = await render()
  openRange(renderer)
  selectRange(renderer, { from: new Date(2026, 9, 8, 14, 30), to: new Date(2026, 9, 10, 8, 45) })
  expect(getSummary).toHaveBeenCalledTimes(1)
  expect(replace).not.toHaveBeenCalled()
  act(() => rangeButton(renderer, 'actions.apply').props.onClick())
  expect(renderer.root.findAllByProps({ 'data-range-popover': true })).toHaveLength(0)
  const applied = appliedQuery()
  const expected = { period: 'custom', start_time: new Date(2026, 9, 8).toISOString(), end_time: new Date(2026, 9, 10, 23, 59, 59, 999).toISOString().replace('.999Z', '.999999Z'), team_id: undefined }
  expect(applied.get('keep')).toBe('retained')
  expect(applied.get('tab')).toBe('overview')
  expect(applied.get('start_time')).toBe(expected.start_time)
  expect(applied.get('end_time')).toBe(expected.end_time)
  expect(getSummary).toHaveBeenCalledTimes(1)
  await navigate(renderer, applied)
  expect(getSummary).toHaveBeenLastCalledWith(expected)
  openRange(renderer)
  expect(calendar(renderer).props.selected.from.toISOString()).toBe(expected.start_time)
  expect(calendar(renderer).props.selected.to.toISOString()).toBe(new Date(expected.end_time).toISOString())
  selectRange(renderer, { from: new Date(2026, 9, 1), to: new Date(2026, 9, 2) })
  act(() => rangeButton(renderer, 'customRange.cancel').props.onClick())
  expect(getSummary).toHaveBeenCalledTimes(2)
  expect(params.get('end_time')).toBe(expected.end_time)
  act(() => renderer.unmount())
})

for (const scenario of [
  { month: 2, day: 8, hours: 23, start: '2026-03-08T05:00:00.000Z', end: '2026-03-09T03:59:59.999999Z' },
  { month: 10, day: 1, hours: 25, start: '2026-11-01T04:00:00.000Z', end: '2026-11-02T04:59:59.999999Z' },
  { month: 9, day: 8, hours: 24, start: '2026-10-08T04:00:00.000Z', end: '2026-10-09T03:59:59.999999Z' },
]) {
  test(`same-day selection includes every microsecond across a ${scenario.hours}-hour local day`, async () => {
    const originalTimezone = process.env.TZ
    process.env.TZ = 'America/New_York'
    const mounted: ReactTestRenderer[] = []
    try {
      const renderer = await render()
      mounted.push(renderer)
      openRange(renderer)
      const day = new Date(2026, scenario.month, scenario.day, 12)
      selectRange(renderer, { from: day, to: day })
      expect(rangeButton(renderer, 'actions.apply').props.disabled).toBe(false)
      act(() => rangeButton(renderer!, 'actions.apply').props.onClick())
      const query = appliedQuery()
      expect(query.get('start_time')).toBe(scenario.start)
      expect(query.get('end_time')).toBe(scenario.end)
      expect((new Date(scenario.end).getTime() + 1 - new Date(scenario.start).getTime()) / 3600000).toBe(scenario.hours)
      await navigate(renderer, query)
      expect(getSummary).toHaveBeenLastCalledWith({ period: 'custom', start_time: scenario.start, end_time: scenario.end, team_id: undefined })
    } finally {
      for (const current of mounted) act(() => current.unmount())
      if (originalTimezone === undefined) delete process.env.TZ
      else process.env.TZ = originalTimezone
    }
  })
}

test('restored custom bounds survive tabs, paging and refresh; calendar apply resets paging; preset removes bounds', async () => {
  params = new URLSearchParams('period=custom&start_time=2026-10-08T10:00:00%2B02:00&end_time=2026-10-08T11:00:00%2B02:00&team_id=team-1&keep=retained')
  const expected = { period: 'custom', start_time: '2026-10-08T08:00:00.000Z', end_time: '2026-10-08T09:00:00.000Z', team_id: 'team-1' }
  const renderer = await render()
  expect(getSummary).toHaveBeenLastCalledWith(expected)
  const query = new URLSearchParams(params)
  query.set('tab', 'dependencies')
  await navigate(renderer, new URLSearchParams(query))
  expect(getDependencies).toHaveBeenLastCalledWith(expected)
  query.set('tab', 'runs')
  await navigate(renderer, new URLSearchParams(query))
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ ...expected, cursor: undefined }))
  getRuns.mockResolvedValueOnce({ items: [{ ...run, run_id: 'older-run', resource_name: 'Older run' }], next_cursor: 'tail-cursor', meta })
  await act(async () => { renderer.root.findAllByType('button').find((node) => node.children.includes('actions.loadMore'))!.props.onClick(); await Promise.resolve() })
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ ...expected, cursor: 'opaque-cursor' }))
  expect(renderer.root.findAllByType('tr')).toHaveLength(3)
  await act(async () => { renderer.root.findAllByType('button').find((node) => node.children.includes('actions.refresh'))!.props.onClick(); await Promise.resolve() })
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ ...expected, cursor: undefined }))
  expect(renderer.root.findAllByType('tr')).toHaveLength(2)
  getRuns.mockResolvedValueOnce({ items: [{ ...run, run_id: 'older-run', resource_name: 'Older run' }], next_cursor: 'tail-cursor', meta })
  await act(async () => { renderer.root.findAllByType('button').find((node) => node.children.includes('actions.loadMore'))!.props.onClick(); await Promise.resolve() })
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: 'opaque-cursor' }))
  const requests = getRuns.mock.calls.length
  openRange(renderer)
  selectRange(renderer, { from: new Date(2026, 9, 7), to: new Date(2026, 9, 8) })
  expect(getRuns).toHaveBeenCalledTimes(requests)
  expect(renderer.root.findAllByType('tr')).toHaveLength(3)
  act(() => rangeButton(renderer, 'actions.apply').props.onClick())
  const custom = appliedQuery()
  await navigate(renderer, custom)
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ period: 'custom', start_time: custom.get('start_time'), end_time: custom.get('end_time'), team_id: 'team-1', cursor: undefined }))
  expect(renderer.root.findAllByType('tr')).toHaveLength(2)
  expect(renderer.root.findAllByType('td').some((node) => node.children.includes('Older run'))).toBe(false)
  openRange(renderer)
  act(() => rangeButton(renderer, 'periods.24h').props.onClick())
  const preset = appliedQuery()
  expect(preset.get('period')).toBe('24h')
  expect(preset.has('start_time')).toBe(false)
  expect(preset.has('end_time')).toBe(false)
  expect(preset.get('team_id')).toBe('team-1')
  expect(preset.get('tab')).toBe('runs')
  expect(preset.get('keep')).toBe('retained')
  expect(renderer.root.findAllByProps({ 'data-range-popover': true })).toHaveLength(0)
  await navigate(renderer, preset)
  expect(getRuns).toHaveBeenLastCalledWith(expect.objectContaining({ period: '24h', cursor: undefined, team_id: 'team-1' }))
  const lastRequest = (getRuns.mock.calls as unknown as [Record<string, unknown>][]).at(-1)![0]
  expect(lastRequest.start_time).toBeUndefined()
  expect(lastRequest.end_time).toBeUndefined()
  act(() => renderer.unmount())
})

test('legacy URLs preserve timezone-aware microseconds without rounding or rewriting their interval', async () => {
  params = new URLSearchParams({ period: 'custom', start_time: '2026-10-08T10:00:00.123456+02:00', end_time: '2026-10-08T11:00:00.999999+02:00' })
  const renderer = await render()
  expect(getSummary).toHaveBeenLastCalledWith({ period: 'custom', start_time: '2026-10-08T08:00:00.123456Z', end_time: '2026-10-08T09:00:00.999999Z', team_id: undefined })
  openRange(renderer)
  expect(calendar(renderer).props.selected.from.toISOString()).toBe('2026-10-08T08:00:00.123Z')
  expect(calendar(renderer).props.selected.to.toISOString()).toBe('2026-10-08T09:00:00.999Z')
  act(() => rangeButton(renderer, 'customRange.cancel').props.onClick())
  expect(params.get('end_time')).toBe('2026-10-08T11:00:00.999999+02:00')
  expect(replace).not.toHaveBeenCalled()
  act(() => renderer.unmount())
})

test('an exact sub-millisecond restored interval remains valid', async () => {
  params = new URLSearchParams({ period: 'custom', start_time: '2026-10-08T08:00:00.123456Z', end_time: '2026-10-08T08:00:00.123457Z' })
  const renderer = await render()
  expect(getSummary).toHaveBeenLastCalledWith({ period: 'custom', start_time: '2026-10-08T08:00:00.123456Z', end_time: '2026-10-08T08:00:00.123457Z', team_id: undefined })
  expect(renderer.root.findAllByProps({ role: 'alert' })).toHaveLength(0)
  act(() => renderer.unmount())
})

test('invalid restored custom URL remains correctable without silently requesting a preset window', async () => {
  params = new URLSearchParams('period=custom&start_time=2026-10-08T10:00&end_time=2026-10-08T11:00')
  const renderer = await render()
  expect(getSummary).not.toHaveBeenCalled()
  expect(rangeTrigger(renderer).props['aria-invalid']).toBe(true)
  expect(rangeTrigger(renderer).children).toContain('customRange.pickDate')
  expect(renderer.root.findByProps({ role: 'alert' }).children).toContain('customRange.invalid')
  openRange(renderer)
  expect(calendar(renderer).props.selected).toBeUndefined()
  expect(rangeButton(renderer, 'actions.apply').props.disabled).toBe(true)
  selectRange(renderer, { from: new Date(2026, 9, 8), to: new Date(2026, 9, 9) })
  expect(getSummary).not.toHaveBeenCalled()
  act(() => rangeButton(renderer, 'actions.apply').props.onClick())
  await navigate(renderer, appliedQuery())
  expect(getSummary).toHaveBeenCalledTimes(1)
  expect(renderer.root.findAllByProps({ role: 'alert' })).toHaveLength(0)
  act(() => renderer.unmount())
})

test('retains the legacy 7d URL while footer presets are limited to 15m, 1h and 24h', async () => {
  params = new URLSearchParams('period=7d&tab=dependencies&team_id=team-1')
  const renderer = await render()
  expect(getDependencies).toHaveBeenLastCalledWith({ period: '7d', team_id: 'team-1' })
  expect(rangeTrigger(renderer).children).toContain('periods.7d')
  openRange(renderer)
  expect(rangePopover(renderer).findAllByType('button').some((node) => node.children.includes('periods.7d'))).toBe(false)
  act(() => rangeButton(renderer, 'periods.15m').props.onClick())
  await navigate(renderer, appliedQuery())
  expect(getDependencies).toHaveBeenLastCalledWith({ period: '15m', team_id: 'team-1' })
  expect(params.get('tab')).toBe('dependencies')
  act(() => renderer.unmount())
})

for (const locale of ['en', 'zh'] as const) {
  test(`formats applied dates and preset buttons in ${locale} and passes the matching calendar locale`, async () => {
    instanceLocale = locale
    params = new URLSearchParams('period=custom&start_time=2026-10-08T08:00:00Z&end_time=2026-10-10T09:00:00Z')
    const renderer = await render()
    const dateLocale = locale === 'zh' ? zhCN : enUS
    const messages = (locale === 'en' ? enDashboard : zhDashboard).dashboard.observability
    const label = `${format(new Date(params.get('start_time')!), 'PPP', { locale: dateLocale })} – ${format(new Date(params.get('end_time')!), 'PPP', { locale: dateLocale })}`
    expect(rangeTrigger(renderer).children).toContain(label)
    openRange(renderer)
    expect(calendar(renderer).props.locale.code).toBe(dateLocale.code)
    expect(rangePopover(renderer).findAllByType('button').some((node) => node.children.includes(messages.periods['24h']))).toBe(true)
    act(() => rangeButton(renderer, messages.periods['24h']).props.onClick())
    await navigate(renderer, appliedQuery())
    expect(rangeTrigger(renderer).children).toContain(messages.periods['24h'])
    expect(getSummary).toHaveBeenLastCalledWith({ period: '24h', team_id: undefined })
    act(() => renderer.unmount())
  })
}

const emptySummary = (overrides: Partial<SummaryResponse> = {}): SummaryResponse => ({
  meta,
  agents: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, first_token_p95_ms: null, tokens: 0 },
  workflows: { submitted: 0, completed: 0, failed: 0, success_rate: null, p50_ms: null, p95_ms: null, tokens: 0 },
  trend: [],
  issues: [],
  ...overrides,
})

function buttonWithLabel(renderer: ReactTestRenderer, label: string) {
  return renderer.root.findAllByType('button').find((node) => node.children.includes(label))!
}

function nodesWithText(renderer: ReactTestRenderer, text: string) {
  return renderer.root.findAll((node) => typeof node.type === 'string' && node.children.includes(text))
}

// happy-dom exposes visibilityState as a read-only accessor, so tests override it with a configurable getter.
function setDocumentVisibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
}

test('polls only while the tab is visible and stops polling on unmount', async () => {
  const intervals = new Map<number, () => void>()
  const cleared: number[] = []
  const listeners = new Map<string, () => void>()
  const removed: string[] = []
  const browserWindow = window as unknown as { setInterval: (callback: () => void) => number; clearInterval: (id: number) => void }
  const browserDocument = document as unknown as {
    addEventListener: (type: string, listener: () => void) => void
    removeEventListener: (type: string, listener: () => void) => void
  }
  const originalSetInterval = browserWindow.setInterval
  const originalClearInterval = browserWindow.clearInterval
  const originalAdd = browserDocument.addEventListener
  const originalRemove = browserDocument.removeEventListener
  let nextId = 1
  try {
    browserWindow.setInterval = (callback) => { const id = nextId++; intervals.set(id, callback); return id }
    browserWindow.clearInterval = (id) => { cleared.push(id) }
    browserDocument.addEventListener = (type, listener) => { listeners.set(type, listener) }
    browserDocument.removeEventListener = (type) => { removed.push(type) }

    setDocumentVisibility('visible')
    const renderer = await render()
    expect(intervals.size).toBeGreaterThan(0)
    const pageIntervalId = Array.from(intervals.keys()).at(-1)!
    const tick = intervals.get(pageIntervalId)!
    expect(getSummary).toHaveBeenCalledTimes(1)

    setDocumentVisibility('hidden')
    await act(async () => { tick(); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(1)

    setDocumentVisibility('visible')
    await act(async () => { tick(); await Promise.resolve(); await Promise.resolve(); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(2)

    setDocumentVisibility('hidden')
    await act(async () => { listeners.get('visibilitychange')!(); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(2)

    setDocumentVisibility('visible')
    await act(async () => { listeners.get('visibilitychange')!(); await Promise.resolve(); await Promise.resolve(); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(3)

    act(() => renderer.unmount())
    expect(cleared).toContain(pageIntervalId)
    expect(removed).toContain('visibilitychange')
  } finally {
    browserWindow.setInterval = originalSetInterval
    browserWindow.clearInterval = originalClearInterval
    browserDocument.addEventListener = originalAdd
    browserDocument.removeEventListener = originalRemove
    setDocumentVisibility('visible')
  }
})

test('still performs an explicit refresh while the tab is hidden', async () => {
  const renderer = await render()
  expect(getSummary).toHaveBeenCalledTimes(1)
  setDocumentVisibility('hidden')
  try {
    const refresh = buttonWithLabel(renderer, 'actions.refresh')
    expect(refresh.props.disabled).toBe(false)
    await act(async () => { refresh.props.onClick(); await Promise.resolve(); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(2)
  } finally {
    setDocumentVisibility('visible')
    act(() => renderer.unmount())
  }
})

test('coalesces a view change that lands mid-request into one follow-up load', async () => {
  const renderer = await render()
  const pending = Promise.withResolvers<SummaryResponse>()
  getSummary.mockImplementationOnce(() => pending.promise)
  const refresh = buttonWithLabel(renderer, 'actions.refresh')
  act(() => refresh.props.onClick())
  expect(getSummary).toHaveBeenCalledTimes(2)

  const browserWindow = window as unknown as { setTimeout: (callback: () => void, delay?: number) => number }
  const originalSetTimeout = browserWindow.setTimeout
  let queued: (() => void) | undefined
  browserWindow.setTimeout = (callback) => { queued = callback; return 1 }
  try {
    params = new URLSearchParams('tab=overview&period=24h')
    await act(async () => { renderer.update(<ObservabilityPage />); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(2)

    await act(async () => { pending.resolve(emptySummary()); await Promise.resolve(); await Promise.resolve() })
    expect(queued).toBeDefined()
    await act(async () => { queued!(); await Promise.resolve(); await Promise.resolve() })
    expect(getSummary).toHaveBeenCalledTimes(3)
    expect(getSummary).toHaveBeenLastCalledWith({ period: '24h', team_id: undefined })
  } finally {
    browserWindow.setTimeout = originalSetTimeout
  }
  act(() => renderer.unmount())
})

test('renders triaged issues with severity accents, a single issue link, and empty chart placeholders', async () => {
  getSummary.mockResolvedValueOnce(emptySummary({
    issues: [
      { kind: 'agent_failures', severity: 'critical', title: 'Agent failures escalated', detail: 'Three runs failed.', affected_count: 3, href: '/dashboard/observability?tab=alerts' },
      { kind: 'latency', severity: 'warning', title: 'Latency above baseline', detail: 'P95 doubled.', affected_count: 0, href: '' },
      { kind: 'sampling', severity: 'info', title: 'Sampling is active', detail: 'One percent sample.', affected_count: 0, href: '' },
    ],
  }))
  const renderer = await render()
  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('severity.critical')
  expect(text).toContain('severity.warning')
  expect(text).toContain('severity.info')
  expect(text).toContain('Agent failures escalated')
  expect(text).toContain('issues.affected')

  const accents = renderer.root.findAll(
    (node) =>
      typeof node.type === 'string' &&
      typeof node.props.className === 'string' &&
      (node.props.className.includes('border-destructive/30') ||
        node.props.className.includes('border-amber-500/30') ||
        node.props.className.includes('border-primary/25')),
  )
  expect(accents.map((node) => String(node.props.className))).toEqual([
    'border-destructive/30 bg-destructive/5',
    'border-amber-500/30 bg-amber-500/5',
    'border-primary/25 bg-primary/5',
  ])
  const links = renderer.root.findAllByType('a')
  expect(links).toHaveLength(1)
  expect(links[0].props.href).toBe('/dashboard/observability?tab=alerts')
  expect(links[0].props['aria-label']).toBe('actions.openIssue')

  expect(nodesWithText(renderer, 'states.noSamples')).toHaveLength(3)
  expect(renderer.root.findAllByType('p').filter((node) => node.children.includes('metrics.workflowSubmitted'))).toHaveLength(1)
  expect(renderer.root.findAllByType('p').filter((node) => node.children.includes('metrics.workflowTokens'))).toHaveLength(1)
  act(() => renderer.unmount())
})

test('reports non-fresh telemetry states and falls back to a neutral notice for partial coverage', async () => {
  getSummary.mockResolvedValueOnce(emptySummary({ meta: { ...meta, state: 'stale', sample_count: 1 } }))
  const stale = await render()
  const staleStatus = stale.root.findByProps({ role: 'status' })
  expect(staleStatus.props.className).toContain('border-amber-500/30')
  expect(staleStatus.findAllByType('strong')[0].children).toContain('quality.stale')
  expect(JSON.stringify(stale.toJSON())).toContain('quality.window')
  expect(nodesWithText(stale, 'states.lastUpdated')).toHaveLength(1)
  act(() => stale.unmount())

  getSummary.mockResolvedValueOnce(emptySummary({ meta: { ...meta, state: 'partial', sample_count: 2 } }))
  const partial = await render()
  const partialStatus = partial.root.findByProps({ role: 'status' })
  expect(partialStatus.props.className).toContain('border-border bg-muted/30')
  expect(partialStatus.findAllByType('strong')[0].children).toContain('quality.partial')
  act(() => partial.unmount())

  const fresh = await render()
  expect(fresh.root.findAllByProps({ role: 'status' })).toHaveLength(0)
  expect(JSON.stringify(fresh.toJSON())).toContain('quality.fresh')
  act(() => fresh.unmount())
})

test('renders infrastructure dependency health alongside sampled slow queries', async () => {
  params = new URLSearchParams('tab=infrastructure')
  getInfrastructure.mockResolvedValueOnce({
    meta,
    instances: [],
    dependencies: [
      { name: 'postgres', status: 'unhealthy', observed_at: '2026-10-08T11:00:00Z', latency_ms: 1500, detail: 'Connection refused' },
      { name: 'redis', status: 'healthy', observed_at: null, latency_ms: 3, detail: null },
    ],
    slow_queries: {
      available: true,
      reset_at: '2026-10-08T10:00:00Z',
      items: [{ query_id: 'q1', query: 'SELECT * FROM agent_runs WHERE status = $1', calls: 12, mean_ms: 40, max_ms: 500, total_ms: 2400 }],
    },
  })
  const renderer = await render()
  const text = JSON.stringify(renderer.toJSON())
  expect(text).toContain('postgres')
  expect(text).toContain('status.unhealthy')
  expect(text).toContain('1.50 s')
  expect(text).toContain('Connection refused')
  expect(text).toContain('redis')
  expect(text).toContain('3 ms')
  expect(text).toContain('infrastructure.queryReset')
  expect(text).toContain('SELECT * FROM agent_runs WHERE status = $1')
  expect(text).toContain('infrastructure.calls')
  expect(text).toContain('2.40 s')
  expect(nodesWithText(renderer, 'states.unavailableDetail')).toHaveLength(1)
  act(() => renderer.unmount())
})

test('distinguishes unavailable slow-query sampling from an empty sample window', async () => {
  params = new URLSearchParams('tab=infrastructure')
  getInfrastructure.mockResolvedValueOnce({ meta, instances: [], dependencies: [], slow_queries: { available: false, reset_at: null, items: [] } })
  const unavailable = await render()
  expect(nodesWithText(unavailable, 'states.unavailableDetail')).toHaveLength(3)
  expect(JSON.stringify(unavailable.toJSON())).toContain('infrastructure.safeQueryNotice')
  act(() => unavailable.unmount())

  getInfrastructure.mockResolvedValueOnce({ meta, instances: [], dependencies: [], slow_queries: { available: true, reset_at: null, items: [] } })
  const sampled = await render()
  expect(nodesWithText(sampled, 'states.noSamples')).toHaveLength(1)
  expect(nodesWithText(sampled, 'states.unavailableDetail')).toHaveLength(2)
  act(() => sampled.unmount())
})

test('opens runs from keyboard activation, percent-encodes ids, and marks incomplete traces', async () => {
  params = new URLSearchParams('tab=runs&period=24h')
  getRuns.mockResolvedValueOnce({
    items: [
      { ...run, run_id: 'a/b c', trace_available: true, trace_complete: true },
      { ...run, run_id: 'partial-run', trace_available: true, trace_complete: false },
      { ...run, run_id: 'unrecorded-run', trace_available: false, trace_complete: false },
    ],
    next_cursor: null,
    meta,
  })
  const renderer = await render()
  const rows = renderer.root.findAllByType('tr')
  expect(rows).toHaveLength(4)

  const completeTrace = rows[1].findAllByType('td').at(-1)!
  expect(completeTrace.findAll((node) => node.props.className === 'h-4 w-4 text-emerald-600')).toHaveLength(1)
  const partialTrace = rows[2].findAllByType('td').at(-1)!
  expect(partialTrace.findAll((node) => node.props.className === 'h-4 w-4 text-amber-600')).toHaveLength(1)
  const missingTrace = rows[3].findAllByType('td').at(-1)!
  expect(missingTrace.children).toEqual(['—'])

  const row = rows[1]
  expect(row.props.role).toBe('link')
  expect(row.props.tabIndex).toBe(0)
  const preventDefault = mock(() => {})
  act(() => row.props.onKeyDown({ key: 'Escape', preventDefault }))
  expect(preventDefault).not.toHaveBeenCalled()
  expect(push).not.toHaveBeenCalled()
  act(() => row.props.onKeyDown({ key: 'Enter', preventDefault }))
  expect(preventDefault).toHaveBeenCalledTimes(1)
  expect(push).toHaveBeenLastCalledWith('/dashboard/observability/runs/agent/a%2Fb%20c?tab=runs&period=24h')
  act(() => row.props.onKeyDown({ key: ' ', preventDefault }))
  expect(preventDefault).toHaveBeenCalledTimes(2)
  expect(push).toHaveBeenCalledTimes(2)
  act(() => renderer.unmount())
})

test('shows an empty run table and blocks pagination when no runs match', async () => {
  params = new URLSearchParams('tab=runs')
  getRuns.mockResolvedValueOnce({ items: [], next_cursor: null, meta })
  const renderer = await render()
  expect(nodesWithText(renderer, 'states.noSamples')).toHaveLength(1)
  const loadMore = buttonWithLabel(renderer, 'actions.loadMore')
  expect(loadMore.props.disabled).toBe(true)
  await act(async () => { loadMore.props.onClick(); await Promise.resolve() })
  expect(getRuns).toHaveBeenCalledTimes(1)
  act(() => renderer.unmount())
})

test('silences alerts with the selected duration and surfaces silence failures', async () => {
  params = new URLSearchParams('tab=alerts')
  const renderer = await render()
  const durationSelect = () => renderer.root.findAllByProps({ 'data-select-root': true }).find((node) => node.findAllByProps({ 'aria-label': 'alerts.silenceDuration' }).length > 0)!
  expect(durationSelect().props['data-selected-value']).toBe('3600')
  act(() => durationSelect().props.onValueChange(''))
  act(() => durationSelect().props.onValueChange(null))
  expect(durationSelect().props['data-selected-value']).toBe('3600')
  expect(getAlerts).toHaveBeenCalledTimes(1)
  act(() => durationSelect().props.onValueChange('900'))
  expect(durationSelect().props['data-selected-value']).toBe('900')
  expect(durationSelect().findAllByProps({ 'data-slot': 'select-value' })[0].children).toEqual(['alerts.seconds'])

  await act(async () => { buttonWithLabel(renderer, 'alerts.silence').props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(silenceAlert).toHaveBeenCalledWith('alert-1', 900)
  expect(getAlerts).toHaveBeenCalledTimes(2)
  expect(buttonWithLabel(renderer, 'actions.loadMore').props.disabled).toBe(true)

  silenceAlert.mockRejectedValueOnce(new Error('silence failed'))
  await act(async () => { buttonWithLabel(renderer, 'alerts.silence').props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(renderer.root.findByProps({ role: 'alert' }).findAllByType('span').some((node) => node.children.includes('states.errorDescription'))).toBe(true)
  act(() => renderer.unmount())
})

test('blocks rule saves for blank or out-of-bounds windows and submits the accepted bounds', async () => {
  params = new URLSearchParams('tab=alerts')
  const renderer = await render()
  const save = () => buttonWithLabel(renderer, 'actions.save')
  const threshold = () => renderer.root.findAllByType('input').find((input) => input.props.type === 'number' && input.props.min === '0')!
  const recovery = () => renderer.root.findByProps({ 'aria-label': 'alerts.recoveryWindow' })
  expect(save().props.disabled).toBe(true)

  act(() => threshold().props.onChange({ target: { value: '' } }))
  expect(save().props.disabled).toBe(true)
  act(() => threshold().props.onChange({ target: { value: '0.5' } }))
  expect(save().props.disabled).toBe(true)

  act(() => recovery().props.onChange({ target: { value: '59' } }))
  expect(save().props.disabled).toBe(true)
  act(() => renderer.root.findByProps({ 'aria-label': 'alerts.evaluationWindow' }).props.onChange({ target: { value: '604801' } }))
  expect(save().props.disabled).toBe(true)

  act(() => recovery().props.onChange({ target: { value: '604800' } }))
  act(() => renderer.root.findByProps({ 'aria-label': 'alerts.evaluationWindow' }).props.onChange({ target: { value: '60' } }))
  expect(save().props.disabled).toBe(false)
  await act(async () => { save().props.onClick(); await Promise.resolve(); await Promise.resolve() })
  expect(updateAlertRule).toHaveBeenCalledWith('rule-1', { threshold: 0.5, enabled: true, evaluation_window_seconds: 60, recovery_window_seconds: 604800 })
  act(() => renderer.unmount())
})

test('enables the team filter only once the trimmed draft differs from the applied identifier', async () => {
  params = new URLSearchParams('tab=overview&team_id=team-1')
  const renderer = await render()
  expect(getSummary).toHaveBeenLastCalledWith({ period: '1h', team_id: 'team-1' })
  const form = renderer.root.findByType('form')
  const submit = form.findAllByType('button')[0]
  const teamInput = renderer.root.findByProps({ id: 'obs-team' })
  expect(teamInput.props.value).toBe('team-1')
  expect(submit.props.disabled).toBe(true)

  act(() => teamInput.props.onChange({ target: { value: ' team-1 ' } }))
  expect(submit.props.disabled).toBe(true)
  act(() => teamInput.props.onChange({ target: { value: '   ' } }))
  expect(submit.props.disabled).toBe(false)
  act(() => teamInput.props.onChange({ target: { value: ' team-2 ' } }))
  expect(submit.props.disabled).toBe(false)

  await act(async () => { form.props.onSubmit({ preventDefault: () => {} }); await Promise.resolve() })
  expect(replace).toHaveBeenCalledWith('/dashboard/observability?tab=overview&team_id=team-2', { scroll: false })
  act(() => renderer.unmount())
})
