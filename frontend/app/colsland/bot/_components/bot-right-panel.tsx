'use client'

import * as React from 'react'
import Link from '@/lib/link'
import { useLocale, useTranslations } from '@/lib/i18n'
import {
  AudioLines,
  CircleUserRound,
  Download,
  Eye,
  FileCog,
  FileText,
  IdCard,
  Loader2,
  RotateCcw,
  Wrench,
  X,
  type LucideIcon,
} from 'lucide-react'
import { BotPortrait } from './bot-portrait'
import { ScheduledTasksSection } from './scheduled-tasks-section'
import { SummaryIcon } from './summary-icon'
import { toast } from 'sonner'
import { colslandApi, type BotActivity, type ColslandBot } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button, buttonVariants } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { FileTypeIcon } from '@/components/file-type-icon'
import type { ColslandOrbState } from '@/components/layout/colsland-ball'
import {
  downloadAuthenticatedAsset,
  useAuthenticatedAssetToken,
} from '@/components/chat/authenticated-asset'
import { isArtifactPreviewable } from '@/components/chat/artifact-utils'
import type { ChatMessage, ChatPreviewPayload } from '@/components/chat/types'
import {
  extractBotActivities,
  extractBotFiles,
  getFileBadgeFormat,
  groupItemsByDate,
  isAudioFile,
  type BotActivityItem,
} from '../_lib/bot-bubbles'

type RightPanelTab = 'activity' | 'files' | 'customize'
type CustomizeField = 'name' | 'system_prompt'

const AVATAR_TYPES = ['image/jpeg', 'image/png', 'image/gif', 'image/webp']
const MAX_AVATAR_SIZE = 10 * 1024 * 1024
const CUSTOMIZE_ROW_CLASS =
  'flex min-h-11 w-full items-center gap-3 rounded-xl px-1 py-3 text-left transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50'

export interface BotRightPanelProps {
  bot: ColslandBot
  botDisplayName: string
  avatarSrc: string | null
  updatingAvatar: boolean
  onAvatarChange: (file: File | null) => Promise<void>
  orbState: ColslandOrbState
  conversationId?: string
  scheduledTasksVersion?: number
  messages: ChatMessage[]
  activities?: BotActivity[]
  activitiesLoading?: boolean
  onCancelActivity?: (activityId: string) => Promise<void>
  onClose: () => void
  orbRef?: React.Ref<HTMLDivElement>
  onBotUpdated: (updated: ColslandBot) => void
  onOpenPreview: (payload: ChatPreviewPayload) => void
}

function ActivityIcon({ kind }: { kind: BotActivityItem['kind'] }) {
  if (kind === 'audio') {
    return <AudioLines className="size-4.5" aria-hidden="true" />
  }
  if (kind === 'file') {
    return <FileText className="size-4.5" aria-hidden="true" />
  }
  return <Wrench className="size-4.5" aria-hidden="true" />
}

const MEDIATION_REASON_KEYS: Record<string, string> = {
  max_auto_answers_reached: 'activityMediationReasonMaxAutoAnswers',
  high_risk_or_sensitive_question: 'activityMediationReasonHighRiskOrSensitive',
  invalid_json_decision: 'activityMediationReasonInvalidJsonDecision',
  invalid_auto_answer_payload: 'activityMediationReasonInvalidAutoAnswerPayload',
  mediation_error_or_timeout: 'activityMediationReasonMediationErrorOrTimeout',
  invalid_decision_shape: 'activityMediationReasonInvalidDecisionShape',
  unknown_decision_action: 'activityMediationReasonUnknownDecisionAction',
  invalid_questions_or_user: 'activityMediationReasonInvalidQuestionsOrUser',
  low_confidence_or_needs_user: 'activityMediationReasonLowConfidenceOrNeedsUser',
}

