'use client'

import * as React from 'react'
import { Send } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

export interface MemberCardContentProps {
  name: string
  avatarUrl?: string | null
  /** Fallback avatar background when no image is available. */
  color?: string
  /** "Team · role" line. */
  affiliation?: string
  statusLine?: string
  sending?: boolean
  canMessage?: boolean
  onSend?: () => void
  sendLabel: string
  sendingLabel: string
  onPointerEnter?: React.PointerEventHandler<HTMLDivElement>
  onPointerLeave?: React.PointerEventHandler<HTMLDivElement>
  className?: string
}

/** Shared card body for presence avatars, mention chips and notifications. */
export function MemberCardContent({
  name,
  avatarUrl,
  color,
  affiliation,
  statusLine,
  sending = false,
  canMessage = false,
  onSend,
  sendLabel,
  sendingLabel,
  onPointerEnter,
  onPointerLeave,
  className,
}: MemberCardContentProps) {
  return (
    <div
      className={cn('flex items-center gap-3', className)}
      onPointerEnter={onPointerEnter}
      onPointerLeave={onPointerLeave}
    >
      <span
        className="flex size-9 flex-none items-center justify-center overflow-hidden rounded-full text-sm font-semibold text-white"
        style={{ backgroundColor: color ?? 'var(--muted)' }}
        aria-hidden="true"
      >
        {avatarUrl ? (
          <img src={avatarUrl} alt="" className="size-full object-cover" />
        ) : (
          (Array.from(name)[0] ?? '?').toUpperCase()
        )}
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{name}</p>
        {affiliation ? (
          <p className="truncate text-xs text-muted-foreground">{affiliation}</p>
        ) : null}
        {statusLine ? (
          <p className="text-xs text-muted-foreground">{statusLine}</p>
        ) : null}
      </div>
      {canMessage ? (
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-8 flex-none"
          aria-label={sendLabel}
          title={sending ? sendingLabel : sendLabel}
          disabled={sending}
          onClick={onSend}
        >
          <Send
            className={sending ? 'size-4 animate-pulse' : 'size-4'}
            aria-hidden="true"
          />
        </Button>
      ) : null}
    </div>
  )
}
