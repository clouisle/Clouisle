'use client'

import * as React from 'react'
import Image from '@/lib/image'
import { Sparkles } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { ChatInputFile, AttachmentConfig } from './chat-input'
import { ChatContainer } from './chat-container'
import { ChatInput } from './chat-input'
import { PendingAskUserForm, type PendingAskUserFormProps } from './ask-user-form'
import { RunInteractionPanel } from './run-interaction-panel'
import { PendingToolApprovalCard } from '@/components/tool-interactions'
import type { PendingToolApproval } from '@/lib/chat/pending-approval'
import type { ChatMessage, ChatPreviewPayload, MessagePart } from './types'
type PreviewCanvasProps = {
  preview: ChatPreviewPayload
  onClose: () => void
}

type PreviewCanvasComponent = React.ComponentType<PreviewCanvasProps>

type ImageReference = {
  asset_ref: string
  url: string
}

export interface AgentChatEmptyStateProps {
  agentName: string
  icon?: string | null
  avatarUrl?: string | null
  openingMessage?: string | null
  fallbackMessage: string
  suggestedQuestions?: string[]
  onSuggestedQuestion: (question: string) => void | Promise<void>
}

/**
 * Shared welcome content for the debug and preview agent chat surfaces.
 * Message history stays in AgentChatSurface; this component only owns the
 * empty-state presentation and suggested-question actions.
 */
