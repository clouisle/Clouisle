'use client'

import * as React from 'react'
import Link from 'next/link'
import { useTranslations } from 'next-intl'
import { ArrowLeft, FolderKanban, Settings2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { ProjectSettingsSheet } from './project-settings-sheet'
import { useWorkspace } from './workspace-context'

export function ProjectInfoPanel() {
  const t = useTranslations('platform.colslandWorkspace')
  const { project, canManage, loading } = useWorkspace()
  const [settingsOpen, setSettingsOpen] = React.useState(false)

  if (loading || !project) {
    return <div className="h-24 shrink-0 animate-pulse border-b bg-muted/30" />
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
        <Link
          href="/colsland"
          className="inline-flex items-center gap-1.5 text-xs text-muted-foreground transition hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" aria-hidden="true" />
          {t('allProjects')}
        </Link>

        <div className="flex items-start gap-2">
          <span className="grid size-8 shrink-0 place-items-center rounded-lg border bg-background">
            <FolderKanban className="size-4 text-muted-foreground" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold" title={project.name}>
              {project.name}
            </h2>
            <p className="truncate text-[11px] text-muted-foreground">
              {project.team.name}
            </p>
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

        <Button
          variant="outline"
          size="sm"
          className="w-full"
          disabled={!canManage}
          onClick={() => setSettingsOpen(true)}
        >
          <Settings2 className="mr-2 size-4" aria-hidden="true" />
          {t('projectSettings')}
        </Button>
      </div>

      <ProjectSettingsSheet open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  )
}
