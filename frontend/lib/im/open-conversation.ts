'use client'

/**
 * Ask the global message center to open one conversation.
 *
 * The document editor and the header are siblings in the app shell, so a
 * document-side action (a mention profile card) cannot open the dialog by
 * lifting state. This event keeps the handoff explicit and one-way.
 */
export const OPEN_CONVERSATION_EVENT = 'clouisle:open-im-conversation'

export interface OpenConversationDetail {
  conversationId: string
  teamId: string
}

export function requestOpenConversation(detail: OpenConversationDetail): void {
  window.dispatchEvent(
    new CustomEvent<OpenConversationDetail>(OPEN_CONVERSATION_EVENT, {
      detail,
    }),
  )
}
