'use client'

import { useState } from 'react'
import { enUS, zhCN } from 'date-fns/locale'
import { CalendarIcon } from 'lucide-react'
import { useLocale, useTranslations } from '@/lib/i18n'
import { Button } from '@/components/ui/button'
import { Calendar } from '@/components/ui/calendar'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { cn, formatDate } from '@/lib/utils'
import { dueDateOnly, localDateString } from '../_lib/todo-utils'

export function TodoDueDatePicker({ id, value, onChange, disabled, className }: {
  id: string
  value: string
  onChange: (value: string) => void
  disabled?: boolean
  className?: string
}) {
  const t = useTranslations('platform.colslandTodo')
  const locale = useLocale()
  const [open, setOpen] = useState(false)
  const selected = dueDateOnly(value) ?? undefined

  const select = (date: Date | undefined) => {
    onChange(date ? localDateString(date) : '')
    setOpen(false)
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger render={
        <Button id={id} type="button" variant="outline" disabled={disabled}
          className={cn('w-full min-w-0 justify-start gap-2 px-2.5 font-normal', className)} />
      }>
        <CalendarIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span className={cn('truncate', selected ? 'text-foreground' : 'text-muted-foreground')}>
          {selected ? formatDate(selected, locale) : t('due.none')}
        </span>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-auto max-w-[calc(100vw-2rem)] p-0" aria-label={t('fieldDueDate')}>
        <Calendar mode="single" selected={selected} defaultMonth={selected}
          onSelect={select} locale={locale.startsWith('zh') ? zhCN : enUS} />
        {selected && (
          <div className="flex justify-end border-t p-2">
            <Button type="button" size="sm" variant="ghost" onClick={() => select(undefined)}>
              {t('due.none')}
            </Button>
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}
