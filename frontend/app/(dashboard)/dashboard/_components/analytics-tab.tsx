'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Workflow, TrendingUp, Clock, Bot } from 'lucide-react'
import { Card, CardContent } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { WorkflowStatusChart } from '@/components/dashboard/workflow-status-chart'
import { WorkflowTriggerChart } from '@/components/dashboard/workflow-trigger-chart'
import { TopWorkflowsCard } from '@/components/dashboard/top-workflows-card'
import { AgentPerformanceChart } from '@/components/dashboard/agent-performance-chart'
import type { DashboardActivitySummary, WorkflowSummary, TopAgent } from '@/lib/api/admin/dashboard'

interface AnalyticsTabProps {
  activitySummary: DashboardActivitySummary
  workflowData: WorkflowSummary | null
  topAgentsData: TopAgent[]
  isLoading: boolean
  isLoadingAgents: boolean
  onMetricChange: (metric: 'conversation_count' | 'message_count' | 'total_tokens') => void
  currentMetric: 'conversation_count' | 'message_count' | 'total_tokens'
}

function formatNumber(num: number): string {
  if (num >= 1000000) {
    return (num / 1000000).toFixed(1) + 'M'
  }
  if (num >= 1000) {
    return (num / 1000).toFixed(1) + 'K'
  }
  return num.toString()
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`
  return `${(ms / 60000).toFixed(1)}m`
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
  icon: Icon,
  isLoading,
  color = 'primary',
  formatter = formatNumber,
}: {
  title: string
  value: number | string
  icon: React.ElementType
  isLoading: boolean
  color?: string
  formatter?: (value: number) => string
}) {
  const colorClasses = {
    primary: 'bg-primary/10 text-primary',
    blue: 'bg-blue-500/10 text-blue-500',
    purple: 'bg-purple-500/10 text-purple-500',
    green: 'bg-green-500/10 text-green-500',
    orange: 'bg-orange-500/10 text-orange-500',
    cyan: 'bg-cyan-500/10 text-cyan-500',
  }
  const animatedValue = useCountUp(typeof value === 'number' ? value : 0, isLoading)
  const displayValue = typeof value === 'number' ? formatter(animatedValue) : value

  return (
    <Card size="sm" className="hover:shadow-md transition-shadow">
      <CardContent className="py-0">
        <div className="flex items-start justify-between">
          <div className="space-y-2">
            <p className="text-sm font-medium text-muted-foreground">{title}</p>
            {isLoading ? (
              <Skeleton className="h-9 w-32 rounded" />
            ) : (
              <p className="text-3xl font-bold tracking-tight">
                {displayValue}
              </p>
            )}
          </div>
          <div className={`h-12 w-12 rounded-xl flex items-center justify-center ${colorClasses[color as keyof typeof colorClasses] || colorClasses.primary}`}>
            <Icon className="h-6 w-6" />
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

function AnalyticsTabComponent({ activitySummary, workflowData, topAgentsData, isLoading, isLoadingAgents, onMetricChange, currentMetric }: AnalyticsTabProps) {
  const t = useTranslations('dashboard')

  const topAgent = topAgentsData.length > 0 ? topAgentsData[0].name : 'N/A'

  return (
    <div className="space-y-6">
      {/* Top Stats */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          title={t('analytics.workflowRuns')}
          value={workflowData?.total_runs || 0}
          icon={Workflow}
          isLoading={isLoading}
          color="cyan"
        />
        <StatCard
          title={t('analytics.successRate')}
          value={workflowData?.success_rate || 0}
          icon={TrendingUp}
          isLoading={isLoading}
          color="green"
          formatter={(value) => `${value.toFixed(1)}%`}
        />
        <StatCard
          title={t('analytics.avgDuration')}
          value={workflowData?.avg_duration_ms || 0}
          icon={Clock}
          isLoading={isLoading}
          color="orange"
          formatter={formatDuration}
        />
        <StatCard
          title={t('analytics.topAgent')}
          value={topAgent}
          icon={Bot}
          isLoading={isLoading}
          color="purple"
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="lg:col-span-8">
          {/* Agent Performance Comparison */}
          <AgentPerformanceChart
            data={topAgentsData}
            metric={currentMetric}
            onMetricChange={onMetricChange}
            isLoading={isLoading || isLoadingAgents}
          />
        </div>

        <div className="lg:col-span-4">
          {/* Workflow Status Distribution */}
          <WorkflowStatusChart
            data={workflowData?.status_distribution || []}
            isLoading={isLoading}
          />
        </div>

        <div className="lg:col-span-8">
          {/* Workflow Trigger Distribution */}
          <WorkflowTriggerChart
            data={workflowData?.trigger_type_distribution || []}
            isLoading={isLoading}
          />
        </div>

        <div className="lg:col-span-4">
          <div className="space-y-4">
            {/* Top Workflows */}
            <TopWorkflowsCard
              data={workflowData?.top_workflows || []}
              isLoading={isLoading}
            />

            {/* System Stats */}
            <Card size="sm">
              <CardContent className="py-0">
                <div className="space-y-3">
                  <div>
                    <h3 className="mb-2 text-sm font-medium">{t('home.systemStats')}</h3>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-sm text-muted-foreground">{t('home.stats.messages')}</span>
                    <span className="text-base font-semibold">{formatNumber(activitySummary.messages)}</span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-sm text-muted-foreground">{t('home.stats.avgMessagesPerConv')}</span>
                    <span className="text-base font-semibold">
                      {activitySummary.conversations > 0
                        ? (activitySummary.messages / activitySummary.conversations).toFixed(1)
                        : '0'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-sm text-muted-foreground">{t('home.stats.avgTokensPerMessage')}</span>
                    <span className="text-base font-semibold">
                      {activitySummary.messages > 0
                        ? formatNumber(Math.round(activitySummary.tokens / activitySummary.messages))
                        : '0'}
                    </span>
                  </div>
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
      </div>
    </div>
  )
}

export const AnalyticsTab = React.memo(AnalyticsTabComponent)
