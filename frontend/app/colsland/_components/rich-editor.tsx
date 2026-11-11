'use client'

import * as React from 'react'
import { useLocale, useTranslations } from 'next-intl'
import { useTheme } from 'next-themes'
import type { BlockNoteEditor, PartialBlock } from '@blocknote/core'
import type { VersionStorage, VersioningController } from '@blocknote/core/extensions'
import { en, zh } from '@blocknote/core/locales'
import { withCollaboration, YjsVersioningExtension } from '@blocknote/core/yjs'
import { YAttributionMarksExtension } from '@blocknote/core/y'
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
  History,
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
import { colorForUser } from '@/lib/collab/presence'
import { createHistoryVersionStorage } from '@/lib/collab/version-storage'
import { formatAuthorLabels } from '@/lib/collab/history-attribution'
import {
  createHistoryDiffBridge,
  HistoryDiffExtension,
} from '@/lib/collab/history-diff-extension'
import { VersionHistoryPanel } from './version-history-panel'
import {
  contextBlockId,
  mediaTargetFromBlock,
  selectionPositions,
} from './editor-context-menu'
import { colslandApi } from '@/lib/api'

const HISTORY_ATTRIBUTION_MARK_SELECTOR =
  'ins[data-user-ids], del[data-user-ids], [data-type="attributes"][data-user-ids]'

/**
 * The element that actually renders the floating author chip, or null when a
 * mark has no chip rules (block-level `attributes` marks use a plain
 * `.bn-suggestion-node`).
 */
function historyAttributionLabelTarget(mark: HTMLElement): HTMLElement | null {
  const target = mark.querySelector<HTMLElement>('.bn-suggestion-mark, .bn-suggestion-node')
  if (!target) return null
  if (mark.dataset.type === 'attributes' && !target.classList.contains('bn-suggestion-mark')) {
    return null
  }
  return target
}

/** Structural block key: marks in different blocks never merge, even when adjacent. */
function historyAttributionBlock(mark: HTMLElement): Element | null {
  return (
    mark.querySelector('[data-node-type="blockContainer"]')
    ?? mark.closest('[data-node-type="blockContainer"]')
    ?? mark.closest('[data-node-type="blockGroup"]')
  )
}

function historyAttributionAuthorIds(mark: HTMLElement): string[] {
  let parsed: unknown
  try {
    parsed = JSON.parse(mark.dataset.userIds ?? '[]')
  } catch {
    return []
  }
  if (!Array.isArray(parsed)) return []
  return parsed.filter(
    (value): value is string => typeof value === 'string' && value.length > 0,
  )
}

/**
 * Colour one mark like the editor's live presence colour for its author.
 * Multiple authors share the first author's colour; unknown ranges keep the
 * neutral preview colour. The variable is scoped to the mark so the underline,
 * strike-through and floating chip all follow it.
 */
function tintAttributionMark(target: HTMLElement, authorIds: string[]): void {
  if (authorIds.length === 0) {
    target.style.removeProperty('--colsland-diff-color')
    return
  }
  target.style.setProperty('--colsland-diff-color', colorForUser(authorIds[0]))
}

type AttributionChangeKind = 'insert' | 'delete' | 'attributes'

interface AttributionRunEntry {
  mark: HTMLElement
  target: HTMLElement
  kind: AttributionChangeKind
}

interface AttributionRun {
  authorKey: string
  block: Element | null
  anchor: HTMLElement
  end: HTMLElement
  entries: AttributionRunEntry[]
}

/** Zero-width/whitespace nodes between two marks are visually no gap. */
const INVISIBLE_RUN_GAP = /[\s\u200b\u200c\u200d\ufeff]/g

function attributionRunTouches(run: AttributionRun, mark: HTMLElement): boolean {
  if (run.anchor.contains(mark) || run.end.contains(mark)) return true
  try {
    const gap = mark.ownerDocument.createRange()
    gap.setStartAfter(run.end)
    gap.setEndBefore(mark)
    return gap.toString().replace(INVISIBLE_RUN_GAP, '').length === 0
  } catch {
    // DOM order disagreed with the query order; treat as a new run.
    return false
  }
}

