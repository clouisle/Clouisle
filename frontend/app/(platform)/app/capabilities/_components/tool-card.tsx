'use client'

import Image from '@/lib/image'
import { useTranslations } from '@/lib/i18n'
import { Tool, ToolType, isPresetToolCategory, type PresetToolCategory } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Card, CardContent, CardDescription, CardTitle } from '@/components/ui/card'
import { renderToolIcon } from '@/components/tools/tool-icons'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  AlertCircle,
  Check,
  MoreVertical,
  Pencil,
  Trash2,
  Play,
  Settings,
  Share2,
  Users,
  Clock3,
  Calculator,
  Search,
  Globe,
  FolderOpen,
  Code2,
  Link,
  ChartColumn,
  Wrench,
  Lock,
} from 'lucide-react'

interface ToolCardProps {
  tool: Tool
  onSelect?: (tool: Tool) => void
  onTest?: (tool: Tool) => void
  onEdit?: (tool: Tool) => void
  onDelete?: (tool: Tool) => void
  onConfigure?: (tool: Tool) => void
  onBrowseMcp?: (tool: Tool) => void
  onShare?: (tool: Tool) => void
  canConfigure?: boolean
  canEdit?: boolean
  canShare?: boolean
  canDelete?: boolean
  /**
   * Whether the caller has confirmed an existing usable connection for this
   * builtin tool. Only `true` — backed by fetched connection state — may be
   * presented as configured; `undefined` means no evidence was loaded.
   */
  configured?: boolean
}

// 分类图标和颜色映射
const categoryConfig: Record<PresetToolCategory, { icon: React.ReactNode; color: string }> = {
  time: {
    icon: <Clock3 className="h-4 w-4" />,
    color: 'bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-300',
  },
  math: {
    icon: <Calculator className="h-4 w-4" />,
    color: 'bg-purple-100 text-purple-800 dark:bg-purple-900 dark:text-purple-300',
  },
  search: {
    icon: <Search className="h-4 w-4" />,
    color: 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-300',
  },
  web: {
    icon: <Globe className="h-4 w-4" />,
    color: 'bg-cyan-100 text-cyan-800 dark:bg-cyan-900 dark:text-cyan-300',
  },
  file: {
    icon: <FolderOpen className="h-4 w-4" />,
    color: 'bg-orange-100 text-orange-800 dark:bg-orange-900 dark:text-orange-300',
  },
  code: {
    icon: <Code2 className="h-4 w-4" />,
    color: 'bg-pink-100 text-pink-800 dark:bg-pink-900 dark:text-pink-300',
  },
  sandbox: {
    icon: <Code2 className="h-4 w-4" />,
    color: 'bg-slate-100 text-slate-800 dark:bg-slate-900 dark:text-slate-300',
  },
  api: {
    icon: <Link className="h-4 w-4" />,
    color: 'bg-indigo-100 text-indigo-800 dark:bg-indigo-900 dark:text-indigo-300',
  },
  data: {
    icon: <ChartColumn className="h-4 w-4" />,
    color: 'bg-teal-100 text-teal-800 dark:bg-teal-900 dark:text-teal-300',
  },
  other: {
    icon: <Wrench className="h-4 w-4" />,
    color: 'bg-gray-100 text-gray-800 dark:bg-gray-900 dark:text-gray-300',
  },
}

// 类型颜色配置
const typeColorConfig: Record<ToolType, string> = {
  builtin: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-300',
  custom: 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-300',
  mcp: 'bg-violet-100 text-violet-800 dark:bg-violet-900 dark:text-violet-300',
  skill: 'bg-sky-100 text-sky-800 dark:bg-sky-900 dark:text-sky-300',
}

