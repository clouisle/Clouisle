'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { useTranslations } from '@/lib/i18n'
import { ArrowLeft, FolderKanban, PanelLeftClose, Settings2 } from 'lucide-react'
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useSidebar } from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { MessageCenterLauncher } from '@/components/im/message-center-launcher'
import { ProjectSettingsSheet } from './project-settings-sheet'
import { useWorkspace } from './workspace-context'

export function ProjectInfoPanel() {
  const t = useTranslations('platform.colslandWorkspace')
  const { toggleSidebar } = useSidebar()
  const { project, canManage, loading } = useWorkspace()
  const [settingsOpen, setSettingsOpen] = React.useState(false)

  if (loading || !project) {
    return (
      <div className="shrink-0 space-y-3 border-b p-3" aria-hidden="true">
        <div className="flex items-start gap-2">
          <Skeleton className="size-8 shrink-0 rounded-lg" />
          <div className="min-w-0 flex-1 space-y-1.5 pt-0.5">
            <Skeleton className="h-4 w-32 max-w-full" />
            <Skeleton className="h-3 w-20" />
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-0.5">
            <Skeleton className="size-8 rounded-md" />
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
    )
  }

  const counts = [
    { label: t('documentsLabel'), value: project.document_count },
    { label: t('filesCountLabel'), value: project.asset_count },
    { label: t('membersLabel'), value: project.member_count },
    { label: t('agentsLabel'), value: project.agent_count },
  ]

  return (
    <>
      <div className="shrink-0 space-y-3 border-b p-3">
        <div className="flex items-start gap-2">
          <Tooltip>
            <TooltipTrigger
              render={
                <Link
                  href="/colsland"
                  aria-label={t('allProjects')}
                  className="group/logo relative grid size-8 shrink-0 place-items-center rounded-lg border bg-background transition hover:bg-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                >
                  <Avatar className="size-full rounded-[inherit] transition after:hidden group-hover/logo:opacity-0 group-focus-visible/logo:opacity-0">
                    {project.icon && /^(https?:\/\/|\/)/i.test(project.icon) && (
                      <AvatarImage src={project.icon} alt="" className="rounded-[inherit] object-cover" />
                    )}
                    <AvatarFallback className="rounded-[inherit] bg-transparent">
                      <FolderKanban className="size-4 text-muted-foreground" aria-hidden="true" />
                    </AvatarFallback>
                  </Avatar>
                  <ArrowLeft
                    className="absolute size-4 text-muted-foreground opacity-0 transition group-hover/logo:opacity-100 group-focus-visible/logo:opacity-100"
                    aria-hidden="true"
                  />
                </Link>
              }
            />
            <TooltipContent>{t('allProjects')}</TooltipContent>
          </Tooltip>
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold" title={project.name}>
              {project.name}
            </h2>
            <p className="truncate text-[11px] text-muted-foreground">
              {project.team.name}
            </p>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-0.5">
            <MessageCenterLauncher variant="ghost" />
            <Tooltip>
              <TooltipTrigger
                render={
                  <span className={canManage ? 'inline-flex' : 'inline-flex cursor-not-allowed'}>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('projectSettings')}
                      disabled={!canManage}
                      onClick={() => setSettingsOpen(true)}
                    >
                      <Settings2 className="size-4" aria-hidden="true" />
                    </Button>
                  </span>
                }
              />
              <TooltipContent>{t('projectSettings')}</TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={t('collapseSidebar')}
                    className="shrink-0"
                    onClick={() => toggleSidebar()}
                  >
                    <PanelLeftClose className="size-4" aria-hidden="true" />
                  </Button>
                }
              />
              <TooltipContent>{t('collapseSidebar')}</TooltipContent>
            </Tooltip>
          </div>
        </div>

        <dl className="grid grid-cols-4 gap-1 text-center text-[10px]">
          {counts.map(item => (
            <div key={item.label} className="min-w-0 rounded-md border px-1 py-1.5">
              <dd className="text-sm font-medium">{item.value}</dd>
              <dt className="truncate text-muted-foreground">{item.label}</dt>
            </div>
          ))}
        </dl>
      </div>

      <ProjectSettingsSheet open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  )
}
