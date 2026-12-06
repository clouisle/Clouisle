'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { toast } from 'sonner'

import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from '@/components/ui/hover-card'
import { imApi } from '@/lib/api'
import { colorForUser } from '@/lib/collab/presence'
import { requestOpenConversation } from '@/lib/im/open-conversation'
import { useTeamRoles } from '@/hooks/use-team-roles'
import { MemberCardContent } from './member-card-content'

interface MentionMemberChipProps {
  userId: string
  name: string
  avatarUrl?: string | null
  teamId?: string
  teamName?: string
  currentUserId?: string
}

/** Inline `@name` chip with the same hover card as document mentions. */
export function MentionMemberChip({
  userId,
  name,
  avatarUrl,
  teamId,
  teamName,
  currentUserId,
}: MentionMemberChipProps) {
  const t = useTranslations('platform.colslandWorkspace')
  const tTeams = useTranslations('teams')
  const teamRoles = useTeamRoles(teamId)
  const [sending, setSending] = React.useState(false)
  const teamRole = teamRoles.get(userId)
  const affiliation = [
    teamName,
    teamRole ? tTeams(`roles.${teamRole}`) : '',
  ]
    .filter(Boolean)
    .join(' · ')
  const canMessage = Boolean(teamId && userId && userId !== currentUserId)

  const startConversation = async () => {
    if (!teamId || !userId || sending) return
    setSending(true)
    try {
      const conversation = await imApi.createDirectConversation(teamId, userId, { silent: true })
      requestOpenConversation({
        conversationId: conversation.id,
        teamId,
      })
    } catch {
      toast.error(t('mentionCardSendFailed'))
    } finally {
      setSending(false)
    }
  }

  return (
    <HoverCard>
      <HoverCardTrigger
        delay={140}
        closeDelay={120}
        render={
          <span className="inline-flex cursor-pointer items-center gap-1 rounded-md border bg-muted px-1.5 py-0.5 text-xs font-medium" />
        }
      >
        {avatarUrl ? (
          <img src={avatarUrl} alt="" className="size-4 rounded-full object-cover" />
        ) : (
          <span
            className="flex size-4 items-center justify-center rounded-full text-[9px] font-bold text-white"
            style={{ backgroundColor: colorForUser(userId) }}
            aria-hidden="true"
          >
            {(Array.from(name)[0] ?? '?').toUpperCase()}
          </span>
        )}
        @{name}
      </HoverCardTrigger>
      <HoverCardContent className="w-60 p-3" side="bottom" align="start">
        <MemberCardContent
          name={name}
          avatarUrl={avatarUrl}
          color={colorForUser(userId)}
          affiliation={affiliation}
          sending={sending}
          canMessage={canMessage}
          onSend={() => void startConversation()}
          sendLabel={t('mentionCardSendMessage')}
          sendingLabel={t('mentionCardSending')}
        />
      </HoverCardContent>
    </HoverCard>
  )
}
