'use client'

import { ThinkingLoader } from '@/components/ai-elements/thinking-loader'

export function RouteLoadingFallback() {
  return (
    <div className="flex h-screen items-center justify-center bg-background">
      <ThinkingLoader className="size-8 text-muted-foreground" />
    </div>
  )
}
