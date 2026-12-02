'use client'

import { SiteSettingsProvider } from '@/contexts/site-settings-context'
import { GlobalWatermark } from '@/components/watermark/global-watermark'
import { Outlet } from 'react-router-dom'

export default function ChatLayout({
  children,
}: {
  children?: React.ReactNode
}) {
  return (
    <SiteSettingsProvider skipFaviconUpdate>
      <div className="fixed inset-0 bg-background">
        {children ?? <Outlet />}
      </div>
      <GlobalWatermark />
    </SiteSettingsProvider>
  )
}