/**
 * One label per visually continuous change cluster.
 *
 * The Yjs diff renderer splits one person's edit into several marks: one per
 * content struct / node attribute, and a replacement (delete + insert at the
 * same position) alternates `del` and `ins` marks character by character. Each
 * mark would otherwise draw its own floating chip over the same sentence, so
 * a continuously rewritten paragraph showed one chip per character.
 *
 * A cluster is collapsed only when every mark has the same author set and the
 * same block and there is no visible text between them. A different author, an
 * untouched run, or a block boundary starts a new label, so concurrent editors
 * and non-contiguous edits keep their own labels. Insert and delete keeps its
 * own underline/strikethrough styling; just the redundant chips are removed.
 * When a cluster contains both kinds the remaining chip reports both actions
 * (`data-colsland-diff-kind="both"`) instead of pretending it was an insert.
 *
 * Only the preview DOM is annotated; the Yjs document and the diff data are
 * untouched.
 */
const EMPTY_DELETED_ATTRIBUTE = 'data-colsland-empty-deleted'

/**
 * A block deletion tombstone with no text and no embedded content renders as a
 * bare tinted bar, which reads as a rendering glitch rather than a deletion.
 * Hide those blocks entirely; deletions with content keep their mask.
 */
export function hideEmptyDeletedBlocks(root: ParentNode): void {
  for (const wrapper of root.querySelectorAll<HTMLElement>(
    'del[data-inline="false"]',
  )) {
    const hasContent = Boolean(
      wrapper.querySelector(
        'img, video, audio, table, .colsland-media-view, [data-content-type="divider"], [data-content-type="table"]',
      ),
    )
    const empty = !hasContent && !(wrapper.textContent ?? '').trim()
    if (empty) wrapper.setAttribute(EMPTY_DELETED_ATTRIBUTE, '')
    else wrapper.removeAttribute(EMPTY_DELETED_ATTRIBUTE)
  }
}

export function mergeHistoryAttributionRuns(root: ParentNode): void {
  let run: AttributionRun | null = null

  const finalize = (cluster: AttributionRun | null) => {
    if (!cluster || cluster.entries.length === 0) return
    const hasInsert = cluster.entries.some(entry => entry.kind === 'insert')
    const hasDelete = cluster.entries.some(entry => entry.kind === 'delete')
    // Prefer a text mark over a block-level attributes wrapper so the chip
    // sits next to the changed text, not at the start of the block.
    const label =
      cluster.entries.find(entry => entry.kind === 'insert' && entry.target.classList.contains('bn-suggestion-mark'))
      ?? cluster.entries.find(entry => entry.kind === 'delete' && entry.target.classList.contains('bn-suggestion-mark'))
      ?? cluster.entries.find(entry => entry.kind === 'insert')
      ?? cluster.entries.find(entry => entry.kind === 'delete')
      ?? cluster.entries[0]
    for (const entry of cluster.entries) {
      if (entry === label) continue
      entry.mark.dataset.colslandDiffMerged = 'true'
    }
    if (hasInsert && hasDelete) {
      label.target.dataset.colslandDiffKind = 'both'
    } else {
      delete label.target.dataset.colslandDiffKind
    }
  }

  for (const mark of root.querySelectorAll<HTMLElement>(HISTORY_ATTRIBUTION_MARK_SELECTOR)) {
    mark.removeAttribute('data-colsland-diff-merged')
    const target = historyAttributionLabelTarget(mark)
    // Keep the current run open across wrappers that draw no chip: the nested
    // mark right after them must still be compared with the run's label.
    if (!target) continue
    delete target.dataset.colslandDiffKind
    const contentBlocks = target.querySelectorAll<HTMLElement>('[data-content-type]')
    const textOnly = target.classList.contains('bn-suggestion-mark')
      || (contentBlocks.length > 0 && [...contentBlocks].every(block =>
        block.dataset.contentType === 'paragraph' || block.dataset.contentType === 'heading',
      ))
    const blockGroup = target.querySelectorAll('[data-node-type="blockContainer"]').length > 1
    if (blockGroup || (textOnly && !(target.textContent ?? '').replace(INVISIBLE_RUN_GAP, ''))) {
      mark.dataset.colslandDiffMerged = 'true'
      finalize(run)
      run = null
      continue
    }

    const kind: AttributionChangeKind =
      mark.tagName === 'DEL'
        ? 'delete'
        : mark.tagName === 'INS'
          ? 'insert'
          : 'attributes'
    const authorIds = historyAttributionAuthorIds(mark)
    tintAttributionMark(target, authorIds)
    const authorKey = authorIds.slice().sort().join('\u0000')
    const block = historyAttributionBlock(mark)

    if (run && run.authorKey === authorKey && run.block === block && attributionRunTouches(run, mark)) {
      run.entries.push({ mark, target, kind })
      run.end = mark
      continue
    }

    finalize(run)
    run = { authorKey, block, anchor: mark, end: mark, entries: [{ mark, target, kind }] }
  }
  finalize(run)
}

