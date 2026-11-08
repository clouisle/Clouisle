'use client'

import * as React from 'react'
import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { useOptionalColslandTransition } from '@/components/layout/colsland-transition'
import { PanelLeftOpen } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  Sidebar,
  SidebarInset,
  SidebarProvider,
  SidebarRail,
  useSidebar,
} from '@/components/ui/sidebar'
import { ProjectTree } from './project-tree'
import { AssetPreviewPanel } from './asset-preview-panel'
import type { ProjectAsset } from '@/lib/api'
import { ProjectInfoPanel } from './project-info-panel'
import { useWorkspace } from './workspace-context'

function FloatingSidebarTrigger() {
  const t = useTranslations('platform.colslandWorkspace')
  const { isMobile, open, toggleSidebar } = useSidebar()
  if (!isMobile && open) return null
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            variant="outline"
            size="icon"
            aria-label={t('expandSidebar')}
            className="fixed left-3 top-3 z-30 bg-background/90 shadow-sm backdrop-blur"
            onClick={() => toggleSidebar()}
          >
            <PanelLeftOpen className="size-4" aria-hidden="true" />
          </Button>
        }
      />
      <TooltipContent side="right">{t('expandSidebar')}</TooltipContent>
    </Tooltip>
  )
}

export function WorkspaceFrame({ children }: { children: React.ReactNode }) {
  const t = useTranslations('platform.colslandWorkspace')
  const { project, loading, error } = useWorkspace()
  const transition = useOptionalColslandTransition()
  const pathname = usePathname()
  const [previewAsset, setPreviewAsset] = React.useState<ProjectAsset | null>(null)

  React.useEffect(() => {
    setPreviewAsset(null)
  }, [pathname])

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
        <div className="mx-auto grid w-full max-w-[1700px] gap-4 px-4 pt-4 sm:px-6 lg:grid-cols-[300px_minmax(0,1fr)] lg:pt-6">
          <div className="h-[55vh] animate-pulse rounded-2xl border bg-card lg:h-[calc(100dvh-3rem)]" />
          <div className="h-[60vh] animate-pulse rounded-2xl border bg-card" />
        </div>
      </main>
    )
  }

  return (
    <SidebarProvider
      style={{ '--sidebar-width': '300px' } as React.CSSProperties}
    >
      <Sidebar className="border-r">
        <ProjectInfoPanel />
        <ProjectTree
          activeAssetId={previewAsset?.id ?? null}
          onSelectAsset={setPreviewAsset}
        />
        <SidebarRail />
      </Sidebar>
      <SidebarInset>
        <FloatingSidebarTrigger />
        <div className="min-h-0 flex-1 overflow-y-auto">
          {previewAsset ? (
            <div className="h-full min-h-0">
              <AssetPreviewPanel asset={previewAsset} onClose={() => setPreviewAsset(null)} />
            </div>
          ) : (
            <div className="mx-auto w-full max-w-4xl px-4 py-4 sm:px-6">
              {children}
            </div>
          )}
        </div>
      </SidebarInset>
    </SidebarProvider>
  )
}
