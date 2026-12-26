'use client'

import * as React from 'react'
import { Check, Users } from 'lucide-react'
import { Streamdown } from 'streamdown'
import { toast } from 'sonner'
import { useOptionalTeam } from '@/contexts/team-context'
import { useTranslations } from '@/lib/i18n'
import type { ImMessage } from '@/lib/api/im'
import {
  teamNoticeText,
  type TeamNoticeContext,
} from '@/lib/im/message-presentation'
import { remarkLineBreaks } from '@/lib/im/remark-line-breaks'
import { Button } from '@/components/ui/button'
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from '@/components/ui/hover-card'
import { MentionMemberChip } from '@/components/im/mention-member-chip'
import { cn } from '@/lib/utils'

const TEAM_NOTICE_REMARK_PLUGINS = [remarkLineBreaks]

interface TeamNotificationCardProps {
  message: ImMessage
  context: TeamNoticeContext
  currentUserId?: string
}

function recordValue(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  return value as Record<string, unknown>
}

function stringField(record: Record<string, unknown> | null, key: string): string {
  const value = record?.[key]
  return typeof value === 'string' ? value.trim() : ''
}

function extractMentionUser(data: Record<string, unknown> | null) {
  if (!data) return null
  const candidates = [
    {
      id: stringField(data, 'target_user_id'),
      name: stringField(data, 'target_username'),
      avatar: stringField(data, 'target_avatar_url'),
    },
    {
      id: stringField(data, 'added_user_id'),
      name: stringField(data, 'added_username'),
      avatar: stringField(data, 'added_avatar_url'),
    },
    {
      id: stringField(data, 'removed_user_id'),
      name: stringField(data, 'removed_username'),
      avatar: stringField(data, 'removed_avatar_url'),
    },
    {
      id: stringField(data, 'actor_id'),
      name: stringField(data, 'actor_username'),
      avatar: stringField(data, 'actor_avatar_url'),
    },
    {
      id: stringField(data, 'user_id'),
      name: stringField(data, 'username'),
      avatar: stringField(data, 'avatar_url'),
    },
  ]
  return candidates.find((c) => c.id && c.name) ?? null
}

function localizeRoles(
  body: string,
  t: (key: string) => string,
): string {
  return body
    .replace(/\*\*owner\*\*/g, `**${t('roleOwner')}**`)
    .replace(/\*\*admin\*\*/g, `**${t('roleAdmin')}**`)
    .replace(/\*\*member\*\*/g, `**${t('roleMember')}**`)
    .replace(/`owner`/g, `\`${t('roleOwner')}\``)
    .replace(/`admin`/g, `\`${t('roleAdmin')}\``)
    .replace(/`member`/g, `\`${t('roleMember')}\``)
}

function headerTone(notifType: string): string {
  if (
    notifType.endsWith('.failed') ||
    notifType === 'team.member_removed' ||
    notifType === 'team.model_revoked' ||
    notifType === 'agent.unpublished'
  ) {
    return 'border-amber-500/15 bg-amber-500/[0.08] text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/15 dark:text-amber-300'
  }
  if (
    notifType === 'workflow.run_success' ||
    notifType === 'kb.doc_indexed' ||
    notifType === 'agent.published'
  ) {
    return 'border-emerald-500/15 bg-emerald-500/[0.08] text-emerald-700 dark:border-emerald-500/25 dark:bg-emerald-500/15 dark:text-emerald-300'
  }
  return 'border-primary/15 bg-primary/[0.07] text-primary'
}

