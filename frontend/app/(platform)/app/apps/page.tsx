'use client'

import * as React from 'react'
import Link from '@/lib/link'
import Image from '@/lib/image'
import { useTranslations } from '@/lib/i18n'
import { useRouter, useSearchParams } from '@/lib/navigation'
import { toast } from 'sonner'
import {
  AppWindow,
  Plus,
  Sparkles,
  GitBranch,
  MoreHorizontal,
  Trash2,
  Copy,
  Send,
  FileEdit,
  MessageSquare,
  Loader2,
  Upload,
  Download,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardTitle,
} from '@/components/ui/card'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Input } from '@/components/ui/input'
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
import { agentsApi, type AgentListItem } from '@/lib/api/agents'
import { workflowsApi, type WorkflowListItem } from '@/lib/api/workflows'
import { useTeam } from '@/contexts/team-context'
import { useRequireTeam } from '@/hooks/use-require-team'
import { usePermissions } from '@/hooks/use-permissions'
import { useDebounce } from '@/hooks/use-debounce'
import { useInfiniteScroll } from '@/hooks/use-infinite-scroll'
import { AppCreateDialog } from './_components/app-create-dialog'
import { useCanPerform } from '@/components/permission-guard'
import { ImportPackageDialog } from '@/components/packages/import-package-dialog'
import { downloadBlob, packagesApi, type ClouisleResourceType } from '@/lib/api/packages'

type AppType = 'all' | 'agent' | 'workflow'

// Unified app item type for display
interface AppItem {
  id: string
  name: string
  description?: string | null
  icon?: string | null
  status: 'draft' | 'published'
  type: 'agent' | 'workflow'
  visibility?: 'private' | 'team' | 'public'
  conversation_count?: number
  message_count?: number
  // Workflow-specific
  run_count?: number
  success_count?: number
  fail_count?: number
  created_at: string
  updated_at: string
  created_by_id?: string | null
  created_by_name?: string | null
}

const PAGE_SIZE = 20

interface SourceState<T> {
  items: T[]
  total: number
  page: number
}

function sourceHasMore<T>(source: SourceState<T>): boolean {
  return source.page > 0 && source.items.length < source.total
}

function appendPage<T extends { id: string }>(
  source: SourceState<T>,
  items: T[],
  total: number | undefined,
  page: number,
): SourceState<T> {
  const seen = new Set(source.items.map((item) => item.id))
  const nextItems = [...source.items]
  for (const item of items) {
    if (seen.has(item.id)) continue
    seen.add(item.id)
    nextItems.push(item)
  }
  const reachedTotal = items.length === 0
    || (total === undefined ? items.length < PAGE_SIZE : nextItems.length >= total)
  return {
    items: nextItems,
    total: reachedTotal ? nextItems.length : total ?? nextItems.length,
    page,
  }
}

