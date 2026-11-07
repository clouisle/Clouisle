'use client'

import * as React from 'react'
import { useLocale } from 'next-intl'
import { useTheme } from 'next-themes'
import {
  BlockNoteSchema,
  defaultBlockSpecs,
  type PartialBlock,
} from '@blocknote/core'
import { en, zh } from '@blocknote/core/locales'
import { useCreateBlockNote } from '@blocknote/react'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import './rich-editor.css'
import { colslandShortcuts } from './editor-shortcuts'

// Media blocks are disabled until authenticated media references land with the
// collaboration phase. Uploading to an ephemeral URL would silently lose data.
const EXCLUDED_MEDIA_BLOCKS: Record<string, true> = {
  audio: true,
  image: true,
  video: true,
  file: true,
}

const documentBlockSpecs = Object.fromEntries(
  Object.entries(defaultBlockSpecs).filter(
    ([blockType]) => !(blockType in EXCLUDED_MEDIA_BLOCKS),
  ),
) as typeof defaultBlockSpecs

const documentSchema = BlockNoteSchema.create({
  blockSpecs: documentBlockSpecs,
})

export interface RichEditorProps {
  documentId: string
  initialContent?: Record<string, unknown>[]
  editable?: boolean
  onChange?: (content: Record<string, unknown>[]) => void
}

export function RichEditor({
  documentId,
  initialContent,
  editable = true,
  onChange,
}: RichEditorProps) {
  const locale = useLocale()
  const { resolvedTheme } = useTheme()

  const editor = useCreateBlockNote(
    {
      schema: documentSchema,
      dictionary: locale.startsWith('zh') ? zh : en,
      initialContent: initialContent?.length
        ? (initialContent as unknown as PartialBlock[])
        : undefined,
      extensions: [colslandShortcuts()],
    },
    [locale, documentId],
  )

  React.useEffect(() => {
    const updateFocusedBlock = () => {
      const root = editor.domElement
      if (!root) return
      root
        .querySelector('[data-colsland-focused-block]')
        ?.removeAttribute('data-colsland-focused-block')
      if (!editor.isFocused()) return
      const id = editor.getTextCursorPosition().block.id
      const block = root.querySelector(
        `[data-node-type="blockContainer"][data-id="${CSS.escape(id)}"]`,
      )
      block?.setAttribute('data-colsland-focused-block', '')
    }
    const unsubscribeFocus = editor.onFocusChange(updateFocusedBlock)
    const unsubscribeSelection = editor.onSelectionChange(updateFocusedBlock)
    const unsubscribeChange = editor.onChange(updateFocusedBlock)
    updateFocusedBlock()
    return () => {
      unsubscribeFocus()
      unsubscribeSelection()
      unsubscribeChange()
      editor.domElement
        ?.querySelector('[data-colsland-focused-block]')
        ?.removeAttribute('data-colsland-focused-block')
    }
  }, [editor])

  return (
    <BlockNoteView
      key={`${documentId}-${locale}`}
      className="colsland-rich-editor"
      editor={editor}
      editable={editable}
      theme={resolvedTheme === 'dark' ? 'dark' : 'light'}
      onChange={() => onChange?.(editor.document as Record<string, unknown>[])}
    />
  )
}
