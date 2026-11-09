'use client'

import * as React from 'react'
import { useLocale, useTranslations } from 'next-intl'
import { useTheme } from 'next-themes'
import type { BlockNoteEditor, PartialBlock } from '@blocknote/core'
import { en, zh } from '@blocknote/core/locales'
import { withCollaboration } from '@blocknote/core/yjs'
import { useCreateBlockNote } from '@blocknote/react'
import { BlockNoteView } from '@blocknote/mantine'
import type { WebsocketProvider } from 'y-websocket'
import type * as Y from 'yjs'
import '@blocknote/mantine/style.css'
import './rich-editor.css'
import { colslandShortcuts } from './editor-shortcuts'
import {
  blockAtCoords,
  insertMediaRowFromFiles,
  type TargetBlock,
} from '@/lib/collab/media-row-upload'
import {
  DOCUMENT_FRAGMENT,
  documentSchema,
} from '@/lib/collab/document-schema'
import { revokeAllMediaUrls, setMediaContext } from '@/lib/collab/media'
import {
  setMediaUploadListener,
  uploadErrorMessage,
  uploadProjectMedia,
} from '@/lib/collab/media-upload'
import { toast } from 'sonner'
import {
  Bold,
  ClipboardPaste,
  Copy,
  Download,
  Eye,
  Italic,
  SquareDashedMousePointer,
  Strikethrough,
  Trash2,
  Underline,
} from 'lucide-react'
import { selectAll } from '@tiptap/pm/commands'

import { downloadAuthenticatedAsset } from '@/components/chat/authenticated-asset'
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from '@/components/ui/context-menu'
import { requestMediaOpen } from '@/lib/collab/media-preview'

export interface RichEditorCollaboration {
  ydoc: Y.Doc
  provider: WebsocketProvider
  user: { name: string; color: string }
}

type EditorContextMenuKind = 'media' | 'text' | 'general'

interface EditorContextMenuState {
  kind: EditorContextMenuKind
  media: {
    url: string
    name: string
    mime: string
    assetId: string
  } | null
  rowItem: HTMLElement | null
}

const EMPTY_CONTEXT_MENU: EditorContextMenuState = {
  kind: 'general',
  media: null,
  rowItem: null,
}

export interface RichEditorProps {
  documentId: string
  projectId?: string
  initialContent?: Record<string, unknown>[]
  editable?: boolean
  collaboration?: RichEditorCollaboration
  onChange?: (content: Record<string, unknown>[]) => void
  onEditorReady?: (editor: BlockNoteEditor) => void
  onAssetUploaded?: () => void
}

