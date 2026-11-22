'use client'

import * as React from 'react'
import { Loader2 } from 'lucide-react'
import {
  Sheet,
  SheetContent,
} from '@/components/ui/sheet'
import type { ChatMessage } from '@/components/chat'
import { ConversationMessageList } from '@/components/chat/conversation-message-list'
import { ConversationDrawerHeader } from '@/components/chat/conversation-drawer-header'
import { convertBackendMessages, type BackendMessage } from '@/lib/utils/message-converter'
import type { ConversationWithMessages } from '@/lib/api'

interface ConversationDrawerProps {
  conversation: ConversationWithMessages | null
  isLoading: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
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
    return convertBackendMessages(conversation.messages as BackendMessage[])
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

            <ConversationMessageList messages={chatMessages} />
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  )
}
