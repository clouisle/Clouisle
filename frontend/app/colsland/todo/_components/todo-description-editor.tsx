'use client'

import { useState } from 'react'
import type { BlockNoteEditor } from '@blocknote/core'
import { en, zh } from '@blocknote/core/locales'
import { BlockNoteView } from '@blocknote/mantine'
import { useCreateBlockNote } from '@blocknote/react'
import { useLocale, useTranslations } from '@/lib/i18n'
import { useTheme } from '@/lib/theme'
import '@blocknote/mantine/style.css'

export function TodoDescriptionEditor({ initialMarkdown, editable, onChange }: {
  initialMarkdown: string
  editable: boolean
  onChange: (markdown: string) => void
}) {
  const t = useTranslations('platform.colslandTodo')
  const locale = useLocale()
  const { resolvedTheme } = useTheme()
  const dictionary = locale.startsWith('zh') ? zh : en
  const editor = useCreateBlockNote({
    dictionary: {
      ...dictionary,
      placeholders: { ...dictionary.placeholders, default: t('descriptionPlaceholder'), emptyDocument: t('descriptionPlaceholder') },
    },
    domAttributes: { editor: { 'aria-label': t('fieldDescription') } },
  })

  return <TodoDescriptionContent editor={editor} initialMarkdown={initialMarkdown} editable={editable} onChange={onChange} theme={resolvedTheme === 'dark' ? 'dark' : 'light'} />
}

function TodoDescriptionContent({ editor, initialMarkdown, editable, onChange, theme }: {
  editor: BlockNoteEditor
  initialMarkdown: string
  editable: boolean
  onChange: (markdown: string) => void
  theme: 'dark' | 'light'
}) {
  // Initialize before mounting the view, so importing Markdown is not a user edit.
  const [baseline] = useState(() => {
    if (initialMarkdown) editor.replaceBlocks(editor.document, editor.tryParseMarkdownToBlocks(initialMarkdown))
    return editor.blocksToMarkdownLossy().trim()
  })

  return (
    <BlockNoteView
      className="[&_.bn-editor]:min-h-24 [&_.bn-editor]:bg-transparent [&_.bn-editor]:px-[calc(var(--spacing)*2+1px)]! [&_.bn-editor]:text-sm"
      editor={editor}
      editable={editable}
      theme={theme}
      formattingToolbar={false}
      linkToolbar={false}
      slashMenu={false}
      sideMenu={false}
      filePanel={false}
      tableHandles={false}
      emojiPicker={false}
      onChange={() => {
        if (!editable) return
        const markdown = editor.blocksToMarkdownLossy().trim()
        onChange(markdown === baseline ? initialMarkdown : markdown)
      }}
    />
  )
}
