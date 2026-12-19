'use client'

import * as React from 'react'
import { useRouter, useSearchParams } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { authApi, type User } from '@/lib/api'
import { Skeleton } from '@/components/ui/skeleton'
import { MessageCenterContent } from '@/components/im/message-center-content'

export default function MessagesPage() {
  const t = useTranslations('notifications')
  const router = useRouter()
  const searchParams = useSearchParams()
  const queryConversationId = searchParams.get('conversation')
  const [user, setUser] = React.useState<User | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [initialConversationId, setInitialConversationId] = React.useState<string | null>(
    queryConversationId,
  )

  React.useEffect(() => {
    if (queryConversationId) {
      setInitialConversationId(queryConversationId)
    }
  }, [queryConversationId])

  React.useEffect(() => {
    let active = true
    authApi
      .getCurrentUser({ skipAuthRedirect: true })
      .then((data) => {
        if (active) setUser(data)
      })
      .catch(() => {
        if (active) setUser(null)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [])

  const handleInitialConversationHandled = React.useCallback(() => {
    setInitialConversationId(null)
    router.replace('/app/messages', { scroll: false })
  }, [router])

  if (loading) {
    return (
      <div className="flex h-full w-full overflow-hidden" aria-hidden="true">
        <div className="w-72 shrink-0 border-r p-3 space-y-3">
          <Skeleton className="h-9 w-full rounded-md" />
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="flex items-center gap-3 py-1">
              <Skeleton className="h-9 w-9 shrink-0 rounded-full" />
              <div className="flex-1 space-y-1.5">
                <Skeleton className="h-3.5 w-2/3" />
                <Skeleton className="h-3 w-4/5" />
              </div>
            </div>
          ))}
        </div>
        <div className="flex flex-1 flex-col min-w-0">
          <div className="h-14 border-b px-4 flex items-center gap-3">
            <Skeleton className="h-8 w-8 rounded-full" />
            <Skeleton className="h-4 w-32" />
          </div>
          <div className="flex-1 p-4 space-y-4">
            <Skeleton className="h-12 w-2/5 rounded-lg" />
            <Skeleton className="ml-auto h-12 w-1/3 rounded-lg" />
            <Skeleton className="h-16 w-1/2 rounded-lg" />
          </div>
        </div>
      </div>
    )
  }

  if (!user) {
    return (
      <div className="flex h-full w-full items-center justify-center text-sm text-muted-foreground">
        {t('title')}
      </div>
    )
  }

  return (
    <div className="h-full w-full overflow-hidden">
      <MessageCenterContent
        currentUserId={user.id}
        currentUserName={user.username}
        currentUserAvatar={user.avatar_url}
        initialConversationId={initialConversationId}
        onInitialConversationHandled={handleInitialConversationHandled}
      />
    </div>
  )
}