export function BotRightPanel({
  bot,
  botDisplayName,
  avatarSrc,
  updatingAvatar,
  onAvatarChange,
  orbState,
  conversationId,
  scheduledTasksVersion = 0,
  messages,
  activities: persistedActivities,
  activitiesLoading = false,
  onCancelActivity,
  onClose,
  orbRef,
  onBotUpdated,
  onOpenPreview,
}: BotRightPanelProps) {
  const t = useTranslations('platform.colslandBot')
  const tCommon = useTranslations('common')
  const locale = useLocale()
  const assetToken = useAuthenticatedAssetToken()
  const [activeTab, setActiveTab] = React.useState<RightPanelTab>('activity')

  const [editingField, setEditingField] = React.useState<CustomizeField | null>(null)
  const [draft, setDraft] = React.useState('')
  const [saving, setSaving] = React.useState(false)
  const [selectedActivityId, setSelectedActivityId] = React.useState<string | null>(null)
  const [cancellingId, setCancellingId] = React.useState<string | null>(null)
  const [scheduledTasksState, setScheduledTasksState] = React.useState({
    hasItems: false,
    loaded: false,
  })
  const handleScheduledTasksVisibility = React.useCallback(
    (hasItems: boolean, loaded: boolean) => setScheduledTasksState({ hasItems, loaded }),
    [],
  )
  const avatarInput = React.useRef<HTMLInputElement>(null)
  const instructionsHelpId = React.useId()

  const customizeFields: Array<{
    id: CustomizeField
    label: string
    placeholder: string
    icon: LucideIcon
    max: number
  }> = [
    { id: 'name', label: t('customizeName'), placeholder: t('customizeNamePlaceholder'), icon: IdCard, max: 100 },
    { id: 'system_prompt', label: t('customizeInstructions'), placeholder: t('customizeInstructionsPlaceholder'), icon: FileCog, max: 10000 },
  ]
  const activeField = customizeFields.find((field) => field.id === editingField) ?? null
  const isInstructions = activeField?.id === 'system_prompt'

  const fieldValue = (field: CustomizeField): string =>
    field === 'name' ? bot.name : (bot[field] ?? '')

  const openEditor = (field: CustomizeField) => {
    setDraft(fieldValue(field))
    setEditingField(field)
  }

  const usePersistedActivities = persistedActivities !== undefined
  const selectedActivity = React.useMemo(
    () =>
      selectedActivityId
        ? (persistedActivities ?? []).find((activity) => activity.id === selectedActivityId) ?? null
        : null,
    [persistedActivities, selectedActivityId],
  )
  const workflowPause = selectedActivity?.pending_interaction
  const fallbackActivities = React.useMemo(
    () => (usePersistedActivities ? [] : extractBotActivities(messages)),
    [messages, usePersistedActivities],
  )
  const persistedActivityItems = React.useMemo(
    () =>
      (persistedActivities ?? []).map((activity) => ({
        activity,
        createdAt: activity.created_at ? new Date(activity.created_at) : undefined,
      })),
    [persistedActivities],
  )
  const persistedActivityGroups = React.useMemo(
    () =>
      groupItemsByDate(persistedActivityItems, {
        locale,
        todayLabel: t('activityToday'),
        yesterdayLabel: t('activityYesterday'),
        fallbackLabel: t('activityRecent'),
      }),
    [persistedActivityItems, locale, t],
  )
  const activityGroups = React.useMemo(
    () =>
      groupItemsByDate(fallbackActivities, {
        locale,
        todayLabel: t('activityToday'),
        yesterdayLabel: t('activityYesterday'),
        fallbackLabel: t('activityRecent'),
      }),
    [fallbackActivities, locale, t],
  )
  const fileItems = React.useMemo(() => extractBotFiles(messages), [messages])

  const persistedStatusLabel = (status: BotActivity['status']) => {
    switch (status) {
      case 'queued':
        return t('activityStatusQueued')
      case 'running':
        return t('activityStatusRunning')
      case 'waiting_approval':
        return t('activityStatusWaitingApproval')
      case 'waiting_input':
        return t('activityStatusWaitingInput')
      case 'failed':
        return t('activityStatusFailed')
      case 'cancelled':
        return t('activityStatusCancelled')
      default:
        return t('activityStatusCompleted')
    }
  }

  const isPersistedActivityActive = (status: BotActivity['status']) =>
    status === 'queued' ||
    status === 'running' ||
    status === 'waiting_approval' ||
    status === 'waiting_input'

  const handleCancelActivity = async (activityId: string) => {
    if (!onCancelActivity || cancellingId) return
    setCancellingId(activityId)
    try {
      await onCancelActivity(activityId)
    } finally {
      setCancellingId(null)
    }
  }

  const handleSave = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!editingField || saving) return
    const trimmed = draft.trim()
    if (editingField === 'name' && !trimmed) return

    setSaving(true)
    try {
      const updated = await colslandApi.updateBot({
        [editingField]: editingField === 'name' ? trimmed : trimmed || null,
      })
      onBotUpdated(updated)
      setEditingField(null)
      toast.success(t('customizeSaved'))
    } catch {
      toast.error(t('customizeSaveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleAvatarSelection = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0]
    event.currentTarget.value = ''
    if (!file) return
    if (!AVATAR_TYPES.includes(file.type)) {
      toast.error(tCommon('invalidImageFileTypeWithAllowed', { allowed: 'JPEG, PNG, GIF, WebP' }))
      return
    }
    if (file.size > MAX_AVATAR_SIZE) {
      toast.error(tCommon('fileTooLarge'))
      return
    }

    void onAvatarChange(file)
  }

  const handleDownload = async (url: string, filename: string) => {
    try {
      await downloadAuthenticatedAsset(url, filename, assetToken)
    } catch {
      toast.error(t('loadFailed'))
    }
  }

  const statusLabel = (status: BotActivityItem['status']) => {
    if (status === 'running') return t('activityStatusRunning')
    if (status === 'failed') return t('activityStatusFailed')
    return t('activityStatusCompleted')
  }

  return (
    <div
      data-testid="bot-right-panel"
      className="flex h-full min-h-0 flex-col bg-background"
    >
      {/* Top collapse control */}
      <div className="flex h-12 shrink-0 items-center justify-end px-5">
        <Tooltip>
          <TooltipTrigger
            render={
              <button
                type="button"
                data-testid="bot-panel-close"
                aria-label={t('closePanel')}
                aria-pressed
                onClick={onClose}
                className="inline-flex size-7 items-center justify-center rounded-full bg-muted text-foreground transition-colors hover:bg-muted/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <SummaryIcon className="size-4" />
              </button>
            }
          />
          <TooltipContent>{t('closePanel')}</TooltipContent>
        </Tooltip>
      </div>

      {/* Centered Bot identity hero */}
      <div className="flex shrink-0 flex-col items-center px-5 pb-8 pt-1">
        <div ref={orbRef} className="flex size-[68px] items-center justify-center">
          <div className="relative size-[52px] scale-[1.25]">
            <BotPortrait src={avatarSrc} state={orbState} />
          </div>
        </div>
        <h2
          data-testid="bot-panel-name"
          className="mt-2 max-w-full truncate text-2xl font-semibold tracking-tight text-foreground"
        >
          {botDisplayName}
        </h2>
      </div>

      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as RightPanelTab)}
        className="flex min-h-0 flex-1 flex-col gap-0"
      >
        <div className="shrink-0 px-5 pb-4 pt-2">
          <TabsList className="grid w-full grid-cols-3">
            <TabsTrigger value="activity" data-testid="bot-tab-activity">
              {t('tabActivity')}
            </TabsTrigger>
            <TabsTrigger value="files" data-testid="bot-tab-files">
              {t('tabFiles')}
            </TabsTrigger>
            <TabsTrigger value="customize" data-testid="bot-tab-customize">
              {t('tabCustomize')}
            </TabsTrigger>
          </TabsList>
        </div>

        <TabsContent
          value="activity"
          data-testid="bot-tabpanel-activity"
          className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 pt-2"
        >
          <ScheduledTasksSection
            conversationId={conversationId}
            refreshToken={scheduledTasksVersion}
            onVisibilityChange={handleScheduledTasksVisibility}
          />
          {usePersistedActivities && activitiesLoading ? (
            <div className="space-y-4" data-testid="bot-activity-skeleton">
              {Array.from({ length: 3 }).map((_, index) => (
                <div key={index} className="flex items-start gap-3">
                  <Skeleton className="size-11 shrink-0 rounded-xl" />
                  <div className="min-w-0 flex-1 space-y-2 pt-1">
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-3.5 w-1/2" />
                  </div>
                </div>
              ))}
            </div>
          ) : usePersistedActivities ? (
            persistedActivityGroups.length === 0 ? (
              scheduledTasksState.loaded && !scheduledTasksState.hasItems ? (
                <div className="flex flex-col items-center justify-center py-14 text-center">
                  <p className="text-sm font-medium text-foreground">{t('activityEmpty')}</p>
                  <p className="mt-1.5 max-w-[240px] text-xs leading-relaxed text-muted-foreground">
                    {t('activityEmptyHint')}
                  </p>
                </div>
              ) : null
            ) : (
              <div className="space-y-6">
                {persistedActivityGroups.map((group) => (
                  <section key={group.key}>
                    <h3 className="mb-3 text-[13px] font-medium text-muted-foreground">
                      {group.label}
                    </h3>
                    <div className="space-y-3">
                      {group.items.map(({ activity }) => {
                        const active = isPersistedActivityActive(activity.status)
                        const summary = active
                          ? activity.progress_summary || ''
                          : activity.error_message || activity.result_summary || ''
                        const kind: BotActivityItem['kind'] =
                          activity.kind === 'audio'
                            ? 'audio'
                            : activity.kind === 'file'
                              ? 'file'
                              : 'tool'
                        return (
                          <div
                            key={activity.id}
                            data-testid="bot-activity-item"
                            className="flex items-start gap-3 rounded-xl p-1.5 transition-colors hover:bg-muted/40"
                          >
                            <button
                              type="button"
                              onClick={() => setSelectedActivityId(activity.id)}
                              className="flex min-w-0 flex-1 items-start gap-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                            >
                              <div className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-[#f2f2f3] text-foreground/80 dark:bg-muted">
                                <ActivityIcon kind={kind} />
                              </div>
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5">
                                  <p className="truncate text-[15px] font-semibold leading-snug text-foreground">
                                    {activity.title}
                                  </p>
                                  {(activity.status === 'running' ||
                                    activity.status === 'queued') && (
                                    <Loader2
                                      className="size-3.5 shrink-0 animate-spin text-muted-foreground"
                                      aria-hidden="true"
                                    />
                                  )}
                                </div>
                                <p
                                  className={cn(
                                    'mt-0.5 line-clamp-2 text-[14px] leading-relaxed',
                                    activity.status === 'failed'
                                      ? 'text-destructive'
                                      : activity.status === 'waiting_approval' ||
                                          activity.status === 'waiting_input'
                                        ? 'text-amber-600 dark:text-amber-400'
                                        : 'text-muted-foreground',
                                  )}
                                >
                                  {persistedStatusLabel(activity.status)}
                                  {summary ? ` · ${summary}` : ''}
                                </p>
                              </div>
                            </button>
                            {active && onCancelActivity && (
                              <button
                                type="button"
                                data-testid={`bot-activity-cancel-${activity.id}`}
                                aria-label={`${t('activityCancel')}: ${activity.title}`}
                                disabled={cancellingId === activity.id}
                                onClick={() => void handleCancelActivity(activity.id)}
                                className="inline-flex size-11 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 md:size-8"
                              >
                                {cancellingId === activity.id ? (
                                  <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                                ) : (
                                  <X className="size-4" aria-hidden="true" />
                                )}
                              </button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </section>
                ))}
              </div>
            )
          ) : activityGroups.length === 0 ? (
            scheduledTasksState.loaded && !scheduledTasksState.hasItems ? (
              <div className="flex flex-col items-center justify-center py-14 text-center">
                <p className="text-sm font-medium text-foreground">{t('activityEmpty')}</p>
                <p className="mt-1.5 max-w-[240px] text-xs leading-relaxed text-muted-foreground">
                  {t('activityEmptyHint')}
                </p>
              </div>
            ) : null
          ) : (
            <div className="space-y-6">
              {activityGroups.map((group) => (
                <section key={group.key}>
                  <h3 className="mb-3 text-[13px] font-medium text-muted-foreground">
                    {group.label}
                  </h3>
                  <div className="space-y-4">
                    {group.items.map((item) => (
                      <div key={item.id} className="flex items-start gap-3">
                        <div className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-[#f2f2f3] text-foreground/80 dark:bg-muted">
                          <ActivityIcon kind={item.kind} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <p className="truncate text-[15px] font-semibold leading-snug text-foreground">
                              {item.title}
                            </p>
                            {item.status === 'running' && (
                              <Loader2
                                className="size-3.5 shrink-0 animate-spin text-muted-foreground"
                                aria-hidden="true"
                              />
                            )}
                          </div>
                          <p
                            className={cn(
                              'mt-0.5 line-clamp-2 text-[14px] leading-relaxed',
                              item.status === 'failed'
                                ? 'text-destructive'
                                : 'text-muted-foreground',
                            )}
                          >
                            {statusLabel(item.status)}
                            {item.summary ? ` · ${item.summary}` : ''}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              ))}
            </div>
          )}
        </TabsContent>

        <TabsContent
          value="files"
          data-testid="bot-tabpanel-files"
          className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 pt-2"
        >
          {fileItems.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-14 text-center">
              <p className="text-sm font-medium text-foreground">{t('filesEmpty')}</p>
              <p className="mt-1.5 max-w-[240px] text-xs leading-relaxed text-muted-foreground">
                {t('filesEmptyHint')}
              </p>
            </div>
          ) : (
            <div className="space-y-2.5">
              {fileItems.map((item) => {
                const { file } = item
                const audio = isAudioFile(file.filename, file.mimeType)
                const format = getFileBadgeFormat(file.filename, file.mimeType)
                const previewable = Boolean(file.url && isArtifactPreviewable(file))
                return (
                  <div
                    key={item.id}
                    data-testid="bot-panel-file-row"
                    className="flex items-center gap-3 rounded-2xl bg-[#f7f7f8] px-3 py-2.5 transition-colors hover:bg-[#f2f2f3] dark:bg-muted/60 dark:hover:bg-muted"
                  >
                    <div
                      className={cn(
                        'flex size-11 shrink-0 items-center justify-center rounded-xl bg-background shadow-[0_1px_2px_rgba(0,0,0,0.06)] dark:shadow-none',
                        audio && 'text-[#7c5cff]',
                      )}
                    >
                      {audio ? (
                        <AudioLines className="size-5" aria-hidden="true" />
                      ) : (
                        <FileTypeIcon filename={file.filename} mimeType={file.mimeType} />
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[15px] font-medium leading-tight text-foreground">
                        {file.filename}
                      </p>
                      <p className="mt-0.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                        {format}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-0.5">
                      {previewable && (
                        <button
                          type="button"
                          aria-label={`${t('preview')}: ${file.filename}`}
                          onClick={() =>
                            onOpenPreview({
                              id: file.url || file.filename,
                              kind: 'artifact',
                              file,
                            })
                          }
                          className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          <Eye className="size-4" aria-hidden="true" />
                        </button>
                      )}
                      {file.url && (
                        <button
                          type="button"
                          aria-label={`${t('download')}: ${file.filename}`}
                          onClick={() => void handleDownload(file.url!, file.filename)}
                          className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          <Download className="size-4" aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </TabsContent>

        <TabsContent
          value="customize"
          data-testid="bot-tabpanel-customize"
          className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 pt-1"
        >
          <ul className="divide-y-0">
            <li className="flex items-center gap-1">
              <input
                ref={avatarInput}
                type="file"
                data-testid="bot-avatar-input"
                accept={AVATAR_TYPES.join(',')}
                className="hidden"
                disabled={updatingAvatar}
                onChange={handleAvatarSelection}
              />
              <button
                type="button"
                data-testid="bot-customize-row-avatar"
                aria-label={t('customizeChangeAvatar')}
                aria-busy={updatingAvatar}
                disabled={updatingAvatar}
                onClick={() => avatarInput.current?.click()}
                className={cn(CUSTOMIZE_ROW_CLASS, 'min-w-0 flex-1')}
              >
                <CircleUserRound className="size-[18px] shrink-0 text-foreground/80" aria-hidden="true" />
                <span className="text-[15px] font-medium text-foreground">{t('customizeAvatar')}</span>
                {updatingAvatar ? (
                  <Loader2 className="ml-auto size-4 animate-spin text-muted-foreground" aria-hidden="true" />
                ) : avatarSrc ? (
                  <img src={avatarSrc} alt="" className="ml-auto size-7 shrink-0 rounded-full object-cover" />
                ) : (
                  <span className="ml-auto text-sm text-muted-foreground">{t('customizeDefaultAvatar')}</span>
                )}
              </button>
              {bot.avatar_url && (
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-11 sm:size-9"
                        data-testid="bot-reset-avatar"
                        aria-label={t('customizeResetAvatar')}
                        disabled={updatingAvatar}
                        onClick={() => void onAvatarChange(null)}
                      />
                    }
                  >
                    <RotateCcw className="size-4" aria-hidden="true" />
                  </TooltipTrigger>
                  <TooltipContent>{t('customizeResetAvatar')}</TooltipContent>
                </Tooltip>
              )}
            </li>
            {customizeFields.map((field) => {
              const value = fieldValue(field.id).trim()
              const Icon = field.icon
              return (
                <li key={field.id}>
                  <button
                    type="button"
                    data-testid={`bot-customize-row-${field.id}`}
                    disabled={updatingAvatar}
                    onClick={() => openEditor(field.id)}
                    className={CUSTOMIZE_ROW_CLASS}
                  >
                    <Icon className="size-[18px] shrink-0 text-foreground/80" aria-hidden="true" />
                    <span className="text-[15px] font-medium text-foreground">{field.label}</span>
                    <span
                      className={cn(
                        'ml-auto min-w-0 max-w-[50%] truncate text-[14px]',
                        value ? 'text-muted-foreground' : 'text-muted-foreground/60',
                      )}
                    >
                      {value || t('customizeNotSet')}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </TabsContent>
      </Tabs>

      <Dialog
        open={editingField !== null}
        onOpenChange={(open) => {
          if (!open && !saving) setEditingField(null)
        }}
      >
        <DialogContent
          showCloseButton={!isInstructions}
          className={cn(
            isInstructions &&
              'h-[min(42rem,calc(100svh-2rem))] overflow-y-auto p-4 sm:max-w-3xl sm:p-6',
          )}
        >
          {activeField && (
            <form
              onSubmit={(event) => void handleSave(event)}
              className={
                isInstructions
                  ? 'grid min-h-0 grid-rows-[auto_minmax(6rem,1fr)_auto_auto] gap-4'
                  : 'space-y-4'
              }
            >
              <DialogHeader
                className={cn(isInstructions && 'flex-row items-center justify-between gap-2')}
              >
                <DialogTitle className={cn(isInstructions && 'text-lg font-semibold')}>
                  {activeField.label}
                </DialogTitle>
                {isInstructions && (
                  <div className="flex shrink-0 items-center gap-1 sm:gap-2">
                    <span className="whitespace-nowrap text-xs tabular-nums text-muted-foreground sm:text-sm">
                      {t('customizeInstructionsCount', { count: draft.length, limit: activeField.max })}
                    </span>
                    <DialogClose
                      aria-label={tCommon('close')}
                      disabled={saving}
                      render={<Button type="button" variant="ghost" size="icon" className="size-11 sm:size-9" />}
                    >
                      <X aria-hidden="true" />
                    </DialogClose>
                  </div>
                )}
              </DialogHeader>
              {isInstructions ? (
                <Textarea
                  id="bot-customize-input"
                  data-testid="bot-customize-input"
                  aria-label={activeField.label}
                  aria-describedby={instructionsHelpId}
                  autoFocus
                  value={draft}
                  readOnly={saving}
                  onChange={(event) => setDraft(event.target.value)}
                  placeholder={activeField.placeholder}
                  rows={8}
                  maxLength={activeField.max}
                  className="h-full min-h-0 resize-none rounded-lg bg-muted/30 px-3.5 py-3 leading-relaxed md:text-base"
                />
              ) : (
                <Input
                  id="bot-customize-input"
                  data-testid="bot-customize-input"
                  autoFocus
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  placeholder={activeField.placeholder}
                  maxLength={activeField.max}
                  required
                />
              )}
              {isInstructions && (
                <DialogDescription id={instructionsHelpId} className="leading-relaxed">
                  {t('customizeInstructionsHelp')}
                </DialogDescription>
              )}
              <DialogFooter className={cn(isInstructions && 'flex-row flex-wrap justify-end')}>
                <Button
                  type="button"
                  variant="outline"
                  className={cn(isInstructions && 'min-h-11 sm:min-h-9')}
                  disabled={saving}
                  onClick={() => setEditingField(null)}
                >
                  {t('cancel')}
                </Button>
                <Button
                  type="submit"
                  data-testid="bot-customize-save"
                  className={cn(isInstructions && 'min-h-11 sm:min-h-9')}
                  disabled={
                    saving ||
                    draft.trim() === fieldValue(activeField.id).trim() ||
                    (activeField.id === 'name' && !draft.trim())
                  }
                >
                  {saving && <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" />}
                  {saving ? t('saving') : t('save')}
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={selectedActivity !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedActivityId(null)
        }}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {selectedActivity?.title || t('activityDetailTitle')}
            </DialogTitle>
            {selectedActivity && (
              <DialogDescription>
                {persistedStatusLabel(selectedActivity.status)}
              </DialogDescription>
            )}
          </DialogHeader>
          {selectedActivity && (
            <div className="space-y-4 text-sm">
              {selectedActivity.instruction_summary && (
                <p className="whitespace-pre-wrap break-words text-muted-foreground">
                  {selectedActivity.instruction_summary}
                </p>
              )}
              {selectedActivity.progress_summary &&
                !selectedActivity.result_summary &&
                !selectedActivity.error_message && (
                  <p className="whitespace-pre-wrap break-words text-foreground">
                    {selectedActivity.progress_summary}
                  </p>
                )}
              {selectedActivity.result_summary && (
                <div className="space-y-1">
                  <p className="text-xs font-medium text-muted-foreground">
                    {t('activityResult')}
                  </p>
                  <div className="max-h-60 overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-muted/60 p-3 text-foreground">
                    {selectedActivity.result_summary}
                  </div>
                </div>
              )}
              {selectedActivity.error_message && (
                <div className="space-y-1">
                  <p className="text-xs font-medium text-destructive">
                    {t('activityError')}
                  </p>
                  <div className="whitespace-pre-wrap break-words rounded-xl bg-destructive/10 p-3 text-destructive">
                    {selectedActivity.error_message}
                  </div>
                </div>
              )}
              {selectedActivity.mediation_history &&
                selectedActivity.mediation_history.length > 0 && (
                  <div className="space-y-1.5" data-testid="bot-activity-mediation-log">
                    <p className="text-xs font-medium text-muted-foreground">
                      {t('activityMediationLog')}
                    </p>
                    <div className="max-h-48 space-y-2 overflow-y-auto rounded-xl bg-muted/40 p-3">
                      {selectedActivity.mediation_history.map((entry, idx) => {
                        const actionLabel =
                          entry.action === 'auto_answer'
                            ? t('activityMediationAutoAnswered')
                            : entry.action === 'escalate'
                              ? t('activityMediationEscalated')
                              : entry.action === 'human_skip'
                                ? t('activityMediationHumanSkipped')
                                : t('activityMediationHumanAnswered')
                        const answerValues = entry.answers
                          ? Object.values(entry.answers)
                              .filter((v) => v !== null && v !== undefined)
                              .map((v) =>
                                Array.isArray(v)
                                  ? v.map((item) => String(item)).join(', ')
                                  : typeof v === 'string' ||
                                      typeof v === 'number' ||
                                      typeof v === 'boolean'
                                    ? String(v)
                                    : JSON.stringify(v),
                              )
                              .filter(Boolean)
                              .join(', ')
                          : ''
                        return (
                          <div
                            key={`${entry.tool_call_id ?? idx}-${entry.created_at ?? idx}`}
                            className="space-y-0.5 text-xs"
                          >
                            <p className="font-medium text-foreground">{actionLabel}</p>
                            {entry.questions && entry.questions.length > 0 && (
                              <p className="text-muted-foreground">
                                {entry.questions.map((q) => q.question).join(' / ')}
                              </p>
                            )}
                            {answerValues && (
                              <p className="text-foreground/90">{answerValues}</p>
                            )}
                            {entry.reason && (
                              <p className="text-muted-foreground">
                                {Object.hasOwn(MEDIATION_REASON_KEYS, entry.reason)
                                  ? t(MEDIATION_REASON_KEYS[entry.reason])
                                  : entry.reason}
                              </p>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )}
            </div>
          )}
          <DialogFooter>
            {workflowPause?.kind === 'workflow_pause' && workflowPause.workflow_id && (
              <Link
                className={buttonVariants({ className: 'min-h-11' })}
                href={`/run/${workflowPause.workflow_id}?type=workflow&run=${workflowPause.run_id}`}
              >
                {t('activityOpenWorkflow')}
              </Link>
            )}
            {selectedActivity &&
              isPersistedActivityActive(selectedActivity.status) &&
              onCancelActivity && (
                <Button
                  type="button"
                  variant="destructive"
                  data-testid={`bot-activity-detail-cancel-${selectedActivity.id}`}
                  disabled={cancellingId === selectedActivity.id}
                  onClick={() => void handleCancelActivity(selectedActivity.id)}
                >
                  {cancellingId === selectedActivity.id && (
                    <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" />
                  )}
                  {t('activityCancel')}
                </Button>
              )}
            <DialogClose render={<Button type="button" variant="outline" />}>
              {t('cancel')}
            </DialogClose>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
