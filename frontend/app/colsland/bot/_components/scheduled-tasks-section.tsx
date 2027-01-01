'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  CalendarDays,
  ChevronDown,
  ChevronRight,
  Clock,
  Code2,
  Loader2,
  Pause,
  Play,
  Radar,
  RefreshCw,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { colslandApi } from '@/lib/api/colsland'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  formatCadenceLabel,
  formatNextRunLabel,
  sortScheduledItems,
  unifyScheduledItems,
  type UnifiedScheduledItem,
} from '../_lib/scheduled-tasks'

type FilterKind = 'all' | 'schedule' | 'trigger'

const PREVIEW_LIMIT = 3

function ScheduledItemIcon({
  item,
}: {
  item: UnifiedScheduledItem
}) {
  const paused = item.status !== 'active'
  const Icon =
    item.kind === 'script'
      ? Code2
      : item.kind === 'rule'
        ? Radar
        : CalendarDays

  return (
    <div className="relative flex size-11 shrink-0 items-center justify-center rounded-xl bg-[#f2f2f3] text-foreground/75 dark:bg-muted">
      <Icon className="size-5" aria-hidden="true" />
      <span
        className={cn(
          'absolute -bottom-0.5 -right-0.5 flex size-4.5 items-center justify-center rounded-full ring-2 ring-background',
          paused
            ? 'bg-muted-foreground/35 text-background'
            : 'bg-amber-400 text-amber-950 dark:bg-amber-500',
        )}
      >
        <Clock className="size-2.5 stroke-[2.5]" aria-hidden="true" />
      </span>
    </div>
  )
}

export interface ScheduledTasksSectionProps {
  conversationId?: string
  refreshToken?: number | string
  onVisibilityChange?: (hasItems: boolean, loaded: boolean) => void
}

const PAGE_SIZE = 50
const MAX_PAGE_SIZE = 100
const EMPTY_RANGE = { sched: 0, trig: 0, schedTotal: 0, trigTotal: 0, schedEnd: 0, trigEnd: 0 }

async function fetchScheduledRange<T>(
  load: (options: { limit: number; offset: number }) => Promise<{ items?: T[]; total?: number }>,
  start: number,
  end: number,
  knownTotal: number,
) {
  const items: T[] = []
  let total = knownTotal
  for (let offset = start; offset < end;) {
    const limit = Math.min(MAX_PAGE_SIZE, end - offset)
    const response = await load({ limit, offset })
    const rows = response.items ?? []
    items.push(...rows)
    offset += rows.length
    total = response.total ?? offset
    if (rows.length < limit || offset >= total) break
  }
  return { items, total }
}

