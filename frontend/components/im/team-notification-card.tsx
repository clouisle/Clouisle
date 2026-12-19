'use client'

import * as React from 'react'
import {
  Bell,
  Check,
  ChevronsUpDown,
  FileText,
  ShieldCheck,
  Sparkles,
  UserMinus,
  UserPlus,
  Users,
  type LucideIcon,
} from 'lucide-react'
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
import { cn } from '@/lib/utils'

const TEAM_NOTICE_REMARK_PLUGINS = [remarkLineBreaks]

const EVENT_ICON_BY_TYPE: Record<string, LucideIcon> = {
  'team.member_added': UserPlus,
  'team.member_removed': UserMinus,
  'team.role_changed': ShieldCheck,
  'team.ownership_transferred': ShieldCheck,
  'team.model_granted': Sparkles,
  'team.model_revoked': Sparkles,
  'agent.published': Sparkles,
  'agent.unpublished': Sparkles,
  'workflow.run_success': Sparkles,
  'workflow.run_failed': Sparkles,
  'kb.doc_indexed': FileText,
  'kb.doc_failed': FileText,
}

function eventIcon(notificationType: unknown): LucideIcon {
  if (typeof notificationType !== 'string') return Bell
  if (EVENT_ICON_BY_TYPE[notificationType]) {
    return EVENT_ICON_BY_TYPE[notificationType]
  }
  if (notificationType.startsWith('team.')) return Users
  return Bell
}

interface TeamNotificationCardProps {
  message: ImMessage
  context: TeamNoticeContext
}

export function TeamNotificationCard({
  message,
  context,
}: TeamNotificationCardProps) {
  const t = useTranslations('notifications.im')
  const teamContext = useOptionalTeam()
  const { title, body } = teamNoticeText(message, context.teamName)
  const payload = message.payload ?? {}
  const Icon = eventIcon(payload.type)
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

  const teamPill = (
    <>
      <Users className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="max-w-52 truncate">{context.teamName}</span>
      {isCurrentTeam ? (
        <Check className="size-3.5 shrink-0" aria-hidden="true" />
      ) : canSwitch ? (
        <ChevronsUpDown className="size-3.5 shrink-0 opacity-60" aria-hidden="true" />
      ) : null}
    </>
  )
  const pillClassName =
    'inline-flex max-w-full items-center gap-1.5 rounded-md border px-2 py-1 text-xs font-medium'

  return (
    <div
      data-testid="im-team-notification"
      className="w-full max-w-2xl overflow-hidden rounded-xl border bg-card shadow-xs"
    >
      <div className="flex items-start gap-3 p-4">
        <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <Icon className="size-4.5" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            {canSwitch ? (
              <button
                type="button"
                data-testid="team-notice-switch"
                className={cn(
                  pillClassName,
                  'cursor-pointer border-primary/20 bg-primary/[0.06] text-primary transition-colors hover:bg-primary/10'
                )}
                title={t('teamNoticeSwitchTeam', { team: context.teamName })}
                aria-label={t('teamNoticeSwitchTeam', { team: context.teamName })}
                onClick={handleSwitchTeam}
              >
                {teamPill}
              </button>
            ) : (
              <span
                className={cn(
                  pillClassName,
                  'border-border bg-muted/60 text-muted-foreground'
                )}
                title={
                  team
                    ? t('teamNoticeCurrentTeam')
                    : t('teamNoticeTeamUnavailable')
                }
              >
                {teamPill}
              </span>
            )}
            <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
              {t('teamNoticeLabel')}
            </span>
          </div>
          {title ? (
            <h4 className="text-sm font-semibold leading-snug text-foreground">
              {title}
            </h4>
          ) : null}
          {body ? (
            <div className="prose prose-xs max-w-none text-xs leading-relaxed text-foreground/90 dark:prose-invert [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
              <Streamdown remarkPlugins={TEAM_NOTICE_REMARK_PLUGINS}>
                {body}
              </Streamdown>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  )
}
