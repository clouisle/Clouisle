'use client'

import { useTranslations } from '@/lib/i18n'
import { Coins, Database, MessageSquare } from 'lucide-react'
import { formatCacheHitRate, StatCard } from '@/components/dashboard/stat-card'
import { ModelDistributionChart } from '@/components/dashboard/model-distribution-chart'
import { TeamTokenUsageChart } from '@/components/dashboard/team-token-usage-chart'
import { TokenTrendChart } from '@/components/dashboard/token-trend-chart'
import { ModelDetailsCard } from '@/components/dashboard/model-details-card'
import { TopAgentsChart } from '@/components/dashboard/top-agents-chart'
import type { DashboardActivitySummary, DashboardTrends, ModelDistribution, TeamTokenUsage, TopAgent } from '@/lib/api/admin/dashboard'

interface ModelsTabProps {
  activitySummary: DashboardActivitySummary
  modelData: ModelDistribution[]
  teamTokenData: TeamTokenUsage[]
  topAgentsData: TopAgent[]
  trendsData: DashboardTrends['data']
  isLoading: boolean
}

export function ModelsTab({ activitySummary, modelData, teamTokenData, topAgentsData, trendsData, isLoading }: ModelsTabProps) {
  const t = useTranslations('dashboard')

  const avgTokensPerMessage = activitySummary.messages > 0
    ? Math.round(activitySummary.tokens / activitySummary.messages)
    : 0
  const cacheReadTokens = activitySummary.cache_read_tokens ?? 0
  const cacheHitHint =
    activitySummary.cache_hit_rate != null
      ? t('models.cacheHitRateHint', { rate: formatCacheHitRate(activitySummary.cache_hit_rate) })
      : t('models.cacheHitUnavailable')

  const hasTopAgentsData = topAgentsData.some((agent) => agent.value > 0)

  // Model data is already in the correct format for pie chart
  const modelChartData = modelData

  return (
    <div className="space-y-6">
      {/* Top Stats */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          title={t('home.stats.tokens')}
          value={activitySummary.tokens}
          icon={Coins}
          isLoading={isLoading}
          compact
          animate
          tone="orange"
        />
        <StatCard
          title={t('models.cacheReadTokens')}
          value={cacheReadTokens}
          hint={cacheHitHint}
          icon={Database}
          isLoading={isLoading}
          compact
          animate
          tone="green"
        />
        <StatCard
          title={t('models.avgTokensPerMessage')}
          value={avgTokensPerMessage}
          icon={MessageSquare}
          isLoading={isLoading}
          compact
          animate
          tone="blue"
        />
        <StatCard
          title={t('home.stats.messages')}
          value={activitySummary.messages}
          icon={MessageSquare}
          isLoading={isLoading}
          compact
          animate
          tone="cyan"
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <TokenTrendChart data={trendsData} isLoading={isLoading} />
        </div>

        <div className="lg:col-span-5">
          <TeamTokenUsageChart data={teamTokenData} isLoading={isLoading} />
        </div>

        <div className="lg:col-span-7">
          <ModelDistributionChart data={modelChartData} isLoading={isLoading} />
        </div>

        <div className="lg:col-span-5">
          <ModelDetailsCard data={modelData} isLoading={isLoading} />
        </div>

        {(isLoading || hasTopAgentsData) && (
          <div className="lg:col-span-12">
            <TopAgentsChart
              data={topAgentsData}
              metric="total_tokens"
              isLoading={isLoading}
            />
          </div>
        )}
      </div>
    </div>
  )
}
