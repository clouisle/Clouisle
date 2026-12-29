'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import {
  AlertCircle,
  AudioLines,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Copy,
  Download,
  Eye,
  Loader2,
  Pencil,
  RefreshCw,
} from 'lucide-react'
import { Streamdown, defaultRehypePlugins } from 'streamdown'
import type { CodeHighlighterPlugin, PluginConfig } from 'streamdown'
import { bundledLanguages, codeToTokens } from 'shiki'
import type { BundledLanguage, BundledTheme } from 'shiki'
import { createMathPlugin } from '@streamdown/math'
import { toast } from 'sonner'
import type { BotActivity } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { FileTypeIcon } from '@/components/file-type-icon'
import { AuthenticatedImage, AuthenticatedVideo } from '@/components/chat/authenticated-media'
import { UserMessageText } from '@/components/chat/user-message-text'
import { downloadAuthenticatedAsset, useAuthenticatedAssetToken } from '@/components/chat/authenticated-asset'
import { isArtifactPreviewable } from '@/components/chat/artifact-utils'
import { getImageAssetUrl, getVideoAssetUrl } from '@/lib/utils/tool-result'
import {
  isFilePart,
  isImagePart,
  isMcpToolCallPart,
  isMediaResultPart,
  isReasoningPart,
  isStoppedPart,
  isTextPart,
  isToolCallPart,
  type ChatMessage,
  type ChatPreviewPayload,
  type FilePart,
  type MessagePart,
} from '@/components/chat/types'
import {
  collectExtraArtifactFiles,
  getFileBadgeFormat,
  isAudioFile,
  splitAssistantMarkdownBubbles,
  stripBotCitationMarkers,
} from '../_lib/bot-bubbles'

const BOT_REHYPE_PLUGINS = [
  defaultRehypePlugins.sanitize,
  defaultRehypePlugins.harden,
]

const BOT_CODE_THEMES: [BundledTheme, BundledTheme] = ['github-light', 'github-dark']

const botCodeHighlighter: CodeHighlighterPlugin = {
  name: 'shiki',
  type: 'code-highlighter',
  highlight: (options, callback) => {
    if (!(options.language in bundledLanguages)) {
      return null
    }
    void codeToTokens(options.code, {
      lang: options.language as BundledLanguage,
      themes: {
        light: options.themes[0] as BundledTheme,
        dark: options.themes[1] as BundledTheme,
      },
    })
      .then((result) => callback?.(result))
      .catch(() => undefined)
    return null
  },
  supportsLanguage: (language) => language in bundledLanguages,
  getSupportedLanguages: () => Object.keys(bundledLanguages) as BundledLanguage[],
  getThemes: () => BOT_CODE_THEMES,
}

const botMathPlugin = createMathPlugin({ singleDollarTextMath: true })
const botStreamdownPlugins: PluginConfig = {
  code: botCodeHighlighter,
  math: botMathPlugin,
}
const streamingBotStreamdownPlugins: PluginConfig = {
  math: botMathPlugin,
}

interface BotFileCardProps {
  file: FilePart
  onOpenPreview?: (payload: ChatPreviewPayload) => void
}

