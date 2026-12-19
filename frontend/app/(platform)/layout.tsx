'use client'

import { usePathname } from '@/lib/navigation'
import { Outlet } from 'react-router-dom'
import { PlatformHeader } from '@/components/layout/platform-header'
import { TeamProvider } from '@/contexts/team-context'
import { PasswordExpirationBanner } from '@/components/password-expiration-banner'
import { AuthGuard } from '@/components/auth-guard'
import { FullPageLoader } from '@/components/full-page-loader'
import { OnboardingProvider } from '@/components/onboarding/onboarding-provider'
import { OnboardingTour, allTourIds } from '@/components/onboarding/onboarding-tour'
import { OAuthResultToast } from '@/components/tools/oauth-result-toast'
import { GlobalWatermark } from '@/components/watermark/global-watermark'
import { MessageCenterLauncher } from '@/components/im/message-center-launcher'

export default function PlatformLayout({
  children,
}: {
  children?: React.ReactNode
}) {
  const pathname = usePathname()
  const content = children ?? <Outlet />

  // 工作流编辑页面不显示顶部导航
  const isWorkflowEditor = pathname?.match(/^\/app\/apps\/workflow\/[^/]+$/)
  // 代理编排页使用内部滚动，避免 main 被撑高
  const isAgentConfig = pathname?.match(/^\/app\/apps\/[^/]+$/)
  // 消息中心使用内部双栏滚动，避免页面整体滚动
  const isMessagesPage = pathname === '/app/messages'

  // Render all onboarding tours
  const renderTours = () => (
    <>
      {allTourIds.map(tourId => (
        <OnboardingTour key={tourId} tourId={tourId} />
      ))}
    </>
  )

  // 消息中心独立页面：不沿用平台 header/页面外壳，只渲染双栏消息内容
  if (isMessagesPage) {
    return (
      <AuthGuard fallback={<FullPageLoader />}>
        <TeamProvider>
          <>
            <main className="h-svh w-full overflow-hidden">{content}</main>
            <GlobalWatermark />
          </>
        </TeamProvider>
      </AuthGuard>
    )
  }

  if (isWorkflowEditor) {
    return (
      <AuthGuard fallback={<FullPageLoader />}>
        <TeamProvider>
          <OnboardingProvider>
            <div className="h-screen flex flex-col overflow-hidden">
              <main className="flex-1 relative overflow-hidden">
                {content}
                <div className="absolute right-4 top-4 z-30">
                  <MessageCenterLauncher />
                </div>
              </main>
              <OAuthResultToast />
              <GlobalWatermark />
              {renderTours()}
            </div>
          </OnboardingProvider>
        </TeamProvider>
      </AuthGuard>
    )
  }

  return (
    <AuthGuard fallback={<FullPageLoader />}>
      <TeamProvider>
        <OnboardingProvider>
          <div className="h-screen flex flex-col overflow-hidden">
            <PlatformHeader />
            <PasswordExpirationBanner />
            <main className={`flex-1 relative ${isAgentConfig ? 'overflow-hidden' : 'overflow-y-auto'}`}>
              {content}
            </main>
            <OAuthResultToast />
            <GlobalWatermark />
            {renderTours()}
          </div>
        </OnboardingProvider>
      </TeamProvider>
    </AuthGuard>
  )
}
