import { afterEach, beforeEach, describe, expect, mock, spyOn, test } from 'bun:test'
import React from 'react'
import { NextIntlClientProvider } from '@/lib/i18n'
import { act, create, type ReactTestRenderer } from '@/test-utils/rtl-renderer'
import { colslandApi, type BotScheduledEvent, type BotTrigger } from '@/lib/api'
import platformMessages from '@/i18n/en/platform.json'

mock.module('@/components/ui/dialog', () => ({
  Dialog: ({ open, children }: { open?: boolean; children?: React.ReactNode }) =>
    open ? <div data-testid="mock-dialog">{children}</div> : null,
  DialogClose: ({ children }: { children?: React.ReactNode }) => <button type="button">{children}</button>,
  DialogContent: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DialogHeader: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DialogFooter: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children?: React.ReactNode }) => <h3>{children}</h3>,
  DialogDescription: (props: React.ComponentProps<'p'>) => <p {...props} />,
}))

const { ScheduledTasksSection } = await import('./scheduled-tasks-section')

async function flush() {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve()
  }
}

const baseSchedule = (overrides: Partial<BotScheduledEvent> = {}): BotScheduledEvent => ({
  id: 's1',
  user_id: 'u1',
  bot_conversation_id: 'c1',
  schedule_kind: 'cron',
  cron_expr: '0 9 * * *',
  timezone: 'UTC',
  event_type: 'proactive.reminder',
  title: 'Daily Standup',
  payload: {},
  status: 'active',
  next_run_at: '2027-01-03T09:00:00Z',
  run_count: 1,
  ...overrides,
})

const baseTrigger = (overrides: Partial<BotTrigger> = {}): BotTrigger => ({
  id: 't1',
  user_id: 'u1',
  bot_conversation_id: 'c1',
  title: 'Price Watch',
  kind: 'rule',
  schedule_mode: 'interval',
  interval_seconds: 1800,
  timezone: 'UTC',
  rule_config: {},
  delivery_mode: 'bot',
  status: 'active',
  next_run_at: '2027-01-03T10:00:00Z',
  run_count: 2,
  trigger_count: 1,
  consecutive_failures: 0,
  cooldown_seconds: 0,
  ...overrides,
})

function section(props: {
  conversationId?: string
  refreshToken?: number
  onVisibilityChange?: (visible: boolean) => void
}) {
  return (
    <NextIntlClientProvider locale="en" messages={platformMessages}>
      <ScheduledTasksSection {...props} />
    </NextIntlClientProvider>
  )
}

function renderSection(props: Parameters<typeof section>[0]) {
  return create(section(props))
}

