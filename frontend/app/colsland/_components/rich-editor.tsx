'use client'

import * as React from 'react'
import { createPortal } from 'react-dom'
import { useLocale, useTranslations } from '@/lib/i18n'
import { useTheme } from '@/lib/theme'
import type { Block, BlockNoteEditor, PartialBlock } from '@blocknote/core'
import { createExtension } from '@blocknote/core'
import type { VersionStorage, VersioningController } from '@blocknote/core/extensions'
import { en, zh } from '@blocknote/core/locales'
import { withCollaboration, YjsVersioningExtension } from '@blocknote/core/yjs'
import { YAttributionMarksExtension } from '@blocknote/core/y'
import {
  AddBlockButton,
  DragHandleMenu,
  SideMenu,
  SideMenuController,
  SuggestionMenuController,
  getDefaultReactSlashMenuItems,
  useBlockNoteEditor,
  useComponentsContext,
  useCreateBlockNote,
  useDictionary,
  useExtension,
  useExtensionState,
  usePortalElement,
  type DefaultReactSuggestionItem,
  type SideMenuProps,
  type SuggestionMenuProps,
} from '@blocknote/react'
import {
  SideMenuExtension,
  SuggestionMenu,
  type SuggestionMenuOptions,
} from '@blocknote/core/extensions'
import {
  blockHasType,
  filterSuggestionItems,
  insertOrUpdateBlockForSlashMenu,
} from '@blocknote/core'
import { BlockNoteView } from '@blocknote/mantine'
import type { WebsocketProvider } from 'y-websocket'
import * as Y from 'yjs'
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
import {
  beginMentionPreview,
  canOpenMentionAfter,
  setMentionLabels,
  setMentionState,
  type DeliverMention,
  type MentionDeliveryResult,
  type MentionPreview,
} from '@/lib/collab/mention'
import { randomUuid } from '@/lib/collab/local-transaction'
import {
  AGENT_MENTION_LABEL_MAX_LENGTH,
  AGENT_MENTION_TYPE,
  agentMentionModeToggleRequest,
  agentMentionRunRequest,
  getAgentMentionLabels,
  setAgentMentionLabels,
  type AgentMentionRunRequest,
} from '@/lib/collab/agent-mention'
import {
  ensureAgentTaskLoaded,
  isActiveAgentTask,
  setAgentTaskContext,
  setAgentTaskLabels,
} from '@/lib/collab/agent-task'
import {
  formatMathMarkdown,
  insertMathMarkdown,
  insertPastedMath,
  mathMarkdownExtension,
  mathTargetFromElement,
  requestMathEdit,
  setMathLabels,
  MATH_BLOCK_TYPE,
  MATH_INLINE_TYPE,
  type MathTarget,
} from '@/lib/collab/math'
import { markdownTextFromRange, rangeContainsMath } from '@/lib/collab/math-copy'
import { revokeAllMediaUrls, setMediaContext } from '@/lib/collab/media'
import {
  setMediaUploadListener,
  uploadErrorMessage,
  uploadProjectMedia,
} from '@/lib/collab/media-upload'
import { toast } from 'sonner'
import {
  AlignCenter,
  Bold,
  ChevronDown,
  ClipboardPaste,
  Copy,
  Download,
  ExternalLink,
  Eye,
  Globe,
  GripVertical,
  Italic,
  Palette,
  Pencil,
  SquareDashedMousePointer,
  Strikethrough,
  Trash2,
  Underline,
} from 'lucide-react'
import { selectAll } from '@tiptap/pm/commands'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'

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
import { setMediaReadOnly } from '@/lib/collab/media-view'
import { insertPastedEmbed, insertPastedUrl } from '@/lib/collab/embed-view'
import {
  installCustomColorPicker,
  installInlineColorStyles,
  registerInlineColor,
} from '@/lib/collab/custom-inline-colors'
import { VersionHistoryPanel } from './version-history-panel'
import {
  contextBlockId,
  embedSourceFromBlock,
  mediaTargetFromBlock,
  selectionPositions,
} from './editor-context-menu'
import { colslandApi, imApi } from '@/lib/api'
import { ApiError } from '@/lib/api/client'
import { requestOpenConversation } from '@/lib/im/open-conversation'
import { MemberCardContent } from '@/components/im/member-card-content'
import { useTeamRoles } from '@/hooks/use-team-roles'
import type {
  ProjectAgent,
  ProjectDocumentMentionCandidate,
  ProjectMember,
  ProjectRole,
} from '@/lib/api/colsland'

/** Member names rarely change while a document is open. */
const MEMBERS_CACHE_MS = 60_000
/** One debounced @ query; stale responses are discarded by request id. */
const MENTION_SEARCH_DEBOUNCE_MS = 150
/** BlockNote block ids are short alphanumeric tokens. */
const RESULT_BLOCK_ID_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'

/**
 * Reserve a result-block id before creating the task. The id is stored with
 * the task so a later document open can restore a block that a crash or a
 * concurrent anchor deletion prevented from being inserted.
 */
function newAgentResultBlockId(existing: Set<string>): string {
  const bytes = new Uint8Array(8)
  for (;;) {
    if (globalThis.crypto?.getRandomValues) {
      globalThis.crypto.getRandomValues(bytes)
    } else {
      for (let index = 0; index < bytes.length; index += 1) {
        bytes[index] = Math.floor(Math.random() * 256)
      }
    }
    let id = ''
    for (const byte of bytes) {
      id += RESULT_BLOCK_ID_ALPHABET[byte % RESULT_BLOCK_ID_ALPHABET.length]
    }
    if (!existing.has(id)) return id
  }
}

interface MentionSuggestionItem extends Omit<DefaultReactSuggestionItem, 'onItemClick'> {
  /**
   * Members are delivered as mention intents; agents are only referenced and
   * run later by an explicit user action.
   */
  kind: 'member' | 'agent'
  /** Stable member user id or agent id. */
  id: string
  agentId?: string
  username: string
  avatar_url?: string | null
}

function mentionCandidateIcon(
  candidate: ProjectDocumentMentionCandidate,
): React.ReactElement {
  const fallback = (candidate.username || candidate.id).slice(0, 1).toUpperCase()
  return (
    <span className="colsland-mention-avatar" aria-hidden="true">
      {candidate.avatar_url ? (
        <img src={candidate.avatar_url} alt="" />
      ) : (
        fallback
      )}
    </span>
  )
}

function agentCandidateIcon(
  candidate: Pick<ProjectAgent, 'name' | 'avatar_url' | 'icon'>,
): React.ReactElement {
  const icon = (candidate.icon || candidate.avatar_url || '').trim()
  const image = /^(https?:\/\/|\/)/i.test(icon)
  return (
    <span className="colsland-agent-suggestion-avatar" aria-hidden="true">
      {image ? (
        <img src={icon} alt="" />
      ) : icon ? (
        icon
      ) : (
        (candidate.name || 'A').slice(0, 1).toUpperCase()
      )}
    </span>
  )
}

interface MentionMenuMeta {
  searchError: boolean
  hasMore: boolean
  loadingMore: boolean
  loadMoreError: boolean
}

const INITIAL_MENTION_MENU_META: MentionMenuMeta = {
  searchError: false,
  hasMore: false,
  loadingMore: false,
  loadMoreError: false,
}

/**
 * BlockNote's suggestion plugin has no Escape handling. Close only the `@`
 * menu so Escape never swallows the key while the slash menu is open.
 */
function MentionMenuEscape({ onClose }: { onClose?: () => void }) {
  const suggestionMenu = useExtension(SuggestionMenu)
  const state = useExtensionState(SuggestionMenu)
  const open = Boolean(state?.show && state.triggerCharacter === '@')
  const wasOpenRef = React.useRef(false)

  React.useEffect(() => {
    if (wasOpenRef.current && !open) {
      onClose?.()
    }
    wasOpenRef.current = open
  }, [open, onClose])

  React.useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing) return
      event.preventDefault()
      event.stopPropagation()
      suggestionMenu.closeMenu()
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [open, suggestionMenu])

  return null
}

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
// U+200D (zero-width joiner) is alternated rather than grouped inside the
// class: ESLint's no-misleading-character-class flags that joined sequence.
const INVISIBLE_RUN_GAP = /(?:\s|[\u200B\u200C]|\u200D|\uFEFF)/g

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


const MEDIA_COLOR_TYPES = new Set([
  'image',
  'video',
  'audio',
  'file',
  'embed',
])

const BACKGROUND_PRESETS = [
  '#f8fafc',
  '#fee2e2',
  '#ffedd5',
  '#fef9c3',
  '#dcfce7',
  '#dbeafe',
  '#ede9fe',
  '#fce7f3',
]

const TEXT_PRESETS = [
  '#111827',
  '#b91c1c',
  '#c2410c',
  '#a16207',
  '#15803d',
  '#1d4ed8',
  '#6d28d9',
  '#be185d',
]

const HEX_COLOR = /^#[0-9a-f]{6}$/i

interface ColorPaletteProps {
  editor: BlockNoteEditor
  block: Block
  labels: {
    title: string
    text: string
    background: string
    custom: string
    reset: string
  }
  /** Close the current undo group before a menu-driven edit. */
  onBeforeChange?: () => void
}

/**
 * One inline palette for every block. Media/embed blocks store arbitrary hex
 * values in `customTextColor`/`customBackgroundColor`; standard blocks use
 * BlockNote's `textColor`/`backgroundColor` props. Hex values render through
 * the rules registered by `registerInlineColor`.
 */