export default function AppsPage() {
  const t = useTranslations('apps')
  const packageT = useTranslations('packages')
  const tCommon = useTranslations('common')
  const { currentTeam } = useTeam()
  const { user } = usePermissions()
  const router = useRouter()
  const searchParams = useSearchParams()
  const { canPerform } = useCanPerform()

  // 没有团队时重定向到首页
  useRequireTeam()
  const teamId = currentTeam?.id

  const [activeTab, setActiveTab] = React.useState<AppType>('all')
  const [searchQuery, setSearchQuery] = React.useState('')
  const debouncedSearchQuery = useDebounce(searchQuery, 300)
  const [agentSource, setAgentSource] = React.useState<SourceState<AgentListItem>>({ items: [], total: 0, page: 0 })
  const [workflowSource, setWorkflowSource] = React.useState<SourceState<WorkflowListItem>>({ items: [], total: 0, page: 0 })
  const [isLoading, setIsLoading] = React.useState(true)
  const [isLoadingMore, setIsLoadingMore] = React.useState(false)
  const [loadError, setLoadError] = React.useState<'initial' | 'more' | null>(null)
  const sourcesRef = React.useRef({
    agent: { items: [], total: 0, page: 0 } as SourceState<AgentListItem>,
    workflow: { items: [], total: 0, page: 0 } as SourceState<WorkflowListItem>,
  })
  const generationRef = React.useRef(0)
  const inFlightRef = React.useRef(false)
  const [createDialogOpen, setCreateDialogOpen] = React.useState(false)
  const [initialCreateType, setInitialCreateType] = React.useState<'agent' | 'workflow'>('agent')
  const [importDialogOpen, setImportDialogOpen] = React.useState(false)
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false)
  const [deletingApp, setDeletingApp] = React.useState<AppItem | null>(null)

  // Initialize activeTab from URL parameter after mount
  React.useEffect(() => {
    const tabParam = searchParams.get('tab')
    if (tabParam === 'agent' || tabParam === 'workflow') {
      setActiveTab(tabParam)
    }

    // Auto-open create dialog when navigated with ?action=create
    const actionParam = searchParams.get('action')
    if (actionParam === 'create') {
      const typeParam = searchParams.get('type')
      if (typeParam === 'agent' || typeParam === 'workflow') {
        setInitialCreateType(typeParam)
      }
      setCreateDialogOpen(true)
      // Clear URL params to avoid re-opening on refresh
      const params = new URLSearchParams(searchParams.toString())
      params.delete('action')
      params.delete('type')
      const queryString = params.toString()
      router.replace(window.location.pathname + (queryString ? `?${queryString}` : ''), { scroll: false })
    }
  }, [searchParams, router])

  const commitSources = React.useCallback((
    agent: SourceState<AgentListItem>,
    workflow: SourceState<WorkflowListItem>,
  ) => {
    sourcesRef.current = { agent, workflow }
    setAgentSource(agent)
    setWorkflowSource(workflow)
  }, [])

  // Load (or reload) page 1 of both sources. Team, search, and tab changes start
  // a new generation so responses from the previous generation cannot land.
  const fetchFirstPage = React.useCallback(async () => {
    if (!teamId) {
      generationRef.current += 1
      inFlightRef.current = false
      return
    }
    const generation = ++generationRef.current
    const search = debouncedSearchQuery.trim() || undefined
    inFlightRef.current = true
    setIsLoading(true)
    setIsLoadingMore(false)
    setLoadError(null)
    commitSources(
      { items: [], total: 0, page: 0 },
      { items: [], total: 0, page: 0 },
    )
    try {
      const [agentsData, workflowsData] = await Promise.all([
        agentsApi.getAgents({
          page: 1,
          pageSize: PAGE_SIZE,
          search,
          teamId,
        }),
        workflowsApi.getWorkflows({
          page: 1,
          pageSize: PAGE_SIZE,
          keyword: search,
          teamId,
        }),
      ])
      if (generation !== generationRef.current) return
      commitSources(
        { items: agentsData.items, total: agentsData.total ?? agentsData.items.length, page: 1 },
        { items: workflowsData.items, total: workflowsData.total ?? workflowsData.items.length, page: 1 },
      )
    } catch {
      if (generation !== generationRef.current) return
      setLoadError('initial')
    } finally {
      if (generation === generationRef.current) {
        inFlightRef.current = false
        setIsLoading(false)
      }
    }
  }, [commitSources, teamId, debouncedSearchQuery])

  React.useEffect(() => {
    void fetchFirstPage()
    return () => {
      // Invalidate this effect's generation so a response settling after a
      // dependency change or unmount can never commit.
      generationRef.current += 1
      inFlightRef.current = false
    }
  }, [fetchFirstPage, activeTab])

  const loadMore = React.useCallback(async () => {
    if (!teamId || inFlightRef.current) return
    const requestAgents = activeTab !== 'workflow' && sourceHasMore(sourcesRef.current.agent)
    const requestWorkflows = activeTab !== 'agent' && sourceHasMore(sourcesRef.current.workflow)
    if (!requestAgents && !requestWorkflows) return

    const generation = generationRef.current
    const search = debouncedSearchQuery.trim() || undefined
    const nextAgentPage = sourcesRef.current.agent.page + 1
    const nextWorkflowPage = sourcesRef.current.workflow.page + 1
    inFlightRef.current = true
    setIsLoadingMore(true)
    setLoadError(null)

    const [agentsPage, workflowsPage] = await Promise.all([
      requestAgents
        ? agentsApi
            .getAgents({ page: nextAgentPage, pageSize: PAGE_SIZE, search, teamId })
            .then((data) => ({ ok: true as const, data }))
            .catch(() => ({ ok: false as const, data: null }))
        : null,
      requestWorkflows
        ? workflowsApi
            .getWorkflows({ page: nextWorkflowPage, pageSize: PAGE_SIZE, keyword: search, teamId })
            .then((data) => ({ ok: true as const, data }))
            .catch(() => ({ ok: false as const, data: null }))
        : null,
    ])

    if (generation !== generationRef.current) return

    let nextAgent = sourcesRef.current.agent
    let nextWorkflow = sourcesRef.current.workflow
    if (agentsPage && agentsPage.ok) {
      nextAgent = appendPage(nextAgent, agentsPage.data.items, agentsPage.data.total, nextAgentPage)
    }
    if (workflowsPage && workflowsPage.ok) {
      nextWorkflow = appendPage(nextWorkflow, workflowsPage.data.items, workflowsPage.data.total, nextWorkflowPage)
    }
    commitSources(nextAgent, nextWorkflow)
    setLoadError(agentsPage?.ok === false || workflowsPage?.ok === false ? 'more' : null)
    setIsLoadingMore(false)
    inFlightRef.current = false
  }, [activeTab, commitSources, teamId, debouncedSearchQuery])

  const apps = React.useMemo(() => {
    const merged = [
      ...agentSource.items.map((agent): AppItem => ({
        id: agent.id,
        name: agent.name,
        description: agent.description,
        icon: agent.icon,
        status: agent.status,
        visibility: agent.visibility,
        type: 'agent',
        message_count: agent.message_count,
        created_at: agent.created_at,
        updated_at: agent.updated_at,
        created_by_id: agent.created_by?.id ?? null,
        created_by_name: agent.created_by?.username ?? null,
      })),
      ...workflowSource.items.map((workflow): AppItem => ({
        id: workflow.id,
        name: workflow.name,
        description: workflow.description,
        icon: workflow.icon,
        status: workflow.status,
        visibility: workflow.visibility,
        type: 'workflow',
        success_count: workflow.success_count,
        fail_count: workflow.fail_count,
        created_at: workflow.created_at,
        updated_at: workflow.updated_at,
        created_by_id: workflow.created_by_id ?? null,
        created_by_name: workflow.created_by_name ?? null,
      })),
    ]
    // Independent source pages are unioned and re-sorted; without a unified
    // backend cursor this is the only stable global order over loaded items.
    const seen = new Set<string>()
    return merged
      .filter((app) => {
        const key = `${app.type}:${app.id}`
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
      .sort((a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime())
  }, [agentSource.items, workflowSource.items])

  // Filter apps by type
  const filteredApps = React.useMemo(() => {
    if (activeTab === 'all') return apps
    return apps.filter(app => app.type === activeTab)
  }, [apps, activeTab])
  const firstAgentId = filteredApps.find(app => app.type === 'agent')?.id

  const activeSourceHasMore = activeTab === 'all'
    ? sourceHasMore(agentSource) || sourceHasMore(workflowSource)
    : activeTab === 'agent' ? sourceHasMore(agentSource) : sourceHasMore(workflowSource)

  const handleRetry = () => {
    if (loadError === 'initial') {
      void fetchFirstPage()
    } else {
      void loadMore()
    }
  }

  const scrollSentinelRef = useInfiniteScroll({
    hasMore: activeSourceHasMore && loadError === null,
    loading: isLoading || isLoadingMore,
    onLoadMore: loadMore,
  })

  // Handle delete
  const handleDelete = async () => {
    if (!deletingApp) return
    try {
      if (deletingApp.type === 'agent') {
        await agentsApi.deleteAgent(deletingApp.id)
      } else {
        await workflowsApi.deleteWorkflow(deletingApp.id)
      }
      toast.success(t('appDeleted'))
      setDeleteDialogOpen(false)
      setDeletingApp(null)
      void fetchFirstPage()
    } catch {
      // toast handled by API interceptor
    }
  }

  // Handle duplicate
  const handleDuplicate = async (app: AppItem) => {
    try {
      if (app.type === 'agent') {
        await agentsApi.duplicateAgent(app.id)
      } else {
        await workflowsApi.duplicateWorkflow(app.id)
      }
      toast.success(t('appDuplicated'))
      void fetchFirstPage()
    } catch {
      // toast handled by API interceptor
    }
  }

  const handleExport = async (app: AppItem) => {
    try {
      const { blob, filename } = await packagesApi.export(app.type, app.id)
      downloadBlob(blob, filename)
    } catch {
      // toast handled by API interceptor
    }
  }

  // Handle publish/unpublish
  const handleTogglePublish = async (app: AppItem) => {
    try {
      if (app.type === 'agent') {
        if (app.status === 'published') {
          await agentsApi.unpublishAgent(app.id)
        } else {
          await agentsApi.publishAgent(app.id)
        }
      } else {
        if (app.status === 'published') {
          await workflowsApi.unpublishWorkflow(app.id)
        } else {
          await workflowsApi.publishWorkflow(app.id)
        }
      }
      toast.success(app.status === 'published' ? t('appUnpublished') : t('appPublished'))
      void fetchFirstPage()
    } catch {
      // toast handled by API interceptor
    }
  }

  // Get app icon based on type
  const getAppIcon = (type: 'agent' | 'workflow') => {
    if (type === 'agent') return Sparkles
    return GitBranch
  }

  // Get app link
  const getAppLink = (app: AppItem) => {
    if (app.type === 'agent') return `/app/apps/${app.id}`
    return `/app/apps/workflow/${app.id}`
  }

  // Handle tab change and update URL
  const handleTabChange = (value: string) => {
    const newTab = value as AppType
    setActiveTab(newTab)
    router.push(`?tab=${newTab}`, { scroll: false })
  }

  const expectedImportType: ClouisleResourceType | undefined = activeTab === 'agent' || activeTab === 'workflow' ? activeTab : undefined
  const isTeamAdmin = Boolean(user?.is_superuser || currentTeam?.role === 'owner' || currentTeam?.role === 'admin')
  const canCreateAgent = isTeamAdmin || canPerform('agent:create')
  const canCreateWorkflow = isTeamAdmin || canPerform('workflow:create')
  const canCreateApp = canCreateAgent || canCreateWorkflow
  const isAppOwner = (app: AppItem) => Boolean(user?.id && app.created_by_id === user.id)
  const canEditApp = (app: AppItem) => isTeamAdmin || isAppOwner(app)
  const canDuplicateApp = (app: AppItem) => app.type === 'agent' ? canCreateAgent : canCreateWorkflow
  const canExportApp = (app: AppItem) => isTeamAdmin || isAppOwner(app)
  const canPublishApp = () => isTeamAdmin
  const canDeleteApp = () => isTeamAdmin

  return (
    <div className="py-6 px-8 h-full overflow-y-auto">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">{t('title')}</h1>
          <p className="text-muted-foreground mt-1">{t('description')}</p>
        </div>
        <div className="flex items-center gap-2">
          {currentTeam && canCreateApp && (
            <Button variant="outline" onClick={() => setImportDialogOpen(true)}>
              <Upload className="mr-2 h-4 w-4" />
              {packageT('import')}
            </Button>
          )}
          {canCreateApp && (
            <Button data-testid="apps-create-button" onClick={() => setCreateDialogOpen(true)}>
              <Plus className="mr-2 h-4 w-4" />
              {t('createApp')}
            </Button>
          )}
        </div>
      </div>

      {/* Filters */}
      <div className="flex items-center gap-4 mb-6" suppressHydrationWarning>
        <Tabs value={activeTab} onValueChange={handleTabChange}>
          <TabsList>
            <TabsTrigger value="all">{t('tabs.all')}</TabsTrigger>
            <TabsTrigger value="agent">
              <Sparkles className="mr-1 h-3.5 w-3.5" />
              {t('tabs.agent')}
            </TabsTrigger>
            <TabsTrigger value="workflow">
              <GitBranch className="mr-1 h-3.5 w-3.5" />
              {t('tabs.workflow')}
            </TabsTrigger>
          </TabsList>
        </Tabs>

        <Input
          placeholder={t('searchPlaceholder')}
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          className="max-w-xs"
        />
      </div>

      {/* Content */}
      {isLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
          {Array.from({ length: 8 }).map((_, i) => (
            <Card key={i} size="sm" className="h-36 py-0!" aria-hidden="true">
              <div className="flex flex-col justify-between px-2.5 py-3 h-full">
                <div className="flex items-center gap-2">
                  <Skeleton className="h-8 w-8 shrink-0 rounded-lg" />
                  <div className="flex-1 space-y-1.5">
                    <Skeleton className="h-4 w-2/3" />
                    <Skeleton className="h-3 w-1/3" />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <Skeleton className="h-3 w-full" />
                  <Skeleton className="h-3 w-4/5" />
                </div>
                <div className="flex items-center justify-between">
                  <Skeleton className="h-5 w-14 rounded-full" />
                  <Skeleton className="h-3 w-16" />
                </div>
              </div>
            </Card>
          ))}
        </div>
      ) : filteredApps.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center justify-center py-12">
            <AppWindow className="h-12 w-12 text-muted-foreground mb-4" />
            {loadError ? (
              <>
                <CardTitle className="mb-4">{tCommon('loadFailed')}</CardTitle>
                <Button variant="outline" data-testid="apps-retry" onClick={handleRetry}>
                  {tCommon('retry')}
                </Button>
              </>
            ) : (
              <>
                <CardTitle className="mb-2">{t('noApps')}</CardTitle>
                <CardDescription className="mb-4">{t('noAppsHint')}</CardDescription>
                {canCreateApp && (
                  <Button onClick={() => setCreateDialogOpen(true)}>
                    <Plus className="mr-2 h-4 w-4" />
                    {t('createFirstApp')}
                  </Button>
                )}
              </>
            )}
          </CardContent>
        </Card>
      ) : (
        <div data-testid="apps-grid" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3">
          {filteredApps.map((app) => {
            const AppIcon = getAppIcon(app.type)
            // Check if icon is a URL or emoji
            const isIconUrl = app.icon && (app.icon.startsWith('http') || app.icon.startsWith('/'))
            const isFirstAgent = app.type === 'agent' && app.id === firstAgentId
            return (
              <Card key={`${app.type}:${app.id}`} size="sm" className="group relative hover:shadow-md transition-shadow py-0! h-36" data-testid={isFirstAgent ? 'app-card-first' : `app-card-${app.id}`}>
                <Link href={getAppLink(app)} className="flex flex-col justify-between px-2.5 py-3 h-full">
                  {/* Header */}
                  <div className="flex items-center gap-2">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary relative overflow-hidden">
                      {app.icon ? (
                        isIconUrl ? (
                          <Image
                            src={app.icon}
                            alt={app.name}
                            fill
                            unoptimized
                            className="object-cover"
                          />
                        ) : (
                          <span className="flex h-full w-full items-center justify-center leading-none text-base">{app.icon}</span>
                        )
                      ) : (
                        <AppIcon className="h-4 w-4" />
                      )}
                    </div>
                    <div className="flex-1 min-w-0">
                      <h3 className="text-sm font-medium truncate">
                        {app.name}
                      </h3>
                      {app.created_by_name && (
                        <p className="text-xs text-muted-foreground truncate">
                          {tCommon('createdBy')}：{app.created_by_name}
                        </p>
                      )}
                      <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                        {app.visibility === 'private' && (
                          <Badge
                            variant="outline"
                            className="text-[10px] px-1.5 py-0 border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-300"
                          >
                            {t('visibility.private')}
                          </Badge>
                        )}
                        <Badge
                          variant={app.status === 'published' ? 'default' : 'secondary'}
                          className="text-[10px] px-1.5 py-0"
                        >
                          {app.status === 'published' ? t('published') : t('draft')}
                        </Badge>
                        <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                          {app.type === 'agent' ? (
                            <>
                              <Sparkles className="mr-0.5 h-2.5 w-2.5" />
                              {t('types.agent.title')}
                            </>
                          ) : (
                            <>
                              <GitBranch className="mr-0.5 h-2.5 w-2.5" />
                              {t('types.workflow.title')}
                            </>
                          )}
                        </Badge>
                      </div>
                    </div>
                  </div>

                  {/* Description */}
                  <p className="text-xs text-muted-foreground line-clamp-2 leading-relaxed">
                    {app.description || t('noDescription')}
                  </p>

                  {/* Stats */}
                  <div className="flex items-center gap-3 text-xs text-muted-foreground border-t pt-1.5">
                    {app.type === 'agent' ? (
                      <>
                        <span>{app.conversation_count || 0} {t('conversations')}</span>
                        <span>{app.message_count || 0} {t('messages')}</span>
                      </>
                    ) : (
                      <>
                        <span>{app.run_count || 0} {t('runs')}</span>
                        <span className="text-green-600">{app.success_count || 0} {t('success')}</span>
                        {(app.fail_count || 0) > 0 && (
                          <span className="text-red-600">{app.fail_count} {t('failed')}</span>
                        )}
                      </>
                    )}
                  </div>
                </Link>

                {/* Actions */}
                <div className="absolute top-1.5 right-1.5 opacity-0 group-hover:opacity-100 transition-opacity">
                  <DropdownMenu>
                    <DropdownMenuTrigger
                      render={(props) => (
                        <Button {...props} variant="ghost" size="icon" className="h-7 w-7" data-testid={isFirstAgent ? 'app-actions-button-first' : `app-actions-button-${app.id}`}>
                          <MoreHorizontal className="h-4 w-4" />
                        </Button>
                      )}
                    />
                    <DropdownMenuContent align="end">
                      {canEditApp(app) && (
                        <Link href={getAppLink(app)}>
                          <DropdownMenuItem>
                            <FileEdit className="mr-2 h-4 w-4" />
                            {t('configure')}
                          </DropdownMenuItem>
                        </Link>
                      )}
                      {app.type === 'agent' && (
                        <Link href={`/chat/${app.id}`} target="_blank">
                          <DropdownMenuItem data-testid={isFirstAgent ? 'app-chat-button-first' : `app-chat-button-${app.id}`}>
                            <MessageSquare className="mr-2 h-4 w-4" />
                            {t('chat')}
                          </DropdownMenuItem>
                        </Link>
                      )}
                      {app.type === 'workflow' && (
                        <Link href={`/run/${app.id}?type=workflow`} target="_blank">
                          <DropdownMenuItem>
                            <MessageSquare className="mr-2 h-4 w-4" />
                            {t('run')}
                          </DropdownMenuItem>
                        </Link>
                      )}
                      {canPublishApp() && (
                        <>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem onClick={(e) => {
                            e.preventDefault()
                            void handleTogglePublish(app)
                          }}>
                            <Send className="mr-2 h-4 w-4" />
                            {app.status === 'published' ? t('unpublish') : t('publish')}
                          </DropdownMenuItem>
                        </>
                      )}
                      {canDuplicateApp(app) && (
                        <DropdownMenuItem onClick={(e) => {
                          e.preventDefault()
                          void handleDuplicate(app)
                        }}>
                          <Copy className="mr-2 h-4 w-4" />
                          {t('duplicate')}
                        </DropdownMenuItem>
                      )}
                      {canExportApp(app) && (
                        <DropdownMenuItem onClick={(e) => {
                          e.preventDefault()
                          void handleExport(app)
                        }}>
                          <Download className="mr-2 h-4 w-4" />
                          {packageT('export')}
                        </DropdownMenuItem>
                      )}
                      {canDeleteApp() && (
                        <>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            variant="destructive"
                            onClick={(e) => {
                              e.preventDefault()
                              setDeletingApp(app)
                              setDeleteDialogOpen(true)
                            }}
                          >
                            <Trash2 className="mr-2 h-4 w-4" />
                            {tCommon('delete')}
                          </DropdownMenuItem>
                        </>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              </Card>
            )
          })}
        </div>
      )}

      <div ref={scrollSentinelRef} data-testid="apps-scroll-sentinel" aria-hidden="true" className="h-px w-full" />
      {isLoadingMore && (
        <div className="flex items-center justify-center py-4" data-testid="apps-loading-more">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          <span className="ml-2 text-sm text-muted-foreground">{tCommon('loadingMore')}</span>
        </div>
      )}
      {loadError && filteredApps.length > 0 && (
        <div className="flex flex-col items-center gap-2 py-4" data-testid="apps-load-error">
          <p className="text-sm text-muted-foreground">{tCommon('loadFailed')}</p>
          <Button variant="outline" size="sm" data-testid="apps-retry" onClick={handleRetry}>
            {tCommon('retry')}
          </Button>
        </div>
      )}

      {/* Create Dialog */}
      <AppCreateDialog
        open={createDialogOpen}
        onOpenChange={setCreateDialogOpen}
        initialType={initialCreateType}
        onSuccess={() => {
          setCreateDialogOpen(false)
          void fetchFirstPage()
        }}
      />

      {currentTeam && (
        <ImportPackageDialog
          open={importDialogOpen}
          onOpenChange={setImportDialogOpen}
          teamId={currentTeam.id}
          expectedResourceType={expectedImportType}
          onImported={fetchFirstPage}
        />
      )}

      {/* Delete Confirmation */}
      <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('confirmDelete')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('deleteConfirmMessage', { name: deletingApp?.name || '' })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{tCommon('cancel')}</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={handleDelete}>
              {tCommon('delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