export interface RichEditorCollaboration {
  ydoc: Y.Doc
  provider: WebsocketProvider
  user: { name: string; color: string }
  /**
   * Ends the live edit session. Naming or restoring a version is a boundary,
   * so later keystrokes start a new operation group in document history.
   */
  onVersionBoundary?: () => void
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
  /** Block under the pointer; the delete entry removes exactly this block. */
  blockId: string | null
  /** Right-clicked selection maps to document positions, so it can be deleted. */
  canDeleteText: boolean
}

const EMPTY_CONTEXT_MENU: EditorContextMenuState = {
  kind: 'general',
  media: null,
  rowItem: null,
  blockId: null,
  canDeleteText: false,
}

export interface RichEditorProps {
  documentId: string
  title?: string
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
  title,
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

  const editorRef = React.useRef<BlockNoteEditor | null>(null)
  const collabYdoc = collaboration?.ydoc ?? null

  const resolveUsers = React.useCallback(
    async (userIds: string[]) => {
      if (!projectId) {
        return userIds.map(id => ({ id, username: id, avatarUrl: '' }))
      }
      try {
        const members = await colslandApi.listMembers(projectId)
        const byId = new Map(members.map(member => [member.user_id, member]))
        return userIds.map(id => {
          const member = byId.get(id)
          return {
            id,
            username: member?.username ?? id,
            avatarUrl: member?.avatar_url ?? '',
            color: colorForUser(id),
          }
        })
      } catch {
        return userIds.map(id => ({ id, username: id, avatarUrl: '', color: colorForUser(id) }))
      }
    },
    [projectId],
  )

  const historyDiffBridge = React.useMemo(() => createHistoryDiffBridge(), [])

  // Session scope of the comparison currently prepared by the version
  // storage. It survives `takePrepared`, so the preview can tell the reader
  // whose net changes are highlighted.
  const historySession = React.useSyncExternalStore(
    historyDiffBridge.subscribe,
    historyDiffBridge.getSession,
    historyDiffBridge.getSession,
  )
  const historySessionAuthor =
    historySession?.authorId
      ? historyDiffBridge.resolveAuthor(historySession.authorId) ?? historySession.authorId
      : null

  React.useEffect(() => {
    // A prepared diff belongs to one document/session; never let a later
    // document consume an older replay.
    historyDiffBridge.setPrepared(null)
  }, [historyDiffBridge, collabYdoc, documentId])

  const historyStorage = React.useMemo(
    () =>
      collabYdoc && projectId
        ? createHistoryVersionStorage({
            projectId,
            documentId,
            bridge: historyDiffBridge,
            canWrite: editable,
            getEditor: () => editorRef.current,
            onVersionBoundary: collaboration?.onVersionBoundary,
          })
        : null,
    [
      collabYdoc,
      projectId,
      documentId,
      editable,
      historyDiffBridge,
      collaboration?.onVersionBoundary,
    ],
  )

  const extensions = React.useMemo(
    () =>
      collabYdoc && historyStorage
        ? [
            colslandShortcuts(),
            YjsVersioningExtension({
              // The v13 adapter's public type fixes Attributions to `never`
              // even though the version controller forwards getAttributions at
              // runtime; the concrete storage still exposes it.
              storage: historyStorage as unknown as VersionStorage<Uint8Array>,
              resolveUsers,
            }),
            YAttributionMarksExtension(),
            HistoryDiffExtension({ bridge: historyDiffBridge }),
          ]
        : [colslandShortcuts()],
    [collabYdoc, historyStorage, resolveUsers, historyDiffBridge],
  )

