import { describe, expect, test } from 'bun:test'
import type { BotScheduledEvent, BotTrigger } from '@/lib/api/colsland'
import {
  formatCadenceLabel,
  formatNextRunLabel,
  unifyScheduledItems,
} from './scheduled-tasks'

const labels = {
  once: '仅一次',
  daily: '每日',
  weekdays: '工作日',
  weekly: '每周',
  everyMinutes: (count: number) => `每 ${count} 分钟`,
  everyHours: (count: number) => `每 ${count} 小时`,
  everyDays: (count: number) => `每 ${count} 天`,
}

describe('scheduled-tasks helpers', () => {
  test('unifies schedules and triggers ordered by status then nextRunAt', () => {
    const schedules: BotScheduledEvent[] = [
      {
        id: 's1',
        user_id: 'u1',
        bot_conversation_id: 'c1',
        schedule_kind: 'cron',
        cron_expr: '20 10 * * *',
        timezone: 'Asia/Shanghai',
        event_type: 'proactive.task',
        title: '抖音每日内容运营',
        payload: {},
        status: 'active',
        next_run_at: '2027-01-02T02:20:00Z',
        run_count: 1,
        max_runs: null,
      },
      {
        id: 's2',
        user_id: 'u1',
        bot_conversation_id: 'c1',
        schedule_kind: 'once',
        run_at: '2027-01-01T16:00:00Z',
        timezone: 'Asia/Shanghai',
        event_type: 'proactive.reminder',
        title: '喝水提醒',
        payload: {},
        status: 'completed',
        run_count: 1,
        max_runs: 1,
      },
    ]

    const triggers: BotTrigger[] = [
      {
        id: 't1',
        user_id: 'u1',
        bot_conversation_id: 'c1',
        title: 'HTML 价格监控',
        kind: 'script',
        schedule_mode: 'interval',
        interval_seconds: 900,
        timezone: 'Asia/Shanghai',
        rule_config: {},
        delivery_mode: 'bot',
        status: 'active',
        next_run_at: '2027-01-02T01:00:00Z',
        run_count: 2,
        trigger_count: 1,
        consecutive_failures: 0,
        cooldown_seconds: 0,
      },
      {
        id: 't2',
        user_id: 'u1',
        bot_conversation_id: 'c1',
        title: 'OpenRouter 模型变动',
        kind: 'rule',
        schedule_mode: 'interval',
        interval_seconds: 3600,
        timezone: 'Asia/Shanghai',
        rule_config: {},
        delivery_mode: 'bot',
        status: 'paused',
        next_run_at: null,
        run_count: 5,
        trigger_count: 1,
        consecutive_failures: 0,
        cooldown_seconds: 0,
      },
    ]

    const unified = unifyScheduledItems(schedules, triggers)
    expect(unified.map((i) => i.id)).toEqual(['t1', 's1', 't2', 's2'])
    expect(unified[0]?.kind).toBe('script')
    expect(unified[1]?.kind).toBe('task')
    expect(unified[2]?.kind).toBe('rule')
    expect(unified[3]?.isOneShot).toBe(true)
  })

  test('formats next run labels for today, tomorrow, and later dates', () => {
    const now = new Date('2027-01-01T10:00:00')
    expect(
      formatNextRunLabel('2027-01-01T14:30:00', {
        locale: 'zh',
        now,
        todayLabel: '今天',
        tomorrowLabel: '明天',
      }),
    ).toContain('今天')
    expect(
      formatNextRunLabel('2027-01-02T10:20:00', {
        locale: 'en',
        now,
        todayLabel: 'Today',
        tomorrowLabel: 'Tomorrow',
      }),
    ).toContain('Tomorrow')
    expect(
      formatNextRunLabel('2027-01-05T09:00:00', {
        locale: 'zh',
        now,
        todayLabel: '今天',
        tomorrowLabel: '明天',
      }),
    ).toContain('1月5日')
    expect(
      formatNextRunLabel(null, { locale: 'zh', now, todayLabel: '今天', tomorrowLabel: '明天' }),
    ).toBe('')
    expect(
      formatNextRunLabel('not-a-date', {
        locale: 'en',
        now,
        todayLabel: 'Today',
        tomorrowLabel: 'Tomorrow',
      }),
    ).toBe('')
    expect(
      formatNextRunLabel('2027-01-05T09:00:00', {
        locale: 'en',
        now,
        todayLabel: 'Today',
        tomorrowLabel: 'Tomorrow',
      }),
    ).toContain('Jan 5')
  })

  test('unifies cron-mode triggers', () => {
    const unified = unifyScheduledItems(
      [],
      [
        {
          id: 't-cron',
          user_id: 'u1',
          bot_conversation_id: 'c1',
          title: 'Hourly watch',
          kind: 'rule',
          schedule_mode: 'cron',
          cron_expr: '0 * * * *',
          timezone: 'UTC',
          rule_config: {},
          delivery_mode: 'bot',
          status: 'active',
          run_count: 0,
          trigger_count: 0,
          consecutive_failures: 0,
          cooldown_seconds: 0,
        },
      ],
    )
    expect(unified).toHaveLength(1)
    expect(unified[0]?.scheduleMode).toBe('cron')
    expect(unified[0]?.cronExpr).toBe('0 * * * *')
    expect(unified[0]?.nextRunAt).toBeNull()
  })

  test('formats cadence labels for interval, cron, and once items', () => {
    const base = {
      id: 'x',
      key: 'trigger:x',
      source: 'trigger' as const,
      kind: 'rule' as const,
      title: 'X',
      status: 'active' as const,
      nextRunAt: null,
      lastRunAt: null,
      lastStatus: null,
      lastError: null,
      timezone: 'UTC',
      runCount: 0,
      triggerCount: 0,
      maxRuns: null,
      isOneShot: false,
    }
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'once', intervalSeconds: null, cronExpr: null },
        labels,
      ),
    ).toBe('仅一次')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'interval', intervalSeconds: 900, cronExpr: null },
        labels,
      ),
    ).toBe('每 15 分钟')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'interval', intervalSeconds: 7200, cronExpr: null },
        labels,
      ),
    ).toBe('每 2 小时')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'interval', intervalSeconds: 86400, cronExpr: null },
        labels,
      ),
    ).toBe('每日')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'interval', intervalSeconds: 172800, cronExpr: null },
        labels,
      ),
    ).toBe('每 2 天')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 9 1 * *' },
        labels,
      ),
    ).toBe('0 9 1 * *')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 9 * * *' },
        labels,
      ),
    ).toBe('每日')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 9 * * 1-5' },
        labels,
      ),
    ).toBe('工作日')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 9 * * 1' },
        labels,
      ),
    ).toBe('每周')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '*/30 * * * *' },
        labels,
      ),
    ).toBe('每 30 分钟')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 */6 * * *' },
        labels,
      ),
    ).toBe('每 6 小时')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 * * * *' },
        labels,
      ),
    ).toBe('每 1 小时')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '* * * * *' },
        labels,
      ),
    ).toBe('每 1 分钟')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '*/40 * * * *' },
        labels,
      ),
    ).toBe('*/40 * * * *')
    expect(
      formatCadenceLabel(
        { ...base, scheduleMode: 'cron', intervalSeconds: null, cronExpr: '0 */5 * * *' },
        labels,
      ),
    ).toBe('0 */5 * * *')
  })
})
