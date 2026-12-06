'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  RotateCcw,
} from 'lucide-react'
import type { VersioningController, VersionSelection } from '@blocknote/core/extensions'

import { Button } from '@/components/ui/button'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Switch } from '@/components/ui/switch'
import { colorForUser } from '@/lib/collab/presence'
import { cn } from '@/lib/utils'

export interface VersionHistoryPanelProps {
  controller: VersioningController
  canRestore: boolean
  onClose: () => void
}

export function VersionHistoryPanel({ controller, canRestore, onClose }: VersionHistoryPanelProps) {
  const t = useTranslations('platform.colslandWorkspace')
  const locale = useLocale()
  const state = React.useSyncExternalStore(
    controller.store.subscribe,
    () => controller.store.state,
    () => controller.store.state,
  )
  const [showChanges, setShowChanges] = React.useState(true)
  const [error, setError] = React.useState(false)

  const rows = React.useMemo(
    () => (state.mode === 'versions' ? state.history.data ?? [] : []),
    [state],
  )

  const select = React.useCallback(
    async (target: VersionSelection, compare: boolean) => {
      const index = target.type === 'current' ? -1 : rows.findIndex(row => row.id === target.id)
      // Current is the pristine captured document: selecting it must never
      // render change marks, whatever the "show changes" switch says.
      const sessionGroup = (rows[index]?.metadata as { operation_group_id?: string | null } | undefined)?.operation_group_id
      const baseline = compare && target.type === 'snapshot'
        ? rows[index + 1] ?? (sessionGroup ? rows[index] : undefined)
        : undefined
      try {
        const result = await controller.select(target, baseline ? { compareTo: baseline.id } : undefined)
        setError(result.status === 'error')
      } catch {
        setError(true)
      }
    },
    [controller, rows],
  )

  React.useEffect(() => {
    void controller
      .list()
      .then(result => setError(result.status === 'error'))
      .catch(() => setError(true))
  }, [controller])

  const loadMoreSentinelRef = React.useRef<HTMLDivElement | null>(null)
  const loadingMoreRef = React.useRef(false)
  const historyState = state.mode === 'versions' ? state : null

  // Infinite scroll: reaching the bottom loads the next page without a button.
  React.useEffect(() => {
    const sentinel = loadMoreSentinelRef.current
    if (!sentinel || !historyState?.nextCursor) return
    if (typeof IntersectionObserver === 'undefined') return
    const scrollRoot = sentinel.closest('[data-slot="scroll-area-viewport"]')
    const observer = new IntersectionObserver(
      entries => {
        if (!entries.some(entry => entry.isIntersecting)) return
        if (loadingMoreRef.current) return
        if (
          historyState.history.status === 'pending'
          || historyState.pending
          || historyState.restoring
        ) {
          return
        }
        loadingMoreRef.current = true
        controller
          .loadMore()
          .then(result => setError(result.status === 'error'))
          .catch(() => setError(true))
          .finally(() => {
            loadingMoreRef.current = false
          })
      },
      { root: scrollRoot, rootMargin: '160px' },
    )
    observer.observe(sentinel)
    return () => observer.disconnect()
  }, [
    controller,
    historyState,
    historyState?.nextCursor,
    historyState?.history.status,
    historyState?.pending,
    historyState?.restoring,
  ])

  const timeline = React.useMemo(() => {
    const dayFormatter = new Intl.DateTimeFormat(locale, { dateStyle: 'long' })
    const timeFormatter = new Intl.DateTimeFormat(locale, { timeStyle: 'short' })
    return rows.map((row, index) => {
      const date = new Date(row.createdAt)
      const day = dayFormatter.format(date)
      const previous = index > 0 ? dayFormatter.format(new Date(rows[index - 1].createdAt)) : ''
      return { row, day, time: timeFormatter.format(date), showDay: day !== previous }
    })
  }, [locale, rows])

  if (state.mode !== 'versions') return null

  const selected = state.displayed.type === 'current'
    ? -1
    : rows.findIndex(row => row.id === (state.displayed.type === 'snapshot' ? state.displayed.id : ''))
  const busy = Boolean(state.pending || state.restoring)

  const navigate = (index: number) => {
    if (index < 0) void select({ type: 'current' }, false)
    else if (rows[index]) void select({ type: 'snapshot', id: rows[index].id }, showChanges)
  }

  const restore = async () => {
    if (state.displayed.type !== 'snapshot' || !window.confirm(t('historyRestoreConfirm'))) return
    try {
      const result = await controller.restore(state.displayed.id)
      if (result.status === 'done') onClose()
      else if (result.status === 'error') setError(true)
    } catch {
      setError(true)
    }
  }

  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={onClose}
              data-testid="history-back"
              aria-label={t('historyBack')}
              className="fixed left-6 top-6 z-[62] h-9 w-9 border border-input bg-card shadow-sm"
            >
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Button>
          }
        />
        <TooltipContent side="bottom">{t('historyBack')}</TooltipContent>
      </Tooltip>
      <Button
        type="button"
        variant="ghost"
        onClick={() => void restore()}
        disabled={!canRestore || selected < 0 || busy}
        data-testid="history-restore"
        className="fixed right-[calc(16rem+1.5rem)] top-6 z-[62] h-9 gap-2 border border-input bg-card px-3 text-sm font-medium shadow-sm hover:bg-accent sm:right-[calc(20rem+1.5rem)]"
      >
        <span className="flex size-6 items-center justify-center rounded-md bg-primary/10 text-primary">
          <RotateCcw className="h-4 w-4" aria-hidden="true" />
        </span>
        {t('historyRestore')}
      </Button>
      <aside
        className="fixed bottom-0 right-0 top-0 z-[62] flex w-64 flex-col border-l bg-background sm:w-80"
        data-testid="history-timeline"
      >
        <div className="flex items-center justify-between gap-2 border-b px-4 py-2.5">
          <h2 className="font-semibold">{t('history')}</h2>
          <div className="flex items-center gap-1" data-testid="history-pager">
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    className="size-7"
                    aria-label={t('historyPrevious')}
                    disabled={selected < 0 || busy}
                    onClick={() => navigate(selected - 1)}
                  >
                    <ChevronLeft className="size-4" aria-hidden="true" />
                  </Button>
                }
              />
              <TooltipContent side="bottom">{t('historyPrevious')}</TooltipContent>
            </Tooltip>
            <span
              className="min-w-10 text-center text-xs tabular-nums text-muted-foreground"
              data-testid="history-position"
            >
              {selected + 2} / {rows.length + 1}
            </span>
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="outline"
                    size="icon"
                    className="size-7"
                    aria-label={t('historyNext')}
                    disabled={selected + 1 >= rows.length || busy}
                    onClick={() => navigate(selected + 1)}
                  >
                    <ChevronRight className="size-4" aria-hidden="true" />
                  </Button>
                }
              />
              <TooltipContent side="bottom">{t('historyNext')}</TooltipContent>
            </Tooltip>
          </div>
        </div>
        <ScrollArea className="min-h-0 flex-1" data-testid="history-records">
          <div className="relative px-3 py-2">
            <span
              aria-hidden="true"
              className="pointer-events-none absolute bottom-4 left-[25px] top-4 z-[1] w-px bg-border"
            />
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => navigate(-1)}
              className={cn(
                'relative h-auto w-full justify-start rounded-md px-3 py-2.5 pl-9 text-left font-normal transition-colors hover:bg-accent/60',
                selected === -1 && 'bg-accent',
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  'absolute left-[9px] top-4 z-[2] size-2 rounded-full border-2',
                  selected === -1
                    ? 'border-primary bg-primary'
                    : 'border-border bg-background',
                )}
              />
              <span className="flex flex-col items-start gap-1">
                <span
                  className={cn(
                    'text-sm font-medium',
                    selected === -1 ? 'text-primary' : 'text-foreground',
                  )}
                >
                  {t('historyCurrent')}
                </span>
              </span>
            </Button>
            {timeline.map(({ row, day, time, showDay }, index) => {
              const authors = (
                (row.metadata as { authors?: Array<{ username?: string; id?: string }> } | undefined)
                  ?.authors ?? []
              ).slice(0, 3)
              const active = selected === index
              return (
                <React.Fragment key={row.id}>
                  {showDay && (
                    <div className="mb-1 mt-4 pl-9 pr-2 text-[11px] font-medium tracking-wide text-muted-foreground">
                      {day}
                    </div>
                  )}
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => navigate(index)}
                    className={cn(
                      'relative h-auto w-full justify-start rounded-md px-3 py-2.5 pl-9 text-left font-normal transition-colors hover:bg-accent/60',
                      active && 'bg-accent',
                    )}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        'absolute left-[9px] top-4 z-[2] size-2 rounded-full border-2',
                        active
                          ? 'border-primary bg-primary'
                          : 'border-border bg-background',
                      )}
                    />
                    <span className="flex min-w-0 flex-col items-start gap-1">
                      <span className="flex w-full min-w-0 items-baseline gap-2">
                        <span
                          className={cn(
                            'shrink-0 text-sm font-medium',
                            active ? 'text-primary' : 'text-foreground',
                          )}
                        >
                          {time}
                        </span>
                        {row.name && (
                          <span className="truncate text-xs text-muted-foreground">
                            {row.name}
                          </span>
                        )}
                      </span>
                      <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                        {authors.length
                          ? authors.map(author => (
                              <span key={author.id ?? author.username} className="inline-flex items-center gap-1">
                                <span
                                  className="size-2 rounded-full"
                                  style={{
                                    backgroundColor: author.id
                                      ? colorForUser(author.id)
                                      : 'var(--muted-foreground)',
                                  }}
                                />
                                {author.username ?? t('historyUnknownAuthor')}
                              </span>
                            ))
                          : t('historyUnknownAuthor')}
                      </span>
                    </span>
                  </Button>
                </React.Fragment>
              )
            })}
          </div>
          {state.history.status === 'pending' && (
            <p className="p-4 text-sm text-muted-foreground">{t('historyLoading')}</p>
          )}
          {state.history.status !== 'pending' && !rows.length && (
            <p className="p-4 text-sm text-muted-foreground">{t('historyEmpty')}</p>
          )}
          {state.nextCursor && (
            <div ref={loadMoreSentinelRef} className="h-1 w-full" aria-hidden="true" />
          )}
          {(error || state.history.status === 'error') && (
            <div role="alert" className="p-4 text-sm text-destructive">
              {t('historyError')}{' '}
              <Button
                type="button"
                variant="link"
                size="sm"
                className="h-auto p-0"
                onClick={() =>
                  void controller
                    .list()
                    .then(result => setError(result.status === 'error'))
                    .catch(() => setError(true))
                }
              >
                {t('historyRetry')}
              </Button>
            </div>
          )}
        </ScrollArea>
        <label className="flex items-center justify-between border-t px-5 py-4 text-sm">
          <span>{t('historyShowChanges')}</span>
          <Switch
            checked={showChanges}
            disabled={busy || !rows[selected + 1]}
            onCheckedChange={checked => {
              setShowChanges(checked)
              // Current is always shown raw, so only a stored version needs
              // its comparison refreshed when the switch flips.
              if (state.displayed.type === 'snapshot') void select(state.displayed, checked)
            }}
          />
        </label>
      </aside>
    </>
  )
}
