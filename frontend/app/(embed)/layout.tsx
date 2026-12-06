'use client'

import { ThemeProvider } from '@/lib/theme'
import { useSearchParams } from '@/lib/navigation'
import { Suspense } from 'react'
import { Outlet } from 'react-router-dom'

function EmbedThemeWrapper({ children }: { children: React.ReactNode }) {
  const searchParams = useSearchParams()
  const theme = searchParams.get('theme') || 'auto'
  const forcedTheme = theme === 'light' || theme === 'dark' ? theme : undefined

  return (
    <ThemeProvider
      attribute="class"
      defaultTheme={forcedTheme || 'system'}
      forcedTheme={forcedTheme}
      enableSystem={!forcedTheme}
      disableTransitionOnChange
    >
      {children}
    </ThemeProvider>
  )
}

export default function EmbedLayout({
  children,
}: {
  children?: React.ReactNode
}) {
  return (
    <Suspense fallback={null}>
      <EmbedThemeWrapper>
        <div className="fixed inset-0 bg-background">
          {children ?? <Outlet />}
        </div>
      </EmbedThemeWrapper>
    </Suspense>
  )
}
