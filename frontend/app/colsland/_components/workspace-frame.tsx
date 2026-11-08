'use client'

import * as React from 'react'
import Link from 'next/link'
import { useTranslations } from 'next-intl'
import { useOptionalColslandTransition } from '@/components/layout/colsland-transition'
import {
  Sidebar,
  SidebarInset,
  SidebarProvider,
  SidebarRail,
  SidebarTrigger,
} from '@/components/ui/sidebar'
import { ProjectTree } from './project-tree'
import { ProjectInfoPanel } from './project-info-panel'
import { useWorkspace } from './workspace-context'

export function WorkspaceFrame({ children }: { children: React.ReactNode }) {
  const t = useTranslations('platform.colslandWorkspace')
  const { project, loading, error } = useWorkspace()
  const transition = useOptionalColslandTransition()

  React.useEffect(() => {
    if (!transition) return
    transition.registerPage(true)
    return () => transition.registerPage(false)
  }, [transition])

  if (error) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background px-6 text-center">
        <p className="text-sm font-medium">{t('projectUnavailable')}</p>
        <Link className="text-xs text-muted-foreground underline" href="/colsland">
          {t('allProjects')}
        </Link>
      </main>
    )
  }

  if (loading || !project) {
    return (
      <main className="min-h-screen bg-background">
        <div className="mx-auto grid w-full max-w-[1700px] gap-4 px-4 pt-4 sm:px-6 lg:grid-cols-[300px_minmax(0,1fr)_280px] lg:pt-6">
          <div className="h-[55vh] animate-pulse rounded-2xl border bg-card lg:h-[calc(100dvh-3rem)]" />
          <div className="h-[60vh] animate-pulse rounded-2xl border bg-card" />
          <div className="hidden h-[calc(100dvh-3rem)] animate-pulse rounded-2xl border bg-card lg:block" />
        </div>
      </main>
    )
  }

  return (
    <SidebarProvider
      style={{ '--sidebar-width': '300px' } as React.CSSProperties}
    >
      <Sidebar className="border-r">
        <ProjectTree />
        <SidebarRail />
      </Sidebar>
      <SidebarInset>
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex h-12 shrink-0 items-center gap-2 border-b px-4">
            <SidebarTrigger />
            <span className="truncate text-sm font-medium">{project.name}</span>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <div className="mx-auto grid w-full max-w-[1400px] gap-4 px-4 py-4 sm:px-6 lg:grid-cols-[minmax(0,1fr)_280px]">
              <div className="min-w-0">{children}</div>
              <aside className="min-h-0 lg:sticky lg:top-6 lg:h-[calc(100dvh-3rem)]">
                <ProjectInfoPanel />
              </aside>
            </div>
          </div>
        </div>
      </SidebarInset>
    </SidebarProvider>
  )
}
