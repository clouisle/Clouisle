'use client'

import * as React from 'react'
import { Bell } from 'lucide-react'
import { useTranslations } from '@/lib/i18n'
import { authApi, imApi, type User } from '@/lib/api'
import { useOpenConversationRequest } from '@/hooks/use-open-conversation'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { MessageCenterDialog } from './message-center-dialog'

/**
 * Message-center entry for layouts without `PlatformHeader`
 * (the workflow editor and Colsland). Keeps the same unread + SSE behavior as
 * the header and opens the shared modal message center (with a fullscreen action).
 */
export function MessageCenterLauncher({
  variant = 'floating',
}: {
  variant?: 'floating' | 'ghost'
} = {}) {
  const t = useTranslations('notifications')
  const [user, setUser] = React.useState<User | null>(null)
  const [unread, setUnread] = React.useState(0)
  const [open, setOpen] = React.useState(false)
  const [pendingConversationId, setPendingConversationId] = React.useState<string | null>(null)
  const openMessageCenter = React.useCallback((conversationId?: string) => {
    if (conversationId) {
      setPendingConversationId(conversationId)
    }
    setOpen(true)
  }, [])
  useOpenConversationRequest(openMessageCenter)

  React.useEffect(() => {
    authApi
      .getCurrentUser({ skipAuthRedirect: true })
      .then(setUser)
      .catch(() => {})
  }, [])

  const lastLegacySyncRef = React.useRef(0)
  const fetchUnread = React.useCallback(async () => {
    const now = Date.now()
    if (user?.id && now - lastLegacySyncRef.current > 60_000) {
      lastLegacySyncRef.current = now
      try {
        await imApi.listConversations()
      } catch {
        lastLegacySyncRef.current = 0
      }
    }
    try {
      const data = await imApi.getUnreadCount({ silent: true, skipAuthRedirect: true })
      setUnread(data.total)
    } catch {
      // 忽略读取失败
    }
  }, [user?.id])

  React.useEffect(() => {
    if (!user?.id) return
    void fetchUnread()
    const unsubscribe = imApi.subscribeEvents({
      onReconnect: () => void fetchUnread(),
      onNewMessage: () => void fetchUnread(),
      onConversationRead: () => void fetchUnread(),
    })
    return () => unsubscribe()
  }, [user?.id, fetchUnread])

  if (!user?.id) return null

  return (
    <>
      <Tooltip>
        <TooltipTrigger
          render={
            <Button
              variant={variant === 'ghost' ? 'ghost' : 'outline'}
              size="icon"
              className={
                variant === 'ghost'
                  ? 'relative'
                  : 'relative rounded-full bg-background/90 shadow-sm'
              }
              aria-label={t('title')}
              onClick={() => openMessageCenter()}
            >
              <Bell className="size-4" />
              {unread > 0 && (
                <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] text-white">
                  {unread > 99 ? '99+' : unread}
                </span>
              )}
            </Button>
          }
        />
        <TooltipContent>{t('title')}</TooltipContent>
      </Tooltip>

      <MessageCenterDialog
        open={open}
        onOpenChange={setOpen}
        currentUserId={user.id}
        currentUserName={user.username}
        currentUserAvatar={user.avatar_url}
        onUnreadUpdated={() => void fetchUnread()}
        initialConversationId={pendingConversationId}
        onInitialConversationHandled={() => setPendingConversationId(null)}
      />
    </>
  )
}
