'use client'

import * as React from 'react'
import { useLocale, useTranslations } from 'next-intl'
import type { VersioningController, VersionSelection } from '@blocknote/core/extensions'

import { Button } from '@/components/ui/button'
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
      <header
        className="fixed inset-x-0 top-0 z-[62] flex h-16 items-center gap-2 border-b bg-background px-4 sm:gap-4"
        data-testid="history-toolbar"
      >
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          ← {t('historyBack')}
        </Button>
        <Button
          type="button"
          size="sm"
          onClick={() => void restore()}
          disabled={!canRestore || selected < 0 || busy}
        >
          {t('historyRestore')}
        </Button>
        <div className="ml-auto flex items-center gap-2">
          <span className="text-sm text-muted-foreground">
            {t('historyPosition', { current: selected + 2, total: rows.length + 1 })}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={selected < 0 || busy}
            onClick={() => navigate(selected - 1)}
          >
            {t('historyPrevious')}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={selected + 1 >= rows.length || busy}
            onClick={() => navigate(selected + 1)}
          >
            {t('historyNext')}
          </Button>
        </div>
      </header>
      <aside
        className="fixed bottom-0 right-0 top-16 z-[62] flex w-64 flex-col border-l bg-background sm:w-80"
        data-testid="history-timeline"
      >
        <h2 className="border-b px-5 py-4 font-semibold">{t('history')}</h2>
        <ScrollArea className="min-h-0 flex-1">
          <Button
            type="button"
            variant="ghost"
            disabled={busy}
            onClick={() => navigate(-1)}
            className={cn(
              'h-auto w-full justify-start rounded-none border-b px-5 py-4 text-left',
              selected === -1 && 'border-l-2 border-l-primary bg-accent',
            )}
          >
            <span className="font-medium text-primary">{t('historyCurrent')}</span>
          </Button>
          {timeline.map(({ row, day, time, showDay }, index) => {
            const authors = (
              (row.metadata as { authors?: Array<{ username?: string; id?: string }> } | undefined)
                ?.authors ?? []
            ).slice(0, 3)
            return (
              <React.Fragment key={row.id}>
                {showDay && (
                  <div className="border-b bg-muted/30 px-5 py-2 text-xs text-muted-foreground">
                    {day}
                  </div>
                )}
                <Button
                  type="button"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => navigate(index)}
                  className={cn(
                    'h-auto w-full justify-start rounded-none border-b px-5 py-3 text-left font-normal',
                    selected === index && 'border-l-2 border-l-primary bg-accent',
                  )}
                >
                  <span className="flex flex-col items-start gap-1">
                    <span className="font-medium text-primary">{time}</span>
                    {row.name && <span>{row.name}</span>}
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
          {state.history.status === 'pending' && (
            <p className="p-4 text-sm text-muted-foreground">{t('historyLoading')}</p>
          )}
          {state.history.status !== 'pending' && !rows.length && (
            <p className="p-4 text-sm text-muted-foreground">{t('historyEmpty')}</p>
          )}
          {state.nextCursor && (
            <Button
              type="button"
              variant="ghost"
              className="w-full"
              disabled={busy || state.history.status === 'pending'}
              onClick={() =>
                void controller
                  .loadMore()
                  .then(result => setError(result.status === 'error'))
                  .catch(() => setError(true))
              }
            >
              {t('historyLoadMore')}
            </Button>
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
