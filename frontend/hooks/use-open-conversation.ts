'use client'

import * as React from 'react'

import { useTeam } from '@/contexts/team-context'
import {
  OPEN_CONVERSATION_EVENT,
  type OpenConversationDetail,
} from '@/lib/im/open-conversation'

/**
 * Let a document-side action (mention card) open one conversation in whichever
 * message center this layout renders. Switching teams first keeps the dialog's
 * conversation list and the requested conversation in the same team.
 */
export function useOpenConversationRequest(onOpen: () => void) {
  const { currentTeam, teams = [], setCurrentTeam } = useTeam()
  const [pendingConversationId, setPendingConversationId] = React.useState<
    string | null
  >(null)

  React.useEffect(() => {
    const onRequest = (event: Event) => {
      const detail = (event as CustomEvent<OpenConversationDetail>).detail
      if (!detail?.conversationId || !detail.teamId) return
      const team = teams.find(candidate => candidate.id === detail.teamId)
      if (team && currentTeam?.id !== team.id) setCurrentTeam(team)
      setPendingConversationId(detail.conversationId)
      onOpen()
    }
    window.addEventListener(OPEN_CONVERSATION_EVENT, onRequest)
    return () => window.removeEventListener(OPEN_CONVERSATION_EVENT, onRequest)
  }, [teams, currentTeam?.id, setCurrentTeam, onOpen])

  const clearPendingConversation = React.useCallback(
    () => setPendingConversationId(null),
    [],
  )

  return { pendingConversationId, clearPendingConversation }
}