export function AgentChatEmptyState({
  agentName,
  icon,
  avatarUrl,
  openingMessage,
  fallbackMessage,
  suggestedQuestions = [],
  onSuggestedQuestion,
}: AgentChatEmptyStateProps) {
  const displayIcon = icon || avatarUrl
  const isIconUrl = Boolean(displayIcon && (displayIcon.startsWith('http') || displayIcon.startsWith('/')))

  return (
    <div className="flex w-full max-w-3xl flex-col items-center px-4 py-6 text-center">
      <div className="mb-8">
        {displayIcon ? (
          isIconUrl ? (
            <div className="relative h-20 w-20 overflow-hidden rounded-full ring-2 ring-border">
              <Image src={displayIcon} alt={agentName} fill unoptimized className="object-cover" />
            </div>
          ) : (
            <div className="flex h-20 w-20 items-center justify-center rounded-full bg-muted ring-2 ring-border">
              <span className="text-4xl leading-none">{displayIcon}</span>
            </div>
          )
        ) : (
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-primary/10">
            <Sparkles className="h-6 w-6 text-primary" />
          </div>
        )}
      </div>

      <h1 className="mb-4 max-w-3xl text-center text-2xl font-medium text-foreground md:text-3xl">
        {openingMessage || fallbackMessage}
      </h1>

      {suggestedQuestions.length > 0 && (
        <div className="mt-4 grid w-full max-w-[614px] grid-cols-1 gap-2 sm:grid-cols-2">
          {suggestedQuestions.slice(0, 4).map((question, index) => (
            <button
              key={`${question}-${index}`}
              type="button"
              onClick={() => void onSuggestedQuestion(question)}
              className="w-full min-w-0 break-words rounded-lg border border-border px-4 py-2 text-center text-sm text-foreground/80 transition-colors hover:bg-accent"
            >
              {question}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export interface AgentChatSurfaceProps {
  messages: ChatMessage[]
  isStreaming?: boolean
  isLoading?: boolean
  isWaiting?: boolean
  loadingLabel?: string
  autoScroll?: boolean
  renderPart?: (part: MessagePart, index: number) => React.ReactNode
  emptyState?: React.ReactNode
  onRegenerate?: (messageId: string) => void
  onEditMessage?: (messageId: string, content: string) => Promise<void>
  onSwitchVersion?: (messageId: string, versionIndex: number) => void
  onSelectImageReference?: (reference: ImageReference) => void
  onOpenCodePreview?: (payload: ChatPreviewPayload) => void
  hideToolCalls?: boolean
  hideMessageActions?: boolean
  hideReasoning?: boolean
  hideCitations?: boolean
  hideArtifactList?: boolean
  conversationId?: string | null
  headerInset?: boolean
  showUserMessageScale?: boolean
  className?: string

  inputValue: string
  onInputChange: (value: string) => void
  onSubmit: (message: string, files?: ChatInputFile[]) => void | Promise<void>
  onStop?: () => void
  placeholder?: string
  inputDisabled?: boolean
  allowAttachments?: boolean
  enableFileUpload?: boolean
  inputModalities?: string[]
  inputMimeTypes?: Record<string, string[]>
  fileUploadConfig?: AttachmentConfig | null
  files?: ChatInputFile[]
  onFilesChange?: (files: ChatInputFile[]) => void
  isUploading?: boolean

  pendingAskUserToolCallId?: string | null
  onSubmitAskUser?: PendingAskUserFormProps['onSubmit']

  /** Durable tool call waiting for an approval decision (never ask_user). */
  pendingToolApproval?: PendingToolApproval | null
  /** Durable run id used to load in-run MCP interactions. */
  runId?: string | null
  runInteractionsEnabled?: boolean
  /** Re-read the run after an approval/interaction changes its state. */
  onRefreshRun?: () => void | Promise<void>

  poweredByText?: string | null
}

/**
 * Shared message/composer shell for agent debug and preview pages.
 * Page-specific data loading and submission policies stay in the callers;
 * message rendering, pending ask_user placement, and composer
 * layout are maintained here in one place.
 */
export function AgentChatSurface({
  messages,
  isStreaming = false,
  isLoading = false,
  isWaiting = false,
  loadingLabel,
  autoScroll = true,
  renderPart,
  emptyState,
  onRegenerate,
  onEditMessage,
  onSwitchVersion,
  onSelectImageReference,
  onOpenCodePreview,
  hideToolCalls = false,
  hideMessageActions = false,
  hideReasoning = false,
  hideCitations = false,
  hideArtifactList = false,
  conversationId,
  headerInset = false,
  showUserMessageScale = false,
  className,
  inputValue,
  onInputChange,
  onSubmit,
  onStop,
  placeholder,
  inputDisabled = false,
  allowAttachments = false,
  enableFileUpload = false,
  inputModalities = ['text'],
  inputMimeTypes,
  fileUploadConfig,
  files,
  onFilesChange,
  isUploading = false,
  pendingAskUserToolCallId,
  onSubmitAskUser,
  pendingToolApproval,
  runId,
  runInteractionsEnabled,
  onRefreshRun,
  poweredByText,
}: AgentChatSurfaceProps) {
  const hasPendingAskUser = Boolean(pendingAskUserToolCallId)
  const [preview, setPreview] = React.useState<ChatPreviewPayload | null>(null)
  const [PreviewCanvas, setPreviewCanvas] = React.useState<PreviewCanvasComponent | null>(null)

  const handleOpenCodePreview = (payload: ChatPreviewPayload) => {
    onOpenCodePreview?.(payload)
    setPreview(payload)
    void import('./code-preview-canvas')
      .then(({ CodePreviewCanvas }) => setPreviewCanvas(() => CodePreviewCanvas))
      .catch(() => setPreview(null))
  }

  return (
    <div className={cn('relative flex min-h-0 flex-1 flex-col overflow-hidden', className)}>
      <ChatContainer
        messages={messages}
        isStreaming={isStreaming || isWaiting}
        isLoading={isLoading}
        loadingLabel={loadingLabel}
        autoScroll={autoScroll}
        renderPart={renderPart}
        emptyState={emptyState}
        onRegenerate={onRegenerate}
        onEditMessage={onEditMessage}
        onSwitchVersion={onSwitchVersion}
        onSelectImageReference={onSelectImageReference}
        onOpenCodePreview={handleOpenCodePreview}
        hideToolCalls={hideToolCalls}
        hideMessageActions={hideMessageActions}
        hideReasoning={hideReasoning}
        hideCitations={hideCitations}
        hideArtifactList={hideArtifactList}
        conversationId={conversationId}
        headerInset={headerInset}
        showUserMessageScale={showUserMessageScale}
        className="min-h-0 flex-1 overflow-y-auto"
      />

      <div className="relative shrink-0 pb-4">
        {pendingToolApproval ? (
          <PendingToolApprovalCard
            key={pendingToolApproval.executionId}
            executionId={pendingToolApproval.executionId}
            toolName={pendingToolApproval.toolName}
            toolDescription={pendingToolApproval.toolDescription}
            onRefreshRun={onRefreshRun}
          />
        ) : hasPendingAskUser ? (
          <PendingAskUserForm
            messages={messages}
            pendingToolCallId={pendingAskUserToolCallId}
            disabled={isStreaming}
            onSubmit={onSubmitAskUser}
          />
        ) : null}
        <RunInteractionPanel
          runId={runId}
          enabled={runInteractionsEnabled ?? Boolean(runId)}
          onRefreshRun={onRefreshRun}
          className="mb-2"
        />
        <ChatInput
          value={inputValue}
          onChange={onInputChange}
          onSubmit={onSubmit}
          onStop={onStop}
          placeholder={placeholder}
          disabled={inputDisabled || Boolean(pendingToolApproval)}
          isLoading={isLoading || isWaiting}
          isStreaming={isStreaming}
          allowAttachments={allowAttachments}
          enableFileUpload={enableFileUpload}
          inputModalities={inputModalities}
          inputMimeTypes={inputMimeTypes}
          fileUploadConfig={fileUploadConfig}
          files={files}
          onFilesChange={onFilesChange}
          isUploading={isUploading}
        />
        {poweredByText && (
          <p className="mt-2 text-center text-[11px] text-muted-foreground">{poweredByText}</p>
        )}
      </div>
      {preview && PreviewCanvas && (
        <div className="absolute inset-0 z-20 bg-background">
          <PreviewCanvas preview={preview} onClose={() => setPreview(null)} />
        </div>
      )}
    </div>
  )
}

