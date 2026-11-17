'use client'

import * as React from 'react'
import { useTranslations } from 'next-intl'
import { Send } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from '@/components/ui/hover-card'
import { imApi, type ProjectMember } from '@/lib/api'
import type { CollabUser } from '@/lib/collab/presence'
import { requestOpenConversation } from '@/lib/im/open-conversation'

interface PresenceBarProps {
  users: CollabUser[]
  /** Project roster; supplies the real avatar for each presence entry. */
  members?: ProjectMember[]
  /** Team that owns the project; enables the card's message action. */
  projectTeamId?: string
  /** The message action is pointless for your own avatar. */
  currentUserId?: string
}

export function PresenceBar({
  users,
  members = [],
  projectTeamId,
  currentUserId,
}: PresenceBarProps) {
  const t = useTranslations('platform.colslandWorkspace')
  const [sendingTo, setSendingTo] = React.useState<string | null>(null)
  const avatarByUserId = React.useMemo(
    () =>
      new Map(
        members.map(member => [member.user_id, member.avatar_url ?? ''] as const),
      ),
    [members],
  )
  if (users.length === 0) return null
  const visible = users.slice(0, 5)
  const overflow = users.length - visible.length

  const startConversation = async (user: CollabUser) => {
    if (!projectTeamId || sendingTo) return
    setSendingTo(user.id)
    try {
      const conversation = await imApi.createDirectConversation(
        projectTeamId,
        user.id,
      )
      requestOpenConversation({
        conversationId: conversation.id,
        teamId: projectTeamId,
      })
    } catch {
      toast.error(t('mentionCardSendFailed'))
    } finally {
      setSendingTo(null)
    }
  }

  return (
    <span
      className="flex items-center -space-x-1.5"
      aria-label={users.map(user => user.name).join(', ')}
    >
      {visible.map(user => (
        <HoverCard key={user.id}>
          <HoverCardTrigger
            delay={140}
            closeDelay={120}
            render={
              <span
                title={user.name}
                className="inline-flex size-6 items-center justify-center overflow-hidden rounded-full border-2 border-background text-[10px] font-medium text-white"
                style={{ backgroundColor: user.color }}
              />
            }
          >
            {avatarByUserId.get(user.id) ? (
              <img
                src={avatarByUserId.get(user.id)}
                alt=""
                className="size-full object-cover"
              />
            ) : (
              user.name.slice(0, 1).toUpperCase()
            )}
          </HoverCardTrigger>
          <HoverCardContent className="w-60 p-3" side="bottom" align="end">
            <div className="flex items-center gap-3">
              <span
                className="flex size-9 flex-none items-center justify-center overflow-hidden rounded-full text-sm font-semibold text-white"
                style={{ backgroundColor: user.color }}
                aria-hidden="true"
              >
                {avatarByUserId.get(user.id) ? (
                  <img
                    src={avatarByUserId.get(user.id)}
                    alt=""
                    className="size-full object-cover"
                  />
                ) : (
                  user.name.slice(0, 1).toUpperCase()
                )}
              </span>
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{user.name}</p>
                <p className="text-xs text-muted-foreground">
                  {t('presenceCardEditing')}
                </p>
              </div>
              {user.id !== currentUserId && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-8 flex-none"
                  aria-label={t('mentionCardSendMessage')}
                  title={
                    sendingTo === user.id
                      ? t('mentionCardSending')
                      : t('mentionCardSendMessage')
                  }
                  disabled={!projectTeamId || sendingTo !== null}
                  onClick={() => void startConversation(user)}
                >
                  <Send
                    className={
                      sendingTo === user.id ? 'size-4 animate-pulse' : 'size-4'
                    }
                    aria-hidden="true"
                  />
                </Button>
              )}
            </div>
          </HoverCardContent>
        </HoverCard>
      ))}
      {overflow > 0 && (
        <span className="inline-flex size-6 items-center justify-center rounded-full border-2 border-background bg-muted text-[10px] text-muted-foreground">
          +{overflow}
        </span>
      )}
    </span>
  )
}