describe('ScheduledTasksSection', () => {
  // oxlint-disable-next-line typescript/no-redundant-type-constituents
  let renderer: ReactTestRenderer | undefined
  let listSchedulesSpy: ReturnType<typeof spyOn>
  let listTriggersSpy: ReturnType<typeof spyOn>
  let pauseSpy: ReturnType<typeof spyOn>
  let resumeSpy: ReturnType<typeof spyOn>
  let cancelTriggerSpy: ReturnType<typeof spyOn>
  let cancelScheduleSpy: ReturnType<typeof spyOn>
  let resumeScheduleSpy: ReturnType<typeof spyOn>

  beforeEach(() => {
    listSchedulesSpy = spyOn(colslandApi, 'listScheduledEvents').mockResolvedValue({
      items: [
        baseSchedule({ id: 's1', title: 'Daily Standup', event_type: 'proactive.reminder' }),
        baseSchedule({ id: 's2', title: 'Nightly Task', event_type: 'proactive.task', status: 'paused' }),
      ],
      total: 3,
    })
    listTriggersSpy = spyOn(colslandApi, 'listTriggers').mockResolvedValue({
      items: [
        baseTrigger({ id: 't1', title: 'Price Watch', kind: 'rule', status: 'active' }),
        baseTrigger({
          id: 't2',
          title: 'HTML Script',
          kind: 'script',
          status: 'paused',
          last_error: 'Timeout',
        }),
      ],
      total: 2,
    })
    pauseSpy = spyOn(colslandApi, 'pauseTrigger').mockResolvedValue(
      baseTrigger({ id: 't1', status: 'paused' }),
    )
    resumeSpy = spyOn(colslandApi, 'resumeTrigger').mockResolvedValue(
      baseTrigger({ id: 't2', status: 'active' }),
    )
    cancelTriggerSpy = spyOn(colslandApi, 'cancelTrigger').mockResolvedValue(
      baseTrigger({ id: 't1', status: 'cancelled' }),
    )
    cancelScheduleSpy = spyOn(colslandApi, 'cancelScheduledEvent').mockResolvedValue(
      baseSchedule({ id: 's1', status: 'cancelled' }),
    )
    resumeScheduleSpy = spyOn(colslandApi, 'resumeScheduledEvent').mockResolvedValue(
      baseSchedule({ id: 's2', status: 'active' }),
    )
  })

  afterEach(() => {
    renderer?.unmount()
    renderer = undefined
    listSchedulesSpy.mockRestore()
    listTriggersSpy.mockRestore()
    pauseSpy.mockRestore()
    resumeSpy.mockRestore()
    cancelTriggerSpy.mockRestore()
    cancelScheduleSpy.mockRestore()
    resumeScheduleSpy.mockRestore()
  })

  test('renders preview, dialog filters, inactive toggle, pagination, and actions', async () => {
    const visibility: boolean[] = []
    await act(async () => {
      renderer = renderSection({
        conversationId: 'c1',
        refreshToken: 1,
        onVisibilityChange: (v) => visibility.push(v),
      })
      await flush()
    })

    expect(visibility).toContain(true)
    const toggle = renderer!.root.findByProps({ 'data-testid': 'bot-scheduled-toggle' })
    await act(async () => {
      toggle.props.onClick()
    })
    await act(async () => {
      toggle.props.onClick()
    })

    const viewAll = renderer!.root.findByProps({ 'data-testid': 'bot-scheduled-view-all' })
    await act(async () => {
      viewAll.props.onClick()
      await flush()
    })

    // Filter tabs
    const allButtons = renderer!.root.findAllByType('button')
    const filterWatches = allButtons.find((b) => b.children.includes('Watch Rules'))
    const filterSchedules = allButtons.find((b) => b.children.includes('Schedules'))
    const filterAll = allButtons.find((b) => b.children.includes('All'))
    await act(async () => {
      filterWatches?.props.onClick()
      filterSchedules?.props.onClick()
      filterAll?.props.onClick()
    })

    // Refresh button
    const refreshBtn = renderer!.root.findAllByType('button').find(
      (b) => b.props['aria-label'] === 'Refresh scheduled tasks',
    )
    expect(refreshBtn).toBeTruthy()
    await act(async () => {
      refreshBtn!.props.onClick()
      await flush()
    })

    // Actions: pause active trigger, resume paused trigger, cancel schedule & trigger
    const pauseBtn = renderer!.root.findAllByType('button').find(
      (b) => typeof b.props['aria-label'] === 'string' && b.props['aria-label'].startsWith('Pause:'),
    )
    expect(pauseBtn).toBeTruthy()
    await act(async () => {
      await pauseBtn!.props.onClick()
      await flush()
    })
    expect(pauseSpy).toHaveBeenCalledWith('t1')

    const resumeBtn = renderer!.root.findAllByType('button').find(
      (b) => b.props['aria-label'] === 'Resume: HTML Script',
    )
    expect(resumeBtn).toBeTruthy()
    await act(async () => {
      await resumeBtn!.props.onClick()
      await flush()
    })
    expect(resumeSpy).toHaveBeenCalledWith('t2')

    const resumeScheduleBtn = renderer!.root.findByProps({ 'aria-label': 'Resume: Nightly Task' })
    await act(async () => {
      await resumeScheduleBtn.props.onClick()
      await flush()
    })
    expect(resumeScheduleSpy).toHaveBeenCalledWith('s2')

    const cancelBtns = renderer!.root.findAllByType('button').filter(
      (b) => typeof b.props['aria-label'] === 'string' && b.props['aria-label'].startsWith('Cancel:'),
    )
    expect(cancelBtns.length).toBeGreaterThan(0)
    await act(async () => {
      await cancelBtns[0]!.props.onClick()
      await flush()
    })
    expect(cancelScheduleSpy.mock.calls.length + cancelTriggerSpy.mock.calls.length).toBeGreaterThan(0)

    // Load more button (total 3 > loaded 2)
    listSchedulesSpy.mockResolvedValueOnce({
      items: [baseSchedule({ id: 's3', title: 'Loaded Extra' })],
      total: 3,
    })
    const loadMoreBtn = renderer!.root.findAllByType('button').find((b) =>
      b.children.some((c) => typeof c === 'string' && c.includes('Load more')),
    )
    expect(loadMoreBtn).toBeTruthy()
    await act(async () => {
      await loadMoreBtn!.props.onClick()
      await flush()
    })
    expect(listSchedulesSpy).toHaveBeenCalled()

    // Toggle Show inactive
    listSchedulesSpy.mockResolvedValueOnce({
      items: [baseSchedule({ id: 's9', status: 'completed' })],
      total: 1,
    })
    listTriggersSpy.mockResolvedValueOnce({
      items: [baseTrigger({ id: 't9', status: 'cancelled' })],
      total: 1,
    })
    const showInactiveBtn = renderer!.root.findAllByType('button').find((b) =>
      b.children.includes('Show inactive'),
    )
    expect(showInactiveBtn).toBeTruthy()
    await act(async () => {
      showInactiveBtn!.props.onClick()
      await flush()
    })
    expect(listSchedulesSpy).toHaveBeenCalledWith('c1', true, { limit: 50, offset: 0 })
  })

  test('keeps history entry mounted when no active items exist', async () => {
    listSchedulesSpy.mockResolvedValue({ items: [], total: 0 })
    listTriggersSpy.mockResolvedValue({ items: [], total: 0 })

    await act(async () => {
      renderer = renderSection({ conversationId: 'c-empty' })
      await flush()
    })

    const emptyHistory = renderer!.root.findByProps({
      'data-testid': 'bot-scheduled-empty-history',
    })
    expect(emptyHistory).toBeTruthy()
    const viewAll = renderer!.root.findByProps({ 'data-testid': 'bot-scheduled-view-all' })
    await act(async () => {
      viewAll.props.onClick()
      await flush()
    })
    expect(listSchedulesSpy).toHaveBeenCalledWith('c-empty', true, { limit: 50, offset: 0 })
  })

  test('retains loaded pages and refreshes their data on a live event', async () => {
    const schedules = Array.from({ length: 151 }, (_, index) => baseSchedule({
      id: String(index),
      title: `Schedule ${index}`,
    }))
    listSchedulesSpy.mockImplementation((_conversationId, _includeInactive, page) => ({
      items: schedules.slice(page.offset, page.offset + page.limit),
      total: schedules.length,
    }))
    listTriggersSpy.mockResolvedValue({ items: [], total: 0 })
    await act(async () => {
      renderer = renderSection({ conversationId: 'c1', refreshToken: 1 })
      await flush()
    })
    await act(async () => {
      renderer!.root.findByProps({ 'data-testid': 'bot-scheduled-view-all' }).props.onClick()
    })
    const findLoadMore = () => renderer!.root.findAllByType('button').find((button) =>
      button.children.includes('Load more'),
    )!
    for (let page = 0; page < 2; page += 1) {
      await act(async () => {
        findLoadMore().props.onClick()
        await flush()
      })
    }
    const dialogItems = renderer!.root.findAllByProps({
      'data-testid': 'bot-scheduled-dialog-item',
    })
    expect(dialogItems).toHaveLength(150)
    const cancelLabels = new Set(
      renderer!.root
        .findAllByType('button')
        .map((button) => button.props['aria-label']),
    )
    expect(cancelLabels.has('Cancel: Schedule 0')).toBe(true)
    expect(cancelLabels.has('Cancel: Schedule 50')).toBe(true)
    expect(cancelLabels.has('Cancel: Schedule 149')).toBe(true)

    schedules[149] = { ...schedules[149]!, title: 'Updated schedule' }
    await act(async () => {
      renderer!.update(section({ conversationId: 'c1', refreshToken: 2 }))
      await flush()
    })
    expect(listSchedulesSpy).toHaveBeenCalledWith('c1', false, { limit: 100, offset: 0 })
    expect(listSchedulesSpy).toHaveBeenCalledWith('c1', false, { limit: 50, offset: 100 })
    expect(renderer!.root.findByProps({ 'aria-label': 'Cancel: Updated schedule' })).toBeTruthy()
    expect(findLoadMore()).toBeTruthy()
  }, 15000)
})
