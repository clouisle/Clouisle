'use client'

import * as React from 'react'
import Link from 'next/link'
import { useTranslations } from 'next-intl'
import { ArrowLeft, Bot, FolderKanban, Settings2, Users } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { ProjectSettingsSheet } from './project-settings-sheet'
import { useWorkspace } from './workspace-context'

export function ProjectInfoPanel() {
  const t = useTranslations('platform.colslandWorkspace')
  const { project, canManage, loading } = useWorkspace()
  const [settingsOpen, setSettingsOpen] = React.useState(false)

  if (loading || !project) {
    return (
      <div className="h-full animate-pulse rounded-2xl border bg-card" />
    )
  }

  return (
    <>
      <div className="flex h-full min-h-0 flex-col rounded-2xl border bg-card p-4 text-card-foreground shadow-lg shadow-black/5">
        <Link
          href="/colsland"
          className="inline-flex items-center gap-1.5 text-xs text-muted-foreground transition hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" aria-hidden="true" />
          {t('allProjects')}
        </Link>

        <div className="mt-5 flex items-start gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl border bg-background">
            <FolderKanban className="size-5 text-muted-foreground" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2 className="truncate text-base font-semibold">{project.name}</h2>
            <p className="truncate text-xs text-muted-foreground">{project.team.name}</p>
          </div>
        </div>

        {project.description && (
          <p className="mt-4 text-xs leading-relaxed text-muted-foreground">
            {project.description}
          </p>
        )}

        <dl className="mt-5 grid grid-cols-2 gap-2 text-[11px]">
          <div className="rounded-lg border px-3 py-2">
            <dt className="text-muted-foreground">{t('documentsLabel')}</dt>
            <dd className="mt-0.5 text-sm font-medium">{project.document_count}</dd>
          </div>
          <div className="rounded-lg border px-3 py-2">
            <dt className="text-muted-foreground">{t('filesCountLabel')}</dt>
            <dd className="mt-0.5 text-sm font-medium">{project.asset_count}</dd>
          </div>
          <div className="rounded-lg border px-3 py-2">
            <dt className="flex items-center gap-1 text-muted-foreground">
              <Users className="size-3" aria-hidden="true" />
              {t('membersLabel')}
            </dt>
            <dd className="mt-0.5 text-sm font-medium">{project.member_count}</dd>
          </div>
          <div className="rounded-lg border px-3 py-2">
            <dt className="flex items-center gap-1 text-muted-foreground">
              <Bot className="size-3" aria-hidden="true" />
              {t('agentsLabel')}
            </dt>
            <dd className="mt-0.5 text-sm font-medium">{project.agent_count}</dd>
          </div>
        </dl>

        <div className="mt-auto pt-5">
          <Button
            variant="outline"
            className="w-full"
            disabled={!canManage}
            onClick={() => setSettingsOpen(true)}
          >
            <Settings2 className="mr-2 size-4" aria-hidden="true" />
            {t('projectSettings')}
          </Button>
        </div>
      </div>

      <ProjectSettingsSheet open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  )
}