export function ToolCard({
  tool,
  onSelect,
  onTest,
  onEdit,
  onDelete,
  onConfigure,
  onBrowseMcp,
  onShare,
  canConfigure = false,
  canEdit = false,
  canShare = false,
  canDelete = false,
  configured,
}: ToolCardProps) {
  const t = useTranslations('platform.tools')
  const tCommon = useTranslations('common')
  const category = isPresetToolCategory(tool.category) ? categoryConfig[tool.category] : categoryConfig.other
  const categoryLabel = isPresetToolCategory(tool.category) ? t(`categories.${tool.category}`) : tool.category
  const typeColor = typeColorConfig[tool.type]
  const isEditable = tool.type === 'custom' || tool.type === 'mcp'
  const needsConfig = tool.requires_config
  const hasConfiguredEvidence = tool.type === 'builtin' && configured === true
  const isOwned = tool.is_owned !== false // 默认为 true
  const isShared = !isOwned // 共享给当前团队的工具
  const showConfig = needsConfig && canConfigure
  const showMenu = isEditable && (canEdit || canShare || canDelete)
  const configLabel = hasConfiguredEvidence
    ? t('manageConnections')
    : t('configureConnections')

  // 类型标签映射（使用 i18n）
  const typeLabels: Record<ToolType, string> = {
    builtin: t('filters.builtin'),
    custom: t('filters.custom'),
    mcp: t('filters.mcp'),
    skill: 'Skill',
  }

  // 判断图标是否为 URL
  const iconUrl = tool.icon?.startsWith('http') || tool.icon?.startsWith('/') || tool.icon?.startsWith('data:') ? tool.icon : null
  const displayIcon = renderToolIcon({
    name: tool.name,
    icon: tool.icon,
    type: tool.type,
    custom_type: tool.custom_type,
    category: tool.category,
    size: 18,
    className: 'shrink-0',
  })

  return (
    <Card
      size="sm"
      className={cn(
        'group cursor-pointer transition-all hover:shadow-md hover:border-primary/50 py-0! h-36',
        !tool.is_enabled && 'opacity-60'
      )}
      onClick={() => onSelect?.(tool)}
    >
      <CardContent className="flex flex-col justify-between h-full px-2.5 py-3">
        {/* 上半部分：图标、标题、描述 */}
        <div className="flex items-start gap-2">
          {/* 图标 */}
          <div className="shrink-0 w-8 h-8 rounded-lg bg-muted flex items-center justify-center text-base overflow-hidden relative">
            {iconUrl ? (
              <Image
                src={iconUrl}
                alt={tool.display_name}
                fill
                className="object-cover"
                loading="eager"
                unoptimized
              />
            ) : (
              displayIcon
            )}
          </div>

          {/* 内容 */}
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-1.5">
              <CardTitle className="text-sm font-medium truncate">
                {tool.display_name}
              </CardTitle>
              {needsConfig && !hasConfiguredEvidence && (
                <Tooltip>
                  <TooltipTrigger render={<span />} className="cursor-help">
                    <AlertCircle className="h-3 w-3 text-amber-500 shrink-0" />
                  </TooltipTrigger>
                  <TooltipContent>{t('requiresConfig')}</TooltipContent>
                </Tooltip>
              )}
              {hasConfiguredEvidence && (
                <Badge
                  variant="outline"
                  className="text-xs px-1.5 py-0 shrink-0 text-emerald-600 dark:text-emerald-400 border-emerald-500/30 bg-emerald-500/10"
                >
                  <Check className="h-3 w-3 mr-1" />
                  {t('configured')}
                </Badge>
              )}
              {tool.type !== 'builtin' && tool.visibility === 'private' && (
                <Badge variant="outline" className="text-xs px-1.5 py-0 shrink-0 text-amber-600 dark:text-amber-400 border-amber-500/30 bg-amber-500/10">
                  <Lock className="h-3 w-3 mr-1" />
                  {t('visibilityPrivate')}
                </Badge>
              )}
              {/* 共享状态标识 */}
              {isShared && (
                <Badge variant="secondary" className="text-xs px-1.5 py-0 shrink-0">
                  <Users className="h-3 w-3 mr-1" />
                  {t('share.sharedBadge')}
                </Badge>
              )}
              {/* 已共享数量 */}
              {(isOwned && Number(tool.shared_with_count) > 0) && (
                <Badge variant="outline" className="text-xs px-1.5 py-0 shrink-0">
                  <Share2 className="h-3 w-3 mr-1" />
                  {tool.shared_with_count}
                </Badge>
              )}
            </div>

            <CardDescription className="text-xs line-clamp-2 mt-0.5">
              {tool.description}
              {tool.created_by_name && (
                <span className="block text-muted-foreground mt-0.5 truncate">
                  {tCommon('createdBy')}：{tool.created_by_name}
                </span>
              )}
              {/* 显示所有者信息（如果是共享工具） */}
              {isShared && tool.owner_team_name && (
                <span className="block text-muted-foreground mt-0.5">
                  {t('share.sharedFrom', { teamName: tool.owner_team_name })}
                </span>
              )}
            </CardDescription>
          </div>
        </div>

        {/* 下半部分：标签和操作按钮 */}
        <div className="flex items-center justify-between border-t pt-2 mt-auto">
          {/* 标签 */}
          <div className="flex items-center gap-1 flex-wrap">
            <Badge
              variant="outline"
              className={cn('text-xs px-1.5 py-0', typeColor)}
            >
              {typeLabels[tool.type]}
            </Badge>
            <Badge
              variant="outline"
              className={cn('text-xs px-1.5 py-0', category.color)}
            >
              {categoryLabel}
            </Badge>
          </div>

          {/* 操作按钮 */}
          <div className="shrink-0 flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity">
            <Button
              variant="ghost"
              size="sm"
              className="h-6 w-6 p-0"
              onClick={(e) => {
                e.stopPropagation()
                onTest?.(tool)
              }}
            >
              <Play className="h-3.5 w-3.5" />
            </Button>

            {tool.type === 'mcp' && (
              <Tooltip>
                <TooltipTrigger
                  onClick={(e) => {
                    e.stopPropagation()
                    onBrowseMcp?.(tool)
                  }}
                  render={
                    <Button variant="ghost" size="sm" className="h-6 w-6 p-0" aria-label={t('mcpBrowser.open')}>
                      <Globe className="h-3.5 w-3.5" />
                    </Button>
                  }
                />
                <TooltipContent>{t('mcpBrowser.open')}</TooltipContent>
              </Tooltip>
            )}

            {showConfig && (
              <Tooltip>
                <TooltipTrigger
                  onClick={(e) => {
                    e.stopPropagation()
                    onConfigure?.(tool)
                  }}
                  render={
                    <Button variant="ghost" size="sm" className="h-6 w-6 p-0" aria-label={configLabel}>
                      <Settings className="h-3.5 w-3.5" />
                    </Button>
                  }
                />
                <TooltipContent>{configLabel}</TooltipContent>
              </Tooltip>
            )}

            {showMenu && (
              <DropdownMenu>
                <DropdownMenuTrigger
                  render={
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 w-6 p-0"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <MoreVertical className="h-3.5 w-3.5" />
                    </Button>
                  }
                />
                <DropdownMenuContent align="end">
                  {isShared && (
                    <DropdownMenuItem disabled className="text-muted-foreground">
                      {t('share.sharedFrom', { teamName: tool.owner_team_name || '' })}
                    </DropdownMenuItem>
                  )}
                  {isOwned && canEdit && (
                    <DropdownMenuItem
                      onClick={(e) => {
                        e.stopPropagation()
                        onEdit?.(tool)
                      }}
                    >
                      <Pencil className="h-4 w-4 mr-2" />
                      {tCommon('edit')}
                    </DropdownMenuItem>
                  )}
                  {isOwned && canShare && (
                    <DropdownMenuItem
                      onClick={(e) => {
                        e.stopPropagation()
                        onShare?.(tool)
                      }}
                    >
                      <Share2 className="h-4 w-4 mr-2" />
                      {t('share.title')}
                    </DropdownMenuItem>
                  )}
                  {isOwned && canDelete && (
                    <DropdownMenuItem
                      variant="destructive"
                      onClick={(e) => {
                        e.stopPropagation()
                        onDelete?.(tool)
                      }}
                    >
                      <Trash2 className="h-4 w-4 mr-2" />
                      {tCommon('delete')}
                    </DropdownMenuItem>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

export default ToolCard
