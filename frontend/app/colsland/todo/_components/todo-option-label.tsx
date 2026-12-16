import { Circle, CircleAlert, CircleCheck, CircleDashed, CircleMinus, CirclePause, Minus } from 'lucide-react'
import type { TodoPriority, TodoStatus } from '@/lib/api/colsland-todos'
import { cn } from '@/lib/utils'

function ProgressIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
      <path d="M12 6a6 6 0 0 1 0 12Z" fill="currentColor" />
    </svg>
  )
}

const statuses = {
  backlog: [CircleDashed, 'text-muted-foreground'],
  todo: [Circle, 'text-muted-foreground'],
  in_progress: [ProgressIcon, 'text-blue-600 dark:text-blue-400'],
  blocked: [CirclePause, 'text-orange-600 dark:text-orange-400'],
  done: [CircleCheck, 'text-emerald-600 dark:text-emerald-400'],
  cancelled: [CircleMinus, 'text-zinc-600 dark:text-zinc-400'],
} as const satisfies Record<TodoStatus, readonly [React.ElementType<{ className?: string; 'aria-hidden'?: boolean }>, string]>

const priorities: Record<TodoPriority, string> = {
  none: 'bg-muted text-muted-foreground',
  low: 'bg-sky-500/10 text-sky-700 dark:text-sky-400',
  normal: 'bg-amber-500/10 text-amber-700 dark:text-amber-400',
  high: 'bg-orange-500/10 text-orange-700 dark:text-orange-400',
  urgent: 'bg-red-500/10 text-red-700 dark:text-red-400',
}

function isStatus(value: TodoStatus | TodoPriority): value is TodoStatus {
  return Object.hasOwn(statuses, value)
}

export function TodoStatusDot({ status, className }: { status: TodoStatus; className?: string }) {
  return (
    <span className={cn('rounded-full bg-current', statuses[status][1], className)} aria-hidden="true" />
  )
}

export function TodoStatusIcon({ status, className }: { status: TodoStatus; className?: string }) {
  const [Icon, tone] = statuses[status]
  return <Icon className={cn('size-4 shrink-0', tone, className)} aria-hidden="true" />
}

export function TodoOptionLabel({ value, children }: {
  value: TodoStatus | TodoPriority
  children: string
}) {
  if (isStatus(value)) {
    return (
      <span className="inline-flex min-w-0 items-center gap-2">
        <TodoStatusIcon status={value} />
        {children}
      </span>
    )
  }

  const level = value === 'low' ? 1 : value === 'normal' ? 2 : 3
  return (
    <span className={cn('inline-flex min-w-0 items-center gap-1.5 rounded px-2 py-0.5 text-xs font-medium', priorities[value])}>
      {value === 'none' ? (
        <Minus className="size-3.5 shrink-0" aria-hidden="true" />
      ) : value === 'urgent' ? (
        <CircleAlert className="size-3.5 shrink-0" aria-hidden="true" />
      ) : (
        <svg viewBox="0 0 16 16" fill="currentColor" className="size-3.5 shrink-0" aria-hidden="true">
          {[6, 9, 12].map((height, index) => (
            <rect key={height} x={2 + index * 4.25} y={14 - height} width={3.5} height={height} rx={1} opacity={index < level ? 1 : 0.35} />
          ))}
        </svg>
      )}
      {children}
    </span>
  )
}
