'use client'

import * as React from 'react'

import {
  OPEN_CONVERSATION_EVENT,
  type OpenConversationDetail,
} from '@/lib/im/open-conversation'

/**
 * Let a document-side action (mention card) open one conversation in the
 * message center page.
 */
export function useOpenConversationRequest(
  onOpen: (conversationId: string) => void,
) {
  React.useEffect(() => {
    const onRequest = (event: Event) => {
      const detail = (event as CustomEvent<OpenConversationDetail>).detail
      if (!detail?.conversationId) return
      onOpen(detail.conversationId)
    }
    window.addEventListener(OPEN_CONVERSATION_EVENT, onRequest)
    return () => window.removeEventListener(OPEN_CONVERSATION_EVENT, onRequest)
  }, [onOpen])
}
