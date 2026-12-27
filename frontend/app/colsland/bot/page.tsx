'use client'

import { AuthGuard } from '@/components/auth-guard'
import { FullPageLoader } from '@/components/full-page-loader'
import { GlobalWatermark } from '@/components/watermark/global-watermark'
import { BotChatWorkspace } from './_components/bot-chat-workspace'

export default function ColslandBotPage() {
  return (
    <AuthGuard fallback={<FullPageLoader />}>
      <BotChatWorkspace />
      <GlobalWatermark />
    </AuthGuard>
  )
}
