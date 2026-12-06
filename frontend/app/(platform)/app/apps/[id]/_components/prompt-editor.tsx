'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { MessageSquare } from 'lucide-react'
import { PromptVariableEditor, type PromptVariableItem } from '@/components/prompt-variable-editor'

interface PromptEditorProps {
  value: string
  onChange: (value: string) => void
  placeholder?: string
  className?: string
  enableFileUpload?: boolean
  readOnly?: boolean
}

export function PromptEditor({
  value,
  onChange,
  placeholder,
  className,
  readOnly = false,
}: PromptEditorProps) {
  const t = useTranslations('agents.orchestration.prompt')

  const promptVariables = React.useMemo<PromptVariableItem[]>(
    () => [
      {
        ref: 'query',
        name: 'query',
        label: t('systemVars.query'),
        isSystem: true,
        icon: MessageSquare,
      },
    ],
    [t]
  )

  return (
    <PromptVariableEditor
      value={value}
      onChange={onChange}
      variables={promptVariables}
      placeholder={placeholder}
      className={className}
      editorClassName="min-h-50 max-h-[50vh] w-full resize-none border-0 bg-transparent p-0 text-sm leading-relaxed focus:outline-none focus-visible:ring-0 shadow-none overflow-y-auto"
      groupMode="system-user"
      systemGroupLabel={t('systemVariables')}
      allowCreateVariable={false}
      showUndefinedWarnings={false}
      readOnly={readOnly}
    />
  )
}