  const editor = useCreateBlockNote(
    collaboration
      ? withCollaboration({
          schema: documentSchema,
          dictionary: locale.startsWith('zh') ? zh : en,
          extensions,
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
          extensions,
          uploadFile,
        },
    [locale, documentId, collaboration?.ydoc, uploadFile, extensions],
  )

  React.useEffect(() => {
    editorRef.current = editor
    return () => {
      editorRef.current = null
    }
  }, [editor])

  React.useEffect(() => {
    onEditorReady?.(editor)
  }, [editor, onEditorReady])

  const [historyOpen, setHistoryOpen] = React.useState(false)
  // History previews are read-only forks; deleting there would be discarded.
  const canEditDocument = editable && !historyOpen

  const versioning = editor.getExtension('versioning') as
    | VersioningController
    | undefined

  React.useEffect(() => {
    // Opening history forks the document; edits there would be discarded by
    // merge({ keepChanges: false }), so the preview must be read-only. Set the
    // editor state instead of toggling BlockNoteView's `editable` prop, which
    // would remount and dispose the versioning extension.
    editor.isEditable = editable && !historyOpen
  }, [editor, editable, historyOpen])
  // Ranges without a proven author stay unknown; attributions store user ids
  // (so resolveUsers/colors stay consistent) and the bridge maps them to names.
  const historyAuthorLabel = t('historyUnknownAuthor')
  const historyListFormat = React.useMemo(
    () => new Intl.ListFormat(locale, { type: 'conjunction' }),
    [locale],
  )
  // CSS `content` needs <string> tokens: JSON.stringify produces exactly a
  // CSS string (including the quotes). Do not strip them or `content` becomes
  // invalid in the browser.
  const historyStyle = historyOpen
    ? ({
        '--colsland-diff-author': JSON.stringify(historyAuthorLabel),
        '--colsland-diff-insert-label': JSON.stringify(t('historyAdded')),
        '--colsland-diff-delete-label': JSON.stringify(t('historyDeleted')),
      } as React.CSSProperties)
    : undefined

  React.useEffect(() => {
    if (!historyOpen) return
    const root = editor.domElement
    if (!root) return
    const decorate = () => {
      hideEmptyDeletedBlocks(root)
      mergeHistoryAttributionRuns(root)
      const marks = root.querySelectorAll<HTMLElement>(
        HISTORY_ATTRIBUTION_MARK_SELECTOR,
      )
      for (const mark of marks) {
        let authors: unknown = null
        try {
          authors = JSON.parse(mark.dataset.userIds ?? '[]')
        } catch {
          authors = null
        }
        const userIds = Array.isArray(authors)
          ? authors.filter((value): value is string => typeof value === 'string' && value.length > 0)
          : []
        const target = historyAttributionLabelTarget(mark) ?? mark
        target.dataset.colslandDiffAuthor =
          formatAuthorLabels(
            userIds,
            userId => historyDiffBridge.resolveAuthor(userId),
            historyListFormat,
          ) ?? historyAuthorLabel
      }
    }
    decorate()
    const observer = new MutationObserver(decorate)
    observer.observe(root, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['data-user-ids'],
    })
    return () => observer.disconnect()
  }, [editor, historyOpen, historyAuthorLabel, historyDiffBridge, historyListFormat])

  const openHistory = React.useCallback(() => {
    try {
      const opened = versioning?.open()
      setHistoryOpen(Boolean(opened))
    } catch {
      setHistoryOpen(false)
    }
  }, [versioning])

  const closeHistory = React.useCallback(() => {
    try {
      versioning?.close()
    } finally {
      setHistoryOpen(false)
    }
  }, [versioning])

