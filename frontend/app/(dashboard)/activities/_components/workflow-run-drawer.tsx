'use client'

import * as React from 'react'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  CheckCircle,
  XCircle,
  Clock,
  Loader,
  Ban,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  SkipForward,
  Trash2,
} from 'lucide-react'
import { toast } from 'sonner'
import { workflowsApi, type WorkflowRun, type NodeExecution } from '@/lib/api'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Separator } from '@/components/ui/separator'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { formatDateTime } from '@/lib/utils'
import { useCanPerform } from '@/components/permission-guard'
import { renderNodeOutput } from '@/app/(platform)/app/apps/workflow/[id]/_components/node-output-renderer'

interface WorkflowRunDrawerProps {
  runId: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onDelete?: () => void
}

type WorkflowTranslation = (key: string) => string

// Helper to format duration
function formatDuration(ms: number | null | undefined): string {
  if (!ms) return '-'
  const seconds = Math.floor(ms / 1000)
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  const remainingSeconds = seconds % 60
  return `${minutes}m ${remainingSeconds}s`
}

// Status badge component
function StatusBadge({ status, tWorkflow }: { status: string; tWorkflow: WorkflowTranslation }) {
  const statusConfig: Record<string, { icon: React.ReactNode; className: string; label: string }> = {
    success: {
      icon: <CheckCircle className="h-3 w-3" />,
      className: 'bg-green-500/10 text-green-700 dark:text-green-400 border-green-500/20',
      label: tWorkflow('completed'),
    },
    failed: {
      icon: <XCircle className="h-3 w-3" />,
      className: 'bg-red-500/10 text-red-700 dark:text-red-400 border-red-500/20',
      label: tWorkflow('failed'),
    },
    running: {
      icon: <Loader className="h-3 w-3 animate-spin" />,
      className: 'bg-blue-500/10 text-blue-700 dark:text-blue-400 border-blue-500/20',
      label: tWorkflow('running'),
    },
    pending: {
      icon: <Clock className="h-3 w-3" />,
      className: 'bg-gray-500/10 text-gray-700 dark:text-gray-400 border-gray-500/20',
      label: tWorkflow('pending'),
    },
    waiting: {
      icon: <Clock className="h-3 w-3" />,
      className: 'bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/20',
      label: tWorkflow('waiting'),
    },

    cancelled: {
      icon: <Ban className="h-3 w-3" />,
      className: 'bg-yellow-500/10 text-yellow-700 dark:text-yellow-400 border-yellow-500/20',
      label: tWorkflow('cancelled'),
    },
    skipped: {
      icon: <SkipForward className="h-3 w-3" />,
      className: 'bg-gray-500/10 text-gray-700 dark:text-gray-400 border-gray-500/20',
      label: tWorkflow('runDrawer.statusSkipped'),
    },
    timeout: {
      icon: <AlertTriangle className="h-3 w-3" />,
      className: 'bg-orange-500/10 text-orange-700 dark:text-orange-400 border-orange-500/20',
      label: tWorkflow('timeout'),
    },
  }

  const config = statusConfig[status] || statusConfig.pending

  return (
    <Badge variant="outline" className={config.className}>
      <span className="flex items-center gap-1">
        {config.icon}
        {config.label}
      </span>
    </Badge>
  )
}

