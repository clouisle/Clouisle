'use client'

import * as React from 'react'
import { Maximize2, X } from 'lucide-react'
import { useTranslations } from '@/lib/i18n'
import { useRouter } from '@/lib/navigation'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { MessageCenterContent } from './message-center-content'

export interface MessageCenterDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  currentUserId: string
  currentUserName?: string
  currentUserAvatar?: string | null
  onUnreadUpdated?: () => void
  initialConversationId?: string | null
  onInitialConversationHandled?: () => void
}

/**
 * Modal message center shared by the platform header and floating launcher.
 * Includes an action button to expand into the fullscreen `/app/messages` page.
 */
export function MessageCenterDialog({
  open,
  onOpenChange,
  currentUserId,
  currentUserName,
  currentUserAvatar,
  onUnreadUpdated,
  initialConversationId = null,
  onInitialConversationHandled,
}: MessageCenterDialogProps) {
  const t = useTranslations('notifications')
  const tCommon = useTranslations('common')
  const router = useRouter()
  const [activeConversationId, setActiveConversationId] = React.useState<string | null>(
    initialConversationId,
  )

  React.useEffect(() => {
    if (initialConversationId) {
      setActiveConversationId(initialConversationId)
    }
  }, [initialConversationId])

  const handleOpenFullscreen = React.useCallback(() => {
    const convId = activeConversationId ?? initialConversationId
    const target = convId
      ? `/app/messages?conversation=${encodeURIComponent(convId)}`
      : '/app/messages'
    onOpenChange(false)
    router.push(target)
  }, [activeConversationId, initialConversationId, onOpenChange, router])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        open={open}
        showCloseButton={false}
        data-testid="message-center-dialog"
        className="flex h-[min(85svh,760px)] w-[min(95vw,1080px)] max-w-none flex-col gap-0 overflow-hidden p-0 sm:max-w-[1080px]"
      >
        <DialogHeader className="flex shrink-0 flex-row items-center justify-between space-y-0 border-b px-4 py-2.5">
          <DialogTitle className="text-base font-medium">{t('title')}</DialogTitle>
          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-8 w-8 cursor-pointer"
              aria-label={t('openFullscreen')}
              title={t('openFullscreen')}
              data-testid="message-center-fullscreen-button"
              onClick={handleOpenFullscreen}
            >
              <Maximize2 className="h-4 w-4" />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="h-8 w-8 cursor-pointer"
              aria-label={tCommon('close')}
              title={tCommon('close')}
              data-testid="message-center-close-button"
              onClick={() => onOpenChange(false)}
            >
              <X className="h-4 w-4" />
            </Button>
          </div>
        </DialogHeader>
        <div className="flex min-h-0 flex-1 overflow-hidden">
          {open && (
            <MessageCenterContent
              currentUserId={currentUserId}
              currentUserName={currentUserName}
              currentUserAvatar={currentUserAvatar}
              onUnreadUpdated={onUnreadUpdated}
              initialConversationId={initialConversationId}
              onInitialConversationHandled={onInitialConversationHandled}
              onSelectedConversationChange={setActiveConversationId}
              onRequestClose={() => onOpenChange(false)}
            />
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
