'use client'

import * as React from 'react'
import { useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { ArrowLeft, FolderKanban, Settings2 } from 'lucide-react'
import { FloatingCard } from './floating-card'
import { ProjectSettingsSheet } from './project-settings-sheet'
import { useWorkspace } from './workspace-context'
import { Button } from '@/components/ui/button'

export function ProjectCard({
  open,
  onOpenChange,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useTranslations('platform.colslandWorkspace')
  const router = useRouter()
  const { project, canManage, loading } = useWorkspace()
  const [settingsOpen, setSettingsOpen] = React.useState(false)

  return (
    <>
      <FloatingCard
        title={project?.name || t('projectFallback')}
        icon={<FolderKanban className="size-4 text-muted-foreground" aria-hidden="true" />}
        open={open}
        onOpenChange={onOpenChange}
      >
        {loading ? (
          <div className="h-16 animate-pulse rounded-lg bg-muted" />
        ) : project ? (
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">{project.team.name}</p>
            {project.description && (
              <p className="line-clamp-3 text-xs">{project.description}</p>
            )}
            <div className="flex flex-wrap gap-2 text-[11px]">
              <span className="rounded-full border px-2 py-0.5">
                {t('documentCount', { count: project.document_count })}
              </span>
              <span className="rounded-full border px-2 py-0.5">
                {t('assetCount', { count: project.asset_count })}
              </span>
              <span className="rounded-full border px-2 py-0.5">
                {t('memberCount', { count: project.member_count })}
              </span>
            </div>
            <div className="flex flex-wrap gap-2 pt-1">
              <Button
                variant="outline"
                size="sm"
                onClick={() => router.push('/colsland')}
              >
                <ArrowLeft className="mr-1.5 size-3.5" aria-hidden="true" />
                {t('allProjects')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={!canManage}
                onClick={() => setSettingsOpen(true)}
              >
                <Settings2 className="mr-1.5 size-3.5" aria-hidden="true" />
                {t('projectSettings')}
              </Button>
            </div>
          </div>
        ) : (
          <p>{t('projectUnavailable')}</p>
        )}
      </FloatingCard>
      {project && (
        <ProjectSettingsSheet
          open={settingsOpen}
          onOpenChange={setSettingsOpen}
        />
      )}
    </>
  )
}