export function TeamNotificationCard({
  message,
  context,
  currentUserId,
}: TeamNotificationCardProps) {
  const t = useTranslations('notifications.im')
  const teamContext = useOptionalTeam()
  const { title, body } = teamNoticeText(message, context.teamName)
  const payload = recordValue(message.payload)
  const data = recordValue(payload?.data)
  const notifType = stringField(payload, 'type')
  const mentionUser = extractMentionUser(data)
  const displayBody = body ? localizeRoles(body, t) : ''

  const team = teamContext?.teams.find((item) => item.id === context.teamId)
  const isCurrentTeam = Boolean(
    team && teamContext?.currentTeam?.id === team.id
  )
  const canSwitch = Boolean(team && !isCurrentTeam)

  const handleSwitchTeam = (event: React.MouseEvent) => {
    event.stopPropagation()
    if (!team || !teamContext || !canSwitch) return
    teamContext.setCurrentTeam(team)
    toast.success(t('teamNoticeSwitched', { team: team.name }))
  }

  return (
    <div
      data-testid="im-team-notification"
      className="w-fit min-w-72 max-w-2xl overflow-hidden rounded-md border bg-card shadow-xs"
    >
      {/* Feishu-style compact header band: title only */}
      <div className={cn('border-b px-4 py-2', headerTone(notifType))}>
        {title ? (
          <h4 className="truncate text-xs font-semibold text-foreground">
            {title}
          </h4>
        ) : (
          <span className="text-xs font-semibold opacity-90">
            {t('teamNoticeLabel')}
          </span>
        )}
      </div>

      <div className="space-y-2 px-4 py-3">
        {mentionUser ? (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <MentionMemberChip
              userId={mentionUser.id}
              name={mentionUser.name}
              avatarUrl={mentionUser.avatar || null}
              teamId={context.teamId || undefined}
              teamName={context.teamName}
              currentUserId={currentUserId}
            />
          </div>
        ) : null}
        {displayBody ? (
          <div className="prose prose-xs max-w-none break-words text-xs leading-relaxed text-foreground/90 dark:prose-invert [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
            <Streamdown remarkPlugins={TEAM_NOTICE_REMARK_PLUGINS}>
              {displayBody}
            </Streamdown>
          </div>
        ) : null}
      </div>

      {/* Subtle footer attribution with hoverable team card */}
      <div className="flex items-center gap-1 border-t px-4 py-2 text-[11px] text-muted-foreground">
        <span>{t('teamNoticeFrom')}</span>
        <HoverCard>
          <HoverCardTrigger
            delay={140}
            closeDelay={120}
            render={
              <span
                data-testid="team-notice-team-trigger"
                className={cn(
                  'inline-flex max-w-52 items-center gap-1 rounded-md border bg-muted px-1.5 py-0.5 text-[11px] font-medium transition-colors',
                  canSwitch
                    ? 'cursor-pointer text-foreground hover:bg-accent'
                    : 'cursor-default text-foreground/80'
                )}
              >
                <Users className="size-3 shrink-0 text-muted-foreground" aria-hidden="true" />
                <span className="truncate">{context.teamName}</span>
              </span>
            }
          />
          <HoverCardContent
            align="start"
            className="w-60 space-y-3 p-3 text-left text-foreground"
          >
            <div className="flex items-start gap-2.5">
              <div className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Users className="size-4" aria-hidden="true" />
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-semibold">
                  {context.teamName}
                </p>
                <p className="text-xs text-muted-foreground">
                  {isCurrentTeam
                    ? t('teamNoticeCurrentTeam')
                    : team
                      ? t('teamNoticeSwitchTeam', { team: context.teamName })
                      : t('teamNoticeTeamUnavailable')}
                </p>
              </div>
            </div>
            {canSwitch ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="w-full"
                data-testid="team-notice-switch"
                title={t('teamNoticeSwitchTeam', { team: context.teamName })}
                onClick={handleSwitchTeam}
              >
                {t('systemNoticeSwitchAction')}
              </Button>
            ) : isCurrentTeam ? (
              <div className="flex items-center gap-1.5 text-xs text-emerald-600 dark:text-emerald-400">
                <Check className="size-3.5" aria-hidden="true" />
                {t('teamNoticeCurrentTeam')}
              </div>
            ) : null}
          </HoverCardContent>
        </HoverCard>
      </div>
    </div>
  )
}
