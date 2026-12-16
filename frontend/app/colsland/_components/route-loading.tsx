'use client'

import * as React from 'react'
import { Loader2 } from 'lucide-react'
import { useTranslations } from '@/lib/i18n'
import { Skeleton } from '@/components/ui/skeleton'

const SIDEBAR_ROW_WIDTHS = ['w-36', 'w-24', 'w-40', 'w-20', 'w-28']

function resolvePathname(pathname?: string): string {
  if (pathname) return pathname
  return typeof window === 'undefined' ? '' : window.location.pathname
}

export function ColslandProjectCardSkeleton() {
  return (
    <div className="flex h-36 flex-col justify-between rounded-xl bg-card p-3 ring-1 ring-foreground/10 shadow-xs">
      <div className="flex items-start gap-2">
        <Skeleton className="size-8 shrink-0 rounded-lg" />
        <div className="min-w-0 flex-1 space-y-2">
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-4/5" />
        </div>
      </div>
      <div className="flex items-center gap-x-3 border-t pt-1.5">
        <Skeleton className="h-3 w-12" />
        <Skeleton className="h-3 w-12" />
        <Skeleton className="h-3 w-12" />
        <Skeleton className="ml-auto h-4 w-12 rounded-full" />
      </div>
    </div>
  )
}

export function ColslandHomeLoading() {
  return (
    <main
      aria-busy="true"
      className="min-h-screen bg-background"
    >
      <div
        aria-hidden="true"
        className="flex w-full flex-col gap-8 px-8 pb-36 pt-14"
      >
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <Skeleton className="h-3 w-20" />
            <Skeleton className="h-8 w-48 max-w-full" />
            <Skeleton className="h-4 w-80 max-w-full" />
          </div>
          <div className="flex items-center gap-2">
            <Skeleton className="h-9 w-24 rounded-md" />
            <Skeleton className="h-9 w-28 rounded-md" />
          </div>
        </header>
        <section>
          <Skeleton className="h-4 w-20" />
          <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {[0, 1, 2, 3].map(index => (
              <ColslandProjectCardSkeleton key={index} />
            ))}
          </div>
        </section>
      </div>
    </main>
  )
}

export function ColslandTodoLoading() {
  return (
    <main aria-busy="true" className="min-h-screen bg-background">
      <div
        aria-hidden="true"
        className="w-full px-8 pb-4 pt-6"
      >
        <Skeleton className="h-8 w-40" />
        <div className="mt-6 grid gap-3 md:grid-cols-3">
          {[0, 1, 2].map(index => (
            <Skeleton key={index} className="h-64 rounded-xl border" />
          ))}
        </div>
      </div>
    </main>
  )
}

export function ColslandDocumentLoading() {
  const t = useTranslations('platform.colslandWorkspace')
  return (
    <div className="flex min-h-0 w-full items-start">
      <section className="mx-auto w-full max-w-4xl px-5 pb-36 pt-14 sm:px-12 sm:pt-16">
        <div className="mb-6 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span className="inline-flex items-center gap-1.5">
            <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
            {t('openingDocument')}
          </span>
          <Skeleton className="ml-auto h-7 w-44 max-w-full" />
        </div>
        <div className="space-y-3" aria-hidden="true">
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-11/12" />
          <Skeleton className="h-4 w-4/5" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      </section>
    </div>
  )
}

function ColslandFileLoading() {
  return (
    <div className="h-full p-4" aria-hidden="true">
      <Skeleton className="h-full min-h-40 w-full rounded-xl bg-muted/40" />
    </div>
  )
}

function ColslandIndexLoading() {
  return (
    <div
      className="flex min-h-[60vh] items-center justify-center"
      aria-hidden="true"
    >
      <div className="w-full max-w-md space-y-3">
        <Skeleton className="mx-auto h-4 w-40" />
        <Skeleton className="mx-auto h-3 w-64 max-w-full" />
      </div>
    </div>
  )
}

export function ColslandContentLoading({ pathname }: { pathname?: string }) {
  const path = resolvePathname(pathname)
  if (path.includes('/files/')) return <ColslandFileLoading />
  if (path.includes('/documents/')) return <ColslandDocumentLoading />
  return <ColslandIndexLoading />
}

export function ColslandWorkspaceLoading({ pathname }: { pathname?: string }) {
  const path = resolvePathname(pathname)
  return (
    <main
      aria-busy="true"
      className="flex min-h-svh w-full bg-background"
    >
      <aside
        aria-hidden="true"
        className="hidden h-svh w-[300px] shrink-0 flex-col border-r bg-sidebar md:flex"
      >
        <div className="shrink-0 space-y-3 border-b p-3">
          <div className="flex items-start gap-2">
            <Skeleton className="size-8 shrink-0 rounded-lg" />
            <div className="min-w-0 flex-1 space-y-1.5 pt-0.5">
              <Skeleton className="h-4 w-32 max-w-full" />
              <Skeleton className="h-3 w-20" />
            </div>
            <div className="ml-auto flex shrink-0 items-center gap-0.5">
              <Skeleton className="size-8 rounded-md" />
              <Skeleton className="size-8 rounded-md" />
            </div>
          </div>
          <div className="grid grid-cols-4 gap-1">
            {[0, 1, 2, 3].map(index => (
              <Skeleton key={index} className="h-[42px] rounded-md border" />
            ))}
          </div>
        </div>
        <div className="space-y-2 p-3">
          <div className="flex items-center justify-between px-1">
            <Skeleton className="h-4 w-16" />
            <div className="flex items-center gap-1">
              {[0, 1, 2].map(index => (
                <Skeleton key={index} className="size-7 rounded-md" />
              ))}
            </div>
          </div>
          <div className="space-y-1 pt-1">
            {SIDEBAR_ROW_WIDTHS.map((width, index) => (
              <div key={index} className="flex items-center gap-2 px-1 py-1.5">
                <Skeleton className="size-4 shrink-0 rounded" />
                <Skeleton className={`h-3.5 ${width}`} />
              </div>
            ))}
          </div>
        </div>
      </aside>
      <div className="flex h-svh max-h-svh min-w-0 flex-1 flex-col overflow-hidden">
        <div className="min-h-0 flex-1 overflow-hidden">
          <div
            className={
              path.includes('/files/')
                ? 'h-full min-h-0'
                : path.includes('/documents/')
                  ? 'w-full'
                  : 'mx-auto w-full max-w-4xl px-4 py-4 sm:px-6'
            }
          >
            <ColslandContentLoading pathname={path} />
          </div>
        </div>
      </div>
    </main>
  )
}
