'use client'

import * as React from 'react'
import { Loader2 } from 'lucide-react'
import { useRouter, useSearchParams } from '@/lib/navigation'
import { useTranslations } from '@/lib/i18n'
import { authApi, type User } from '@/lib/api'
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
      <div className="flex h-full w-full items-center justify-center text-muted-foreground">
        <Loader2 className="size-5 animate-spin" />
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