function ColorPaletteItem({ editor, block, labels, onBeforeChange }: ColorPaletteProps) {
  const [open, setOpen] = React.useState(false)
  const props = block.props as Record<string, unknown>
  const isMedia = MEDIA_COLOR_TYPES.has(block.type)
  const supportsText = blockHasType(block, editor, block.type, {
    textColor: 'string',
  })
  const supportsBackground = blockHasType(block, editor, block.type, {
    backgroundColor: 'string',
  })

  const read = (key: string) => {
    const value = props[key]
    return typeof value === 'string' && value !== 'default' ? value : ''
  }
  const setColor = (key: string, value: string) => {
    onBeforeChange?.()
    editor.updateBlock(block, { props: { [key]: value } as never })
    registerInlineColor(value)
  }

  const sections: Array<{
    key: string
    label: string
    presets: string[]
    value: string
    reset: string
    fallback: string
  }> = []
  if (isMedia || supportsBackground) {
    const key = isMedia ? 'customBackgroundColor' : 'backgroundColor'
    sections.push({
      key,
      label: labels.background,
      presets: BACKGROUND_PRESETS,
      value: read(key),
      reset: isMedia ? '' : 'default',
      fallback: '#ffffff',
    })
  }
  if (isMedia || supportsText) {
    const key = isMedia ? 'customTextColor' : 'textColor'
    sections.push({
      key,
      label: labels.text,
      presets: TEXT_PRESETS,
      value: read(key),
      reset: isMedia ? '' : 'default',
      fallback: '#111827',
    })
  }
  if (sections.length === 0) return null

  // A flat panel inside the menu avoids the submenu hover-bridge closing the
  // palette while the pointer moves onto it.
  return (
    <div>
      <button
        type="button"
        className="flex h-[30px] w-full items-center rounded px-3 text-left text-xs hover:bg-accent"
        // Keep the editor focused: the menu is portaled outside the editor,
        // so focus here would swallow undo/copy shortcuts.
        onMouseDown={event => event.preventDefault()}
        onClick={event => {
          event.preventDefault()
          event.stopPropagation()
          setOpen(value => !value)
        }}
      >
        <Palette
          aria-hidden="true"
          className="me-2 size-4 shrink-0 text-muted-foreground"
        />
        <span className="flex-1">{labels.title}</span>
        <ChevronDown
          aria-hidden="true"
          className={`size-3.5 text-muted-foreground transition-transform ${
            open ? 'rotate-180' : ''
          }`}
        />
      </button>
      {open && (
        <div
          className="colsland-color-palette space-y-2 px-3 pb-2 pt-1"
          onPointerDown={event => event.stopPropagation()}
          onClick={event => event.stopPropagation()}
        >
          {sections.map(section => (
            <div key={section.key}>
              <div className="mb-1 text-xs text-muted-foreground">
                {section.label}
              </div>
              <div className="flex flex-wrap items-center gap-1">
                {section.presets.map(color => (
                  <button
                    key={color}
                    type="button"
                    aria-label={color}
                    title={color}
                    className={`size-5 rounded border border-border ${
                      section.value === color ? 'ring-2 ring-primary ring-offset-1' : ''
                    }`}
                    style={{ backgroundColor: color }}
                    onMouseDown={event => event.preventDefault()}
                    onClick={() => setColor(section.key, color)}
                  />
                ))}
                <label
                  className="relative inline-flex size-5 cursor-pointer items-center justify-center rounded border border-dashed border-border text-xs text-muted-foreground"
                  title={labels.custom}
                >
                  +
                  <input
                    type="color"
                    value={HEX_COLOR.test(section.value) ? section.value : section.fallback}
                    aria-label={labels.custom}
                    className="absolute inset-0 cursor-pointer opacity-0"
                    onChange={event => {
                      setColor(section.key, event.target.value)
                      // The native picker takes focus; hand it back so the
                      // keyboard shortcuts target the document again.
                      editor.focus()
                    }}
                  />
                </label>
                <button
                  type="button"
                  className="ml-1 text-xs text-muted-foreground underline underline-offset-2"
                  onMouseDown={event => event.preventDefault()}
                  onClick={() => setColor(section.key, section.reset)}
                >
                  {labels.reset}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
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
  /**
   * Sends one explicitly selected mention and resolves on a durable ACK.
   * Absent for read-only/embedded editors, which disable the @ menu.
   */
  deliverMention?: DeliverMention
  mentionBarrier?: (mentionId: string) => Promise<boolean>
  /**
   * Send one isolated agentTask delta through the fenced-intent protocol.
   * The live document only receives the block after the server acknowledges.
   */
  /** The initial Yjs handshake finished; the local snapshot is complete. */
  synced?: boolean
}

type EditorContextMenuKind = 'media' | 'embed' | 'math' | 'text' | 'general'

interface EditorContextMenuState {
  kind: EditorContextMenuKind
  media: {
    url: string
    name: string
    mime: string
    assetId: string
  } | null
  /** Formula node under the pointer, if any. */
  math: MathTarget | null
  /** Embed block source under the pointer; empty for other blocks. */
  embedUrl: string
  rowItem: HTMLElement | null
  /** Block under the pointer; the delete entry removes exactly this block. */
  blockId: string | null
  /** Right-clicked selection maps to document positions, so it can be deleted. */
  canDeleteText: boolean
}

const EMPTY_CONTEXT_MENU: EditorContextMenuState = {
  kind: 'general',
  media: null,
  math: null,
  embedUrl: '',
  rowItem: null,
  blockId: null,
  canDeleteText: false,
}

/**
 * BlockNote hardcodes its drag-handle menu to open on the left, over the
 * sidebar gutter. Open into the document instead; `flip`/`shift` still move it
 * to the left when the viewport has no room on the right.
 */
function SideMenuDragHandle({ dragHandleMenu }: SideMenuProps) {
  const Components = useComponentsContext()!
  const portalElement = usePortalElement()
  const dict = useDictionary()
  const editor = useBlockNoteEditor()
  const sideMenu = useExtension(SideMenuExtension)
  const block = useExtensionState(SideMenuExtension, {
    selector: state => state?.block,
  })
  if (block === undefined) return null
  const Menu = dragHandleMenu || DragHandleMenu
  return (
    <Components.Generic.Menu.Root
      onOpenChange={open => {
        if (open) {
          sideMenu.freezeMenu()
          return
        }
        sideMenu.unfreezeMenu()
        // Closing the menu leaves focus on its trigger or <body>; without a
        // focused editor, native copy/cut and undo shortcuts do nothing.
        const active = document.activeElement
        if (
          !active ||
          active === document.body ||
          active.closest('.bn-menu-dropdown, .bn-side-menu')
        ) {
          editor.focus()
        }
      }}
      position="right-start"
      portalElement={portalElement}
    >
      <Components.Generic.Menu.Trigger>
        <Components.SideMenu.Button
          label={dict.side_menu.drag_handle_label}
          draggable
          onDragStart={event => sideMenu.blockDragStart(event, block)}
          onDragEnd={sideMenu.blockDragEnd}
          className="bn-button"
          icon={<GripVertical size={22} data-test="dragHandle" />}
        />
      </Components.Generic.Menu.Trigger>
      <Menu />
    </Components.Generic.Menu.Root>
  )
}

export interface RichEditorProps {
  documentId: string
  title?: string
  projectId?: string
  /** Team that owns the project; used to start a DM from a mention card. */
  projectTeamId?: string
  projectTeamName?: string
  currentUserId?: string
  initialContent?: Record<string, unknown>[]
  editable?: boolean
  collaboration?: RichEditorCollaboration
  onChange?: (content: Record<string, unknown>[]) => void
  onEditorReady?: (editor: BlockNoteEditor) => void
  onAssetUploaded?: () => void
  /** Registers the history action so a parent toolbar can render the button. */
  onHistoryAction?: (open: (() => void) | null) => void
}

export function RichEditor({
  documentId,
  title,
  projectId,
  projectTeamId,
  projectTeamName,
  currentUserId,
  initialContent,
  editable = true,
  collaboration,
  onChange,
  onEditorReady,
  onAssetUploaded,
  onHistoryAction,
}: RichEditorProps) {
  const locale = useLocale()
  const t = useTranslations('platform.colslandWorkspace')
  const tTeams = useTranslations('teams')
  const teamRoles = useTeamRoles(projectTeamId)
  const { resolvedTheme } = useTheme()

  React.useEffect(() => {
    if (!projectId) return
    setMediaContext({ projectId, canEdit: editable })
    // Readers also need tree refreshes: a completed agent task can create new
    // project assets while the document is open.
    if (onAssetUploaded) {
      setMediaUploadListener(onAssetUploaded)
    }
    return () => {
      setMediaUploadListener(null)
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

  // Author labels are resolved repeatedly while browsing history; share one
  // member request per project instead of refetching the whole roster.
  const membersRequestRef = React.useRef<
    Map<string, { promise: Promise<ProjectMember[]>; at: number }>
  >(new Map())

  const loadMembers = React.useCallback(async (): Promise<ProjectMember[]> => {
    if (!projectId) return []
    const cache = membersRequestRef.current
    let request = cache.get(projectId)
    if (!request || Date.now() - request.at > MEMBERS_CACHE_MS) {
      const promise = colslandApi.listMembers(projectId)
      request = { promise, at: Date.now() }
      cache.set(projectId, request)
      // A transient failure must not stick for the whole session.
      void promise.catch(() => {
        if (cache.get(projectId) === request) cache.delete(projectId)
      })
    }
    return request.promise
  }, [projectId])

  const resolveUsers = React.useCallback(
    async (userIds: string[]) => {
      if (!projectId) {
        return userIds.map(id => ({ id, username: id, avatarUrl: '' }))
      }
      try {
        const members = await loadMembers()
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
    [loadMembers, projectId],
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

  const focusHighlight = React.useMemo(() => {
    const key = new PluginKey<boolean>('colsland-focused-block')
    return {
      key,
      extension: createExtension(() => ({
        key: 'colsland-focused-block',
        prosemirrorPlugins: [new Plugin<boolean>({
          key,
          state: {
            init: () => false,
            apply: (tr, focused) => tr.getMeta(key) ?? focused,
          },
          props: {
            decorations(state) {
              if (!key.getState(state)) return null
              const { $head } = state.selection
              for (let depth = $head.depth; depth > 0; depth--) {
                if ($head.node(depth).type.name !== 'blockContainer') continue
                return DecorationSet.create(state.doc, [Decoration.node(
                  $head.before(depth), $head.after(depth), { 'data-colsland-focused-block': '' },
                )])
              }
              return null
            },
          },
        })],
      })),
    }
  }, [])

  const extensions = React.useMemo(
    () =>
      collabYdoc && historyStorage
        ? [
            colslandShortcuts(),
            mathMarkdownExtension(),
            focusHighlight.extension(),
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
        : [colslandShortcuts(), mathMarkdownExtension(), focusHighlight.extension()],
    [collabYdoc, historyStorage, resolveUsers, historyDiffBridge, focusHighlight],
  )

  // Custom blocks appear in the slash menu; give the embed block a label.
  const blockDictionary = React.useMemo(() => {
    const base = locale.startsWith('zh') ? zh : en
    return {
      ...base,
      slash_menu: { ...base.slash_menu, embed: t('embedBlock') },
    }
  }, [locale, t])

  const editor = useCreateBlockNote(
    collaboration
      ? withCollaboration({
          schema: documentSchema,
          dictionary: blockDictionary,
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
          dictionary: blockDictionary,
          initialContent: initialContent?.length
            ? (initialContent as unknown as PartialBlock[])
            : undefined,
          extensions,
          uploadFile,
        },
    [documentId, collaboration?.ydoc, uploadFile, extensions, blockDictionary],
  )

  // BlockNote's yUndo plugin destroys its UndoManager when the ProseMirror
  // view is torn down, but React StrictMode remounts the view while reusing the
  // editor state; the restored plugin state then points at a dead manager and
  // undo is permanently empty. Keep a view-independent manager for shortcuts.
  const manualUndoRef = React.useRef<Y.UndoManager | null>(null)
  React.useEffect(() => {
    if (!collabYdoc) return
    const fragment = collabYdoc.getXmlFragment(DOCUMENT_FRAGMENT)
    const plugins = editor.prosemirrorView?.state.plugins ?? []
    const syncKey = plugins.find(plugin =>
      String(
        (plugin.spec.key as unknown as { key?: string } | undefined)?.key,
      ).includes('y-sync'),
    )?.spec.key
    if (!syncKey) return
    const manager = new Y.UndoManager(fragment, {
      captureTimeout: 500,
      trackedOrigins: new Set([syncKey]),
      captureTransaction: transaction =>
        transaction.meta.get('addToHistory') !== false,
    })
    manualUndoRef.current = manager
    // Time-based grouping alone merges edits made in two places when the gap
    // is short. A click is an explicit new editing step: close the group so
    // each click-separated edit undoes on its own.
    const stopCapturing = () => manager.stopCapturing()
    const domElement = editor.domElement
    domElement?.addEventListener('pointerdown', stopCapturing, true)
    return () => {
      domElement?.removeEventListener('pointerdown', stopCapturing, true)
      manager.destroy()
      manualUndoRef.current = null
    }
  }, [collabYdoc, editor])

  // The default slash menu only lists BlockNote's own blocks; add the web
  // embed entry so it can be inserted from the editor.
  const slashMenuItems = React.useMemo<DefaultReactSuggestionItem[]>(() => {
    const embed: DefaultReactSuggestionItem = {
      title: t('embedBlock'),
      subtext: t('embedBlockDescription'),
      icon: <Globe />,
      aliases: ['embed', 'iframe', 'web', 'url', '嵌入', '网页'],
      onItemClick: () => {
        // Replace the slash-menu trigger paragraph with the embed block.
        insertOrUpdateBlockForSlashMenu(
          editor as never,
          { type: 'embed' } as never,
        )
      },
    }
    return [embed, ...getDefaultReactSlashMenuItems(editor)]
  }, [editor, t])

  // The side (drag-handle) menu has no block prop; track the last block the
  // pointer was over so its items can act on that block.
  const hoveredBlockIdRef = React.useRef<string | null>(null)

  const SideMenuWithActions = React.useMemo(() => {
    const CustomDragHandleMenu = () => {
      const components = useComponentsContext()
      const blockId = hoveredBlockIdRef.current
      const block = blockId ? editor.getBlock(blockId) : undefined
      const isMedia = block?.type === 'image' || block?.type === 'video'
      const centered = Boolean(
        (block?.props as Record<string, unknown> | undefined)?.previewCentered,
      )
      const dragLabels = editor.dictionary?.drag_handle
      const MenuItem = components?.Generic.Menu.Item
      const toggleCentered = () => {
        if (!blockId || !isMedia) return
        manualUndoRef.current?.stopCapturing()
        editor.updateBlock(blockId, {
          props: { previewCentered: !centered } as never,
        })
      }
      const removeBlock = () => {
        if (!blockId) return
        const block = editor.getBlock(blockId)
        if (!block) return
        manualUndoRef.current?.stopCapturing()
        const selected = editor.getSelection()?.blocks
        const targets =
          selected && selected.some(item => item.id === block.id)
            ? selected
            : [block]
        editor.removeBlocks(targets)
      }
      const deleteLabel = dragLabels?.delete_menuitem ?? t('deleteBlock')
      return (
        <DragHandleMenu>
          {MenuItem ? (
            <MenuItem icon={<Trash2 size={16} />} onClick={removeBlock}>
              {deleteLabel}
            </MenuItem>
          ) : (
            deleteLabel
          )}
          {isMedia && MenuItem && (
            <MenuItem
              icon={<AlignCenter size={16} />}
              onClick={toggleCentered}
            >
              {centered ? t('mediaUncenter') : t('mediaCenter')}
            </MenuItem>
          )}
          {block && (
            <ColorPaletteItem
              editor={editor}
              block={block}
              onBeforeChange={() => manualUndoRef.current?.stopCapturing()}
              labels={{
                title: dragLabels?.colors_menuitem ?? t('colorText'),
                text: t('colorText'),
                background: t('colorBackground'),
                custom: t('colorCustom'),
                reset: t('colorDefault'),
              }}
            />
          )}
        </DragHandleMenu>
      )
    }
    const Menu = (props: SideMenuProps) => (
      <SideMenu {...props} dragHandleMenu={CustomDragHandleMenu}>
        <AddBlockButton />
        <SideMenuDragHandle dragHandleMenu={CustomDragHandleMenu} />
      </SideMenu>
    )
    return Menu
  }, [editor, t])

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

  const mentionPendingRef = React.useRef<string | null>(null)
  const checkMentionBlocksRef = React.useRef<() => void>(() => undefined)
  const pendingMentionBlocksRef = React.useRef(new Map<string, string>())
  const [mentionPending, setMentionPending] = React.useState(false)
  const mentionRequestIdRef = React.useRef(0)
  const mentionMenuMetaRef = React.useRef<MentionMenuMeta>(INITIAL_MENTION_MENU_META)
  const mentionMenuMetaListenersRef = React.useRef(new Set<() => void>())
  const mentionPaginationRef = React.useRef<{
    token: number
    query: string
    members: ProjectDocumentMentionCandidate[]
    nextCursor: string | null
  } | null>(null)
  const loadingMoreRequestIdRef = React.useRef<number | null>(null)
  const mentionPageTokenRef = React.useRef(0)
  const [mentionPageToken, setMentionPageToken] = React.useState(0)
  const mountedRef = React.useRef(true)

  const setMentionMenuMeta = React.useCallback(
    (patch: Partial<MentionMenuMeta>) => {
      const prev = mentionMenuMetaRef.current
      const next = { ...prev, ...patch }
      if (
        next.searchError === prev.searchError &&
        next.hasMore === prev.hasMore &&
        next.loadingMore === prev.loadingMore &&
        next.loadMoreError === prev.loadMoreError
      ) {
        return
      }
      mentionMenuMetaRef.current = next
      for (const listener of mentionMenuMetaListenersRef.current) {
        listener()
      }
    },
    [],
  )
  const subscribeMentionMenuMeta = React.useCallback(
    (listener: () => void) => {
      mentionMenuMetaListenersRef.current.add(listener)
      return () => {
        mentionMenuMetaListenersRef.current.delete(listener)
      }
    },
    [],
  )
  const getMentionMenuMeta = React.useCallback(
    () => mentionMenuMetaRef.current,
    [],
  )
  const resetMentionPagination = React.useCallback(() => {
    mentionPaginationRef.current = null
    loadingMoreRequestIdRef.current = null
    setMentionMenuMeta({
      hasMore: false,
      loadingMore: false,
      loadMoreError: false,
    })
  }, [setMentionMenuMeta])
  const handleMentionMenuClose = React.useCallback(() => {
    mentionRequestIdRef.current += 1
    resetMentionPagination()
    setMentionMenuMeta({ searchError: false })
  }, [resetMentionPagination, setMentionMenuMeta])

  React.useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      mentionRequestIdRef.current += 1
      const pendingId = mentionPendingRef.current
      if (pendingId) {
        mentionPendingRef.current = null
        setMentionState(pendingId, 'delivered')
      }
    }
  }, [])

  React.useEffect(() => {
    setMentionLabels({ pending: t('mentionPending') })
  }, [t])

  React.useEffect(() => {
    setMathLabels({
      formula: t('mathFormula'),
      edit: t('mathEdit'),
      copy: t('mathCopy'),
      copied: t('mathCopied'),
      apply: t('mathApply'),
      cancel: t('mathCancel'),
      invalid: t('mathInvalid'),
      empty: t('mathEmpty'),
      input: t('mathInputLabel'),
      placeholder: t('mathPlaceholder'),
    })
  }, [t])

  // Project agents are candidates for an explicit document run. The list only
  // drives suggestions; runtime and project access are still checked by the
  // server when the Run action creates a task.
  const [projectAgents, setProjectAgents] = React.useState<ProjectAgent[]>([])
  React.useEffect(() => {
    if (!projectId) {
      setProjectAgents([])
      return
    }
    let cancelled = false
    const listAgents = colslandApi.listAgents
    if (typeof listAgents !== 'function') {
      setProjectAgents([])
      return
    }
    void listAgents
      .call(colslandApi, projectId)
      .then(items => {
        if (!cancelled) setProjectAgents(items)
      })
      .catch(() => {
        if (!cancelled) setProjectAgents([])
      })
    return () => {
      cancelled = true
    }
  }, [projectId])

  const forceNewMentionIdsRef = React.useRef<Set<string>>(new Set())
  const decorateMentionsRef = React.useRef<(() => void) | null>(null)

  const findPrecedingParentTaskId = React.useCallback(
    async (blockId: string, agentId: string): Promise<string | undefined> => {
      if (!projectId) return undefined
      type SiblingBlock = {
        id?: string
        type?: string
        props?: { taskId?: unknown }
        content?: unknown
        children?: SiblingBlock[]
      }
      const isEmptyParagraph = (block: SiblingBlock): boolean => {
        if (block.type !== 'paragraph') return false
        if (!Array.isArray(block.content)) return true
        return block.content.every(item => {
          if (typeof item === 'string') return item.trim() === ''
          if (
            typeof item === 'object' &&
            item !== null &&
            'type' in item &&
            item.type === 'text' &&
            'text' in item
          ) {
            return String(item.text ?? '').trim() === ''
          }
          return false
        })
      }
      const findPrevSibling = (blocks: SiblingBlock[]): SiblingBlock | null => {
        for (let i = 0; i < blocks.length; i += 1) {
          const current = blocks[i]
          if (current.id === blockId) {
            for (let j = i - 1; j >= 0; j -= 1) {
              const previous = blocks[j]
              if (!isEmptyParagraph(previous)) {
                return previous.children?.findLast(child => child.type === 'agentTask') ?? previous
              }
            }
            return null
          }
          if (Array.isArray(current.children) && current.children.length > 0) {
            const nested = findPrevSibling(current.children)
            if (nested !== null) return nested
          }
        }
        return null
      }
      const prev = findPrevSibling(editor.document as unknown as SiblingBlock[])
      const prevTaskId =
        prev?.type === 'agentTask' && typeof prev.props?.taskId === 'string'
          ? prev.props.taskId.trim()
          : ''
      if (!prevTaskId) return undefined
      const prevTask = await ensureAgentTaskLoaded(projectId, documentId, prevTaskId)
      if (
        prevTask &&
        prevTask.agent_id === agentId &&
        !isActiveAgentTask(prevTask.status)
      ) {
        return prevTask.id
      }
      return undefined
    },
    [editor, projectId, documentId],
  )

  // Agent mentions store only identity; hydrate logos for existing and remote
  // nodes from the current project list without changing collaborative state.
  React.useEffect(() => {
    const root = editor.domElement
    if (!root) return
    const byId = new Map(projectAgents.map(agent => [agent.agent_id, agent]))
    let timer: number | undefined
    let disposed = false
    const decorate = () => {
      timer = undefined
      if (disposed) return
      const mentionLabels = getAgentMentionLabels()
      for (const chip of root.querySelectorAll<HTMLElement>('.colsland-agent-mention[data-agent-id]')) {
        const avatar = chip.querySelector<HTMLElement>('.colsland-agent-mention-avatar')
        if (avatar) {
          const agent = byId.get(chip.dataset.agentId ?? '')
          const icon = (agent?.icon || agent?.avatar_url || '').trim()
          const isImage = /^(https?:\/\/|\/)/i.test(icon)
          const image = avatar.querySelector('img')
          if (isImage) {
            if (image?.getAttribute('src') !== icon && avatar.dataset.failedIcon !== icon) {
              const next = document.createElement('img')
              next.src = icon
              next.alt = ''
              next.addEventListener('error', () => {
                avatar.dataset.failedIcon = icon
                next.remove()
                avatar.textContent = (Array.from((chip.dataset.label || '').trim())[0] ?? '?').toUpperCase()
              }, { once: true })
              avatar.replaceChildren(next)
            }
          } else {
            delete avatar.dataset.failedIcon
            const text = icon || (Array.from((chip.dataset.label || '').trim())[0] ?? '?').toUpperCase()
            if (image || avatar.textContent !== text) avatar.textContent = text
          }
        }

        const runBtn = chip.querySelector<HTMLElement>('[data-agent-mention-run]')
        const blockId = chip
          .closest<HTMLElement>('[data-node-type="blockContainer"]')
          ?.getAttribute('data-id')
        const agentId = chip.dataset.agentId?.trim() ?? ''
        const mentionId = chip.dataset.agentMentionId?.trim() ?? ''
        if (!runBtn || !blockId || !agentId || !mentionId) continue

        void findPrecedingParentTaskId(blockId, agentId).then(parentTaskId => {
          if (disposed || !chip.isConnected) return
          const existingToggle = chip.querySelector<HTMLButtonElement>('[data-agent-mention-toggle]')
          if (!parentTaskId) {
            delete chip.dataset.agentMentionMode
            runBtn.classList.remove('is-continue')
            if (runBtn.textContent !== mentionLabels.run) {
              runBtn.textContent = mentionLabels.run
            }
            existingToggle?.remove()
            return
          }
          const isContinue = !forceNewMentionIdsRef.current.has(mentionId)
          chip.dataset.agentMentionMode = isContinue ? 'continue' : 'new'
          runBtn.classList.toggle('is-continue', isContinue)
          const nextRunText = isContinue
            ? (mentionLabels.runContinue ?? mentionLabels.run)
            : mentionLabels.run
          if (runBtn.textContent !== nextRunText) runBtn.textContent = nextRunText

          const toggleBtn = existingToggle ?? document.createElement('button')
          if (!existingToggle) {
            toggleBtn.type = 'button'
            toggleBtn.className = 'colsland-agent-mention-mode-toggle'
            toggleBtn.dataset.agentMentionToggle = 'true'
            toggleBtn.contentEditable = 'false'
            toggleBtn.addEventListener('mousedown', event => event.preventDefault())
            chip.append(toggleBtn)
          }
          const toggleText = isContinue
            ? (mentionLabels.switchToNew ?? 'New chat')
            : (mentionLabels.switchToContinue ?? 'Continue previous')
          if (toggleBtn.textContent !== toggleText) toggleBtn.textContent = toggleText
          toggleBtn.title = toggleText
        })
      }
    }
    decorateMentionsRef.current = decorate
    const observer = new MutationObserver(() => {
      if (timer === undefined) timer = window.setTimeout(decorate, 200)
    })
    decorate()
    observer.observe(root, { childList: true, subtree: true })
    return () => {
      disposed = true
      decorateMentionsRef.current = null
      observer.disconnect()
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [editor, projectAgents, findPrecedingParentTaskId, t])

  React.useEffect(() => {
    setAgentMentionLabels({
      run: t('agentMentionRun'),
      badge: t('agentMentionBadge'),
      runContinue: t('agentMentionRunContinue'),
      switchToNew: t('agentMentionSwitchToNew'),
      switchToContinue: t('agentMentionSwitchToContinue'),
    })
  }, [t])

  React.useEffect(() => {
    setAgentTaskLabels({
      title: t('agentTaskTitle'),
      agentFallback: t('agentTaskAgentFallback'),
      initiatorLabel: name => t('agentTaskInitiator', { name }),
      initiatorUnknown: t('agentTaskInitiatorUnknown'),
      queued: t('agentTaskQueued'),
      running: t('agentTaskRunning'),
      waitingInput: t('agentTaskWaitingInput'),
      waitingApproval: t('agentTaskWaitingApproval'),
      cancelling: t('agentTaskCancelling'),
      completed: t('agentTaskCompleted'),
      failed: t('agentTaskFailed'),
      cancelled: t('agentTaskCancelled'),
      interrupted: t('agentTaskInterrupted'),
      loading: t('agentTaskLoading'),
      unavailable: t('agentTaskUnavailable'),
      copy: t('agentTaskCopy'),
      actions: t('agentTaskActions'),
      copySelection: t('agentTaskCopySelection'),
      copied: t('agentTaskCopied'),
      insertAsText: t('agentTaskInsertAsText'),
      insertFailed: t('agentTaskInsertFailed'),
      followUp: t('agentTaskFollowUp'),
      viewChat: t('agentTaskViewChat'),
      continuedBadge: t('agentTaskContinuedBadge'),
      cancel: t('agentTaskCancel'),
      cancelConfirm: t('agentTaskCancelConfirm'),
      cancelFailed: t('agentTaskCancelFailed'),
      deleteBlock: t('agentTaskDelete'),
      deleteRunningConfirm: t('agentTaskDeleteRunningConfirm'),
      deleteConfirm: t('agentTaskDeleteConfirm'),
      cannotCancelRunning: t('agentTaskCannotCancelRunning'),
      artifacts: t('agentTaskArtifacts'),
      previewArtifact: name => t('agentTaskArtifactPreview', { name }),
      downloadArtifact: name => t('agentTaskArtifactDownload', { name }),
      artifactDownloadFailed: t('agentTaskArtifactDownloadFailed'),
      pendingVideos: t('agentTaskPendingVideos'),
      pendingVideo: t('agentTaskVideoPending'),
      pendingVideoFailed: t('agentTaskVideoFailed'),
      errorCodes: {
        agent_unavailable: t('agentTaskErrorAgentUnavailable'),
        document_unavailable: t('agentTaskErrorDocumentUnavailable'),
        reading_failed: t('agentTaskErrorReadingFailed'),
        model_failed: t('agentTaskErrorModelFailed'),
        submission_interrupted: t('agentTaskErrorInterrupted'),
        initiator_unavailable: t('agentTaskErrorInitiatorUnavailable'),
        context_lost: t('agentTaskErrorContextLost'),
        lock_busy: t('agentTaskErrorLockBusy'),
        enqueue_failed: t('agentTaskErrorEnqueueFailed'),
      },
    })
  }, [t])

  // The block store has no i18n context; route their user-visible failures
  // through the same toast surface as the editor.
  React.useEffect(() => {
    const onTaskError = (event: Event) => {
      const message = (event as CustomEvent<{ message?: string }>).detail?.message
      if (message) toast.error(message)
    }
    window.addEventListener('colsland-agent-task-toast', onTaskError)
    return () =>
      window.removeEventListener('colsland-agent-task-toast', onTaskError)
  }, [])

  // The block store must validate every mounted block against the current
  // document and never offer mutations in read-only/history views.
  React.useEffect(() => {
    if (!projectId) {
      setAgentTaskContext(null)
      return
    }
    setAgentTaskContext({
      projectId,
      documentId,
      locale,
      canEdit: editable && !historyOpen,
    })
    return () => setAgentTaskContext(null)
  }, [projectId, documentId, editable, historyOpen, locale])

  React.useEffect(() => {
    const root = editor.domElement
    if (!root) return
    root.setAttribute(
      'data-colsland-readonly',
      editable && !historyOpen ? 'false' : 'true',
    )
  }, [editor, editable, historyOpen])

  // Mention and task initiator cards share one click-triggered portal.
  interface MentionCardState {
    mentionId: string
    userId: string
    label: string
    avatarUrl: string
    role: ProjectRole | ''
    top: number
    left: number
    sending: boolean
  }
  const mentionCardRef = React.useRef<HTMLDivElement | null>(null)
  const [mentionCard, setMentionCard] = React.useState<MentionCardState | null>(
    null,
  )

  React.useEffect(() => {
    if (!mentionCard) return
    const dismiss = (event: MouseEvent) => {
      const target = event.target as Node | null
      if (target && mentionCardRef.current?.contains(target)) return
      if ((target as Element | null)?.closest?.('.colsland-mention, .colsland-agent-task-initiator.is-clickable')) return
      setMentionCard(null)
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMentionCard(null)
    }
    document.addEventListener('click', dismiss)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('click', dismiss)
      document.removeEventListener('keydown', escape)
    }
  }, [mentionCard])

  const showMentionCardFor = React.useCallback(
    (target: EventTarget | null) => {
      const element = target as HTMLElement | null
      const chip = element?.closest?.<HTMLElement>('.colsland-mention, .colsland-agent-task-initiator.is-clickable')
      if (!chip) return
      const userId = chip.dataset.userId ?? ''
      const mentionId = chip.dataset.mentionId ?? ''
      if (!userId) return
      const raw =
        chip.dataset.label ||
        chip.querySelector('.colsland-mention-label')?.textContent ||
        ''
      const label = raw.replace(/^@/, '').trim() || userId
      const rect = chip.getBoundingClientRect()
      const width = 236
      const left = Math.max(
        8,
        Math.min(rect.left, window.innerWidth - width - 8),
      )
      setMentionCard(current =>
        current && current.mentionId === mentionId
          ? null
          : {
              mentionId,
              userId,
              label,
              avatarUrl: '',
              role: '',
              top: rect.bottom + 6,
              left,
              sending: false,
            },
      )
      void loadMembers()
        .then(members => {
          const member = members.find(item => item.user_id === userId)
          setMentionCard(current =>
            current && current.userId === userId
              ? {
                  ...current,
                  avatarUrl: member?.avatar_url ?? '',
                  role: member?.role ?? '',
                }
              : current,
          )
        })
        .catch(() => undefined)
    },
    [loadMembers],
  )


  // Keep the card anchored to its chip while the editor scrolls, instead of
  // closing it (auto-scrolling a card into view would otherwise dismiss it).
  const activeMentionId = mentionCard?.mentionId ?? null
  React.useEffect(() => {
    if (!activeMentionId) return
    const reposition = () => {
      const chip = [...document.querySelectorAll<HTMLElement>('.colsland-mention, .colsland-agent-task-initiator.is-clickable')]
        .find(node => node.dataset.mentionId === activeMentionId)
      if (!chip) {
        setMentionCard(null)
        return
      }
      const rect = chip.getBoundingClientRect()
      const width = 236
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))
      const top = rect.bottom + 6
      setMentionCard(current =>
        current && current.mentionId === activeMentionId
          ? { ...current, top, left }
          : current,
      )
    }
    window.addEventListener('scroll', reposition, true)
    window.addEventListener('resize', reposition)
    return () => {
      window.removeEventListener('scroll', reposition, true)
      window.removeEventListener('resize', reposition)
    }
  }, [activeMentionId])

  const startMentionConversation = React.useCallback(async () => {
    const card = mentionCard
    if (!card || !projectTeamId || !currentUserId || card.userId === currentUserId || card.sending) return
    setMentionCard(current => (current ? { ...current, sending: true } : current))
    try {
      const conversation = await imApi.createDirectConversation(
        projectTeamId,
        card.userId,
        { silent: true },
      )
      requestOpenConversation({
        conversationId: conversation.id,
        teamId: projectTeamId,
      })
      setMentionCard(null)
    } catch {
      setMentionCard(current =>
        current ? { ...current, sending: false } : current,
      )
      toast.error(t('mentionCardSendFailed'))
    }
  }, [mentionCard, projectTeamId, currentUserId, t])

  // Chips are plain DOM created by the Yjs inline spec, so hydrate their real
  // avatars after the roster loads and after remote updates re-render them.
  React.useEffect(() => {
    if (!projectId) return
    let cancelled = false
    let avatarByUserId = new Map<string, string>()
    let observer: MutationObserver | null = null
    let timer: number | null = null

    const decorate = () => {
      timer = null
      const root = editor.domElement
      if (!root) return
      for (const chip of root.querySelectorAll<HTMLElement>(
        '.colsland-mention[data-user-id]',
      )) {
        const avatar =
          chip.querySelector<HTMLElement>('.colsland-mention-chip-avatar')
        if (!avatar) continue
        const url = avatarByUserId.get(chip.dataset.userId ?? '') ?? ''
        const existing = avatar.querySelector('img')
        if (url) {
          if (existing) {
            if (existing.getAttribute('src') !== url) {
              existing.setAttribute('src', url)
            }
            continue
          }
          const image = document.createElement('img')
          image.src = url
          image.alt = ''
          avatar.textContent = ''
          avatar.append(image)
        } else if (existing) {
          existing.remove()
          const label = (chip.dataset.label || chip.textContent || '').replace(
            /^@/,
            '',
          )
          avatar.textContent = (Array.from(label.trim())[0] ?? '?').toUpperCase()
        }
      }
    }
    const schedule = () => {
      if (timer !== null) return
      timer = window.setTimeout(decorate, 200)
    }

    void loadMembers()
      .then(members => {
        if (cancelled) return
        avatarByUserId = new Map(
          members.map(member => [member.user_id, member.avatar_url ?? '']),
        )
        decorate()
        const root = editor.domElement
        if (!root) return
        observer = new MutationObserver(schedule)
        observer.observe(root, { childList: true, subtree: true })
      })
      .catch(() => undefined)

    return () => {
      cancelled = true
      if (timer !== null) window.clearTimeout(timer)
      observer?.disconnect()
    }
  }, [editor, loadMembers, projectId])

  const mentionCardTeamRole = mentionCard
    ? teamRoles.get(mentionCard.userId)
    : undefined
  const mentionCardRole = mentionCardTeamRole
    ? tTeams(`roles.${mentionCardTeamRole}`)
    : mentionCard?.role === 'owner'
      ? t('roleOwner')
      : mentionCard?.role === 'editor'
        ? t('roleEditor')
        : mentionCard?.role === 'viewer'
          ? t('roleViewer')
          : t('mentionCardMember')
  const mentionCardAffiliation = mentionCard
    ? [projectTeamName, mentionCardRole].filter(Boolean).join(' · ')
    : ''

  const mentionEnabled =
    editable &&
    !historyOpen &&
    Boolean(collaboration?.deliverMention) &&
    (collaboration?.synced ?? true)

  const prevMentionSessionRef = React.useRef({
    mentionEnabled,
    projectId,
    documentId,
  })
  React.useEffect(() => {
    const prev = prevMentionSessionRef.current
    prevMentionSessionRef.current = { mentionEnabled, projectId, documentId }
    const projectChanged =
      prev.projectId !== projectId || prev.documentId !== documentId
    if ((prev.mentionEnabled && !mentionEnabled) || projectChanged) {
      handleMentionMenuClose()
    }
  }, [mentionEnabled, projectId, documentId, handleMentionMenuClose])

  const buildMentionAgentItems = React.useCallback(
    (query: string): MentionSuggestionItem[] => {
      const normalized = query.trim().toLocaleLowerCase()
      return projectAgents
        .filter(agent => {
          if (!normalized) return true
          return (
            (agent.name || '').toLocaleLowerCase().includes(normalized) ||
            (agent.description || '').toLocaleLowerCase().includes(normalized)
          )
        })
        .map(agent => ({
          kind: 'agent',
          id: agent.agent_id,
          agentId: agent.agent_id,
          username: agent.name || agent.agent_id,
          avatar_url: agent.avatar_url,
          title: agent.name || agent.agent_id,
          group: t('agentMentionCandidatesGroup'),
          badge: t('agentMentionBadge'),
          icon: agentCandidateIcon(agent),
        }))
    },
    [projectAgents, t],
  )

  const buildMentionMemberItems = React.useCallback(
    (candidates: ProjectDocumentMentionCandidate[]): MentionSuggestionItem[] =>
      candidates.map(candidate => ({
        kind: 'member',
        id: candidate.id,
        username: candidate.username || candidate.id,
        avatar_url: candidate.avatar_url,
        title: candidate.username || candidate.id,
        group: t('mentionCandidatesGroup'),
        icon: mentionCandidateIcon(candidate),
      })),
    [t],
  )

  // Debounce one query and drop any response that a newer query superseded.
  const getMentionItems = React.useCallback(
    async (query: string): Promise<MentionSuggestionItem[]> => {
      if (!projectId || !mentionEnabled) return []
      const cached = mentionPaginationRef.current
      if (
        cached &&
        cached.query === query &&
        cached.token === mentionPageToken
      ) {
        return [
          ...buildMentionAgentItems(query),
          ...buildMentionMemberItems(cached.members),
        ]
      }
      const requestId = ++mentionRequestIdRef.current
      resetMentionPagination()
      const { promise, resolve } = Promise.withResolvers<void>()
      setTimeout(resolve, MENTION_SEARCH_DEBOUNCE_MS)
      await promise
      if (
        requestId !== mentionRequestIdRef.current ||
        !mountedRef.current
      ) {
        return []
      }
      const agentItems = buildMentionAgentItems(query)
      try {
        const page = await colslandApi.searchDocumentMentionCandidates(
          projectId,
          documentId,
          query.slice(0, 100),
        )
        if (
          requestId !== mentionRequestIdRef.current ||
          !mountedRef.current
        ) {
          return []
        }
        const nextCursor = page.next_cursor ?? null
        mentionPaginationRef.current = {
          token: mentionPageTokenRef.current,
          query,
          members: page.items,
          nextCursor,
        }
        setMentionMenuMeta({
          searchError: false,
          hasMore: Boolean(nextCursor),
          loadingMore: false,
          loadMoreError: false,
        })
        return [...agentItems, ...buildMentionMemberItems(page.items)]
      } catch {
        if (
          requestId === mentionRequestIdRef.current &&
          mountedRef.current
        ) {
          setMentionMenuMeta({ searchError: true })
        }
        return agentItems
      }
    },
    [
      projectId,
      documentId,
      mentionEnabled,
      mentionPageToken,
      buildMentionAgentItems,
      buildMentionMemberItems,
      resetMentionPagination,
      setMentionMenuMeta,
    ],
  )

  const loadMoreMentionCandidates = React.useCallback(async () => {
    const current = mentionPaginationRef.current
    if (
      !projectId ||
      !mentionEnabled ||
      !current?.nextCursor ||
      loadingMoreRequestIdRef.current !== null
    ) {
      return
    }
    const requestId = mentionRequestIdRef.current
    loadingMoreRequestIdRef.current = requestId
    setMentionMenuMeta({ loadingMore: true, loadMoreError: false })
    try {
      const page = await colslandApi.searchDocumentMentionCandidates(
        projectId,
        documentId,
        current.query.slice(0, 100),
        current.nextCursor,
      )
      if (
        requestId !== mentionRequestIdRef.current ||
        !mountedRef.current
      ) {
        return
      }
      const seen = new Set(current.members.map(member => member.id))
      const merged = [
        ...current.members,
        ...page.items.filter(member => !seen.has(member.id)),
      ]
      const nextCursor = page.next_cursor ?? null
      const nextToken = mentionPageTokenRef.current + 1
      mentionPageTokenRef.current = nextToken
      mentionPaginationRef.current = {
        token: nextToken,
        query: current.query,
        members: merged,
        nextCursor,
      }
      setMentionMenuMeta({
        hasMore: Boolean(nextCursor),
        loadingMore: false,
        loadMoreError: false,
      })
      setMentionPageToken(nextToken)
    } catch {
      if (requestId === mentionRequestIdRef.current && mountedRef.current) {
        setMentionMenuMeta({ loadingMore: false, loadMoreError: true })
      }
    } finally {
      if (loadingMoreRequestIdRef.current === requestId) {
        loadingMoreRequestIdRef.current = null
      }
    }
  }, [projectId, documentId, mentionEnabled, setMentionMenuMeta])

  // `@` is only a command at a word boundary and never in code blocks. A
  // pending mention also blocks a second fork: the editor is still isolated
  // in the first mention's preview.
  const shouldOpenMention = React.useCallback(
    (
      transaction: Parameters<
        NonNullable<SuggestionMenuOptions['shouldOpen']>
      >[0],
    ) => {
      if (!mentionEnabled || mentionPendingRef.current) return false
      const { $from } = transaction.selection
      if ($from.parent.type.name === 'codeBlock') return false
      // The cursor is already after the typed `@`; inspect the character
      // before it so `user@example.com` never opens the member menu while
      // Chinese text (`你好@成员`) still does.
      const end = Math.max(0, $from.parentOffset - 1)
      const before = $from.parent.textBetween(
        Math.max(0, end - 1),
        end,
        undefined,
        '\ufffc',
      )
      return canOpenMentionAfter(before)
    },
    [mentionEnabled],
  )

  const handleMentionSelect = React.useCallback(
    (item: MentionSuggestionItem) => {
      if (!mentionEnabled || mentionPendingRef.current) {
        return
      }
      if (item.kind === 'agent') {
        // Selecting an agent only inserts a reference. No task is created
        // here; the Run button next to the chip is the explicit action.
        handleMentionMenuClose()
        const agentId = item.agentId ?? item.id
        try {
          editor.insertInlineContent([
            {
              type: AGENT_MENTION_TYPE,
              props: {
                agentId,
                mentionId: randomUuid(),
                label: item.username.slice(0, AGENT_MENTION_LABEL_MAX_LENGTH),
              },
            },
          ] as never)
        } catch {
          toast.error(t('agentMentionInsertFailed'))
          return
        }
        queueMicrotask(() => {
          if (!mountedRef.current) return
          onChange?.(editor.document as Record<string, unknown>[])
          editor.focus()
        })
        return
      }
      const deliverMention = collaboration?.deliverMention
      if (!deliverMention) {
        return
      }
      const mentionBlockId = editor.getTextCursorPosition().block.id
      const mentionId = randomUuid()
      mentionPendingRef.current = mentionId
      handleMentionMenuClose()
      // Mark the node before it renders so the preview explains that no
      // recipient has been notified yet.
      setMentionState(mentionId, 'pending')
      const preview: MentionPreview | null = beginMentionPreview(editor, {
        mentionId,
        userId: item.id,
        label: item.username,
      })
      if (!preview) {
        mentionPendingRef.current = null
        setMentionState(mentionId, 'delivered')
        toast.error(t('mentionInsertFailed'))
        return
      }
      setMentionPending(true)

      const finish = (result: MentionDeliveryResult | null) => {
        const mounted = mountedRef.current
        if (!mounted) {
          if (mentionPendingRef.current === mentionId) {
            mentionPendingRef.current = null
          }
          return
        }
        // The committed update only enters the live Y.Doc after the ACK;
        // a rejection removes just this mention, keeping later edits.
        setMentionState(mentionId, 'delivered')
        if (result?.status === 'accepted') {
          pendingMentionBlocksRef.current.set(mentionId, mentionBlockId)
          preview.commit(result.update)
          queueMicrotask(() => checkMentionBlocksRef.current())
        } else {
          preview.rollback()
          toast.error(
            result?.status === 'rejected'
              ? t('mentionRejected')
              : t('mentionUnavailable'),
          )
        }
        if (mentionPendingRef.current === mentionId) {
          mentionPendingRef.current = null
        }
        setMentionPending(false)
        // The settlement change was suppressed while pending; publish the
        // derived snapshot once the live document reflects the outcome.
        queueMicrotask(() => {
          if (!mountedRef.current) return
          onChange?.(editor.document as Record<string, unknown>[])
          editor.focus()
        })
      }

      void deliverMention({
        mentionId,
        recipientId: item.id,
        update: preview.update,
      }).then(finish, () => finish(null))
    },
    [
      collaboration,
      mentionEnabled,
      editor,
      onChange,
      handleMentionMenuClose,
      t,
    ],
  )

  /* ---------------------------------------------------------------------- */
  /* Document agent runs                                                    */
  /* ---------------------------------------------------------------------- */


  interface AgentInsertTarget {
    id: string
    props: Record<string, unknown>
    children?: AgentInsertTarget[]
  }

  const documentHasAgentTask = React.useCallback(
    (taskId: string): boolean => {
      const walk = (blocks: readonly AgentInsertTarget[]): boolean =>
        blocks.some(block => {
          if (block.props.taskId === taskId) return true
          return walk(block.children ?? [])
        })
      return walk(editor.document as unknown as AgentInsertTarget[])
    },
    [editor],
  )

  const documentBlockIds = React.useCallback((): Set<string> => {
    const ids = new Set<string>()
    const walk = (blocks: readonly AgentInsertTarget[]) => {
      for (const block of blocks) {
        ids.add(block.id)
        walk(block.children ?? [])
      }
    }
    walk(editor.document as unknown as AgentInsertTarget[])
    return ids
  }, [editor])

  const documentHasBlockId = React.useCallback(
    (blockId: string): boolean => documentBlockIds().has(blockId),
    [documentBlockIds],
  )

  /**
   * Insert the answer block with a normal editor write. The result block only
   * carries the task id; the block itself renders the server's task projection.
   */
  const insertAgentTaskBlock = React.useCallback(
    (taskId: string, resultBlockId: string, anchorBlockId: string | null): boolean => {
      if (documentHasBlockId(resultBlockId) || documentHasAgentTask(taskId)) {
        return false
      }
      const anchor = anchorBlockId ? editor.getBlock(anchorBlockId) : undefined
      try {
        if (anchor) {
          editor.updateBlock(anchor, {
            ...(anchor.type === 'paragraph' ? { type: 'toggleListItem' }
              : anchor.type === 'heading' ? { props: { isToggleable: true } } : {}),
            children: [...anchor.children, { id: resultBlockId, type: 'agentTask', props: { taskId } }],
          } as never)
        } else if (editor.document.length) {
          editor.insertBlocks(
            [{ id: resultBlockId, type: 'agentTask', props: { taskId } }] as never,
            editor.document.at(-1)!,
            'after',
          )
        } else {
          editor.insertBlocks(
            [{ id: resultBlockId, type: 'agentTask', props: { taskId } }] as never,
            undefined as never,
            'before',
          )
        }
      } catch {
        return false
      }
      return true
    },
    [editor, documentHasAgentTask, documentHasBlockId],
  )

  const agentRunPendingRef = React.useRef(false)
  const submitAgentRun = React.useCallback(async (target: AgentMentionRunRequest & { blockId: string }) => {
    if (!projectId || agentRunPendingRef.current || !editable || historyOpen) return
    const block = editor.getBlock(target.blockId)
    const content = block?.content
    const instruction = Array.isArray(content)
      ? content.map(item => {
          if (item.type === 'text') return item.text
          if (item.type === 'link') return item.content.map(text => text.text).join('')
          return ''
        }).join('').trim()
      : ''
    if (!instruction) {
      toast.error(t('agentRunInstructionRequired'))
      return
    }
    agentRunPendingRef.current = true
    const resultBlockId = newAgentResultBlockId(documentBlockIds())
    try {
      const parentTaskId = forceNewMentionIdsRef.current.has(target.mentionId)
        ? undefined
        : await findPrecedingParentTaskId(target.blockId, target.agentId)
      const created = await colslandApi.createDocumentAgentTask(
        projectId,
        documentId,
        {
          agent_id: target.agentId,
          block_id: target.blockId,
          mention_id: target.mentionId,
          instruction,
          anchor_block_id: target.blockId,
          result_block_id: resultBlockId,
          ...(parentTaskId ? { parent_task_id: parentTaskId } : {}),
        },
      )
      const resultBlockIdForTask = created.result_block_id || resultBlockId
      if (insertAgentTaskBlock(created.task_id, resultBlockIdForTask, target.blockId)) {
        onChange?.(editor.document as Record<string, unknown>[])
        editor.focus()
      }
      toast.success(t('agentRunStarted'))
    } catch (error) {
      if (error instanceof ApiError && error.code === 6724) {
        toast.error(t('agentTaskParentRunning'))
      } else if (
        error instanceof ApiError &&
        [6201, 6701, 6702, 6705, 6706, 6716, 6725].includes(error.code)
      ) {
        toast.error(t('agentRunDenied'))
      } else {
        toast.error(t('agentRunFailed'))
      }
    } finally {
      agentRunPendingRef.current = false
    }
  }, [
    projectId,
    documentId,
    editable,
    historyOpen,
    documentBlockIds,
    findPrecedingParentTaskId,
    insertAgentTaskBlock,
    editor,
    onChange,
    t,
  ])

  React.useEffect(() => {
    const onFollowUp = (event: Event) => {
      if (!editable || historyOpen) return
      const detail = (
        event as CustomEvent<{
          blockId?: string
          agentId?: string
          agentName?: string
        }>
      ).detail
      if (!detail?.blockId || !detail?.agentId) return
      const targetBlock = editor.getBlock(detail.blockId)
      if (!targetBlock) return
      const newBlockId = newAgentResultBlockId(documentBlockIds())
      const mentionId = randomUuid()
      const label = (detail.agentName || t('agentTaskAgentFallback'))
        .trim()
        .slice(0, AGENT_MENTION_LABEL_MAX_LENGTH)
      try {
        editor.insertBlocks(
          [
            {
              id: newBlockId,
              type: 'paragraph',
              content: [
                {
                  type: AGENT_MENTION_TYPE,
                  props: {
                    agentId: detail.agentId,
                    mentionId,
                    label,
                  },
                },
                ' ',
              ],
            } as never,
          ],
          targetBlock,
          'after',
        )
        onChange?.(editor.document as Record<string, unknown>[])
        editor.setTextCursorPosition(newBlockId, 'end')
        editor.focus()
      } catch {
        toast.error(t('agentMentionInsertFailed'))
      }
    }
    window.addEventListener('colsland-agent-task-followup', onFollowUp)
    return () => window.removeEventListener('colsland-agent-task-followup', onFollowUp)
  }, [editor, editable, historyOpen, documentBlockIds, onChange, t])

  React.useEffect(() => {
    const root = editor.domElement
    if (!root) return
    const onClick = (event: MouseEvent) => {
      const toggle = agentMentionModeToggleRequest(event.target)
      if (toggle) {
        if (!editable || historyOpen) return
        event.preventDefault()
        event.stopPropagation()
        if (forceNewMentionIdsRef.current.has(toggle.mentionId)) {
          forceNewMentionIdsRef.current.delete(toggle.mentionId)
        } else {
          forceNewMentionIdsRef.current.add(toggle.mentionId)
        }
        decorateMentionsRef.current?.()
        return
      }
      const request = agentMentionRunRequest(event.target)
      if (!request || !editable || historyOpen || mentionPendingRef.current) return
      event.preventDefault()
      event.stopPropagation()
      if (!projectId) {
        toast.error(t('agentRunUnavailable'))
        return
      }
      const blockId = (event.target as HTMLElement | null)
        ?.closest<HTMLElement>('[data-node-type="blockContainer"]')
        ?.getAttribute('data-id')
      if (!blockId || !editor.getBlock(blockId)) {
        toast.error(t('agentRunFailed'))
        return
      }
      void submitAgentRun({ ...request, blockId })
    }
    root.addEventListener('click', onClick, true)
    return () => root.removeEventListener('click', onClick, true)
  }, [editor, editable, historyOpen, projectId, submitAgentRun, t])


  const MentionSuggestionMenu = React.useMemo(() => {
    const Menu = (props: SuggestionMenuProps<MentionSuggestionItem>) => {
      const Components = useComponentsContext()!
      const { items, loadingState, selectedIndex, onItemClick } = props
      const meta = React.useSyncExternalStore(
        subscribeMentionMenuMeta,
        getMentionMenuMeta,
        getMentionMenuMeta,
      )
      const footerRef = React.useRef<HTMLDivElement | null>(null)
      React.useEffect(() => {
        if (!meta.hasMore || meta.loadingMore || meta.loadMoreError) return
        const menu = footerRef.current?.closest<HTMLElement>('.bn-suggestion-menu')
        if (!menu) return
        const onScroll = () => {
          if (menu.scrollHeight <= menu.clientHeight) return
          if (menu.scrollTop + menu.clientHeight >= menu.scrollHeight - 24) {
            void loadMoreMentionCandidates()
          }
        }
        menu.addEventListener('scroll', onScroll, { passive: true })
        return () => menu.removeEventListener('scroll', onScroll)
      }, [meta.hasMore, meta.loadingMore, meta.loadMoreError])
      const loading =
        loadingState === 'loading-initial' ||
        (loadingState === 'loading' && items.length === 0)
      const renderedItems: React.ReactNode[] = []
      let currentGroup: string | undefined
      items.forEach((item, index) => {
        if (item.group !== currentGroup) {
          currentGroup = item.group
          renderedItems.push(
            <Components.SuggestionMenu.Label
              key={`group:${currentGroup}`}
              className="bn-suggestion-menu-label"
            >
              {currentGroup}
            </Components.SuggestionMenu.Label>,
          )
        }
        renderedItems.push(
          <Components.SuggestionMenu.Item
            key={`${item.kind}:${item.id}`}
            id={`bn-suggestion-menu-item-${index}`}
            className="bn-suggestion-menu-item"
            isSelected={index === selectedIndex}
            onClick={() => onItemClick?.(item)}
            item={item}
          />,
        )
      })
      return (
        <Components.SuggestionMenu.Root
          id="bn-suggestion-menu"
          className="bn-suggestion-menu colsland-mention-menu"
        >
          {renderedItems}
          {!loading && items.length === 0 && (
            <Components.SuggestionMenu.EmptyItem className="bn-suggestion-menu-item">
              {meta.searchError
                ? t('mentionSearchFailed')
                : t('mentionNoResults')}
            </Components.SuggestionMenu.EmptyItem>
          )}
          {loading && (
            <Components.SuggestionMenu.Loader className="bn-suggestion-menu-loader" />
          )}
          {meta.hasMore && (
            <div ref={footerRef} className="colsland-mention-menu-footer">
              <span className="colsland-mention-menu-hint">
                {t('mentionFilterHint')}
              </span>
              <button
                type="button"
                className="colsland-mention-menu-more"
                disabled={meta.loadingMore}
                onMouseDown={event => event.preventDefault()}
                onClick={() => void loadMoreMentionCandidates()}
              >
                {meta.loadingMore
                  ? t('mentionLoadingMore')
                  : meta.loadMoreError
                    ? t('mentionLoadMoreFailed')
                    : t('mentionLoadMore')}
              </button>
            </div>
          )}
        </Components.SuggestionMenu.Root>
      )
    }
    return Menu
  }, [
    subscribeMentionMenuMeta,
    getMentionMenuMeta,
    loadMoreMentionCandidates,
    t,
  ])

  React.useEffect(() => {
    // Read-only previews must not fetch media metadata or bytes.
    setMediaReadOnly(!editable || historyOpen)
    return () => setMediaReadOnly(false)
  }, [editable, historyOpen])

  // BlockNote only ships CSS for its named palette; register hex inline
  // colors and add a custom picker to the built-in color popover.
  React.useEffect(() => {
    const root = editor.domElement
    if (!root) return
    const stopStyles = installInlineColorStyles(root)
    const stopPicker = editable && !historyOpen
      ? installCustomColorPicker(
          (kind, hex) => {
            editor.addStyles(
              kind === 'text'
                ? { textColor: hex as never }
                : { backgroundColor: hex as never },
            )
            editor.focus()
          },
          {
            custom: t('colorCustom'),
            shortCustom: t('colorCustomShort'),
            text: t('colorText'),
            background: t('colorBackground'),
          },
          kind => {
            const color = editor.getActiveStyles()[
              kind === 'text' ? 'textColor' : 'backgroundColor'
            ]
            return typeof color === 'string' ? color : undefined
          },
        )
      : null
    return () => {
      stopStyles()
      stopPicker?.()
    }
  }, [editor, editable, historyOpen, t])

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
        let authors: unknown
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
    // History is another fork of the same editor; it cannot open while the
    // mention preview owns that fork.
    if (mentionPendingRef.current) return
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

  React.useEffect(() => {
    if (!collaboration || !versioning) return
    onHistoryAction?.(openHistory)
    return () => onHistoryAction?.(null)
  }, [collaboration, versioning, openHistory, onHistoryAction])

  const dropRef = React.useRef<HTMLDivElement | null>(null)
  const [contextMenu, setContextMenu] =
    React.useState<EditorContextMenuState>(EMPTY_CONTEXT_MENU)
  const selectionRangeRef = React.useRef<Range | null>(null)
  const selectionPositionsRef = React.useRef<{ from: number; to: number } | null>(null)

  const handleContextMenu = React.useCallback(
    (event: React.MouseEvent<HTMLDivElement>) => {
      const target = event.target as HTMLElement | null
      if (target?.closest('.colsland-math-editor, [data-agent-task-menu="true"]')) return
      event.preventDefault()
      const rowItem =
        target?.closest<HTMLElement>('[data-media-row-item="true"]') ?? null
      let media: EditorContextMenuState['media']
      let embedUrl = ''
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
        embedUrl =
          embedSourceFromBlock(
            target?.closest<HTMLElement>('[data-content-type="embed"]') ?? null,
          ) ?? ''
      }
      const math = mathTargetFromElement(target)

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

      const blockId = contextBlockId(target)
      setContextMenu({
        kind: math
          ? 'math'
          : media
            ? 'media'
            : embedUrl
              ? 'embed'
              : hasSelection
                ? 'text'
                : 'general',
        media,
        math,
        embedUrl,
        rowItem,
        blockId,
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
    const range = selectionRangeRef.current
    if (!range) return
    const root = dropRef.current ?? document.body
    const text = rangeContainsMath(range, root)
      ? markdownTextFromRange(range, root)
      : range.cloneContents().textContent ?? ''
    if (text) void navigator.clipboard.writeText(text).catch(() => undefined)
  }, [])

  const pasteText = React.useCallback(async () => {
    try {
      const text = await navigator.clipboard.readText()
      if (!text) return
      restoreSelection()
      if (!insertMathMarkdown(editor, text)) {
        editor.insertInlineContent(text)
      }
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

  const editEmbed = React.useCallback(
    (blockId: string | null) => {
      if (!blockId) return
      // The embed view owns its editing state; signal it through the block DOM.
      editor.domElement
        ?.querySelector<HTMLElement>(
          `[data-node-type="blockContainer"][data-id="${CSS.escape(blockId)}"] [data-content-type="embed"] .colsland-embed-root`,
        )
        ?.dispatchEvent(new CustomEvent('colsland-embed-edit'))
    },
    [editor],
  )

  const editMath = React.useCallback(() => {
    if (!contextMenu.math) return
    requestMathEdit(contextMenu.math.element)
  }, [contextMenu.math])

  const copyMath = React.useCallback(() => {
    if (!contextMenu.math) return
    const markdown = formatMathMarkdown(
      contextMenu.math.type,
      contextMenu.math.latex,
    )
    void navigator.clipboard.writeText(markdown).catch(() => undefined)
  }, [contextMenu.math])

  const deleteMath = React.useCallback(() => {
    const math = contextMenu.math
    if (!math) return
    if (math.type === MATH_BLOCK_TYPE) {
      deleteContextBlock(contextMenu.blockId)
      return
    }
    const view = editor.prosemirrorView
    if (!view) return
    try {
      const pos = view.posAtDOM(math.element, 0)
      let targetPos = pos
      let node = view.state.doc.nodeAt(targetPos)
      if (node?.type.name !== MATH_INLINE_TYPE) {
        targetPos = pos - 1
        node = targetPos >= 0 ? view.state.doc.nodeAt(targetPos) : null
      }
      if (!node || node.type.name !== MATH_INLINE_TYPE) return
      view.dispatch(view.state.tr.delete(targetPos, targetPos + node.nodeSize))
      editor.focus()
    } catch {
      // The DOM node may already be detached after a remote deletion.
    }
  }, [contextMenu.blockId, contextMenu.math, deleteContextBlock, editor])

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
      if (!editable) return
      const target = event.target as HTMLElement | null
      // The embed block's URL input extracts the iframe source itself.
      if (target?.closest('input, textarea')) return
      const files = Array.from(event.clipboardData?.files ?? [])
      if (files.length >= 2) {
        event.preventDefault()
        event.stopPropagation()
        void insertMediaRowFromFiles(
          editor,
          files,
          editor.getTextCursorPosition().block as unknown as TargetBlock,
        )
        return
      }
      // A copied "<iframe ...>" tag becomes an embed block pointing at its src.
      if (insertPastedEmbed(editor, event.clipboardData)) {
        event.preventDefault()
        event.stopPropagation()
        return
      }
      // A bare URL on an empty line becomes an embed too, instead of the
      // editor's default inline link chip.
      if (insertPastedUrl(editor, event.clipboardData)) {
        event.preventDefault()
        event.stopPropagation()
      }
    }

    element.addEventListener('drop', onDrop, true)
    element.addEventListener('paste', onPaste, true)
    return () => {
      element.removeEventListener('drop', onDrop, true)
      element.removeEventListener('paste', onPaste, true)
    }
  }, [editor, editable, projectId])

  React.useEffect(() => {
    const element = dropRef.current
    if (!element || !editable) return

    const onMathPaste = (event: ClipboardEvent) => {
      if (event.defaultPrevented) return
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea')) return
      if (!insertPastedMath(editor, event.clipboardData)) return
      event.preventDefault()
      event.stopPropagation()
    }
    const onMathDoubleClick = (event: MouseEvent) => {
      const target = event.target as Element | null
      if (target?.closest('input, textarea')) return
      const math = mathTargetFromElement(target)
      if (!math) return
      event.preventDefault()
      event.stopPropagation()
      requestMathEdit(math.element)
    }

    element.addEventListener('paste', onMathPaste, true)
    element.addEventListener('dblclick', onMathDoubleClick, true)
    return () => {
      element.removeEventListener('paste', onMathPaste, true)
      element.removeEventListener('dblclick', onMathDoubleClick, true)
    }
  }, [editor, editable])

  React.useEffect(() => {
    const doc = collaboration?.ydoc
    if (!doc || !projectId) return
    let lastActivity = 0
    const signal = (mentionId: string, kind: 'activity' | 'release') => {
      const send = async () => {
        for (let attempt = 0; attempt < (kind === 'release' ? 5 : 1); attempt++) {
          if (kind === 'release' && !await collaboration?.mentionBarrier?.(mentionId)) return
          try {
            await colslandApi.signalDocumentMention(projectId, documentId, mentionId, kind)
            return
          } catch (error) {
            if (kind === 'release' && error instanceof ApiError && error.code === 6722 && attempt < 4) {
              const { promise, resolve } = Promise.withResolvers<void>()
              window.setTimeout(resolve, 200)
              await promise
            } else {
              return
            }
          }
        }
      }
      void send()
    }
    const onSelection = () => {
      if (mentionPendingRef.current) return
      if (!editor.isFocused()) return
      const currentBlock = editor.getTextCursorPosition().block.id
      for (const [mentionId, blockId] of pendingMentionBlocksRef.current) {
        if (blockId !== currentBlock) {
          pendingMentionBlocksRef.current.delete(mentionId)
          signal(mentionId, 'release')
        }
      }
    }
    checkMentionBlocksRef.current = onSelection
    const onUpdate = (_update: Uint8Array, _origin: unknown, _doc: Y.Doc, transaction: Y.Transaction) => {
      if (!transaction.local || !editor.isFocused() || mentionPendingRef.current) return
      const now = Date.now()
      if (now - lastActivity < 1000) return
      const blockId = editor.getTextCursorPosition().block.id
      for (const [mentionId, ownerBlock] of pendingMentionBlocksRef.current) {
        if (blockId === ownerBlock) signal(mentionId, 'activity')
      }
      lastActivity = now
    }
    const unsubscribeSelection = editor.onSelectionChange(onSelection)
    doc.on('update', onUpdate)
    return () => {
      checkMentionBlocksRef.current = () => undefined
      unsubscribeSelection()
      doc.off('update', onUpdate)
    }
  }, [collaboration, documentId, editor, projectId])

  React.useEffect(() => {
    const updateFocusedBlock = () => {
      const view = editor.prosemirrorView
      const focused = editor.isFocused()
      if (focusHighlight.key.getState(view.state) !== focused) {
        view.dispatch(view.state.tr.setMeta(focusHighlight.key, focused))
      }
    }
    const unsubscribeFocus = editor.onFocusChange(updateFocusedBlock)
    updateFocusedBlock()
    return unsubscribeFocus
  }, [editor, focusHighlight])

  // Undo/redo must not depend on which element currently holds focus: menus
  // and the embed URL field are portaled/focusable siblings of the editable
  // area. Listen at window level and only claim events aimed at the editor (or
  // at <body> when focus was lost), never at inputs, dialogs or other panels.
  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || !editor.isEditable) {
        return
      }
      const key = event.key.toLowerCase()
      if (key !== 'z' && key !== 'y') return
      if (mentionPendingRef.current) {
        // Undoing inside the fork would hide a mention that was already sent
        // for confirmation, so the pending window is not undoable.
        event.preventDefault()
        event.stopPropagation()
        return
      }
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea, select, [role="dialog"]')) return
      const active = document.activeElement as HTMLElement | null
      const inEditor =
        !active ||
        active === document.body ||
        (editor.domElement?.contains(active) ?? false) ||
        target?.closest('[data-slot="context-menu-content"]') ||
        active.closest('.bn-side-menu')
      if (!inEditor) return
      event.preventDefault()
      event.stopPropagation()
      const manager = manualUndoRef.current
      const redo = key === 'y' || event.shiftKey
      if (manager) {
        if (redo) manager.redo()
        else manager.undo()
      } else if (redo) {
        editor.redo()
      } else {
        editor.undo()
      }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [editor])

  return (
    <ContextMenu
      onOpenChange={open => {
        if (open) return
        const active = document.activeElement
        // Right-clicking a block closes the menu onto <body>; hand focus back
        // so document shortcuts keep working.
        if (
          !active ||
          active === document.body ||
          active.closest(
            '[data-slot="context-menu-content"], [data-slot="context-menu-sub-content"]',
          )
        ) {
          editor.focus()
        }
      }}
    >
      <ContextMenuTrigger render={<div />}>
        <div
          ref={dropRef}
          onContextMenuCapture={handleContextMenu}
          onClickCapture={event => showMentionCardFor(event.target)}
          onPointerMoveCapture={event => {
            const block = (event.target as HTMLElement | null)?.closest<HTMLElement>(
              '[data-node-type="blockContainer"]',
            )
            if (block?.dataset.id) hoveredBlockIdRef.current = block.dataset.id
          }}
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
            {mentionPending && (
              <div role="status" className="colsland-mention-feedback">
                {t('mentionSubmitting')}
              </div>
            )}
            <BlockNoteView
              key={`${documentId}-${locale}`}
              className="colsland-rich-editor"
              editor={editor}
              editable={editable}
              theme={resolvedTheme === 'dark' ? 'dark' : 'light'}
              slashMenu={false}
              sideMenu={false}
              onChange={() => {
                // The derived snapshot must not record a mention the server
                // has not confirmed; it is re-emitted after the ACK (or the
                // rollback) settles.
                if (mentionPendingRef.current) return
                onChange?.(editor.document as Record<string, unknown>[])
              }}
            >
              <SuggestionMenuController
                triggerCharacter="/"
                getItems={async query => filterSuggestionItems(slashMenuItems, query)}
              />
              {mentionEnabled && (
                <SuggestionMenuController
                  triggerCharacter="@"
                  shouldOpen={shouldOpenMention}
                  getItems={getMentionItems}
                  suggestionMenuComponent={MentionSuggestionMenu}
                  onItemClick={handleMentionSelect}
                />
              )}
              {mentionEnabled && (
                <MentionMenuEscape onClose={handleMentionMenuClose} />
              )}
              <SideMenuController sideMenu={SideMenuWithActions} />
            </BlockNoteView>
          </div>
          {mentionCard &&
            createPortal(
              <div
                ref={mentionCardRef}
                role="dialog"
                aria-label={mentionCard.label}
                className="fixed z-[90] w-[236px] rounded-xl border bg-popover p-3 text-popover-foreground shadow-lg"
                style={{ top: mentionCard.top, left: mentionCard.left }}
              >
                <MemberCardContent
                  name={mentionCard.label}
                  avatarUrl={mentionCard.avatarUrl}
                  affiliation={mentionCardAffiliation}
                  sending={mentionCard.sending}
                  canMessage={Boolean(projectTeamId && currentUserId && mentionCard.userId !== currentUserId)}
                  onSend={() => void startMentionConversation()}
                  sendLabel={t('mentionCardSendMessage')}
                  sendingLabel={t('mentionCardSending')}
                />
              </div>,
              document.body,
            )}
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
          {contextMenu.kind === 'math' && contextMenu.math && (
            <>
              {canEditDocument && (
                <ContextMenuItem onClick={editMath}>
                  <Pencil aria-hidden="true" />
                  {t('mathEdit')}
                </ContextMenuItem>
              )}
              <ContextMenuItem onClick={copyMath}>
                <Copy aria-hidden="true" />
                {t('mathCopy')}
              </ContextMenuItem>
              {canEditDocument && (
                <>
                  <ContextMenuSeparator />
                  <ContextMenuItem
                    variant="destructive"
                    onClick={deleteMath}
                  >
                    <Trash2 aria-hidden="true" />
                    {contextMenu.math.type === MATH_BLOCK_TYPE
                      ? t('deleteBlock')
                      : t('deleteText')}
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
          {contextMenu.kind === 'embed' && (
            <>
              <ContextMenuItem
                onClick={() => {
                  if (!contextMenu.embedUrl) return
                  window.open(contextMenu.embedUrl, '_blank', 'noopener,noreferrer')
                }}
              >
                <ExternalLink aria-hidden="true" />
                {t('openLink')}
              </ContextMenuItem>
              {canEditDocument && contextMenu.blockId && (
                <ContextMenuItem onClick={() => editEmbed(contextMenu.blockId)}>
                  <Pencil aria-hidden="true" />
                  {t('editLink')}
                </ContextMenuItem>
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
