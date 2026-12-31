'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  Bot,
  Wrench,
  Grid3x3,
  ArrowRight,
  Plus,
  Workflow,
  Clock,
  Zap,
  Activity,
  TrendingUp,
  MessageSquare,
  CheckCircle2,
  Coins,
  User as UserIcon,
  Users,
} from 'lucide-react'
import { useTeam } from '@/contexts/team-context'
import { usePermissions } from '@/hooks/use-permissions'
import { knowledgeBasesApi, teamModelsApi, agentsApi, workflowsApi, type TeamModel } from '@/lib/api'
import { conversationsApi } from '@/lib/api/agents'
import { formatDate } from '@/lib/utils'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Badge } from '@/components/ui/badge'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Tooltip as UiTooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { NoTeamState } from './_components/no-team-state'
import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from '@/components/ui/chart'
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  ComposedChart,
  Area,
  Line,
  Cell,
  ResponsiveContainer,
  Tooltip,
  Legend,
} from 'recharts'
import { CHART_AXIS_COLOR, CHART_COLOR_ORDER, CHART_GRID_COLOR, CHART_HOVER_CURSOR } from '@/lib/chart-theme'
import { formatCacheHitRate, formatCompactNumber } from '@/components/dashboard/stat-card'

interface StatsData {
  knowledgeBases: number
  models: number
  agents: number
  workflows: number
  totalConversations: number
  totalMessages: number
  totalTokens: number
  totalCacheReadTokens: number
  cacheHitRate: number | null
  successRate: number
}

interface RecentItem {
  id: string
  name: string
  type: 'agent' | 'workflow'
  icon?: string | null
  updatedAt: string
}

const CHART_COLORS = CHART_COLOR_ORDER

interface UsageTrendTooltipPayloadItem {
  name: string
  value: number | string
  color: string
}