function BotFileCard({ file, onOpenPreview }: BotFileCardProps) {
  const t = useTranslations('platform.colslandBot')
  const assetToken = useAuthenticatedAssetToken()
  const format = getFileBadgeFormat(file.filename, file.mimeType)
  const audio = isAudioFile(file.filename, file.mimeType)
  const previewable = Boolean(file.url && isArtifactPreviewable(file))

  const handleDownload = async () => {
    if (!file.url) return
    try {
      await downloadAuthenticatedAsset(file.url, file.filename, assetToken)
    } catch {
      toast.error(t('loadFailed'))
    }
  }

  return (
    <div
      data-testid="bot-file-card"
      className="flex w-full max-w-[320px] items-center gap-3 rounded-[20px] bg-[#f2f2f3] px-3 py-2.5 text-foreground dark:bg-muted/85"
    >
      <div
        className={cn(
          'flex size-10 shrink-0 items-center justify-center rounded-xl bg-background shadow-[0_1px_2px_rgba(0,0,0,0.06)] dark:shadow-none',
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
        <p className="truncate text-[14px] font-medium leading-tight text-foreground">
          {file.filename}
        </p>
        <p className="mt-0.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
          {format}
        </p>
      </div>

      <div className="flex shrink-0 items-center gap-0.5">
        {previewable && onOpenPreview && (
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
            className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background/80 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Eye className="size-4" aria-hidden="true" />
          </button>
        )}
        {file.url && (
          <button
            type="button"
            aria-label={`${t('download')}: ${file.filename}`}
            onClick={() => void handleDownload()}
            className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background/80 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Download className="size-4" aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  )
}

function BotBubbleMarkdown({
  text,
  isStreaming,
}: {
  text: string
  isStreaming: boolean
}) {
  return (
    <div className="break-words text-[15px] leading-[1.6] text-foreground [&_p]:my-1.5 [&_pre]:overflow-x-auto [&_pre]:rounded-xl">
      <Streamdown
        className={cn(
          'space-y-2 [&_h1]:text-[17px] [&_h2]:text-base [&_:is(h3,h4,h5,h6)]:text-[15px]',
          '[&_:is(h1,h2,h3,h4,h5,h6)]:mt-0 [&_:is(h1,h2,h3,h4,h5,h6)]:leading-snug',
        )}
        isAnimating={isStreaming}
        plugins={isStreaming ? streamingBotStreamdownPlugins : botStreamdownPlugins}
        rehypePlugins={BOT_REHYPE_PLUGINS}
      >
        {text}
      </Streamdown>
      {isStreaming && (
        <span
          className="ml-0.5 inline-block h-4 w-0.5 animate-pulse bg-current align-text-bottom"
          aria-hidden="true"
        />
      )}
    </div>
  )
}

function BotTraceDisclosure({ parts }: { parts: MessagePart[] }) {
  const t = useTranslations('platform.colslandBot')
  const [open, setOpen] = React.useState(false)

  const reasoningText = parts
    .filter(isReasoningPart)
    .map((part) => part.text.trim())
    .filter(Boolean)
    .join('\n\n')

  const toolCalls = parts.filter(
    (part) => isToolCallPart(part) || isMcpToolCallPart(part),
  )

  const isRunning = parts.some(
    (part) =>
      (isReasoningPart(part) && part.state === 'streaming') ||
      ((isToolCallPart(part) || isMcpToolCallPart(part)) &&
        (part.state === 'pending' || part.state === 'running')),
  )

  if (!reasoningText && toolCalls.length === 0) return null

  return (
    <div className="max-w-[85%] sm:max-w-[78%]">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="inline-flex items-center gap-1.5 rounded-full bg-[#f2f2f3]/80 px-3 py-1 text-xs text-muted-foreground transition-colors hover:bg-[#e8e8ea] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:bg-muted/60 dark:hover:bg-muted"
      >
        {isRunning && <Loader2 className="size-3 animate-spin" aria-hidden="true" />}
        <span>{t('thinkingProcess')}</span>
        {toolCalls.length > 0 && (
          <span className="tabular-nums opacity-75">({toolCalls.length})</span>
        )}
        {open ? (
          <ChevronUp className="size-3" aria-hidden="true" />
        ) : (
          <ChevronDown className="size-3" aria-hidden="true" />
        )}
      </button>

      {open && (
        <div className="mt-1.5 space-y-2 rounded-[18px] bg-[#f7f7f8] px-3.5 py-2.5 text-xs text-muted-foreground dark:bg-muted/50">
          {reasoningText && (
            <p className="whitespace-pre-wrap break-words leading-relaxed">
              {reasoningText}
            </p>
          )}
          {toolCalls.length > 0 && (
            <ul className="space-y-1">
              {toolCalls.map((call) => {
                const label = isMcpToolCallPart(call)
                  ? `${call.serverName}/${call.toolName}`
                  : call.toolDisplayName || call.toolName
                return (
                  <li key={call.toolCallId} className="flex items-center gap-1.5">
                    {(call.state === 'pending' || call.state === 'running') && (
                      <Loader2 className="size-3 shrink-0 animate-spin" aria-hidden="true" />
                    )}
                    <span className="truncate font-medium text-foreground/80">
                      {label}
                    </span>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

function BotLinkedActivityCards({
  activities,
  onOpenActivityPanel,
}: {
  activities: BotActivity[]
  onOpenActivityPanel?: () => void
}) {
  const t = useTranslations('platform.colslandBot')
  if (activities.length === 0) return null

  return (
    <div className="flex w-full max-w-[88%] flex-col gap-1.5 sm:max-w-[78%]">
      {activities.map((activity) => {
        const active = activity.status === 'queued' || activity.status === 'running'
        const waiting =
          activity.status === 'waiting_approval' ||
          activity.status === 'waiting_input'
        const statusText =
          activity.status === 'queued'
            ? t('activityStatusQueued')
            : activity.status === 'running'
              ? t('activityStatusRunning')
              : activity.status === 'waiting_approval'
                ? t('activityStatusWaitingApproval')
                : activity.status === 'waiting_input'
                  ? t('activityStatusWaitingInput')
                  : activity.status === 'failed'
                    ? t('activityStatusFailed')
                    : activity.status === 'cancelled'
                      ? t('activityStatusCancelled')
                      : t('activityStatusCompleted')
        return (
          <button
            key={activity.id}
            type="button"
            data-testid="bot-inline-activity-card"
            onClick={onOpenActivityPanel}
            className="flex w-full items-center gap-2.5 rounded-2xl border border-border/70 bg-background px-3.5 py-2 text-left transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {active && (
              <Loader2
                className="size-3.5 shrink-0 animate-spin text-muted-foreground"
                aria-hidden="true"
              />
            )}
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13px] font-medium text-foreground">
                {activity.title}
              </p>
              <p
                className={cn(
                  'truncate text-[12px]',
                  activity.status === 'failed'
                    ? 'text-destructive'
                    : waiting
                      ? 'text-amber-600 dark:text-amber-400'
                      : 'text-muted-foreground',
                )}
              >
                {statusText}
                {activity.progress_summary
                  ? ` · ${activity.progress_summary}`
                  : ''}
              </p>
            </div>
            <ChevronRight
              className="size-3.5 shrink-0 text-muted-foreground"
              aria-hidden="true"
            />
          </button>
        )
      })}
    </div>
  )
}

export interface BotMessageTurnProps {
  message: ChatMessage
  isLastAssistant?: boolean
  isStreaming?: boolean
  activities?: BotActivity[]
  onOpenActivityPanel?: () => void
  onCopy?: (text: string) => void
  onEditMessage?: (messageId: string, content: string) => Promise<void>
  onRegenerate?: (messageId: string) => void
  onSwitchVersion?: (messageId: string, versionIndex: number) => void
  onOpenPreview?: (payload: ChatPreviewPayload) => void
}

export function BotMessageTurn({
  message,
  isLastAssistant = false,
  isStreaming = false,
  activities,
  onOpenActivityPanel,
  onEditMessage,
  onRegenerate,
  onSwitchVersion,
  onOpenPreview,
}: BotMessageTurnProps) {
  const t = useTranslations('platform.colslandBot')
  const [copied, setCopied] = React.useState(false)
  const [editing, setEditing] = React.useState(false)
  const [draft, setDraft] = React.useState('')
  const [savingEdit, setSavingEdit] = React.useState(false)

  const rawText = message.parts
    .filter(isTextPart)
    .map((part) => part.text)
    .join('')
  const cleanText = stripBotCitationMarkers(rawText)

  const handleCopy = async () => {
    if (!cleanText.trim()) return
    try {
      await navigator.clipboard.writeText(cleanText)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      // Clipboard may be blocked in non-secure contexts.
    }
  }

  const versionCount = message.versionCount ?? 1
  const versionNumber = message.versionNumber ?? versionCount
  const versionIndex = Math.max(0, Math.min(versionCount - 1, versionNumber - 1))

  const linkedActivities = React.useMemo(() => {
    if (!activities || activities.length === 0) return []
    const linkedId =
      typeof message.metadata?.linkedActivityId === 'string'
        ? message.metadata.linkedActivityId
        : undefined
    return activities.filter(
      (activity) =>
        (linkedId && activity.id === linkedId) ||
        activity.card_message_id === message.id ||
        activity.source_message_id === message.id,
    )
  }, [activities, message.id, message.metadata])

  if (message.role === 'user') {
    const images = message.parts.filter(isImagePart)
    const files = message.parts.filter(isFilePart)

    const startEdit = () => {
      setDraft(rawText)
      setEditing(true)
    }

    const submitEdit = async () => {
      const trimmed = draft.trim()
      if (!trimmed || !onEditMessage) return
      setSavingEdit(true)
      try {
        await onEditMessage(message.id, trimmed)
        setEditing(false)
      } finally {
        setSavingEdit(false)
      }
    }

    return (
      <div
        data-testid="bot-user-turn"
        className="group flex flex-col items-end gap-1.5"
      >
        {images.length > 0 && (
          <div className="flex max-w-[78%] flex-wrap justify-end gap-2">
            {images.map((image, index) => (
              <AuthenticatedImage
                key={`${image.url}-${index}`}
                src={image.url}
                alt={image.alt || ''}
                className="max-h-60 rounded-[20px] object-cover"
              />
            ))}
          </div>
        )}

        {files.length > 0 && (
          <div className="flex flex-col items-end gap-1.5">
            {files.map((file, index) => (
              <BotFileCard
                key={`${file.url || file.filename}-${index}`}
                file={file}
                onOpenPreview={onOpenPreview}
              />
            ))}
          </div>
        )}

        {editing ? (
          <div className="w-full max-w-[85%] rounded-[22px] border border-border bg-background p-3 shadow-xs sm:max-w-[72%]">
            <Textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              rows={3}
              className="min-h-0 resize-none border-0 bg-transparent p-0 text-[15px] shadow-none focus-visible:ring-0"
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  setEditing(false)
                } else if (
                  event.key === 'Enter' &&
                  !event.shiftKey &&
                  !event.nativeEvent.isComposing
                ) {
                  event.preventDefault()
                  void submitEdit()
                }
              }}
            />
            <div className="mt-2 flex items-center justify-end gap-1.5">
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setEditing(false)}
                disabled={savingEdit}
              >
                {t('cancel')}
              </Button>
              <Button
                size="sm"
                className="rounded-full bg-[#22a7f2] text-white hover:bg-[#1995db]"
                onClick={() => void submitEdit()}
                disabled={!draft.trim() || savingEdit}
              >
                {savingEdit && <Loader2 className="mr-1.5 size-3.5 animate-spin" aria-hidden="true" />}
                {t('save')}
              </Button>
            </div>
          </div>
        ) : (
          cleanText.trim() && (
            <div
              data-testid="bot-user-bubble"
              className="min-w-0 max-w-[85%] rounded-[22px] rounded-br-[6px] bg-[#22a7f2] px-4 py-2 text-[15px] leading-[1.55] text-white dark:bg-[#1993dc] sm:max-w-[75%]"
            >
              <UserMessageText text={cleanText} />
            </div>
          )
        )}

        {!editing && linkedActivities.length > 0 && (
          <BotLinkedActivityCards
            activities={linkedActivities}
            onOpenActivityPanel={onOpenActivityPanel}
          />
        )}

        {!editing && (
          <div className="flex items-center gap-1 pr-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
            {cleanText.trim() && (
              <button
                type="button"
                aria-label={copied ? t('copied') : t('copy')}
                onClick={() => void handleCopy()}
                className="inline-flex size-6 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
              </button>
            )}
            {onEditMessage && !isStreaming && (
              <button
                type="button"
                aria-label={t('edit')}
                onClick={startEdit}
                className="inline-flex size-6 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Pencil className="size-3" />
              </button>
            )}
          </div>
        )}
      </div>
    )
  }

  // Assistant turn: stacked soft gray bubbles mirroring the reference rhythm.
  const isError = Boolean(message.metadata?.isError)
  const isStopped = message.parts.some(isStoppedPart)
  const streamingThis = isStreaming && isLastAssistant
  const extraFiles = collectExtraArtifactFiles(message)

  // Build ordered blocks: preserve text splits, files, images, and media results.
  const contentBlocks: Array<
    | { kind: 'text'; text: string; key: string; isLast: boolean }
    | { kind: 'file'; file: FilePart; key: string }
    | { kind: 'image'; url: string; alt?: string; key: string }
    | { kind: 'video'; url: string; key: string }
  > = []

  message.parts.forEach((part, index) => {
    if (isTextPart(part)) {
      const segments = splitAssistantMarkdownBubbles(part.text)
      segments.forEach((segment, segIndex) => {
        contentBlocks.push({
          kind: 'text',
          text: segment,
          key: `text-${index}-${segIndex}`,
          isLast: false,
        })
      })
    } else if (isFilePart(part)) {
      contentBlocks.push({
        kind: 'file',
        file: part,
        key: `file-${index}-${part.filename}`,
      })
    } else if (isImagePart(part)) {
      contentBlocks.push({
        kind: 'image',
        url: part.url,
        alt: part.alt,
        key: `image-${index}`,
      })
    } else if (isMediaResultPart(part)) {
      const media = part.output as Parameters<typeof getImageAssetUrl>[0]
      const imgUrl = getImageAssetUrl(media)
      const videoUrl = getVideoAssetUrl(media)
      if (imgUrl) {
        contentBlocks.push({ kind: 'image', url: imgUrl, key: `media-img-${index}` })
      } else if (videoUrl) {
        contentBlocks.push({ kind: 'video', url: videoUrl, key: `media-vid-${index}` })
      }
    }
  })

  extraFiles.forEach((file, index) => {
    contentBlocks.push({
      kind: 'file',
      file,
      key: `artifact-${index}-${file.filename}`,
    })
  })

  for (let i = contentBlocks.length - 1; i >= 0; i -= 1) {
    const block = contentBlocks[i]
    if (block.kind === 'text') {
      block.isLast = true
      break
    }
  }

  return (
    <div
      data-testid="bot-assistant-turn"
      className="group flex flex-col items-start gap-1.5"
    >
      <BotTraceDisclosure parts={message.parts} />

      <BotLinkedActivityCards
        activities={linkedActivities}
        onOpenActivityPanel={onOpenActivityPanel}
      />

      {contentBlocks.map((block) => {
        if (block.kind === 'text') {
          return (
            <div
              key={block.key}
              data-testid="bot-assistant-bubble"
              className="max-w-[88%] rounded-[20px] bg-[#f2f2f3] px-4 py-2.5 text-foreground dark:bg-muted/85 sm:max-w-[78%]"
            >
              <BotBubbleMarkdown
                text={block.text}
                isStreaming={Boolean(streamingThis && block.isLast)}
              />
            </div>
          )
        }
        if (block.kind === 'file') {
          return (
            <BotFileCard
              key={block.key}
              file={block.file}
              onOpenPreview={onOpenPreview}
            />
          )
        }
        if (block.kind === 'image') {
          return (
            <AuthenticatedImage
              key={block.key}
              src={block.url}
              alt={block.alt || ''}
              className="max-h-72 max-w-[85%] rounded-[20px] object-cover sm:max-w-[420px]"
            />
          )
        }
        return (
          <AuthenticatedVideo
            key={block.key}
            src={block.url}
            className="max-h-72 max-w-[85%] rounded-[20px] sm:max-w-[420px]"
          />
        )
      })}

      {isError && (
        <div
          role="alert"
          className="flex max-w-[85%] items-start gap-2 rounded-[20px] bg-destructive/10 px-4 py-2.5 text-[14px] text-destructive sm:max-w-[75%]"
        >
          <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span className="break-words">
            {String(message.metadata?.errorMessage || t('loadFailed'))}
          </span>
        </div>
      )}

      {!streamingThis && contentBlocks.length === 0 && !isError && isStopped && (
        <div className="rounded-[20px] bg-[#f2f2f3] px-4 py-2 text-[14px] text-muted-foreground dark:bg-muted/85">
          {t('stopping')}
        </div>
      )}

      {!streamingThis && (
        <div className="flex items-center gap-1 pl-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
          {cleanText.trim() && (
            <button
              type="button"
              aria-label={copied ? t('copied') : t('copy')}
              onClick={() => void handleCopy()}
              className="inline-flex size-6 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
            </button>
          )}
          {onRegenerate && (
            <button
              type="button"
              aria-label={t('regenerate')}
              onClick={() => onRegenerate(message.id)}
              className="inline-flex size-6 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <RefreshCw className="size-3" />
            </button>
          )}
          {versionCount > 1 && onSwitchVersion && (
            <div className="ml-1 inline-flex items-center gap-0.5 text-[11px] tabular-nums text-muted-foreground">
              <button
                type="button"
                aria-label={t('previousVersion')}
                disabled={versionIndex <= 0}
                onClick={() => onSwitchVersion(message.id, versionIndex - 1)}
                className="inline-flex size-5 items-center justify-center rounded-full hover:bg-muted disabled:opacity-35"
              >
                <ChevronLeft className="size-3" />
              </button>
              <span>
                {versionIndex + 1}/{versionCount}
              </span>
              <button
                type="button"
                aria-label={t('nextVersion')}
                disabled={versionIndex >= versionCount - 1}
                onClick={() => onSwitchVersion(message.id, versionIndex + 1)}
                className="inline-flex size-5 items-center justify-center rounded-full hover:bg-muted disabled:opacity-35"
              >
                <ChevronRight className="size-3" />
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
