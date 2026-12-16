'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { usePathname } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { useOptionalColslandTransition } from '@/components/layout/colsland-transition'
import { MessageCenterLauncher } from '@/components/im/message-center-launcher'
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
import { ProjectInfoPanel } from './project-info-panel'
import { ColslandContentLoading } from './route-loading'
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
  const { error } = useWorkspace()
  const transition = useOptionalColslandTransition()
  const pathname = usePathname()
  const isFileRoute = pathname.includes('/files/')
  const isDocumentRoute = pathname.includes('/documents/')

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

  return (
    <SidebarProvider
      style={{ '--sidebar-width': '300px' } as React.CSSProperties}
    >
      <Sidebar className="border-r">
        <ProjectInfoPanel />
        <ProjectTree />
        <SidebarRail />
      </Sidebar>
      <SidebarInset>
        <FloatingSidebarTrigger />
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className={isFileRoute ? 'h-full min-h-0' : isDocumentRoute ? 'w-full' : 'mx-auto w-full max-w-4xl px-4 py-4 sm:px-6'}>
            <React.Suspense
              fallback={<ColslandContentLoading pathname={pathname} />}
            >
              {children}
            </React.Suspense>
          </div>
        </div>
        {/* 独立工作区自带消息中心入口：贴右下角，避开左上侧栏开关与侧栏内容 */}
        <div className="fixed bottom-4 right-4 z-30">
          <MessageCenterLauncher />
        </div>
      </SidebarInset>
    </SidebarProvider>
  )
}
