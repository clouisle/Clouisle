'use client'

import * as React from 'react'

import { ThinkingLoader } from '@/components/ai-elements/thinking-loader'
import { cn } from '@/lib/utils'

export interface FullPageLoaderProps {
  className?: string
  loaderClassName?: string
  children?: React.ReactNode
}

/**
 * Full-screen / full-area circuit-board loader using `ThinkingLoader`.
 * Use for route lazy-loading fallbacks and unknown-layout initial checks
 * (auth callbacks, chat/run initialization, embeds).
 */
export function FullPageLoader({
  className,
  loaderClassName,
  children,
}: FullPageLoaderProps) {
  return (
    <div
      className={cn(
        'flex h-screen flex-col items-center justify-center gap-3 bg-background',
        className
      )}
    >
      <ThinkingLoader className={cn('size-8 text-muted-foreground', loaderClassName)} />
      {children}
    </div>
  )
}
