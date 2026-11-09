'use client'

import type { CollabUser } from '@/lib/collab/presence'

export function PresenceBar({ users }: { users: CollabUser[] }) {
  if (users.length === 0) return null
  const visible = users.slice(0, 5)
  const overflow = users.length - visible.length

  return (
    <span className="flex items-center -space-x-1.5" aria-label={users.map(user => user.name).join(', ')}>
      {visible.map(user => (
        <span
          key={user.id}
          title={user.name}
          className="inline-flex size-6 items-center justify-center rounded-full border-2 border-background text-[10px] font-medium text-white"
          style={{ backgroundColor: user.color }}
        >
          {user.name.slice(0, 1).toUpperCase()}
        </span>
      ))}
      {overflow > 0 && (
        <span className="inline-flex size-6 items-center justify-center rounded-full border-2 border-background bg-muted text-[10px] text-muted-foreground">
          +{overflow}
        </span>
      )}
    </span>
  )
}
