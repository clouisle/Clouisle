'use client'

import * as React from 'react'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'

interface PromptEditorProps {
  value: string
  onChange: (value: string) => void
  placeholder?: string
  className?: string
  readOnly?: boolean
}

export function PromptEditor({
  value,
  onChange,
  placeholder,
  className,
  readOnly = false,
}: PromptEditorProps) {
  return (
    <Textarea
      value={value}
      onChange={(event) => onChange(event.target.value)}
      placeholder={placeholder}
      readOnly={readOnly}
      className={cn(
        'min-h-50 max-h-[50vh] resize-none overflow-y-auto border-0 bg-transparent p-0 text-sm leading-relaxed shadow-none focus-visible:ring-0',
        className
      )}
    />
  )
}
