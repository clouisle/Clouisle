'use client'

import * as React from 'react'
import { Streamdown } from 'streamdown'
import Link from '@/lib/link'
import { useTranslations } from '@/lib/i18n'
import type { ImMessage } from '@/lib/api/im'
import { remarkLineBreaks } from '@/lib/im/remark-line-breaks'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

const SYSTEM_NOTICE_REMARK_PLUGINS = [remarkLineBreaks]

interface SystemNotificationCardProps {
  message: ImMessage
  highlighted?: boolean
}

function splitTitleAndBody(message: ImMessage): { title: string; body: string } {
  const payload =
    message.payload && typeof message.payload === 'object'
      ? (message.payload as Record<string, unknown>)
      : null
  const rawTitle = typeof payload?.title === 'string' ? payload.title.trim() : ''
  const rawBody = typeof payload?.body === 'string' ? payload.body : ''
  if (rawTitle || rawBody) {
    return { title: rawTitle, body: rawBody || message.content || '' }
  }
  const content = message.content ?? ''
  const match = /^\*\*([^\n]+?)\*\*\s*\n+([\s\S]*)$/.exec(content)
  if (match) {
    return { title: match[1].trim(), body: match[2] }
  }
  return { title: '', body: content }
}

function safeInternalPath(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  if (!trimmed.startsWith('/') || trimmed.startsWith('//')) return null
  return trimmed
}

function categoryStyle(notifType: string, level: string) {
  if (notifType.startsWith('security.') || level === 'high') {
    return {
      key: 'systemNoticeCategorySecurity' as const,
      headerClass:
        'border-red-500/15 bg-red-500/[0.08] text-red-700 dark:border-red-500/25 dark:bg-red-500/15 dark:text-red-300',
    }
  }
  if (notifType.startsWith('password.') || notifType === 'user.password_reset') {
    return {
      key: 'systemNoticeCategoryPassword' as const,
      headerClass:
        'border-amber-500/15 bg-amber-500/[0.08] text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/15 dark:text-amber-300',
    }
  }
  if (notifType.startsWith('apikey.')) {
    return {
      key: 'systemNoticeCategoryApiKey' as const,
      headerClass:
        'border-blue-500/15 bg-blue-500/[0.08] text-blue-700 dark:border-blue-500/25 dark:bg-blue-500/15 dark:text-blue-300',
    }
  }
  if (notifType.startsWith('user.')) {
    return {
      key: 'systemNoticeCategoryAccount' as const,
      headerClass: 'border-primary/15 bg-primary/[0.07] text-primary',
    }
  }
  if (notifType.startsWith('global.') || notifType.includes('announcement')) {
    return {
      key: 'systemNoticeCategoryAnnouncement' as const,
      headerClass: 'border-primary/15 bg-primary/[0.07] text-primary',
    }
  }
  return {
    key: 'systemNoticeCategoryGeneral' as const,
    headerClass: 'border-border bg-muted/40 text-foreground',
  }
}

export function SystemNotificationCard({
  message,
  highlighted = false,
}: SystemNotificationCardProps) {
  const t = useTranslations('notifications.im')
  const payload =
    message.payload && typeof message.payload === 'object'
      ? (message.payload as Record<string, unknown>)
      : null
  const notifType = typeof payload?.type === 'string' ? payload.type : ''
  const level = typeof payload?.level === 'string' ? payload.level : 'medium'
  const linkUrl = safeInternalPath(payload?.link_url)
  const { title, body } = splitTitleAndBody(message)
  const { key, headerClass } = categoryStyle(notifType, level)

  return (
    <div
      data-testid="im-system-notification-card"
      className={cn(
        'w-full max-w-2xl overflow-hidden rounded-md border bg-card shadow-xs transition-all duration-300',
        highlighted && 'ring-2 ring-primary ring-offset-2 shadow-lg animate-pulse'
      )}
    >
      <div className={cn('flex items-center justify-between gap-3 border-b px-4 py-2', headerClass)}>
        {title ? (
          <h4 className="min-w-0 truncate text-xs font-semibold text-foreground">
            {title}
          </h4>
        ) : (
          <span />
        )}
        <span className="shrink-0 text-[11px] font-medium tracking-wide opacity-90">
          {t(key)}
        </span>
      </div>

      {body ? (
        <div className="prose prose-xs max-w-none break-words px-4 py-3 text-xs leading-relaxed text-foreground/90 dark:prose-invert [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
          <Streamdown remarkPlugins={SYSTEM_NOTICE_REMARK_PLUGINS}>
            {body}
          </Streamdown>
        </div>
      ) : null}

      {linkUrl ? (
        <div className="flex justify-start border-t px-4 py-2.5">
          <Link href={linkUrl}>
            <Button variant="outline" size="sm">
              {t('systemNoticeViewDetails')}
            </Button>
          </Link>
        </div>
      ) : null}
    </div>
  )
}