function NodeExecutionTraceCard({
  node,
  tWorkflow,
}: {
  node: NodeExecution
  tWorkflow: WorkflowTranslation
}) {
  const [isExpanded, setIsExpanded] = React.useState(false)
  const hasDetails = Boolean(
    node.inputs ||
    node.config_snapshot ||
    node.outputs ||
    node.error_message ||
    node.model_used ||
    (node.total_tokens !== null && node.total_tokens !== undefined) ||
    (node.prompt_tokens !== null && node.prompt_tokens !== undefined) ||
    (node.completion_tokens !== null && node.completion_tokens !== undefined)
  )

  return (
    <div className="border rounded-lg overflow-hidden">
      <button
        type="button"
        className="flex w-full items-center gap-2 p-3 text-left hover:bg-muted/50 transition-colors"
        onClick={() => hasDetails && setIsExpanded((expanded) => !expanded)}
        aria-expanded={hasDetails ? isExpanded : undefined}
      >
        {hasDetails ? (
          isExpanded ? <ChevronDown className="h-4 w-4 text-muted-foreground" /> : <ChevronRight className="h-4 w-4 text-muted-foreground" />
        ) : (
          <span className="w-4" />
        )}
        <span className="text-xs font-mono text-muted-foreground">{node.execution_order + 1}</span>
        <span className="flex-1 text-sm font-medium truncate">{node.node_name}</span>
        <span className="text-xs text-muted-foreground">{formatDuration(node.execution_duration_ms)}</span>
        <StatusBadge status={node.status} tWorkflow={tWorkflow} />
      </button>

      {isExpanded && (
        <div className="border-t bg-muted/30 p-3 space-y-3">
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
            <span><span className="text-muted-foreground">{tWorkflow('runDrawer.nodeType')}</span> {node.node_type}</span>
            {node.model_used && <span><span className="text-muted-foreground">{tWorkflow('runDrawer.model')}</span> {node.model_used}</span>}
            {node.total_tokens !== null && node.total_tokens !== undefined && (
              <span><span className="text-muted-foreground">{tWorkflow('runDrawer.tokenTotal')}</span> {node.total_tokens.toLocaleString()}</span>
            )}
          </div>

          {(node.prompt_tokens !== null || node.completion_tokens !== null) && (
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
              {node.prompt_tokens !== null && node.prompt_tokens !== undefined && (
                <span><span className="text-muted-foreground">{tWorkflow('runDrawer.tokenPrompt')}</span> {node.prompt_tokens.toLocaleString()}</span>
              )}
              {node.completion_tokens !== null && node.completion_tokens !== undefined && (
                <span><span className="text-muted-foreground">{tWorkflow('runDrawer.tokenCompletion')}</span> {node.completion_tokens.toLocaleString()}</span>
              )}
            </div>
          )}

          {node.inputs && (
            <div className="space-y-1">
              <span className="text-xs text-muted-foreground">{tWorkflow('runDrawer.input')}</span>
              <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-background p-2 text-[10px] font-mono">{JSON.stringify(node.inputs, null, 2)}</pre>
            </div>
          )}
          {node.config_snapshot && (
            <div className="space-y-1">
              <span className="text-xs text-muted-foreground">{tWorkflow('runDrawer.configuration')}</span>
              <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-words rounded bg-background p-2 text-[10px] font-mono">{JSON.stringify(node.config_snapshot, null, 2)}</pre>
            </div>
          )}
          {node.outputs && (
            <div className="space-y-1">
              <span className="text-xs text-muted-foreground">{tWorkflow('runDrawer.outputLabel')}</span>
              {renderNodeOutput(node.node_type, node.outputs, tWorkflow)}
            </div>
          )}
          {node.error_message && (
            <div className="space-y-1">
              <span className="text-xs font-medium text-red-500">{tWorkflow('runDrawer.errorLabel')}</span>
              <div className="rounded bg-red-50 p-2 text-xs text-red-600 dark:bg-red-900/20 dark:text-red-400">{node.error_message}</div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export function WorkflowRunDrawer({ runId, open, onOpenChange, onDelete }: WorkflowRunDrawerProps) {
  const t = useTranslations('activities')
  const tWorkflow = useTranslations('workflow')
  const locale = useLocale()
  const commonT = useTranslations('common')
  const { canPerform } = useCanPerform()
  const canDeleteWorkflowRun = canPerform('workflow:delete')

  const [run, setRun] = React.useState<WorkflowRun | null>(null)
  const [nodeExecutions, setNodeExecutions] = React.useState<NodeExecution[]>([])
  const [loading, setLoading] = React.useState(true)
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false)

  // Load run details
  React.useEffect(() => {
    if (!open || !runId) return

    const loadRunDetails = async () => {
      try {
        setLoading(true)

        const [runData, nodesData] = await Promise.all([
          workflowsApi.getWorkflowRun(runId),
          workflowsApi.getRunNodeExecutions(runId),
        ])

        setRun(runData)
        setNodeExecutions(nodesData)
      } catch (error) {
        console.error('Failed to load run details:', error)
      } finally {
        setLoading(false)
      }
    }

    void loadRunDetails()
  }, [runId, open])

  const handleDelete = async () => {
    try {
      await workflowsApi.deleteWorkflowRun(runId)
      toast.success(t('runDetail.deleteSuccess'))
      onDelete?.()
      onOpenChange(false)
    } catch (error) {
      console.error('Failed to delete run:', error)
    } finally {
      setDeleteDialogOpen(false)
    }
  }

  if (loading || !run) {
    return (
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetContent className="sm:max-w-2xl p-0 flex flex-col">
          <SheetHeader className="px-6 py-4 border-b shrink-0">
            <SheetTitle>{t('runDetail.title')}</SheetTitle>
          </SheetHeader>
          <div className="flex-1 flex items-center justify-center">
            <Loader className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        </SheetContent>
      </Sheet>
    )
  }

  return (
    <>
      <Sheet open={open} onOpenChange={onOpenChange}>
        <SheetContent className="sm:max-w-2xl p-0 flex flex-col">
          <SheetHeader className="px-6 py-4 border-b shrink-0">
            <SheetTitle>{t('runDetail.title')}</SheetTitle>
            <SheetDescription>
              <code className="text-xs">{run.id}</code>
            </SheetDescription>
          </SheetHeader>

          <div className="flex-1 overflow-y-auto">
            <div className="px-6 py-6 space-y-6">
            {/* Basic Info */}
            <div>
              <h3 className="text-sm font-semibold mb-3">{t('runDetail.basicInfo')}</h3>
              <div className="space-y-2 text-sm">
                <div className="flex justify-between">
                  <span className="text-muted-foreground">{t('table.status')}</span>
                  <StatusBadge status={run.status} tWorkflow={tWorkflow} />
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">{t('table.triggerType')}</span>
                  <Badge variant="outline">{run.trigger_type}</Badge>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">{t('table.createdAt')}</span>
                  <span>{formatDateTime(run.created_at, locale)}</span>
                </div>
                {run.started_at && (
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">{t('runDetail.startedAt')}</span>
                    <span>{formatDateTime(run.started_at, locale)}</span>
                  </div>
                )}
                {run.finished_at && (
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">{t('runDetail.finishedAt')}</span>
                    <span>{formatDateTime(run.finished_at, locale)}</span>
                  </div>
                )}
                <div className="flex justify-between">
                  <span className="text-muted-foreground">{t('table.duration')}</span>
                  <span>{formatDuration(run.total_duration_ms)}</span>
                </div>
                {run.is_debug && (
                  <div className="flex justify-between">
                    <span className="text-muted-foreground">{t('runDetail.debugMode')}</span>
                    <Badge variant="secondary">{t('runDetail.debug')}</Badge>
                  </div>
                )}
              </div>
            </div>

            <Separator />

            {/* Execution Stats */}
            <div>
              <h3 className="text-sm font-semibold mb-3">{t('runDetail.executionStats')}</h3>
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-1">
                  <p className="text-xs text-muted-foreground">{t('runDetail.executedNodes')}</p>
                  <p className="text-2xl font-bold">{run.executed_nodes}/{run.total_nodes}</p>
                </div>
                <div className="space-y-1">
                  <p className="text-xs text-muted-foreground">{t('runDetail.failedNodes')}</p>
                  <p className="text-2xl font-bold text-destructive">{run.failed_nodes}</p>
                </div>
                {run.total_token_usage && Object.keys(run.total_token_usage).length > 0 && (
                  <div className="space-y-1 col-span-2">
                    <p className="text-xs text-muted-foreground">{t('runDetail.totalTokens')}</p>
                    <p className="text-2xl font-bold">
                      {Object.values(run.total_token_usage).reduce((a, b) => a + b, 0).toLocaleString()}
                    </p>
                  </div>
                )}
              </div>
            </div>

            <Separator />

            {/* Error Info */}
            {run.error_message && (
              <>
                <div>
                  <h3 className="text-sm font-semibold mb-3">{t('runDetail.errorInfo')}</h3>
                  <Alert variant="destructive">
                    <XCircle className="h-4 w-4" />
                    <AlertTitle>{tWorkflow('failed')}</AlertTitle>
                    <AlertDescription className="mt-2 text-sm">
                      {run.error_message}
                    </AlertDescription>
                    {run.error_node_id && (
                      <AlertDescription className="mt-2 text-xs text-muted-foreground">
                        {tWorkflow('runDrawer.nodeLabel')}: <code>{run.error_node_id}</code>
                      </AlertDescription>
                    )}
                  </Alert>
                </div>
                <Separator />
              </>
            )}

            {/* Inputs/Outputs */}
            <div>
              <Tabs defaultValue="trace">
                <TabsList className="grid w-full grid-cols-3">
                  <TabsTrigger value="inputs">{t('runDetail.inputs')}</TabsTrigger>
                  <TabsTrigger value="outputs">{t('runDetail.outputs')}</TabsTrigger>
                  <TabsTrigger value="trace">{tWorkflow('runDrawer.trace')}</TabsTrigger>
                </TabsList>
                <TabsContent value="inputs" className="mt-4">
                  <pre className="text-xs bg-muted p-4 rounded-md overflow-x-auto">
                    {JSON.stringify(run.inputs, null, 2)}
                  </pre>
                </TabsContent>
                <TabsContent value="outputs" className="mt-4">
                  {run.outputs ? (
                    <pre className="text-xs bg-muted p-4 rounded-md overflow-x-auto">
                      {JSON.stringify(run.outputs, null, 2)}
                    </pre>
                  ) : (
                    <p className="text-sm text-muted-foreground text-center py-4">
                      {t('runDetail.noOutputs')}
                    </p>
                  )}
                </TabsContent>
                <TabsContent value="trace" className="mt-4">
                  {nodeExecutions.length === 0 ? (
                    <p className="text-sm text-muted-foreground text-center py-4">
                      {t('runDetail.noNodeExecutions')}
                    </p>
                  ) : (
                    <div className="space-y-2">
                      {nodeExecutions.map((node) => (
                        <NodeExecutionTraceCard
                          key={node.id}
                          node={node}
                          tWorkflow={tWorkflow}
                        />
                      ))}
                    </div>
                  )}
                </TabsContent>
              </Tabs>
            </div>


            {/* Actions */}
            <div className="flex justify-end gap-2 pt-4">
              <Button
                variant="outline"
                onClick={() => onOpenChange(false)}
              >
                {commonT('close')}
              </Button>
              {canDeleteWorkflowRun && (
                <Button
                  variant="destructive"
                  onClick={() => setDeleteDialogOpen(true)}
                >
                  <Trash2 className="mr-2 h-4 w-4" />
                  {t('runDetail.deleteRun')}
                </Button>
              )}
            </div>
          </div>
        </div>
        </SheetContent>
      </Sheet>

      {/* Delete Confirmation Dialog */}
      <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('runDetail.deleteRun')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('runDetail.confirmDelete')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{commonT('cancel')}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={handleDelete}
            >
              {commonT('delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
