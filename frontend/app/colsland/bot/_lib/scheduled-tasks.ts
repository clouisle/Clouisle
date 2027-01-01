import type { BotScheduledEvent, BotTrigger } from '@/lib/api/colsland'

export type UnifiedScheduledItemSource = 'schedule' | 'trigger'
export type UnifiedScheduledItemKind = 'reminder' | 'task' | 'rule' | 'script'
export type UnifiedScheduledItemStatus = 'active' | 'paused' | 'completed' | 'cancelled'

export interface UnifiedScheduledItem {
  id: string
  key: string
  source: UnifiedScheduledItemSource
  kind: UnifiedScheduledItemKind
  title: string
  status: UnifiedScheduledItemStatus
  nextRunAt: string | null
  lastRunAt: string | null
  lastStatus: string | null
  lastError: string | null
  scheduleMode: 'once' | 'interval' | 'cron'
  intervalSeconds: number | null
  cronExpr: string | null
  timezone: string
  runCount: number
  triggerCount: number
  maxRuns: number | null
  isOneShot: boolean
}

const STATUS_RANK: Record<UnifiedScheduledItemStatus, number> = {
  active: 0,
  paused: 1,
  completed: 2,
  cancelled: 3,
}

export function sortScheduledItems(items: UnifiedScheduledItem[]): UnifiedScheduledItem[] {
  return [...items].sort((a, b) => {
    const sr = STATUS_RANK[a.status] - STATUS_RANK[b.status]
    if (sr !== 0) return sr
    const aTime = a.nextRunAt ? Date.parse(a.nextRunAt) : Number.POSITIVE_INFINITY
    const bTime = b.nextRunAt ? Date.parse(b.nextRunAt) : Number.POSITIVE_INFINITY
    if (Number.isFinite(aTime) || Number.isFinite(bTime)) {
      if (aTime !== bTime) return aTime - bTime
    }
    return a.title.localeCompare(b.title)
  })
}

export function unifyScheduledItems(
  schedules: BotScheduledEvent[],
  triggers: BotTrigger[],
): UnifiedScheduledItem[] {
  const fromSchedules: UnifiedScheduledItem[] = schedules.map((item) => ({
    id: item.id,
    key: `schedule:${item.id}`,
    source: 'schedule',
    kind: item.event_type === 'proactive.task' ? 'task' : 'reminder',
    title: item.title,
    status: item.status,
    nextRunAt: item.next_run_at ?? item.run_at ?? null,
    lastRunAt: item.last_run_at ?? null,
    lastStatus: null,
    lastError: null,
    scheduleMode: item.schedule_kind === 'cron' ? 'cron' : 'once',
    intervalSeconds: null,
    cronExpr: item.cron_expr ?? null,
    timezone: item.timezone || 'UTC',
    runCount: item.run_count ?? 0,
    triggerCount: 0,
    maxRuns: item.max_runs ?? null,
    isOneShot: item.schedule_kind === 'once' || item.max_runs === 1,
  }))

  const fromTriggers: UnifiedScheduledItem[] = triggers.map((item) => ({
    id: item.id,
    key: `trigger:${item.id}`,
    source: 'trigger',
    kind: item.kind === 'script' ? 'script' : 'rule',
    title: item.title,
    status: item.status,
    nextRunAt: item.next_run_at ?? null,
    lastRunAt: item.last_run_at ?? null,
    lastStatus: item.last_status ?? null,
    lastError: item.last_error ?? null,
    scheduleMode: item.schedule_mode === 'cron' ? 'cron' : 'interval',
    intervalSeconds: item.interval_seconds ?? null,
    cronExpr: item.cron_expr ?? null,
    timezone: item.timezone || 'UTC',
    runCount: item.run_count ?? 0,
    triggerCount: item.trigger_count ?? 0,
    maxRuns: item.max_triggers ?? null,
    isOneShot: item.max_triggers === 1,
  }))

  return sortScheduledItems([...fromSchedules, ...fromTriggers])
}

export function formatNextRunLabel(
  iso: string | null,
  options: {
    locale: string
    now?: Date
    todayLabel: string
    tomorrowLabel: string
  },
): string {
  if (!iso) return ''
  const target = new Date(iso)
  if (Number.isNaN(target.getTime())) return ''
  const now = options.now ?? new Date()

  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const diffDays = Math.round((startOfDay(target) - startOfDay(now)) / 86_400_000)

  const timeText = new Intl.DateTimeFormat(options.locale === 'zh' ? 'zh-CN' : 'en-US', {
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  }).format(target)

  if (diffDays === 0) return `${options.todayLabel} ${timeText}`
  if (diffDays === 1) return `${options.tomorrowLabel} ${timeText}`

  const dateText =
    options.locale === 'zh'
      ? `${target.getMonth() + 1}月${target.getDate()}日`
      : new Intl.DateTimeFormat('en-US', {
          month: 'short',
          day: 'numeric',
        }).format(target)
  return `${dateText} ${timeText}`
}

export interface CadenceLabels {
  once: string
  daily: string
  weekdays: string
  weekly: string
  everyMinutes: (count: number) => string
  everyHours: (count: number) => string
  everyDays: (count: number) => string
}

export function formatCadenceLabel(item: UnifiedScheduledItem, labels: CadenceLabels): string {
  if (item.scheduleMode === 'once') {
    return labels.once
  }
  if (item.scheduleMode === 'interval' && item.intervalSeconds && item.intervalSeconds > 0) {
    const secs = item.intervalSeconds
    if (secs % 86_400 === 0) {
      const days = secs / 86_400
      return days === 1 ? labels.daily : labels.everyDays(days)
    }
    if (secs % 3600 === 0) {
      return labels.everyHours(secs / 3600)
    }
    const mins = Math.max(1, Math.round(secs / 60))
    return labels.everyMinutes(mins)
  }
  if (item.scheduleMode === 'cron' && item.cronExpr) {
    const parts = item.cronExpr.trim().split(/\s+/)
    if (parts.length === 5) {
      const [min, hour, dom, mon, dow] = parts
      if (/^\d+$/.test(min) && /^\d+$/.test(hour) && dom === '*' && mon === '*') {
        if (dow === '*') return labels.daily
        if (dow === '1-5') return labels.weekdays
        if (/^[0-7]$/.test(dow)) return labels.weekly
      }
      if (/^\d+$/.test(min) && hour === '*' && dom === '*' && mon === '*' && dow === '*') {
        return labels.everyHours(1)
      }
      if (min === '*' && hour === '*' && dom === '*' && mon === '*' && dow === '*') {
        return labels.everyMinutes(1)
      }
      if (min.startsWith('*/') && hour === '*' && dom === '*' && mon === '*' && dow === '*') {
        const step = Number(min.slice(2))
        if (Number.isInteger(step) && step > 0 && 60 % step === 0) {
          return labels.everyMinutes(step)
        }
      }
      if (/^\d+$/.test(min) && hour.startsWith('*/') && dom === '*' && mon === '*' && dow === '*') {
        const step = Number(hour.slice(2))
        if (Number.isInteger(step) && step > 0 && 24 % step === 0) {
          return labels.everyHours(step)
        }
      }
    }
    return item.cronExpr
  }
  return labels.once
}
