'use client'

import * as React from 'react'
import { useParams, useRouter } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { useTeam } from '@/contexts/team-context'
import { usePermissions } from '@/hooks/use-permissions'
import { ArrowLeft, ExternalLink, FileText, Activity, LayoutGrid, GitBranch } from 'lucide-react'
import Image from '@/lib/image'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { workflowsApi, type Workflow } from '@/lib/api/workflows'
import { WorkflowApiContent } from './_components/workflow-api-content'

export default function WorkflowApiPage() {
  const params = useParams()
  const router = useRouter()
  const t = useTranslations('workflow')
  const { currentTeam } = useTeam()
  const { user } = usePermissions()
  const [workflow, setWorkflow] = React.useState<Workflow | null>(null)
  const [loading, setLoading] = React.useState(true)

  const isWorkflowOwner = Boolean(user?.id && workflow?.created_by_id === user.id)
  const isWorkflowTeamAdmin = Boolean(
    workflow && currentTeam?.id === workflow.team_id && (currentTeam.role === 'owner' || currentTeam.role === 'admin')
  )
  const canViewMonitor = Boolean(
    workflow && (user?.is_superuser || isWorkflowTeamAdmin || isWorkflowOwner)
  )
  const workflowId = params.id as string

  React.useEffect(() => {
    const fetchWorkflow = async () => {
      try {
        const data = await workflowsApi.getWorkflow(workflowId)
        setWorkflow(data)
      } catch (error) {
        console.error('Failed to fetch workflow:', error)
      } finally {
        setLoading(false)
      }
    }

    void fetchWorkflow()
  }, [workflowId])

  if (loading) {
    return (
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
          <Skeleton className="h-9 w-9 rounded-md" />
          <Skeleton className="h-9 w-36 rounded-md" />
        </div>
        <div className="flex-1 p-6">
          <Skeleton className="h-10 w-64 mb-6" />
          <Skeleton className="h-96 rounded-lg" />
        </div>
      </div>
    )
  }

  if (!workflow) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="text-center">
          <p className="text-muted-foreground">{t('workflowNotFound')}</p>
          <Button
            variant="outline"
            className="mt-4"
            onClick={() => router.push('/app/apps/workflow')}
          >
            <ArrowLeft className="mr-2 h-4 w-4" />
            {t('backToWorkflows')}
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Header */}
      <div className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
        {/* Back Button */}
        <Button
          variant="ghost"
          size="icon"
          className="h-9 w-9 bg-card shadow-sm"
          onClick={() => router.push('/app/apps')}
        >
          <ArrowLeft className="h-4 w-4" />
        </Button>

        {/* Workflow Dropdown Menu */}
        <DropdownMenu>
          <DropdownMenuTrigger className="inline-flex items-center justify-center rounded-md text-sm font-medium ring-offset-background transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 border border-input hover:bg-accent hover:text-accent-foreground h-9 bg-card shadow-sm gap-2 px-2">
            {workflow.icon ? (
              workflow.icon.startsWith('http') || workflow.icon.startsWith('/') ? (
                <Image
                  src={workflow.icon}
                  alt={workflow.name || ''}
                  width={20}
                  height={20}
                  className="rounded object-cover"
                  unoptimized
                />
              ) : (
                <span className="text-base">{workflow.icon}</span>
              )
            ) : (
              <div className="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-primary/10">
                <GitBranch className="h-3 w-3 text-primary" />
              </div>
            )}
            <span className="text-sm font-medium max-w-32 truncate">{workflow.name || t('untitled')}</span>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-48">
            <DropdownMenuItem
              className="gap-2"
              onClick={() => router.push(`/app/apps/workflow/${workflowId}`)}
            >
              <LayoutGrid className="h-4 w-4" />
              <span>{t('orchestrate')}</span>
            </DropdownMenuItem>
            <DropdownMenuItem className="gap-2 bg-primary/10 text-primary">
              <ExternalLink className="h-4 w-4" />
              <span>{t('accessApi')}</span>
            </DropdownMenuItem>
            <DropdownMenuItem
              className="gap-2"
              onClick={() => router.push(`/app/apps/workflow/${workflowId}/logs`)}
            >
              <FileText className="h-4 w-4" />
              <span>{t('logs')}</span>
            </DropdownMenuItem>
            {canViewMonitor && (
              <DropdownMenuItem
                className="gap-2"
                onClick={() => router.push(`/app/apps/workflow/${workflowId}/monitor`)}
              >
                <Activity className="h-4 w-4" />
                <span>{t('monitor')}</span>
              </DropdownMenuItem>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {/* Content */}
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <WorkflowApiContent workflow={workflow} />
      </div>
    </div>
  )
}