  const dropRef = React.useRef<HTMLDivElement | null>(null)
  const [contextMenu, setContextMenu] =
    React.useState<EditorContextMenuState>(EMPTY_CONTEXT_MENU)
  const selectionRangeRef = React.useRef<Range | null>(null)
  const selectionPositionsRef = React.useRef<{ from: number; to: number } | null>(null)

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
        media = mediaTargetFromBlock(block ?? null)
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
      selectionPositionsRef.current = null
      if (selectionRangeRef.current) {
        selectionPositionsRef.current = selectionPositions(
          editor.prosemirrorView,
          selectionRangeRef.current,
        )
      }

      setContextMenu({
        kind: media ? 'media' : hasSelection ? 'text' : 'general',
        media,
        rowItem,
        blockId: contextBlockId(target),
        canDeleteText: selectionPositionsRef.current !== null,
      })
    },
    [editor],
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

  const deleteTextSelection = React.useCallback(() => {
    const positions = selectionPositionsRef.current
    selectionRangeRef.current = null
    selectionPositionsRef.current = null
    if (!positions) return
    const view = editor.prosemirrorView
    const size = view.state.doc.content.size
    const from = Math.min(Math.max(positions.from, 0), size)
    const to = Math.min(Math.max(positions.to, 0), size)
    if (to <= from) return
    view.dispatch(view.state.tr.delete(from, to))
    editor.focus()
  }, [editor])

  const deleteContextBlock = React.useCallback(
    (blockId: string | null) => {
      if (!blockId) return
      // The DOM id can be stale if another client removed the block first.
      const block = editor.getBlock(blockId)
      if (!block) return
      // BlockNote keeps the document valid when the last block is removed.
      editor.removeBlocks([block])
      editor.focus()
    },
    [editor],
  )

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
        <div
          ref={dropRef}
          onContextMenuCapture={handleContextMenu}
          className={
            historyOpen
              ? 'colsland-history-preview fixed inset-0 z-[60] overflow-y-auto bg-background pb-10 pt-20 pr-0 sm:pr-80'
              : 'relative'
          }
          style={historyStyle}
        >
          <div className={historyOpen ? 'mx-auto w-full max-w-4xl px-5 pt-4 sm:px-12' : ''}>
            {historyOpen && title && (
              <h1 className="mb-8 text-3xl font-semibold tracking-tight">{title}</h1>
            )}
            {historyOpen && historySessionAuthor && (
              <p
                className="colsland-history-session-note"
                data-testid="history-session-note"
              >
                {t('historySessionNetChanges', { name: historySessionAuthor })}
                {historySession?.status === 'open' && (
                  <> {t('historySessionOpen')}</>
                )}
              </p>
            )}
            {collaboration && !historyOpen && (
              <div className="absolute right-2 top-2 z-20 flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={openHistory}
                  aria-label={t('history')}
                  title={t('history')}
                  className="inline-flex items-center gap-1.5 rounded-md border border-border/70 bg-background/90 px-2.5 py-1.5 text-xs text-muted-foreground shadow-sm backdrop-blur transition-colors hover:text-foreground"
                >
                  <History className="size-3.5" aria-hidden="true" />
                  {t('history')}
                </button>
              </div>
            )}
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
        </div>
      </ContextMenuTrigger>
      {historyOpen && versioning && (
        <VersionHistoryPanel
          controller={versioning}
          canRestore={editable}
          onClose={closeHistory}
        />
      )}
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
              {canEditDocument && contextMenu.blockId && (
                <>
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    variant="destructive"
                    onClick={() => deleteContextBlock(contextMenu.blockId)}
                  >
                    <Trash2 aria-hidden="true" />
                    {t('deleteBlock')}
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
              {canEditDocument && contextMenu.canDeleteText && (
                <>
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    variant="destructive"
                    onClick={deleteTextSelection}
                  >
                    <Trash2 aria-hidden="true" />
                    {t('deleteText')}
                  </ContextMenuItem>
                </>
              )}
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
              {canEditDocument && contextMenu.blockId && (
                <>
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    variant="destructive"
                    onClick={() => deleteContextBlock(contextMenu.blockId)}
                  >
                    <Trash2 aria-hidden="true" />
                    {t('deleteBlock')}
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
      </ContextMenuContent>
    </ContextMenu>
  )
}
