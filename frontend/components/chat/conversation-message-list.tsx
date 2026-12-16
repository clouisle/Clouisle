'use client'

import * as React from 'react'

import { cn } from '@/lib/utils'
import { ScrollFade } from '@/components/ui/scroll-fade'

import { Message } from './message'
import type { ChatMessage } from './types'

export interface ConversationMessageListProps extends React.HTMLAttributes<HTMLDivElement> {
  messages: ChatMessage[]
  hideToolCalls?: boolean
  hideMessageActions?: boolean
  hideReasoning?: boolean
  hideCitations?: boolean
  conversationId?: string | null
  showErrorDetail?: boolean
}

/**
 * Read-only conversation rendering shared by history drawers and panels that
 * cannot continue the conversation (for example, the document agent panel).
 */
export function ConversationMessageList({
  messages,
  className,
  hideToolCalls,
  hideMessageActions,
  hideReasoning,
  hideCitations,
  conversationId,
  showErrorDetail = false,
  ...props
}: ConversationMessageListProps) {
  return (
    <ScrollFade
      axis="y"
      className={cn('flex-1 overflow-y-auto', className)}
      {...props}
    >
      <div className="p-6 space-y-6">
        {messages.map((message) => (
          <Message
            key={message.id}
            message={message}
            hideToolCalls={hideToolCalls}
            hideMessageActions={hideMessageActions}
            hideReasoning={hideReasoning}
            hideCitations={hideCitations}
            conversationId={conversationId}
            showErrorDetail={showErrorDetail}
          />
        ))}
      </div>
    </ScrollFade>
  )
}
