'use client'

import * as React from 'react'

import { cn } from '@/lib/utils'
import { ScrollFade } from '@/components/ui/scroll-fade'

import { ArtifactFileList } from './artifact-file-list'
import { getMessageArtifacts } from './artifact-utils'
import { Message } from './message'
import type { ChatMessage, ChatPreviewPayload, FilePart } from './types'

type PreviewCanvasProps = {
  preview: ChatPreviewPayload
  onClose: () => void
}

type PreviewCanvasComponent = React.ComponentType<PreviewCanvasProps>

export interface ConversationMessageListProps extends React.HTMLAttributes<HTMLDivElement> {
  messages: ChatMessage[]
  hideToolCalls?: boolean
  hideMessageActions?: boolean
  hideReasoning?: boolean
  hideCitations?: boolean
  /** Hide generated artifact lists below assistant messages. */
  hideArtifactList?: boolean
  conversationId?: string | null
  showErrorDetail?: boolean
}

/**
 * Read-only conversation rendering shared by history drawers and panels that
 * cannot continue the conversation (for example, the document agent panel).
 * Mirrors the chat transcript's artifact list and preview canvas so logged
 * conversations render the same generated artifacts as live chat.
 */
export function ConversationMessageList({
  messages,
  className,
  hideToolCalls,
  hideMessageActions,
  hideReasoning,
  hideCitations,
  hideArtifactList = false,
  conversationId,
  showErrorDetail = false,
  ...props
}: ConversationMessageListProps) {
  const [preview, setPreview] = React.useState<ChatPreviewPayload | null>(null)
  const [PreviewCanvas, setPreviewCanvas] = React.useState<PreviewCanvasComponent | null>(null)

  const handleOpenCodePreview = React.useCallback((payload: ChatPreviewPayload) => {
    setPreview(payload)
    if (PreviewCanvas) return
    void import('./code-preview-canvas')
      .then(({ CodePreviewCanvas }) => setPreviewCanvas(() => CodePreviewCanvas))
      .catch(() => setPreview(null))
  }, [PreviewCanvas])

  const handleOpenArtifactPreview = React.useCallback((file: FilePart) => {
    handleOpenCodePreview({
      id: `artifact:${file.path ?? file.url ?? file.filename}`,
      kind: 'artifact',
      file,
    })
  }, [handleOpenCodePreview])

  return (
    <div className={cn('relative flex min-h-0 flex-1 flex-col', className)} {...props}>
      <ScrollFade axis="y" className="min-h-0 flex-1 overflow-y-auto">
        <div className="p-6 space-y-6">
          {messages.map((message) => {
            const messageArtifacts = getMessageArtifacts(message)
            return (
              <Message
                key={message.id}
                message={message}
                hideToolCalls={hideToolCalls}
                hideMessageActions={hideMessageActions}
                hideReasoning={hideReasoning}
                hideCitations={hideCitations}
                conversationId={conversationId}
                showErrorDetail={showErrorDetail}
                onOpenCodePreview={handleOpenCodePreview}
                afterContent={messageArtifacts.length > 0 && !hideArtifactList ? (
                  <ArtifactFileList
                    key={`artifacts-${message.id}`}
                    files={messageArtifacts}
                    className="mt-3 w-full"
                    onOpenPreview={handleOpenArtifactPreview}
                  />
                ) : undefined}
              />
            )
          })}
        </div>
      </ScrollFade>
      {preview && PreviewCanvas && (
        <div className="absolute inset-0 z-20 bg-background">
          <PreviewCanvas preview={preview} onClose={() => setPreview(null)} />
        </div>
      )}
    </div>
  )
}