function UsageTrendTooltip({ active, payload, label }: { active?: boolean; payload?: UsageTrendTooltipPayloadItem[]; label?: string }) {
  if (!active || !payload?.length) {
    return null
  }

  return (
    <div className="min-w-[200px] rounded-lg border border-chart-tooltip-border bg-chart-tooltip-bg p-3 text-chart-tooltip-text shadow-md">
      <p className="mb-2 border-b border-chart-tooltip-border pb-2 text-sm font-semibold text-chart-tooltip-text">
        {label}
      </p>
      <div className="space-y-1.5">
        {payload.map((entry, index) => (
          <div key={index} className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-2">
              <div className="h-3 w-3 rounded-full" style={{ backgroundColor: entry.color }} />
              <span className="text-xs text-chart-tooltip-text/80">{entry.name}</span>
            </div>
            <span className="text-sm font-semibold text-chart-tooltip-text">
              {typeof entry.value === 'number' ? formatNumber(entry.value) : entry.value}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

// 格式化大数字（支持 K / M / B）
function formatNumber(num: number): string {
  return formatCompactNumber(num)
}

type GreetingPeriod = 'EarlyMorning' | 'Morning' | 'Noon' | 'Afternoon' | 'Evening' | 'Night' | 'Friday'

function getGreetingPeriod(): GreetingPeriod {
  const now = new Date()
  const hour = now.getHours()
  const day = now.getDay() // 0 is Sunday, 5 is Friday

  // Friday evening celebration (from 17:00 onwards on Friday)
  if (day === 5 && hour >= 17) return 'Friday'

  if (hour >= 5 && hour < 9) return 'EarlyMorning'
  if (hour >= 9 && hour < 12) return 'Morning'
  if (hour >= 12 && hour < 14) return 'Noon'
  if (hour >= 14 && hour < 18) return 'Afternoon'
  if (hour >= 18 && hour < 23) return 'Evening'
  return 'Night'
}

function useCountUp(value: number, isLoading: boolean) {
  const [displayValue, setDisplayValue] = React.useState(0)

  React.useEffect(() => {
    if (isLoading) {
      setDisplayValue(0)
      return
    }

    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches || value === 0) {
      setDisplayValue(value)
      return
    }

    const duration = 900
    const startedAt = performance.now()
    let frameId = 0

    const tick = (now: number) => {
      const progress = Math.min((now - startedAt) / duration, 1)
      const easedProgress = 1 - Math.pow(1 - progress, 3)
      setDisplayValue(Math.round(value * easedProgress))

      if (progress < 1) {
        frameId = requestAnimationFrame(tick)
      }
    }

    frameId = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frameId)
  }, [isLoading, value])

  return displayValue
}

function StatCard({
  title,
  value,
  hint,
  icon: Icon,
  isLoading,
  change,
  suffix,
  href,
}: {
  title: string
  value: number | string
  hint?: string
  icon: React.ElementType
  isLoading: boolean
  change?: number
  suffix?: string
  href?: string
}) {
  const animatedValue = useCountUp(typeof value === 'number' ? value : 0, isLoading)
  const displayValue = typeof value === 'number' ? formatNumber(animatedValue) : value
  const exactTitle = typeof value === 'number' ? value.toLocaleString() : undefined
  const trendBadgeClassName = change === undefined
    ? ''
    : change >= 0
      ? 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900/60 dark:bg-emerald-950/40 dark:text-emerald-300'
      : 'border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/40 dark:text-rose-300'

  const content = (
    <Card size="sm" className={href ? 'cursor-pointer hover:shadow-md transition-all' : ''}>
      <CardContent className="py-0">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2 self-start">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10">
              <Icon className="h-5 w-5 text-primary" />
            </div>
            {change !== undefined && (
              <Badge variant="outline" className={`gap-1 rounded-full px-2 py-0.5 text-xs font-medium shadow-none ${trendBadgeClassName}`}>
                <TrendingUp className={`h-3 w-3 ${change < 0 ? 'rotate-180' : ''}`} />
                {Math.abs(change)}%
              </Badge>
            )}
          </div>
          <div className="min-w-0 flex-1 text-right">
            <p className="truncate text-sm font-medium text-muted-foreground">{title}</p>
            {isLoading ? (
              <Skeleton className="mt-1 ml-auto h-8 w-20" />
            ) : (
              <>
                {exactTitle ? (
                  <UiTooltip>
                    <TooltipTrigger
                      render={
                        <span
                          tabIndex={0}
                          className="mt-1 inline-block text-2xl font-bold tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                        />
                      }
                    >
                      {displayValue}
                      {suffix && <span className="ml-1 text-sm font-normal text-muted-foreground">{suffix}</span>}
                    </TooltipTrigger>
                    <TooltipContent>{exactTitle}</TooltipContent>
                  </UiTooltip>
                ) : (
                  <p className="mt-1 text-2xl font-bold tabular-nums">
                    {displayValue}
                    {suffix && <span className="ml-1 text-sm font-normal text-muted-foreground">{suffix}</span>}
                  </p>
                )}
                {hint && (
                  <UiTooltip>
                    <TooltipTrigger
                      render={
                        <span
                          tabIndex={0}
                          className="mt-0.5 block truncate text-xs text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                        />
                      }
                    >
                      {hint}
                    </TooltipTrigger>
                    <TooltipContent>{hint}</TooltipContent>
                  </UiTooltip>
                )}
              </>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  )

  if (href) {
    return <Link href={href}>{content}</Link>
  }

  return content
}

function RecentItemCard({ item }: { item: RecentItem }) {
  const t = useTranslations('platform.home')
  const locale = useLocale()
  const href = item.type === 'agent' ? `/app/apps/${item.id}` : `/app/apps/workflow/${item.id}`
  const Icon = item.type === 'agent' ? Bot : Workflow

  return (
    <Link href={href}>
      <div className="group flex items-center gap-3 p-3 rounded-lg hover:bg-muted/50 transition-colors cursor-pointer">
        <div className="h-10 w-10 rounded-lg bg-muted flex items-center justify-center shrink-0">
          {item.icon ? (
            item.icon.startsWith('http') || item.icon.startsWith('/') ? (
              <img src={item.icon} alt={item.name} className="size-full rounded object-cover" />
            ) : (
              <span className="text-base">{item.icon}</span>
            )
          ) : (
            <Icon className="h-5 w-5 text-muted-foreground" />
          )}
        </div>
        <div className="flex-1 min-w-0">
          <p className="font-medium text-sm truncate group-hover:text-primary transition-colors">
            {item.name}
          </p>
          <div className="flex items-center gap-2 text-xs text-muted-foreground mt-0.5">
            <Badge variant="outline" className="text-xs px-1.5 py-0 h-4">
              {t(`recentItemTypes.${item.type}`)}
            </Badge>
            <span className="flex items-center gap-1">
              <Clock className="h-3 w-3" />
              {formatDate(item.updatedAt, locale)}
            </span>
          </div>
        </div>
        <ArrowRight className="h-4 w-4 text-muted-foreground group-hover:text-primary group-hover:translate-x-1 transition-all shrink-0" />
      </div>
    </Link>
  )
}

export default function PlatformHomePage() {
  const t = useTranslations('platform.home')

  // Chart 配置 - 使用 i18n
  const usageTrendChartConfig = {
    conversations: {
      label: t('stats.conversations'),
      color: 'var(--chart-1)',
    },
    tokens: {
      label: t('stats.tokens'),
      color: 'var(--chart-2)',
    },
  } satisfies ChartConfig

  const resourceChartConfig = {
    value: {
      label: t('charts.count'),
    },
    agents: {
      label: t('stats.agents'),
      color: 'var(--chart-1)',
    },
    workflows: {
      label: t('stats.workflows'),
      color: 'var(--chart-2)',
    },
    knowledgeBases: {
      label: t('stats.knowledgeBases'),
      color: 'var(--chart-3)',
    },
    models: {
      label: t('stats.models'),
      color: 'var(--chart-4)',
    },
  } satisfies ChartConfig
  const { currentTeam, isLoading: isTeamLoading } = useTeam()
  const { user, loading: permissionsLoading } = usePermissions()
  const isTeamAdmin = Boolean(user?.is_superuser || currentTeam?.role === 'owner' || currentTeam?.role === 'admin')
  const [scope, setScope] = React.useState<'personal' | 'team'>('personal')
  const activeScope = isTeamAdmin ? scope : 'personal'
  const [stats, setStats] = React.useState<StatsData>({
    knowledgeBases: 0,
    models: 0,
    agents: 0,
    workflows: 0,
    totalConversations: 0,
    totalMessages: 0,
    totalTokens: 0,
    totalCacheReadTokens: 0,
    cacheHitRate: null,
    successRate: 0,
  })
  const [recentItems, setRecentItems] = React.useState<RecentItem[]>([])
  const [isLoading, setIsLoading] = React.useState(true)
  const [usageTrendData, setUsageTrendData] = React.useState<Array<Record<string, number | string>>>([])
  const [usageUserKeys, setUsageUserKeys] = React.useState<string[]>([])
  const [usageUserNames, setUsageUserNames] = React.useState<Record<string, string>>({})
  const [hiddenUsageSeries, setHiddenUsageSeries] = React.useState<Set<string>>(new Set())

  const toggleUsageSeries = (dataKey: unknown) => {
    if (!dataKey || (typeof dataKey !== 'string' && typeof dataKey !== 'number')) return
    const key = String(dataKey)
    const keys = key.endsWith(':conversations')
      ? [key, key.replace(':conversations', ':tokens')]
      : [key]
    setHiddenUsageSeries((current) => {
      const next = new Set(current)
      const shouldShow = keys.some((item) => next.has(item))
      keys.forEach((item) => {
        if (shouldShow) {
          next.delete(item)
        } else {
          next.add(item)
        }
      })
      return next
    })
  }

  // 加载统计数据和最近项目
  const fetchData = React.useCallback(async () => {
    if (!currentTeam || permissionsLoading) return

    try {
      setIsLoading(true)

      const ownOnly = activeScope === 'personal'
      // 并行请求
      const [
        kbResponse,
        modelsResponse,
        agentsResponse,
        workflowsResponse,
        trendsResponse,
        workflowStatsResponse,
      ] = await Promise.all([
        knowledgeBasesApi.getKnowledgeBases({ pageSize: 1, teamId: currentTeam.id, ownOnly }),
        teamModelsApi.getTeamModels(currentTeam.id),
        agentsApi.getAgents({ pageSize: 5, teamId: currentTeam.id, ownOnly }),
        workflowsApi.getWorkflows({ pageSize: 5, teamId: currentTeam.id, ownOnly }),
        conversationsApi.getTrends(currentTeam.id, '7d', ownOnly),
        workflowsApi.getWorkflowRunStats(currentTeam.id, '7d', ownOnly).catch(() => null),
      ])

      // 近7天对话数、消息数、Token消耗、缓存命中：从7天趋势数据中累加，避免全表扫描性能瓶颈
      const totalConversations = trendsResponse.data.reduce((sum, item) => sum + (item.conversations || 0), 0)
      const totalMessages = trendsResponse.data.reduce((sum, item) => sum + (item.messages || 0), 0)
      const totalTokens = trendsResponse.data.reduce((sum, item) => sum + (item.tokens || 0), 0)
      const totalPromptTokens = trendsResponse.data.reduce((sum, item) => sum + (item.prompt_tokens || 0), 0)
      const totalCacheReadTokens = trendsResponse.data.reduce((sum, item) => sum + (item.cache_read_tokens || 0), 0)
      const cacheHitRate = totalPromptTokens > 0 ? Math.min(1, Math.max(0, totalCacheReadTokens / totalPromptTokens)) : null

      // 近7天工作流成功率：优先使用7天运行统计，回退使用工作流自身累计数
      let successRate = 0
      if (workflowStatsResponse && workflowStatsResponse.total_runs > 0) {
        const completedRuns = (workflowStatsResponse.runs_by_status?.completed || 0) + (workflowStatsResponse.runs_by_status?.succeeded || 0)
        successRate = Math.round((completedRuns / workflowStatsResponse.total_runs) * 100)
      } else {
        const totalRuns = workflowsResponse.items.reduce((sum, wf) => sum + (wf.run_count || 0), 0)
        const successRuns = workflowsResponse.items.reduce((sum, wf) => sum + (wf.success_count || 0), 0)
        successRate = totalRuns > 0 ? Math.round((successRuns / totalRuns) * 100) : 0
      }
      setStats({
        knowledgeBases: kbResponse.total,
        models: modelsResponse.filter((m: TeamModel) => m.is_enabled).length,
        agents: agentsResponse.total,
        workflows: workflowsResponse.total,
        totalConversations,
        totalMessages,
        totalTokens,
        totalCacheReadTokens,
        cacheHitRate,
        successRate,
      })

      if (activeScope === 'team') {
        const userNames: Record<string, string> = {}
        const userKeys = new Set<string>()
        const trendData = trendsResponse.data.map((item) => {
          const row: Record<string, number | string> = {
            date: item.date,
            cache_read_tokens: item.cache_read_tokens || 0,
          }
          Object.entries(item.users || {}).forEach(([userId, usage]) => {
            userNames[userId] = usage.name
            userKeys.add(userId)
            row[`${userId}:conversations`] = usage.conversations
            row[`${userId}:tokens`] = usage.tokens
          })
          return row
        })
        setUsageUserKeys(Array.from(userKeys).slice(0, 6))
        setUsageUserNames(userNames)
        setUsageTrendData(trendData)
      } else {
        setUsageUserKeys([])
        setUsageUserNames({})
        const trendData = trendsResponse.data.map((item) => ({
          date: item.date,
          conversations: item.conversations,
          messages: item.messages,
          tokens: item.tokens,
          cache_read_tokens: item.cache_read_tokens || 0,
        }))
        setUsageTrendData(trendData)
      }

      // 合并最近的 agents 和 workflows
      const recent: RecentItem[] = [
        ...agentsResponse.items.map(agent => ({
          id: agent.id,
          name: agent.name,
          type: 'agent' as const,
          icon: agent.icon || agent.avatar_url,
          updatedAt: agent.updated_at,
        })),
        ...workflowsResponse.items.map(workflow => ({
          id: workflow.id,
          name: workflow.name,
          type: 'workflow' as const,
          icon: workflow.icon,
          updatedAt: workflow.updated_at,
        })),
      ]

      // 按更新时间排序，取前5个
      recent.sort((a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime())
      setRecentItems(recent.slice(0, 5))
    } catch (error) {
      console.error('Failed to fetch data:', error)
    } finally {
      setIsLoading(false)
    }
  }, [currentTeam, activeScope, permissionsLoading])

  React.useEffect(() => {
    if (currentTeam) {
      void fetchData()
    }
  }, [currentTeam, fetchData])

  // 等待团队加载
  if (isTeamLoading) {
    return (
      <div className="py-6 px-8 space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="space-y-2">
            <Skeleton className="h-9 w-64" />
            <Skeleton className="h-4 w-80" />
          </div>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {[...Array(4)].map((_, i) => (
            <Skeleton key={i} className="h-24 rounded-xl" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="space-y-6 lg:col-span-2">
            <Skeleton className="h-[300px] rounded-xl" />
            <Skeleton className="h-[300px] rounded-xl" />
          </div>
          <div className="space-y-6">
            <Skeleton className="h-[240px] rounded-xl" />
            <Skeleton className="h-[240px] rounded-xl" />
          </div>
        </div>
      </div>
    )
  }

  // 没有团队时显示提示页面
  if (!currentTeam) {
    return <NoTeamState />
  }

  return (
    <div className="py-6 px-8 space-y-6">
      {/* Header */}
      <div data-testid="platform-home-header" className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">
            {(() => {
              const period = getGreetingPeriod()
              return user?.username
                ? t(`greeting${period}`, { name: user.username })
                : t(`greeting${period}Default`)
            })()}
          </h1>
          <p className="text-muted-foreground mt-1">
            {t(`greeting${getGreetingPeriod()}Desc`)}
          </p>
        </div>
        {isTeamAdmin && (
          <Tabs
            value={scope}
            onValueChange={(val) => setScope(val as 'personal' | 'team')}
            data-testid="platform-home-scope-tabs"
          >
            <TabsList className="grid grid-cols-2 w-[220px]">
              <TabsTrigger value="personal" className="gap-1.5 text-xs">
                <UserIcon className="h-3.5 w-3.5" />
                {t('stats.scopePersonal')}
              </TabsTrigger>
              <TabsTrigger value="team" className="gap-1.5 text-xs">
                <Users className="h-3.5 w-3.5" />
                {t('stats.scopeTeam')}
              </TabsTrigger>
            </TabsList>
          </Tabs>
        )}
      </div>

      {/* Stats period indicator */}
      <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground" data-testid="platform-home-stats-period">
        <Clock className="h-3.5 w-3.5" />
        <span>{t('stats.last7Days')}</span>
      </div>
      {/* Stats Grid */}
      <div data-testid="platform-home-stat-cards" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          title={activeScope === 'team' ? `${t('stats.scopeTeam')} · ${t('stats.totalTokens')}` : t('stats.totalTokens')}
          value={stats.totalTokens}
          hint={
            stats.cacheHitRate != null
              ? t('stats.cacheHitHint', {
                  rate: formatCacheHitRate(stats.cacheHitRate),
                  cached: formatCompactNumber(stats.totalCacheReadTokens),
                })
              : undefined
          }
          icon={Coins}
          isLoading={isLoading}
        />
        <StatCard
          title={t('stats.cacheHitRate')}
          value={formatCacheHitRate(stats.cacheHitRate)}
          hint={
            stats.totalCacheReadTokens > 0
              ? t('stats.cachedTokensHint', { cached: formatCompactNumber(stats.totalCacheReadTokens) })
              : undefined
          }
          icon={Zap}
          isLoading={isLoading}
        />
        <StatCard
          title={t('stats.totalConversations')}
          value={stats.totalConversations}
          hint={t('stats.messagesHint', { count: formatCompactNumber(stats.totalMessages) })}
          icon={MessageSquare}
          isLoading={isLoading}
        />
        <StatCard
          title={t('stats.successRate')}
          value={stats.successRate}
          suffix="%"
          icon={CheckCircle2}
          isLoading={isLoading}
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Main Content - 2/3 width */}
        <div className="space-y-6 lg:col-span-2">
          {/* Usage Trend Chart */}
          <Card data-testid="platform-home-usage-trend">
            <CardHeader>
              <CardTitle className="text-base flex items-center gap-2">
                <Activity className="h-4 w-4" />
                {t('usageTrend')}
              </CardTitle>
              <CardDescription>{t('usageTrendDesc')}</CardDescription>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <Skeleton className="h-[220px] w-full rounded-lg" />
              ) : (
                <ChartContainer config={usageTrendChartConfig} className="h-[220px] w-full aspect-auto">
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={usageTrendData} margin={{ left: 4, right: 4 }}>
                      <CartesianGrid stroke={CHART_GRID_COLOR} strokeDasharray="3 3" vertical={false} />
                      <XAxis
                        dataKey="date"
                        className="text-xs"
                        tick={{ fill: CHART_AXIS_COLOR, fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                      />
                      <YAxis
                        yAxisId="left"
                        className="text-xs"
                        tick={{ fill: CHART_AXIS_COLOR, fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                        tickFormatter={(value) => formatCompactNumber(Number(value))}
                      />
                      <YAxis
                        yAxisId="right"
                        orientation="right"
                        className="text-xs"
                        tick={{ fill: CHART_AXIS_COLOR, fontSize: 11 }}
                        axisLine={false}
                        tickLine={false}
                        tickFormatter={(value) => formatCompactNumber(Number(value))}
                      />
                      <Tooltip
                        cursor={CHART_HOVER_CURSOR}
                        content={<UsageTrendTooltip />}
                        wrapperStyle={{ zIndex: 50, pointerEvents: 'none' }}
                      />
                      <Legend
                        verticalAlign="bottom"
                        height={40}
                        wrapperStyle={{ color: 'var(--chart-label)', cursor: 'pointer' }}
                        onClick={(entry) => toggleUsageSeries(entry.dataKey)}
                      />
                      {activeScope === 'team' ? (
                        usageUserKeys.flatMap((userId, index) => [
                          <Area
                            key={`${userId}:conversations`}
                            yAxisId="left"
                            type="monotone"
                            stackId="conversations"
                            dataKey={`${userId}:conversations`}
                            stroke={CHART_COLORS[index % CHART_COLORS.length]}
                            fill={CHART_COLORS[index % CHART_COLORS.length]}
                            fillOpacity={0.18}
                            name={`${usageUserNames[userId] || userId} · ${t('stats.conversations')}`}
                            hide={hiddenUsageSeries.has(`${userId}:conversations`)}
                          />,
                          <Line
                            key={`${userId}:tokens`}
                            yAxisId="right"
                            type="monotone"
                            dataKey={`${userId}:tokens`}
                            stroke={CHART_COLORS[index % CHART_COLORS.length]}
                            strokeDasharray="4 3"
                            dot={false}
                            legendType="none"
                            name={`${usageUserNames[userId] || userId} · ${t('stats.tokens')}`}
                            hide={hiddenUsageSeries.has(`${userId}:tokens`)}
                          />,
                        ])
                      ) : (
                        <>
                          <Area
                            yAxisId="left"
                            type="monotone"
                            dataKey="conversations"
                            stroke={CHART_COLORS[2]}
                            fill={CHART_COLORS[2]}
                            fillOpacity={0.18}
                            name={t('stats.conversations')}
                            hide={hiddenUsageSeries.has('conversations')}
                          />
                          <Line
                            yAxisId="right"
                            type="monotone"
                            dataKey="tokens"
                            stroke={CHART_COLORS[4]}
                            strokeWidth={2}
                            dot={false}
                            name={t('stats.tokens')}
                            hide={hiddenUsageSeries.has('tokens')}
                          />
                          <Line
                            yAxisId="right"
                            type="monotone"
                            dataKey="cache_read_tokens"
                            stroke="#10b981"
                            strokeWidth={2}
                            strokeDasharray="4 3"
                            dot={false}
                            name={t('stats.cacheRead')}
                            hide={hiddenUsageSeries.has('cache_read_tokens')}
                          />
                        </>
                      )}
                    </ComposedChart>
                  </ResponsiveContainer>
                </ChartContainer>
              )}
            </CardContent>
          </Card>

          {/* Resource Overview */}
          <Card data-testid="platform-home-resource-overview">
            <CardHeader>
              <CardTitle className="text-base flex items-center gap-2">
                <Grid3x3 className="h-4 w-4" />
                {t('resourceOverview')}
              </CardTitle>
              <CardDescription>{t('resourceOverviewDesc')}</CardDescription>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <Skeleton className="h-[200px] w-full rounded-lg" />
              ) : (() => {
                const resourceData = [
                  { category: t('stats.agents'), value: stats.agents, fill: 'var(--chart-1)' },
                  { category: t('stats.workflows'), value: stats.workflows, fill: 'var(--chart-2)' },
                  { category: t('stats.knowledgeBases'), value: stats.knowledgeBases, fill: 'var(--chart-3)' },
                  { category: t('stats.models'), value: stats.models, fill: 'var(--chart-4)' },
                ]
                return (
                  <ChartContainer config={resourceChartConfig} className="h-[200px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        layout="vertical"
                        data={resourceData}
                        margin={{ top: 10, right: 24, left: 12, bottom: 5 }}
                      >
                        <CartesianGrid horizontal={false} stroke={CHART_GRID_COLOR} strokeDasharray="3 3" />
                        <XAxis
                          type="number"
                          tickLine={false}
                          axisLine={false}
                          className="text-xs"
                          tick={{ fill: CHART_AXIS_COLOR }}
                          allowDecimals={false}
                        />
                        <YAxis
                          type="category"
                          dataKey="category"
                          tickLine={false}
                          axisLine={false}
                          className="text-xs"
                          tick={{ fill: CHART_AXIS_COLOR }}
                          width={80}
                        />
                        <ChartTooltip
                          cursor={CHART_HOVER_CURSOR}
                          content={<ChartTooltipContent />}
                        />
                        <Bar dataKey="value" radius={[0, 6, 6, 0]} barSize={20}>
                          {resourceData.map((entry, index) => (
                            <Cell key={`cell-${index}`} fill={entry.fill} />
                          ))}
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </ChartContainer>
                )
              })()}
            </CardContent>
          </Card>
        </div>

        {/* Sidebar - 1/3 width */}
        <div className="space-y-6">
          {/* Quick Actions */}
          <Card data-testid="platform-home-quick-actions">
            <CardHeader>
              <CardTitle className="text-base flex items-center gap-2">
                <Zap className="h-4 w-4" />
                {t('quickActions')}
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Link href="/app/apps?action=create&type=agent" className="block">
                <Button variant="outline" className="w-full justify-start" size="sm">
                  <Plus className="mr-2 h-4 w-4" />
                  {t('actions.createAgent.title')}
                </Button>
              </Link>
              <Link href="/app/apps?action=create&type=workflow" className="block">
                <Button variant="outline" className="w-full justify-start" size="sm">
                  <Plus className="mr-2 h-4 w-4" />
                  {t('actions.createWorkflow.title')}
                </Button>
              </Link>
              <Link href="/app/kb?action=create" className="block">
                <Button variant="outline" className="w-full justify-start" size="sm">
                  <Plus className="mr-2 h-4 w-4" />
                  {t('actions.createKB.title')}
                </Button>
              </Link>
              <Link href="/app/capabilities?action=create" className="block">
                <Button variant="outline" className="w-full justify-start" size="sm">
                  <Wrench className="mr-2 h-4 w-4" />
                  {t('actions.manageTools.title')}
                </Button>
              </Link>
            </CardContent>
          </Card>

          {/* Recent Items */}
          <Card data-testid="platform-home-recent-items">
            <CardHeader>
              <CardTitle className="text-base flex items-center justify-between">
                <span className="flex items-center gap-2">
                  <Clock className="h-4 w-4" />
                  {t('recentItems')}
                </span>
                <Link href="/app/apps">
                  <Button variant="ghost" size="sm" className="h-7 text-xs">
                    {t('viewAll')}
                  </Button>
                </Link>
              </CardTitle>
            </CardHeader>
            <CardContent>
              {isLoading ? (
                <div className="space-y-3">
                  {[1, 2, 3, 4].map((i) => (
                    <div key={i} className="flex items-center gap-3">
                      <Skeleton className="h-10 w-10 rounded-lg" />
                      <div className="flex-1 space-y-2">
                        <Skeleton className="h-4 w-32" />
                        <Skeleton className="h-3 w-24" />
                      </div>
                    </div>
                  ))}
                </div>
              ) : recentItems.length > 0 ? (
                <div className="space-y-1">
                  {recentItems.map((item) => (
                    <RecentItemCard key={item.id} item={item} />
                  ))}
                </div>
              ) : (
                <div className="text-center py-8">
                  <div className="h-12 w-12 rounded-lg bg-muted flex items-center justify-center mx-auto mb-3">
                    <Grid3x3 className="h-6 w-6 text-muted-foreground" />
                  </div>
                  <p className="text-sm text-muted-foreground mb-3">
                    {t('noRecentItems')}
                  </p>
                  <Link href="/app/apps">
                    <Button size="sm" variant="outline">
                      <Plus className="mr-2 h-4 w-4" />
                      {t('createFirst')}
                    </Button>
                  </Link>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
