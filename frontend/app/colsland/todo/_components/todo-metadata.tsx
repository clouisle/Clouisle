import { useTranslations } from 'next-intl'
import { Avatar, AvatarImage } from '@/components/ui/avatar'
import type { Todo } from '@/lib/api/colsland-todos'

export function TodoProjectLogo({ icon }: { icon?: string | null }) {
  if (!icon || !/^(https?:\/\/|\/)/i.test(icon)) return null
  return (
    <Avatar className="size-4 shrink-0 rounded-sm">
      <AvatarImage src={icon} alt="" className="object-cover" />
    </Avatar>
  )
}

export function SubtaskProgress({ todo }: { todo: Todo }) {
  const t = useTranslations('platform.colslandTodo')
  const { subtask_completed: completed, subtask_total: total } = todo
  if (total <= 0) return null
  const percent = completed / total * 100

  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs text-muted-foreground">
      <svg viewBox="0 0 16 16" className="size-4" fill="none" strokeWidth="2" role="progressbar"
        aria-valuenow={Math.round(percent)} aria-label={t('subtaskProgress', { completed, total })}>
        <circle cx="8" cy="8" r="6" className="stroke-muted-foreground/25" />
        {completed > 0 && (
          <circle cx="8" cy="8" r="6" pathLength="100" strokeDasharray={`${percent} 100`}
            transform="rotate(-90 8 8)" className="stroke-emerald-500" />
        )}
      </svg>
      <span aria-hidden="true">{completed}/{total}</span>
    </span>
  )
}
