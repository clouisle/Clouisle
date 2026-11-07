'use client'

import * as React from 'react'
import { ChevronDown, Grip } from 'lucide-react'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'

export interface FloatingCardProps {
  title: string
  icon: React.ReactNode
  children: React.ReactNode
  open: boolean
  onOpenChange: (open: boolean) => void
  resizeLabel?: string
  onResizeStart?: (event: React.PointerEvent<HTMLButtonElement>) => void
  onResizeMove?: (event: React.PointerEvent<HTMLButtonElement>) => void
  onResizeEnd?: (event: React.PointerEvent<HTMLButtonElement>) => void
  onResizeKey?: (event: React.KeyboardEvent<HTMLButtonElement>) => void
}

export function FloatingCard({
  title,
  icon,
  children,
  open,
  onOpenChange,
  resizeLabel,
  onResizeStart,
  onResizeMove,
  onResizeEnd,
  onResizeKey,
}: FloatingCardProps) {
  const resizable =
    resizeLabel && onResizeStart && onResizeMove && onResizeEnd && onResizeKey

  return (
    <Collapsible
      open={open}
      onOpenChange={onOpenChange}
      className="relative flex min-h-0 w-full flex-col overflow-hidden rounded-2xl border bg-card text-card-foreground shadow-lg shadow-black/5"
      style={{ height: open ? '100%' : undefined }}
    >
      <CollapsibleTrigger className="flex w-full items-center gap-2 rounded-2xl p-4 text-left text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring">
        {icon}
        <span className="min-w-0 flex-1 truncate">{title}</span>
        <ChevronDown
          className={`size-4 shrink-0 text-muted-foreground transition-transform ${open ? '' : '-rotate-90'}`}
          aria-hidden="true"
        />
      </CollapsibleTrigger>
      <CollapsibleContent className="min-h-0 flex-1 overflow-y-auto px-4 pb-4 text-xs leading-relaxed text-muted-foreground">
        {children}
      </CollapsibleContent>
      {open && resizable && (
        <button
          type="button"
          aria-label={resizeLabel}
          className="absolute bottom-1 right-1 flex size-6 touch-none cursor-nwse-resize items-center justify-center rounded text-muted-foreground hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring"
          onPointerDown={onResizeStart}
          onPointerMove={onResizeMove}
          onPointerUp={onResizeEnd}
          onPointerCancel={onResizeEnd}
          onLostPointerCapture={onResizeEnd}
          onKeyDown={onResizeKey}
        >
          <Grip className="size-4" aria-hidden="true" />
        </button>
      )}
    </Collapsible>
  )
}
