'use client'

import * as React from 'react'
import Link from 'next/link'
import { useTranslations } from 'next-intl'
import { useOptionalColslandTransition } from '@/components/layout/colsland-transition'
import { ProjectCard } from './project-card'
import { DocumentCard } from './document-card'
import { AssetCard } from './asset-card'
import { useWorkspace } from './workspace-context'

export function WorkspaceFrame({ children }: { children: React.ReactNode }) {
  const t = useTranslations('platform.colslandWorkspace')
  const { project, loading, error } = useWorkspace()
  const transition = useOptionalColslandTransition()
  const [cards, setCards] = React.useState({ project: true, documents: true, assets: true })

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
        <div className="mx-auto grid w-full max-w-[1600px] gap-4 px-4 pt-4 sm:px-6 lg:grid-cols-[minmax(280px,340px)_1fr] lg:pt-6">
          <div className="h-40 animate-pulse rounded-2xl border bg-card" />
          <div className="h-[60vh] animate-pulse rounded-2xl border bg-card" />
        </div>
      </main>
    )
  }

  return (
    <main className="min-h-screen bg-background">
      <div className="mx-auto grid w-full max-w-[1600px] gap-4 px-4 pt-4 sm:px-6 lg:grid-cols-[minmax(280px,340px)_minmax(0,1fr)] lg:pt-6">
        <aside className="flex min-h-0 flex-col gap-3 lg:sticky lg:top-6 lg:h-[calc(100dvh-3rem)]">
          <div className="flex min-h-0 flex-col gap-3 lg:flex-1 lg:overflow-hidden lg:pr-1">
            <div className="min-h-0 lg:flex-1">
              <ProjectCard
                open={cards.project}
                onOpenChange={open => setCards(current => ({ ...current, project: open }))}
              />
            </div>
            <div className="min-h-0 lg:flex-1">
              <DocumentCard
                open={cards.documents}
                onOpenChange={open => setCards(current => ({ ...current, documents: open }))}
              />
            </div>
            <div className="min-h-0 lg:flex-1">
              <AssetCard
                open={cards.assets}
                onOpenChange={open => setCards(current => ({ ...current, assets: open }))}
              />
            </div>
          </div>
        </aside>
        <div className="min-w-0">{children}</div>
      </div>
    </main>
  )
}
