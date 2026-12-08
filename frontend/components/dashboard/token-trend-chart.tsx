'use client'

import { useTranslations } from '@/lib/i18n'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts'
import { TrendingUp } from 'lucide-react'
import { CHART_AXIS_COLOR, CHART_GRID_COLOR, CHART_HOVER_CURSOR, CHART_COLOR_ORDER, CHART_SEMANTIC_COLORS } from '@/lib/chart-theme'
import { formatCacheHitRate, formatCompactNumber } from '@/components/dashboard/stat-card'

interface TrendData {
  date: string
  tokens: number
  prompt_tokens?: number
  cache_read_tokens?: number
  cache_hit_rate?: number | null
}

interface TokenTrendChartProps {
  data: TrendData[]
  isLoading?: boolean
}

const COLORS = CHART_COLOR_ORDER

export function TokenTrendChart({ data, isLoading }: TokenTrendChartProps) {
  const t = useTranslations('dashboard')

  const formatNumber = (num: number | undefined) => {
    if (num === undefined || num === null) return '0'
    return formatCompactNumber(num)
  }

  if (isLoading) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <TrendingUp className="h-5 w-5" />
            {t('models.tokenTrend')}
          </CardTitle>
          <CardDescription>{t('models.tokenTrendDesc')}</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="h-[300px] flex items-center justify-center">
            <div className="text-muted-foreground">{t('common.loading')}</div>
          </div>
        </CardContent>
      </Card>
    )
  }

  if (!data || data.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <TrendingUp className="h-5 w-5" />
            {t('models.tokenTrend')}
          </CardTitle>
          <CardDescription>{t('models.tokenTrendDesc')}</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="h-[300px] flex items-center justify-center">
            <div className="text-muted-foreground">{t('common.noData')}</div>
          </div>
        </CardContent>
      </Card>
    )
  }

  return (
    <Card className="h-full">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <TrendingUp className="h-5 w-5" />
          {t('models.tokenTrend')}
        </CardTitle>
        <CardDescription>{t('models.tokenTrendDesc')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col">
        <div className="min-h-[300px] flex-1">
          <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data}>
            <defs>
              <linearGradient id="colorTokens" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor={COLORS[3]} stopOpacity={0.3}/>
                <stop offset="95%" stopColor={COLORS[3]} stopOpacity={0}/>
              </linearGradient>
              <linearGradient id="colorCacheRead" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor={CHART_SEMANTIC_COLORS.cacheRead} stopOpacity={0.35}/>
                <stop offset="95%" stopColor={CHART_SEMANTIC_COLORS.cacheRead} stopOpacity={0.02}/>
              </linearGradient>
            </defs>
            <CartesianGrid stroke={CHART_GRID_COLOR} strokeDasharray="3 3" vertical={false} />
            <XAxis
              dataKey="date"
              className="text-xs"
              tick={{ fill: CHART_AXIS_COLOR, fontSize: 11 }}
              axisLine={false}
              tickLine={false}
            />
            <YAxis
              className="text-xs"
              tick={{ fill: CHART_AXIS_COLOR, fontSize: 11 }}
              axisLine={false}
              tickLine={false}
              tickFormatter={(value) => formatCompactNumber(Number(value))}
            />
            <Tooltip
              cursor={CHART_HOVER_CURSOR}
              content={({ active, payload }) => {
                if (active && payload && payload.length) {
                  const point = payload[0].payload as TrendData
                  return (
                    <div className="rounded-lg border border-chart-tooltip-border bg-chart-tooltip-bg p-3 text-chart-tooltip-text shadow-md">
                      <div className="font-semibold mb-2">{point.date}</div>
                      <div className="space-y-1 text-sm tabular-nums">
                        <div>
                          {t('common.tokenUsage')}: {formatNumber(payload[0].value as number)}
                        </div>
                        {typeof point.cache_read_tokens === 'number' && point.cache_read_tokens > 0 && (
                          <div className="text-emerald-600 dark:text-emerald-400">
                            {t('common.cacheRead')}: {formatNumber(point.cache_read_tokens)}
                            {point.cache_hit_rate != null ? ` (${formatCacheHitRate(point.cache_hit_rate)})` : ''}
                          </div>
                        )}
                      </div>
                    </div>
                  )
                }
                return null
              }}
            />
            <Area
              type="monotone"
              dataKey="tokens"
              stroke={COLORS[3]}
              strokeWidth={2}
              fillOpacity={1}
              fill="url(#colorTokens)"
            />
            <Area
              type="monotone"
              dataKey="cache_read_tokens"
              stroke={CHART_SEMANTIC_COLORS.cacheRead}
              strokeWidth={2}
              fillOpacity={1}
              fill="url(#colorCacheRead)"
            />
          </AreaChart>
          </ResponsiveContainer>
        </div>
      </CardContent>
    </Card>
  )
}