export function RichEditor({
  documentId,
  projectId,
  initialContent,
  editable = true,
  collaboration,
  onChange,
  onEditorReady,
  onAssetUploaded,
}: RichEditorProps) {
  const locale = useLocale()
  const t = useTranslations('platform.colslandWorkspace')
  const { resolvedTheme } = useTheme()

  React.useEffect(() => {
    if (!projectId) return
    setMediaContext({ projectId, canEdit: editable })
    if (editable && onAssetUploaded) {
      setMediaUploadListener(onAssetUploaded)
    }
    return () => {
      setMediaContext(null)
      revokeAllMediaUrls()
    }
  }, [projectId, editable, onAssetUploaded])

  const uploadFailedRef = React.useRef(t('uploadFailed'))
  uploadFailedRef.current = t('uploadFailed')

  const uploadFile = React.useMemo(() => {
    if (!projectId || !editable) return undefined
    return async (file: File) => {
      try {
        const update = await uploadProjectMedia(projectId, file)
        onAssetUploaded?.()
        return update
      } catch (error) {
        toast.error(
          uploadErrorMessage(error, uploadFailedRef.current),
        )
        throw error
      }
    }
  }, [projectId, editable, onAssetUploaded])

  const editor = useCreateBlockNote(
    collaboration
      ? withCollaboration({
          schema: documentSchema,
          dictionary: locale.startsWith('zh') ? zh : en,
          extensions: [colslandShortcuts()],
          uploadFile,
          collaboration: {
            provider: collaboration.provider,
            fragment: collaboration.ydoc.getXmlFragment(DOCUMENT_FRAGMENT),
            user: collaboration.user,
          },
        })
      : {
          schema: documentSchema,
          dictionary: locale.startsWith('zh') ? zh : en,
          initialContent: initialContent?.length
            ? (initialContent as unknown as PartialBlock[])
            : undefined,
          extensions: [colslandShortcuts()],
          uploadFile,
        },
    [locale, documentId, collaboration?.ydoc, uploadFile],
  )

  React.useEffect(() => {
    onEditorReady?.(editor)
  }, [editor, onEditorReady])

  const dropRef = React.useRef<HTMLDivElement | null>(null)
  const [contextMenu, setContextMenu] =
    React.useState<EditorContextMenuState>(EMPTY_CONTEXT_MENU)
  const selectionRangeRef = React.useRef<Range | null>(null)

  const handleContextMenu = React.useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      event.preventDefault()
      const target = event.target as HTMLElement | null
      const rowItem =
        target?.closest<HTMLElement>('[data-media-row-item="true"]') ?? null
      let media: EditorContextMenuState['media'] = null
      if (rowItem) {
        media = {
          url: rowItem.dataset.mediaUrl ?? '',
          name: rowItem.dataset.mediaName ?? '',
          mime: rowItem.dataset.mediaMime ?? '',
          assetId: rowItem.dataset.mediaAssetId ?? '',
        }
      } else {
        const block = target?.closest<HTMLElement>(
          '[data-content-type="file"], [data-content-type="image"], [data-content-type="video"], [data-content-type="audio"]',
        )
        if (block) {
          const contentType = block.getAttribute('data-content-type') ?? ''
          const mime =
            contentType === 'image'
              ? 'image/*'
              : contentType === 'video'
                ? 'video/*'
                : contentType === 'audio'
                  ? 'audio/*'
                  : ''
          media = {
            url: block.getAttribute('data-url') ?? '',
            name: block.getAttribute('data-name') ?? '',
            mime,
            assetId: '',
          }
        }
      }

      const selection = window.getSelection()
      const anchorNode = selection?.anchorNode ?? null
      const hasSelection = Boolean(
        selection &&
          !selection.isCollapsed &&
          anchorNode &&
          event.currentTarget.contains(anchorNode),
      )
      selectionRangeRef.current =
        hasSelection && selection && selection.rangeCount > 0
          ? selection.getRangeAt(0).cloneRange()
          : null

      setContextMenu({
        kind: media ? 'media' : hasSelection ? 'text' : 'general',
        media,
        rowItem,
      })
    },
    [],
  )

  const restoreSelection = React.useCallback(() => {
    editor.focus()
    const range = selectionRangeRef.current
    const selection = window.getSelection()
    if (!range || !selection) return
    selection.removeAllRanges()
    selection.addRange(range)
  }, [editor])

  const copyText = React.useCallback(() => {
    const text = selectionRangeRef.current?.toString() ?? ''
    if (text) void navigator.clipboard.writeText(text).catch(() => undefined)
  }, [])

  const pasteText = React.useCallback(async () => {
    try {
      const text = await navigator.clipboard.readText()
      if (!text) return
      restoreSelection()
      editor.insertInlineContent(text)
    } catch {
      // Clipboard access can be denied; the native menu is still available
      // through keyboard shortcuts.
    }
  }, [editor, restoreSelection])

  const applyStyle = React.useCallback(
    (style: { bold?: true; italic?: true; underline?: true; strike?: true }) => {
      restoreSelection()
      editor.toggleStyles(style)
    },
    [editor, restoreSelection],
  )

  const selectAllText = React.useCallback(() => {
    editor.focus()
    selectAll(editor.prosemirrorView.state, editor.prosemirrorView.dispatch)
  }, [editor])

  React.useEffect(() => {
    const element = dropRef.current
    if (!element || !editable || !projectId) return

    const onDrop = (event: DragEvent) => {
      const files = Array.from(event.dataTransfer?.files ?? [])
      if (files.length === 0) return
      const target =
        blockAtCoords(editor, event.clientX, event.clientY) ??
        (editor.getTextCursorPosition().block as unknown as TargetBlock)
      if (files.length < 2 && target?.type !== 'mediaRow') return
      event.preventDefault()
      event.stopPropagation()
      void insertMediaRowFromFiles(editor, files, target)
    }

    const onPaste = (event: ClipboardEvent) => {
      const files = Array.from(event.clipboardData?.files ?? [])
      if (files.length < 2) return
      event.preventDefault()
      event.stopPropagation()
      void insertMediaRowFromFiles(
        editor,
        files,
        editor.getTextCursorPosition().block as unknown as TargetBlock,
      )
    }

    element.addEventListener('drop', onDrop, true)
    element.addEventListener('paste', onPaste, true)
    return () => {
      element.removeEventListener('drop', onDrop, true)
      element.removeEventListener('paste', onPaste, true)
    }
  }, [editor, editable, projectId])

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
    <ContextMenu>
      <ContextMenuTrigger render={<div />}>
        <div ref={dropRef} onContextMenuCapture={handleContextMenu}>
          <BlockNoteView
            key={`${documentId}-${locale}`}
            className="colsland-rich-editor"
            editor={editor}
            editable={editable}
            theme={resolvedTheme === 'dark' ? 'dark' : 'light'}
            onChange={() =>
              onChange?.(editor.document as Record<string, unknown>[])
            }
          />
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent className="min-w-44">
          {contextMenu.kind === 'media' && contextMenu.media && (
            <>
              <ContextMenuItem
                onClick={() => {
                  if (contextMenu.media) requestMediaOpen(contextMenu.media)
                }}
              >
                <Eye aria-hidden="true" />
                {t('viewFile')}
              </ContextMenuItem>
              <ContextMenuItem
                onClick={() => {
                  if (!contextMenu.media) return
                  void downloadAuthenticatedAsset(
                    contextMenu.media.url,
                    contextMenu.media.name,
                  )
                }}
              >
                <Download aria-hidden="true" />
                {t('download')}
              </ContextMenuItem>
              {contextMenu.rowItem && (
                <>
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    variant="destructive"
                    onClick={() => {
                      contextMenu.rowItem
                        ?.querySelector<HTMLElement>(
                          '.colsland-media-row-remove',
                        )
                        ?.click()
                    }}
                  >
                    <Trash2 aria-hidden="true" />
                    {t('removeFromRow')}
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
          {contextMenu.kind === 'text' && (
            <>
              <ContextMenuItem onClick={copyText}>
                <Copy aria-hidden="true" />
                {t('copyText')}
              </ContextMenuItem>
              <ContextMenuItem onClick={() => void pasteText()}>
                <ClipboardPaste aria-hidden="true" />
                {t('pasteText')}
              </ContextMenuItem>
              <ContextMenuSeparator />
              <ContextMenuItem onClick={() => applyStyle({ bold: true })}>
                <Bold aria-hidden="true" />
                {t('boldText')}
              </ContextMenuItem>
              <ContextMenuItem onClick={() => applyStyle({ italic: true })}>
                <Italic aria-hidden="true" />
                {t('italicText')}
              </ContextMenuItem>
              <ContextMenuItem onClick={() => applyStyle({ underline: true })}>
                <Underline aria-hidden="true" />
                {t('underlineText')}
              </ContextMenuItem>
              <ContextMenuItem onClick={() => applyStyle({ strike: true })}>
                <Strikethrough aria-hidden="true" />
                {t('strikethroughText')}
              </ContextMenuItem>
            </>
          )}
          {contextMenu.kind === 'general' && (
            <>
              <ContextMenuItem onClick={() => void pasteText()}>
                <ClipboardPaste aria-hidden="true" />
                {t('pasteText')}
              </ContextMenuItem>
              <ContextMenuItem onClick={selectAllText}>
                <SquareDashedMousePointer aria-hidden="true" />
                {t('selectAllText')}
              </ContextMenuItem>
            </>
          )}
      </ContextMenuContent>
    </ContextMenu>
  )
}