export function ScheduledTasksSection({
  conversationId,
  refreshToken,
  onVisibilityChange,
}: ScheduledTasksSectionProps) {
  const t = useTranslations('platform.colslandBot')
  const locale = useLocale()

  const [expanded, setExpanded] = React.useState(true)
  const [dialogOpen, setDialogOpen] = React.useState(false)
  const [filter, setFilter] = React.useState<FilterKind>('all')
  const [includeInactive, setIncludeInactive] = React.useState(false)

  const [loading, setLoading] = React.useState(true)
  const [loaded, setLoaded] = React.useState(false)
  const [refreshing, setRefreshing] = React.useState(false)
  const [loadingMore, setLoadingMore] = React.useState(false)
  const [isFetching, setIsFetching] = React.useState(false)
  const [items, setItems] = React.useState<UnifiedScheduledItem[]>([])
  const [inactiveItems, setInactiveItems] = React.useState<UnifiedScheduledItem[] | null>(null)
  const [activeTotal, setActiveTotal] = React.useState(0)
  const [hasMoreActive, setHasMoreActive] = React.useState(false)
  const [hasMoreInactive, setHasMoreInactive] = React.useState(false)
  const [busyKey, setBusyKey] = React.useState<string | null>(null)
  const hasLoadedRef = React.useRef(false)
  const requestGenRef = React.useRef(0)
  const inFlightRef = React.useRef(false)
  const mountedRef = React.useRef(true)
  const activeOffsetsRef = React.useRef(EMPTY_RANGE)
  const inactiveOffsetsRef = React.useRef(EMPTY_RANGE)
  const conversationIdRef = React.useRef(conversationId)
  conversationIdRef.current = conversationId
  const includeInactiveRef = React.useRef(includeInactive)
  includeInactiveRef.current = includeInactive
  const showHistory = dialogOpen && includeInactive

  const cadenceLabels = React.useMemo(
    () => ({
      once: t('scheduledCadenceOnce'),
      daily: t('scheduledCadenceDaily'),
      weekdays: t('scheduledCadenceWeekdays'),
      weekly: t('scheduledCadenceWeekly'),
      everyMinutes: (count: number) => t('scheduledCadenceMinutes', { count }),
      everyHours: (count: number) => t('scheduledCadenceHours', { count }),
      everyDays: (count: number) => t('scheduledCadenceDays', { count }),
    }),
    [t],
  )

  const mergeUniqueByKey = React.useCallback(
    (base: UnifiedScheduledItem[], extra: UnifiedScheduledItem[]) => {
      const map = new Map<string, UnifiedScheduledItem>()
      for (const item of base) map.set(item.key, item)
      for (const item of extra) map.set(item.key, item)
      return sortScheduledItems(Array.from(map.values()))
    },
    [],
  )

  const fetchItems = React.useCallback(
    async (options?: { withInactive?: boolean; silent?: boolean; append?: boolean }) => {
      const wantInactive = options?.withInactive ?? false
      const append = options?.append ?? false
      if (append && inFlightRef.current) {
        return
      }
      const gen = ++requestGenRef.current
      inFlightRef.current = true
      setIsFetching(true)
      const offsetsRef = wantInactive ? inactiveOffsetsRef : activeOffsetsRef
      const range = offsetsRef.current
      const schedOffset = append ? range.sched : 0
      const trigOffset = append ? range.trig : 0
      const schedEnd = append
        ? schedOffset + (schedOffset < range.schedTotal ? PAGE_SIZE : 0)
        : Math.max(PAGE_SIZE, range.schedEnd)
      const trigEnd = append
        ? trigOffset + (trigOffset < range.trigTotal ? PAGE_SIZE : 0)
        : Math.max(PAGE_SIZE, range.trigEnd)
      if (append) {
        // A live refresh that supersedes this request must include the requested page.
        offsetsRef.current = { ...range, schedEnd, trigEnd }
      }
      if (!options?.silent) {
        if (append) {
          setLoadingMore(true)
        } else if (hasLoadedRef.current) {
          setRefreshing(true)
        } else {
          setLoading(true)
        }
      }
      try {
        const requestConversationId = conversationIdRef.current
        const [schedRes, trigRes] = await Promise.all([
          fetchScheduledRange(
            (page) => colslandApi.listScheduledEvents(requestConversationId, wantInactive, page),
            schedOffset, schedEnd, range.schedTotal,
          ),
          fetchScheduledRange(
            (page) => colslandApi.listTriggers(requestConversationId, wantInactive, page),
            trigOffset, trigEnd, range.trigTotal,
          ),
        ])
        if (!mountedRef.current || gen !== requestGenRef.current) {
          return
        }
        const { items: schedRows, total: schedTotal } = schedRes
        const { items: trigRows, total: trigTotal } = trigRes
        const nextSchedOffset = schedOffset + schedRows.length
        const nextTrigOffset = trigOffset + trigRows.length
        offsetsRef.current = {
          sched: nextSchedOffset,
          trig: nextTrigOffset,
          schedTotal,
          trigTotal,
          schedEnd: nextSchedOffset,
          trigEnd: nextTrigOffset,
        }
        const unified = unifyScheduledItems(schedRows, trigRows)
        const more = nextSchedOffset < schedTotal || nextTrigOffset < trigTotal
        if (wantInactive) {
          setHasMoreInactive(more)
          setInactiveItems((prev) =>
            append && prev ? mergeUniqueByKey(prev, unified) : unified,
          )
        } else {
          setHasMoreActive(more)
          setActiveTotal(schedTotal + trigTotal)
          setItems((prev) => (append ? mergeUniqueByKey(prev, unified) : unified))
        }
        hasLoadedRef.current = true
        setLoaded(true)
      } catch (error) {
        if (mountedRef.current && gen === requestGenRef.current) {
          setLoaded(true)
        }
        if (!options?.silent && mountedRef.current && gen === requestGenRef.current) {
          console.error('Failed to load scheduled tasks:', error)
        }
      } finally {
        if (mountedRef.current && gen === requestGenRef.current) {
          inFlightRef.current = false
          setIsFetching(false)
          setLoading(false)
          setRefreshing(false)
          setLoadingMore(false)
        }
      }
    },
    [mergeUniqueByKey],
  )

  React.useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      requestGenRef.current += 1
    }
  }, [])

  React.useEffect(() => {
    requestGenRef.current += 1
    inFlightRef.current = false
    setIsFetching(false)
    setInactiveItems(null)
    setItems([])
    setActiveTotal(0)
    setHasMoreActive(false)
    setHasMoreInactive(false)
    setLoaded(false)
    setLoading(true)
    activeOffsetsRef.current = EMPTY_RANGE
    inactiveOffsetsRef.current = EMPTY_RANGE
    hasLoadedRef.current = false
  }, [conversationId])

  React.useEffect(() => {
    void fetchItems({
      withInactive: showHistory,
      silent: hasLoadedRef.current,
    })
  }, [conversationId, fetchItems, refreshToken, showHistory])

  React.useEffect(() => {
    onVisibilityChange?.(items.length > 0, loaded)
  }, [items.length, loaded, onVisibilityChange])

  const kindLabel = (kind: UnifiedScheduledItem['kind']) => {
    switch (kind) {
      case 'script':
        return t('scheduledKindScript')
      case 'rule':
        return t('scheduledKindRule')
      case 'task':
        return t('scheduledKindTask')
      default:
        return t('scheduledKindReminder')
    }
  }

  const statusLabel = (status: UnifiedScheduledItem['status']) => {
    switch (status) {
      case 'paused':
        return t('scheduledStatusPaused')
      case 'completed':
        return t('scheduledStatusCompleted')
      case 'cancelled':
        return t('scheduledStatusCancelled')
      default:
        return t('scheduledStatusActive')
    }
  }

  const nextRunText = (item: UnifiedScheduledItem) => {
    if (item.status === 'paused') return t('scheduledStatusPaused')
    if (item.status === 'completed') return t('scheduledStatusCompleted')
    if (item.status === 'cancelled') return t('scheduledStatusCancelled')
    return formatNextRunLabel(item.nextRunAt, {
      locale,
      todayLabel: t('activityToday'),
      tomorrowLabel: t('scheduledTomorrow'),
    })
  }

  const runAction = async (
    item: UnifiedScheduledItem,
    action: 'pause' | 'resume' | 'cancel',
  ) => {
    if (busyKey) return
    const actionConversationId = conversationIdRef.current
    setBusyKey(`${item.key}:${action}`)
    try {
      if (item.source === 'schedule') {
        if (action === 'cancel') {
          await colslandApi.cancelScheduledEvent(item.id)
          toast.success(t('scheduledActionCancelled'))
        } else if (action === 'resume') {
          await colslandApi.resumeScheduledEvent(item.id)
          toast.success(t('scheduledActionResumed'))
        }
      } else {
        if (action === 'pause') {
          await colslandApi.pauseTrigger(item.id)
          toast.success(t('scheduledActionPaused'))
        } else if (action === 'resume') {
          await colslandApi.resumeTrigger(item.id)
          toast.success(t('scheduledActionResumed'))
        } else {
          await colslandApi.cancelTrigger(item.id)
          toast.success(t('scheduledActionCancelled'))
        }
      }
      if (conversationIdRef.current === actionConversationId) {
        await fetchItems({
          withInactive: includeInactiveRef.current,
          silent: false,
        })
      }
    } catch {
      toast.error(t('scheduledActionFailed'))
    } finally {
      setBusyKey(null)
    }
  }

  const activeDialogSource = includeInactive ? (inactiveItems ?? items) : items
  const filteredDialogItems = React.useMemo(
    () =>
      filter === 'all'
        ? activeDialogSource
        : activeDialogSource.filter((it) => it.source === filter),
    [activeDialogSource, filter],
  )

  if (loading && !hasLoadedRef.current) {
    return (
      <div className="mb-6 space-y-3" data-testid="bot-scheduled-skeleton">
        <Skeleton className="h-4 w-28" />
        <div className="flex items-start gap-3">
          <Skeleton className="size-11 shrink-0 rounded-xl" />
          <div className="min-w-0 flex-1 space-y-2 pt-0.5">
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-3.5 w-1/2" />
          </div>
        </div>
      </div>
    )
  }

  const hasMoreDialog = includeInactive ? hasMoreInactive : hasMoreActive
  const displayTotal = Math.max(activeTotal, items.length)
  const previewItems = items.slice(0, PREVIEW_LIMIT)

  return (
    <>
      {items.length === 0 ? (
        <div className="mb-4 text-center" data-testid="bot-scheduled-empty-history">
          <button
            type="button"
            data-testid="bot-scheduled-view-all"
            onClick={() => {
              setIncludeInactive(true)
              setDialogOpen(true)
            }}
            className="inline-flex min-h-11 items-center justify-center rounded-lg px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:min-h-8"
          >
            {t('scheduledViewAll')}
          </button>
        </div>
      ) : (
        <section className="mb-6" data-testid="bot-scheduled-section">
          <button
            type="button"
            data-testid="bot-scheduled-toggle"
            aria-expanded={expanded}
            onClick={() => setExpanded((prev) => !prev)}
            className="mb-3 flex w-full items-center justify-between rounded-lg py-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="text-[15px] font-semibold tracking-tight text-foreground">
              {t('scheduledTasksCount', { count: displayTotal })}
            </span>
            {expanded ? (
              <ChevronDown className="size-4 text-muted-foreground" aria-hidden="true" />
            ) : (
              <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
            )}
          </button>

          {expanded && (
            <div className="space-y-3">
              {previewItems.map((item) => {
                const nextText = nextRunText(item)
                const cadence = formatCadenceLabel(item, cadenceLabels)
                const isWatch = item.source === 'trigger'
                return (
                  <button
                    key={item.key}
                    type="button"
                    data-testid="bot-scheduled-item"
                    onClick={() => setDialogOpen(true)}
                    className="flex w-full items-start gap-3 rounded-xl p-1.5 text-left transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <ScheduledItemIcon item={item} />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[15px] font-semibold leading-snug text-foreground">
                        {item.title}
                      </p>
                      {nextText && (
                        <p
                          className={cn(
                            'mt-0.5 text-[13.5px] leading-snug tabular-nums',
                            item.status === 'paused'
                              ? 'text-amber-600 dark:text-amber-400'
                              : 'text-foreground/85',
                          )}
                        >
                          {nextText}
                        </p>
                      )}
                      <p className="mt-0.5 truncate text-[12.5px] leading-snug text-muted-foreground">
                        {cadence}
                        {isWatch ? ` · ${kindLabel(item.kind)}` : ''}
                      </p>
                    </div>
                  </button>
                )
              })}

              <div className="pt-1 text-center">
                <button
                  type="button"
                  data-testid="bot-scheduled-view-all"
                  onClick={() => setDialogOpen(true)}
                  className="inline-flex min-h-11 items-center justify-center rounded-lg px-3 py-2 text-[14px] font-semibold text-foreground transition-colors hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:min-h-10"
                >
                  {t('scheduledViewAll')}
                </button>
              </div>
            </div>
          )}
        </section>
      )}

      <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
        <DialogContent
          className="flex max-h-[85svh] w-[calc(100vw-2rem)] flex-col gap-4 overflow-hidden sm:max-w-xl"
          data-testid="bot-scheduled-dialog"
        >
          <DialogHeader className="shrink-0 pr-8">
            <DialogTitle>{t('scheduledDialogTitle')}</DialogTitle>
            <DialogDescription>{t('scheduledDialogDesc')}</DialogDescription>
          </DialogHeader>

          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1 rounded-lg bg-muted/60 p-1">
              {(['all', 'schedule', 'trigger'] as const).map((key) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={filter === key}
                  onClick={() => setFilter(key)}
                  className={cn(
                    'min-h-11 rounded-md px-3 py-1 text-xs font-medium transition-colors sm:min-h-7 sm:px-2.5',
                    filter === key
                      ? 'bg-background text-foreground shadow-sm'
                      : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {key === 'all'
                    ? t('scheduledFilterAll')
                    : key === 'schedule'
                      ? t('scheduledFilterSchedules')
                      : t('scheduledFilterWatches')}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                aria-pressed={includeInactive}
                onClick={() => setIncludeInactive((prev) => !prev)}
                className="text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
              >
                {includeInactive ? t('scheduledHideInactive') : t('scheduledShowInactive')}
              </button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-11 shrink-0 text-muted-foreground hover:text-foreground sm:size-8"
                aria-label={t('scheduledRefresh')}
                disabled={refreshing}
                onClick={() => void fetchItems({ withInactive: includeInactive })}
              >
                <RefreshCw
                  className={cn('size-3.5', refreshing && 'animate-spin')}
                  aria-hidden="true"
                />
              </Button>
            </div>
          </div>

          <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto pr-1">
            {filteredDialogItems.length === 0 ? (
              <div className="py-12 text-center text-sm text-muted-foreground">
                {t('scheduledEmpty')}
              </div>
            ) : (
              filteredDialogItems.map((item) => {
                const cadence = formatCadenceLabel(item, cadenceLabels)
                const nextText = nextRunText(item)
                const isActive = item.status === 'active'
                const isPaused = item.status === 'paused'
                const isTerminal = item.status === 'completed' || item.status === 'cancelled'
                return (
                  <div
                    key={item.key}
                    data-testid="bot-scheduled-dialog-item"
                    className="flex items-start gap-3 rounded-xl border border-border/60 bg-background p-3"
                  >
                    <ScheduledItemIcon item={item} />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <p className="truncate text-[14.5px] font-semibold text-foreground">
                          {item.title}
                        </p>
                        <span className="rounded-md bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground">
                          {kindLabel(item.kind)}
                        </span>
                        <span
                          className={cn(
                            'rounded-md px-1.5 py-0.5 text-[11px] font-medium',
                            isActive
                              ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
                              : isPaused
                                ? 'bg-amber-500/10 text-amber-700 dark:text-amber-400'
                                : 'bg-muted text-muted-foreground',
                          )}
                        >
                          {statusLabel(item.status)}
                        </span>
                      </div>
                      <p className="mt-1 text-xs tabular-nums text-muted-foreground">
                        {nextText ? `${nextText} · ` : ''}
                        {cadence}
                        {item.isOneShot ? ` · ${t('scheduledOneShotTag')}` : ''}
                      </p>
                      {item.lastError && (
                        <p className="mt-1 line-clamp-2 text-xs text-destructive">
                          {item.lastError}
                        </p>
                      )}
                    </div>

                    {!isTerminal && (
                      <div className="flex shrink-0 items-center gap-1">
                        {item.source === 'trigger' && isActive && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="size-11 sm:size-8"
                            aria-label={`${t('scheduledPause')}: ${item.title}`}
                            disabled={busyKey !== null}
                            onClick={() => void runAction(item, 'pause')}
                          >
                            {busyKey === `${item.key}:pause` ? (
                              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                            ) : (
                              <Pause className="size-4" aria-hidden="true" />
                            )}
                          </Button>
                        )}
                        {isPaused && (item.source === 'trigger' || item.scheduleMode === 'cron') && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="size-11 sm:size-8"
                            aria-label={`${t('scheduledResume')}: ${item.title}`}
                            disabled={busyKey !== null}
                            onClick={() => void runAction(item, 'resume')}
                          >
                            {busyKey === `${item.key}:resume` ? (
                              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                            ) : (
                              <Play className="size-4" aria-hidden="true" />
                            )}
                          </Button>
                        )}
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="size-11 text-muted-foreground hover:text-destructive sm:size-8"
                          aria-label={`${t('scheduledCancel')}: ${item.title}`}
                          disabled={busyKey !== null}
                          onClick={() => void runAction(item, 'cancel')}
                        >
                          {busyKey === `${item.key}:cancel` ? (
                            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                          ) : (
                            <X className="size-4" aria-hidden="true" />
                          )}
                        </Button>
                      </div>
                    )}
                  </div>
                )
              })
            )}
            {hasMoreDialog && (
              <div className="pt-2 text-center">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="min-h-11 sm:min-h-8"
                  disabled={loadingMore || refreshing || isFetching}
                  onClick={() =>
                    void fetchItems({ withInactive: includeInactive, append: true })
                  }
                >
                  {loadingMore && (
                    <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />
                  )}
                  {t('scheduledLoadMore')}
                </Button>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
