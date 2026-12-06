'use client'

import { Loader2 } from 'lucide-react'

export function RouteLoadingFallback() {
  return (
    <div className="flex h-screen items-center justify-center bg-background">
      <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
    </div>
  )
}
