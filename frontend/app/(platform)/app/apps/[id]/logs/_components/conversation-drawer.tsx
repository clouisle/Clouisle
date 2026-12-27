'use client'

import * as React from 'react'
import { Loader2 } from 'lucide-react'
import {
  Sheet,
  SheetContent,
} from '@/components/ui/sheet'
import type { ChatMessage, MessagePart } from '@/components/chat'
import { ConversationMessageList } from '@/components/chat/conversation-message-list'
import { ConversationDrawerHeader } from '@/components/chat/conversation-drawer-header'
import { convertBackendMessages, type BackendMessage } from '@/lib/utils/message-converter'
import type { ConversationWithMessages } from '@/lib/api'
import { getAuthenticatedApiAssetUrl } from '@/components/chat/authenticated-asset'
import { API_BASE_URL } from '@/lib/constants'

interface ConversationDrawerProps {
  conversation: ConversationWithMessages | null
  isLoading: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
}

function rewriteUploadAssetUrl(url: string, conversationId: string): string {
  const normalized = getAuthenticatedApiAssetUrl(url)
  if (!normalized?.startsWith(`${API_BASE_URL}/upload/files/`)) return url
  const [path, query] = normalized.split('?', 2)
  const params = new URLSearchParams(query)
  params.set('log_conversation_id', conversationId)
  return `${path}?${params}`
}

/** Rewrite every upload-file URL nested in tool output (artifacts, media results). */
function rewriteNestedAssetUrls<T>(value: T, conversationId: string): T {
  if (Array.isArray(value)) {
    let changed = false
    const next = value.map((item) => {
      const rewritten = rewriteNestedAssetUrls(item, conversationId)
      if (rewritten !== item) changed = true
      return rewritten
    })
    return changed ? next as T : value
  }
  if (!value || typeof value !== 'object') return value

  let changed = false
  const next: Record<string, unknown> = {}
  for (const [key, entry] of Object.entries(value)) {
    const rewritten = typeof entry === 'string' && (key === 'url' || key === 'file_url')
      ? rewriteUploadAssetUrl(entry, conversationId)
      : rewriteNestedAssetUrls(entry, conversationId)
    if (rewritten !== entry) changed = true
    next[key] = rewritten
  }
  return changed ? next as T : value
}

function rewritePartAssetUrls(part: MessagePart, conversationId: string): MessagePart {
  if (part.type === 'image' || part.type === 'file') {
    if (!part.url) return part
    const url = rewriteUploadAssetUrl(part.url, conversationId)
    return url === part.url ? part : { ...part, url }
  }
  if (part.type === 'tool-result' || part.type === 'media-result') {
    const output = rewriteNestedAssetUrls(part.output, conversationId)
    return output === part.output ? part : { ...part, output }
  }
  return part
}

export function ConversationDrawer({
  conversation,
  isLoading,
  open,
  onOpenChange,
}: ConversationDrawerProps) {
  const totalTokens =
    conversation?.messages.reduce((sum, msg) => {
      if (msg.token_usage) {
        return sum + (msg.token_usage.prompt || 0) + (msg.token_usage.completion || 0)
      }
      return sum
    }, 0) ?? 0

  const chatMessages = React.useMemo<ChatMessage[]>(() => {
    if (!conversation) return []
    return convertBackendMessages(conversation.messages as BackendMessage[]).map((message) => ({
      ...message,
      parts: message.parts.map((part) => rewritePartAssetUrls(part, conversation.id)),
    }))
  }, [conversation])

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-[60%]! max-w-none! p-0 flex flex-col" showCloseButton={false}>
        {isLoading ? (
          <div className="flex-1 flex items-center justify-center">
            <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
          </div>
        ) : conversation ? (
          <>
            <ConversationDrawerHeader
              title={conversation.title}
              createdAt={conversation.created_at}
              totalTokens={totalTokens}
              variables={conversation.variables}
              agentName={conversation.agent_name}
              agentIcon={conversation.agent_icon}
              conversationId={conversation.id}
            />

            <ConversationMessageList
              messages={chatMessages}
              conversationId={conversation.id}
              showErrorDetail
            />
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  )
}
