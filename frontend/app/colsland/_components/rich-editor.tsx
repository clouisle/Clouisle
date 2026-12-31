'use client'

import * as React from 'react'
import { createPortal } from 'react-dom'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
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
  setAgentMentionLabels,
  type AgentMentionRunRequest,
} from '@/lib/collab/agent-mention'
import { AgentComposerBar } from './agent-composer-bar'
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
  resolveBlockAlign,
  type BlockAlign,
} from '@/lib/collab/media-view'
import {
  notifyMediaUploaded,
  setMediaUploadListener,
  uploadErrorMessage,
  uploadProjectMedia,
} from '@/lib/collab/media-upload'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { toast } from 'sonner'
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  Bold,
  Check,
  ChevronDown,
  ClipboardPaste,
  Copy,
  CopyPlus,
  Download,
  ExternalLink,
  Eye,
  Globe,
  GripVertical,
  Italic,
  Palette,
  Pencil,
  RotateCcw,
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
  ContextMenuRadioGroup,
  ContextMenuRadioItem,
  ContextMenuSeparator,
  ContextMenuShortcut,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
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
const ALIGNABLE_MEDIA_TYPES = new Set(['image', 'video', 'audio', 'embed'])
const MEDIA_ASSET_BLOCK_TYPES = new Set(['image', 'video', 'audio', 'file'])

function extractBlockAsset(
  block: { type?: string; props?: Record<string, unknown> } | undefined,
): { assetId: string; name: string } | null {
  if (!block?.type || !MEDIA_ASSET_BLOCK_TYPES.has(block.type) || !block.props) {
    return null
  }
  const assetId = typeof block.props.assetId === 'string' ? block.props.assetId.trim() : ''
  if (!assetId) return null
  const name = typeof block.props.name === 'string' && block.props.name.trim()
    ? block.props.name.trim()
    : block.type
  return { assetId, name }
}

const BLOCK_TYPE_LABEL_KEYS: Record<string, string> = {
  paragraph: 'blockTypeParagraph',
  heading: 'blockTypeHeading',
  quote: 'blockTypeQuote',
  bulletListItem: 'blockTypeBulletList',
  numberedListItem: 'blockTypeNumberedList',
  checkListItem: 'blockTypeCheckList',
  codeBlock: 'blockTypeCodeBlock',
  table: 'blockTypeTable',
  image: 'blockTypeImage',
  video: 'blockTypeVideo',
  audio: 'blockTypeAudio',
  file: 'blockTypeFile',
  embed: 'blockTypeEmbed',
  mathBlock: 'blockTypeMath',
}

function hasResettableFormatting(
  block: { type?: string; props?: Record<string, unknown> } | undefined,
): boolean {
  const props = block?.props
  if (!props) return false
  if (typeof props.textColor === 'string' && props.textColor && props.textColor !== 'default') return true
  if (typeof props.backgroundColor === 'string' && props.backgroundColor && props.backgroundColor !== 'default') return true
  if (typeof props.customTextColor === 'string' && props.customTextColor) return true
  if (typeof props.customBackgroundColor === 'string' && props.customBackgroundColor) return true
  if (props.previewCentered === true) return true
  if (props.previewAlign === 'center' || props.previewAlign === 'right') return true
  if (props.textAlignment === 'center' || props.textAlignment === 'right' || props.textAlignment === 'justify') return true
  return false
}

function extractBlockCopyText(
  block: { content?: unknown; props?: Record<string, unknown> } | undefined,
): string {
  if (!block) return ''
  if (Array.isArray(block.content)) {
    const joined = block.content
      .map(item => {
        if (typeof item === 'object' && item !== null && 'text' in item) {
          return typeof item.text === 'string' ? item.text : ''
        }
        return ''
      })
      .join('')
      .trim()
    if (joined) return joined
  }
  const url = block.props?.url
  if (typeof url === 'string' && url.trim()) return url.trim()
  return ''
}

function getBlockAlign(
  block: { type?: string; props?: Record<string, unknown> } | undefined,
): { kind: 'media' | 'text'; value: BlockAlign } | null {
  if (!block?.props) return null
  if (block.type && ALIGNABLE_MEDIA_TYPES.has(block.type)) {
    return {
      kind: 'media',
      value: resolveBlockAlign(
        block.props.previewAlign,
        block.props.previewCentered === true,
      ),
    }
  }
  if ('textAlignment' in block.props) {
    const raw = block.props.textAlignment
    const value: BlockAlign =
      raw === 'center' || raw === 'right' ? raw : 'left'
    return { kind: 'text', value }
  }
  return null
}

function AlignmentRow({
  value,
  labels,
  onSelect,
}: {
  value: BlockAlign
  labels: { title: string; left: string; center: string; right: string }
  onSelect: (next: BlockAlign) => void
}) {
  const [open, setOpen] = React.useState(false)
  const TriggerIcon =
    value === 'center' ? AlignCenter : value === 'right' ? AlignRight : AlignLeft
  const options: { key: BlockAlign; label: string; Icon: typeof AlignLeft }[] = [
    { key: 'left', label: labels.left, Icon: AlignLeft },
    { key: 'center', label: labels.center, Icon: AlignCenter },
    { key: 'right', label: labels.right, Icon: AlignRight },
  ]
  return (
    <div className="colsland-alignment-row" role="group" aria-label={labels.title}>
      <button
        type="button"
        className="flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-popover-foreground outline-hidden select-none hover:bg-accent hover:text-accent-foreground"
        aria-expanded={open}
        onMouseDown={event => event.preventDefault()}
        onClick={event => {
          event.preventDefault()
          event.stopPropagation()
          setOpen(current => !current)
        }}
      >
        <TriggerIcon
          aria-hidden="true"
          className="size-4 shrink-0 text-muted-foreground"
        />
        <span className="flex-1">{labels.title}</span>
        <ChevronDown
          aria-hidden="true"
          className={`size-4 text-muted-foreground transition-transform ${
            open ? 'rotate-180' : ''
          }`}
        />
      </button>
      {open && (
        <div
          className="space-y-0.5 px-2 pb-1.5 pt-0.5"
          onPointerDown={event => event.stopPropagation()}
          onClick={event => event.stopPropagation()}
        >
          {options.map(({ key, label, Icon }) => (
            <button
              key={key}
              type="button"
              aria-label={label}
              aria-pressed={value === key}
              className={`flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-hidden select-none transition-colors ${
                value === key
                  ? 'bg-accent font-medium text-accent-foreground'
                  : 'text-popover-foreground hover:bg-accent hover:text-accent-foreground'
              }`}
              onMouseDown={event => event.preventDefault()}
              onClick={event => {
                event.preventDefault()
                event.stopPropagation()
                onSelect(key)
              }}
            >
              <Icon className="size-4 shrink-0" aria-hidden="true" />
              <span className="flex-1 text-left">{label}</span>
              {value === key && (
                <Check className="size-4 shrink-0" aria-hidden="true" />
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function ContextAlignmentSubmenu({
  value,
  labels,
  onSelect,
}: {
  value: BlockAlign
  labels: { title: string; left: string; center: string; right: string }
  onSelect: (next: BlockAlign) => void
}) {
  const TriggerIcon =
    value === 'center' ? AlignCenter : value === 'right' ? AlignRight : AlignLeft
  return (
    <ContextMenuSub>
      <ContextMenuSubTrigger className="gap-2">
        <TriggerIcon aria-hidden="true" />
        {labels.title}
      </ContextMenuSubTrigger>
      <ContextMenuSubContent>
        <ContextMenuRadioGroup
          value={value}
          onValueChange={next => {
            if (next === 'left' || next === 'center' || next === 'right') {
              onSelect(next)
            }
          }}
        >
          <ContextMenuRadioItem value="left" className="gap-2">
            <AlignLeft className="size-4" aria-hidden="true" />
            {labels.left}
          </ContextMenuRadioItem>
          <ContextMenuRadioItem value="center" className="gap-2">
            <AlignCenter className="size-4" aria-hidden="true" />
            {labels.center}
          </ContextMenuRadioItem>
          <ContextMenuRadioItem value="right" className="gap-2">
            <AlignRight className="size-4" aria-hidden="true" />
            {labels.right}
          </ContextMenuRadioItem>
        </ContextMenuRadioGroup>
      </ContextMenuSubContent>
    </ContextMenuSub>
  )
}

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
        className="flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-popover-foreground outline-hidden select-none hover:bg-accent hover:text-accent-foreground"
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
          className="size-4 shrink-0 text-muted-foreground"
        />
        <span className="flex-1">{labels.title}</span>
        <ChevronDown
          aria-hidden="true"
          className={`size-4 text-muted-foreground transition-transform ${
            open ? 'rotate-180' : ''
          }`}
        />
      </button>
      {open && (
        <div
          className="colsland-color-palette space-y-2 px-2 pb-2 pt-1"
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
                  <Tooltip key={color}>
                    <TooltipTrigger
                      render={
                        <button
                          type="button"
                          aria-label={color}
                          className={`size-5 rounded border border-border ${
                            section.value === color ? 'ring-2 ring-primary ring-offset-1' : ''
                          }`}
                          style={{ backgroundColor: color }}
                          onMouseDown={event => event.preventDefault()}
                          onClick={() => setColor(section.key, color)}
                        />
                      }
                    />
                    <TooltipContent>{color}</TooltipContent>
                  </Tooltip>
                ))}
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <label
                        className="relative inline-flex size-5 cursor-pointer items-center justify-center rounded border border-dashed border-border text-xs text-muted-foreground"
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
                    }
                  />
                  <TooltipContent>{labels.custom}</TooltipContent>
                </Tooltip>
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
  const blockId = useExtensionState(SideMenuExtension, {
    selector: state => state?.blockId,
  })
  if (blockId === undefined) return null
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
          onDragStart={event => sideMenu.blockDragStart(event, blockId)}
          onDragEnd={sideMenu.blockDragEnd}
          className="bn-button"
          icon={<GripVertical size={15} data-test="dragHandle" />}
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
        const update = await uploadProjectMedia(projectId, file, documentId)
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
  const subscribeHistoryDiff = React.useCallback(
    (listener: () => void) => historyDiffBridge.subscribe(listener),
    [historyDiffBridge],
  )
  const getHistorySession = React.useCallback(
    () => historyDiffBridge.getSession(),
    [historyDiffBridge],
  )
  const historySession = React.useSyncExternalStore(
    subscribeHistoryDiff,
    getHistorySession,
    getHistorySession,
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
    // Keep one clean set of Heading 1/2/3 entries that automatically support
    // collapsing whenever they have nested child blocks (no duplicate "Toggle
    // heading" feature blocks in the slash menu).
    const defaults = getDefaultReactSlashMenuItems(editor)
      .filter(item => {
        const key = (item as { key?: string }).key ?? ''
        if (key === 'heading' || key === 'heading_2' || key === 'heading_3') {
          return false
        }
        return !/^(?:一级标题|二级标题|三级标题|Heading\s+[123])$/i.test(item.title)
      })
      .map(item => {
        const cleaned = item.title.replace(/^(?:可折叠(?:的)?|Toggle\s+)/i, '')
        return cleaned === item.title ? item : { ...item, title: cleaned }
      })
    return [embed, ...defaults]
  }, [editor, t])

  // The side (drag-handle) menu has no block prop; track the last block the
  // pointer was over so its items can act on that block.
  const hoveredBlockIdRef = React.useRef<string | null>(null)

  const applyBlockAlign = React.useCallback(
    (blockId: string | null | undefined, next: BlockAlign) => {
      if (!blockId) return
      const target = editor.getBlock(blockId)
      const info = getBlockAlign(
        target as { type?: string; props?: Record<string, unknown> } | undefined,
      )
      if (!info) return
      manualUndoRef.current?.stopCapturing()
      if (info.kind === 'media') {
        editor.updateBlock(blockId, {
          props: {
            previewAlign: next,
            previewCentered: next === 'center',
          } as never,
        })
      } else {
        editor.updateBlock(blockId, {
          props: { textAlignment: next } as never,
        })
      }
      editor.focus()
    },
    [editor],
  )

  const resetBlockFormatting = React.useCallback(
    (blockId: string | null | undefined) => {
      if (!blockId) return
      const target = editor.getBlock(blockId) as
        | { type?: string; props?: Record<string, unknown> }
        | undefined
      if (!target?.props) return
      const nextProps: Record<string, unknown> = {}
      if ('textColor' in target.props) nextProps.textColor = 'default'
      if ('backgroundColor' in target.props) nextProps.backgroundColor = 'default'
      if ('customTextColor' in target.props) nextProps.customTextColor = ''
      if ('customBackgroundColor' in target.props) nextProps.customBackgroundColor = ''
      if ('textAlignment' in target.props) nextProps.textAlignment = 'left'
      if ('previewAlign' in target.props) nextProps.previewAlign = 'left'
      if ('previewCentered' in target.props) nextProps.previewCentered = false
      if (Object.keys(nextProps).length === 0) return
      manualUndoRef.current?.stopCapturing()
      editor.updateBlock(blockId, { props: nextProps as never })
      editor.focus()
    },
    [editor],
  )

  const duplicateBlock = React.useCallback(
    (blockId: string | null | undefined) => {
      if (!blockId) return
      const target = editor.getBlock(blockId)
      if (!target) return
      manualUndoRef.current?.stopCapturing()
      const clone: PartialBlock<typeof editor.schema.blockSchema, typeof editor.schema.inlineContentSchema, typeof editor.schema.styleSchema> = {
        type: target.type,
        props: { ...(target.props as Record<string, unknown>) } as never,
        ...(target.content !== undefined ? { content: target.content as never } : {}),
        ...(target.children && target.children.length > 0
          ? { children: target.children as never }
          : {}),
      }
      editor.insertBlocks([clone as never], target, 'after')
      editor.focus()
    },
    [editor],
  )

  const alignLabels = React.useMemo(
    () => ({
      title: t('alignment'),
      left: t('alignLeft'),
      center: t('alignCenter'),
      right: t('alignRight'),
    }),
    [t],
  )

  const [pendingMediaDelete, setPendingMediaDelete] = React.useState<{
    blockIds: string[]
    assetId: string
    name: string
    otherDocumentCount: number
  } | null>(null)
  const [mediaDeleteBusy, setMediaDeleteBusy] = React.useState(false)

  const requestDeleteBlocks = React.useCallback(
    (targets: Block<typeof editor.schema.blockSchema, typeof editor.schema.inlineContentSchema, typeof editor.schema.styleSchema>[]) => {
      if (targets.length === 0) return
      if (targets.length === 1 && projectId) {
        const asset = extractBlockAsset(
          targets[0] as { type?: string; props?: Record<string, unknown> },
        )
        if (asset) {
          const targetId = targets[0].id
          void (async () => {
            let otherDocumentCount = 0
            try {
              const usage = await colslandApi.getAssetUsage(projectId, asset.assetId)
              otherDocumentCount = (usage?.documents ?? []).filter(
                doc => doc.id !== documentId,
              ).length
            } catch {
              otherDocumentCount = 0
            }
            setPendingMediaDelete({
              blockIds: [targetId],
              assetId: asset.assetId,
              name: asset.name,
              otherDocumentCount,
            })
          })()
          return
        }
      }
      manualUndoRef.current?.stopCapturing()
      editor.removeBlocks(targets)
      editor.focus()
    },
    [documentId, editor, projectId],
  )

  const confirmDeleteBlock = React.useCallback(
    async (alsoDeleteFile: boolean) => {
      if (!pendingMediaDelete) return
      const { blockIds, assetId } = pendingMediaDelete
      const targets = blockIds
        .map(id => editor.getBlock(id))
        .filter((item): item is NonNullable<typeof item> => Boolean(item))
      setMediaDeleteBusy(true)
      try {
        if (targets.length > 0) {
          manualUndoRef.current?.stopCapturing()
          editor.removeBlocks(targets)
        }
        if (alsoDeleteFile && projectId) {
          await colslandApi.deleteAsset(projectId, assetId)
          notifyMediaUploaded()
        }
        setPendingMediaDelete(null)
        editor.focus()
      } catch (error) {
        toast.error(uploadErrorMessage(error, t('deleteBlock')))
      } finally {
        setMediaDeleteBusy(false)
      }
    },
    [editor, pendingMediaDelete, projectId, t],
  )

  const SideMenuWithActions = React.useMemo(() => {
    const CustomDragHandleMenu = () => {
      const blockId = hoveredBlockIdRef.current
      const block = blockId ? editor.getBlock(blockId) : undefined
      const blockLike = block as
        | { type?: string; content?: unknown; props?: Record<string, unknown> }
        | undefined
      const alignInfo = getBlockAlign(blockLike)
      const canReset = hasResettableFormatting(blockLike)
      const blockTypeKey = block?.type
        ? BLOCK_TYPE_LABEL_KEYS[block.type] ?? 'blockTypeDefault'
        : 'blockTypeDefault'
      const blockTypeLabel = t(blockTypeKey as never)
      const dragLabels = editor.dictionary?.drag_handle
      const copyTextValue = extractBlockCopyText(blockLike)
      const copyBlockContent = () => {
        if (!copyTextValue) return
        void navigator.clipboard?.writeText(copyTextValue).catch(() => undefined)
      }
      const removeBlock = () => {
        if (!blockId) return
        const target = editor.getBlock(blockId)
        if (!target) return
        const selected = editor.getSelection()?.blocks
        const targets =
          selected && selected.some(item => item.id === target.id)
            ? selected
            : [target]
        requestDeleteBlocks(targets)
      }
      const deleteLabel = dragLabels?.delete_menuitem ?? t('deleteBlock')
      return (
        <DragHandleMenu>
          <div className="px-2 py-1.5 text-xs font-medium text-muted-foreground">
            {blockTypeLabel}
          </div>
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
          {alignInfo && blockId && (
            <AlignmentRow
              value={alignInfo.value}
              labels={alignLabels}
              onSelect={next => applyBlockAlign(blockId, next)}
            />
          )}
          {canReset && blockId && (
            <button
              type="button"
              className="flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-popover-foreground outline-hidden select-none hover:bg-accent hover:text-accent-foreground"
              onMouseDown={event => event.preventDefault()}
              onClick={event => {
                event.preventDefault()
                event.stopPropagation()
                resetBlockFormatting(blockId)
              }}
            >
              <RotateCcw
                aria-hidden="true"
                className="size-4 shrink-0 text-muted-foreground"
              />
              <span className="flex-1">{t('resetFormatting')}</span>
            </button>
          )}
          <div className="-mx-1 my-1 h-px bg-border" role="separator" />
          {blockId && (
            <button
              type="button"
              className="flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-popover-foreground outline-hidden select-none hover:bg-accent hover:text-accent-foreground"
              onMouseDown={event => event.preventDefault()}
              onClick={event => {
                event.preventDefault()
                event.stopPropagation()
                duplicateBlock(blockId)
              }}
            >
              <CopyPlus
                aria-hidden="true"
                className="size-4 shrink-0 text-muted-foreground"
              />
              <span className="flex-1">{t('duplicateBlock')}</span>
            </button>
          )}
          {copyTextValue && (
            <button
              type="button"
              className="flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-popover-foreground outline-hidden select-none hover:bg-accent hover:text-accent-foreground"
              onMouseDown={event => event.preventDefault()}
              onClick={event => {
                event.preventDefault()
                event.stopPropagation()
                copyBlockContent()
              }}
            >
              <Copy
                aria-hidden="true"
                className="size-4 shrink-0 text-muted-foreground"
              />
              <span className="flex-1">{t('copyText')}</span>
              <span className="ml-auto text-xs tracking-widest text-muted-foreground">
                ⌘C
              </span>
            </button>
          )}
          <div className="-mx-1 my-1 h-px bg-border" role="separator" />
          <button
            type="button"
            className="flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm text-destructive outline-hidden select-none hover:bg-destructive/10 focus:bg-destructive/10 dark:hover:bg-destructive/20"
            onMouseDown={event => event.preventDefault()}
            onClick={removeBlock}
          >
            <Trash2 aria-hidden="true" className="size-4 shrink-0" />
            <span className="flex-1">{deleteLabel}</span>
            <span className="ml-auto text-xs tracking-widest text-muted-foreground">
              Del
            </span>
          </button>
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
  }, [alignLabels, applyBlockAlign, duplicateBlock, editor, requestDeleteBlocks, resetBlockFormatting, t])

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
    if (typeof colslandApi.listAgents !== 'function') {
      setProjectAgents([])
      return
    }
    void colslandApi
      .listAgents(projectId)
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

  interface PrecedingParentMatch {
    taskId: string
    blockId: string
    instruction: string
  }
  type DocTreeBlock = {
    id?: string
    type?: string
    props?: { taskId?: unknown }
    content?: unknown
    children?: DocTreeBlock[]
  }
  const [activeDraftBlockId, setActiveDraftBlockId] = React.useState<string | null>(null)
  const [activeDraftParents, setActiveDraftParents] = React.useState<Map<string, PrecedingParentMatch>>(
    () => new Map(),
  )
  const [composerSubmitting, setComposerSubmitting] = React.useState(false)
  const [composerPos, setComposerPos] = React.useState<{
    top: number
    left: number
    width: number
  } | null>(null)
  const [draftCheckVersion, setDraftCheckVersion] = React.useState(0)

  // Locate a block and its outermost enclosing conversation thread root (if any).
  // A block is inside a thread when an ancestor contains at least one `agentTask` child.
  const findThreadContext = React.useCallback(
    (
      blockId: string,
    ): {
      root: DocTreeBlock | null
      siblings: DocTreeBlock[]
      index: number
    } | null => {
      const hasDirectAgentTask = (node: DocTreeBlock): boolean =>
        Array.isArray(node.children) && node.children.some(child => child.type === 'agentTask')
      const walk = (
        blocks: DocTreeBlock[],
        ancestors: DocTreeBlock[],
      ): { root: DocTreeBlock | null; siblings: DocTreeBlock[]; index: number } | null => {
        for (let i = 0; i < blocks.length; i += 1) {
          const current = blocks[i]
          if (current.id === blockId) {
            const root = ancestors.find(hasDirectAgentTask) ?? null
            return { root, siblings: blocks, index: i }
          }
          if (Array.isArray(current.children) && current.children.length > 0) {
            const found = walk(current.children, [...ancestors, current])
            if (found) return found
          }
        }
        return null
      }
      return walk(editor.document as unknown as DocTreeBlock[], [])
    },
    [editor],
  )

  const inspectDraftAgentBlock = React.useCallback(
    (
      blockId: string | null,
    ): {
      blockId: string
      mentions: AgentMentionRunRequest[]
      instruction: string
      hasInstruction: boolean
    } | null => {
      if (!blockId) return null
      const block = editor.getBlock(blockId) as
        | {
            id?: string
            content?: unknown
            children?: Array<{ type?: string }>
          }
        | undefined
      if (!block) return null
      // Nested reply (outermost thread root or legacy nested follow-up)
      if (Array.isArray(block.children) && block.children.some(child => child.type === 'agentTask')) {
        return null
      }
      // Flat reply inside an existing thread (immediately following sibling is an agentTask)
      const ctx = findThreadContext(blockId)
      if (ctx?.root) {
        for (let j = ctx.index + 1; j < ctx.siblings.length; j += 1) {
          const next = ctx.siblings[j]
          if (next.type === 'agentTask') return null
          if (next.type === 'paragraph') {
            const empty =
              !Array.isArray(next.content) ||
              next.content.every(item => {
                if (typeof item === 'string') return item.trim() === ''
                if (typeof item === 'object' && item !== null && 'type' in item && item.type === 'text' && 'text' in item) {
                  return String(item.text ?? '').trim() === ''
                }
                return false
              })
            if (empty) continue
          }
          break
        }
      }
      if (!Array.isArray(block.content)) return null
      const mentions: AgentMentionRunRequest[] = []
      const seenAgentIds = new Set<string>()
      let instruction = ''
      let startedText = false
      for (const item of block.content) {
        if (!item || typeof item !== 'object') continue
        const entry = item as {
          type?: string
          text?: string
          content?: Array<{ text?: string }>
          props?: { agentId?: unknown; mentionId?: unknown; label?: unknown }
        }
        if (entry.type === AGENT_MENTION_TYPE) {
          const agentId = typeof entry.props?.agentId === 'string' ? entry.props.agentId.trim() : ''
          const mentionId = typeof entry.props?.mentionId === 'string' ? entry.props.mentionId.trim() : ''
          const label = typeof entry.props?.label === 'string' ? entry.props.label.trim() : ''
          if (agentId && mentionId) {
            if (!seenAgentIds.has(agentId)) {
              seenAgentIds.add(agentId)
              mentions.push({ agentId, mentionId, label: label || agentId })
            }
            if (startedText) {
              instruction += `@${label || agentId}`
            }
          }
        } else if (entry.type === 'text' && typeof entry.text === 'string') {
          if (!startedText) {
            const trimmedStart = entry.text.replace(/^\s+/, '')
            if (trimmedStart.length > 0) {
              startedText = true
              instruction += trimmedStart
            }
          } else {
            instruction += entry.text
          }
        } else if (entry.type === 'link' && Array.isArray(entry.content)) {
          const linkText = entry.content.map(text => text.text ?? '').join('')
          if (linkText.length > 0) {
            if (!startedText) {
              const trimmedStart = linkText.replace(/^\s+/, '')
              if (trimmedStart.length > 0) {
                startedText = true
                instruction += trimmedStart
              }
            } else {
              instruction += linkText
            }
          }
        }
      }
      if (mentions.length === 0) return null
      const trimmedInstruction = instruction.trim()
      return {
        blockId,
        mentions,
        instruction: trimmedInstruction,
        hasInstruction: trimmedInstruction.length > 0,
      }
    },
    [editor, findThreadContext],
  )

  const activeDraft = React.useMemo(() => {
    if (!editable || historyOpen || !activeDraftBlockId) return null
    return inspectDraftAgentBlock(activeDraftBlockId)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editable, historyOpen, activeDraftBlockId, draftCheckVersion, inspectDraftAgentBlock])

  const activeDraftRef = React.useRef(activeDraft)
  activeDraftRef.current = activeDraft

  const activeDraftTargets = React.useMemo(() => {
    if (!activeDraft) return []
    const byId = new Map(projectAgents.map(agent => [agent.agent_id, agent]))
    return activeDraft.mentions.map(mention => {
      const meta = byId.get(mention.agentId)
      return {
        agentId: mention.agentId,
        name: meta?.name || mention.label,
        icon: meta?.icon || meta?.avatar_url || undefined,
      }
    })
  }, [activeDraft, projectAgents])

  const activeDraftMode: 'continue' | 'new' =
    activeDraft && activeDraftParents.size > 0 ? 'continue' : 'new'

  // Indentation level is the single source of truth for conversation threads:
  // - Outermost block (no thread root) => always a new conversation.
  // - Inside a thread root => continues each agent's latest completed task
  //   within that thread that appears before this block.
  const findPrecedingParentTasks = React.useCallback(
    async (
      blockId: string,
      agentIds: readonly string[],
    ): Promise<Map<string, PrecedingParentMatch>> => {
      const matches = new Map<string, PrecedingParentMatch>()
      if (!projectId || agentIds.length === 0) return matches
      const wanted = new Set(agentIds.filter(Boolean))
      if (wanted.size === 0) return matches
      const ctx = findThreadContext(blockId)
      if (!ctx?.root || !Array.isArray(ctx.root.children)) return matches
      const candidates: DocTreeBlock[] = []
      let reachedCurrent = false
      const collectBefore = (nodes: DocTreeBlock[]) => {
        for (const node of nodes) {
          if (reachedCurrent) return
          if (node.id === blockId) {
            reachedCurrent = true
            return
          }
          if (node.type === 'agentTask') {
            candidates.push(node)
          }
          if (Array.isArray(node.children) && node.children.length > 0) {
            collectBefore(node.children)
          }
        }
      }
      collectBefore(ctx.root.children)
      candidates.reverse()
      for (const candidate of candidates) {
        if (matches.size === wanted.size) break
        const candidateTaskId =
          typeof candidate.props?.taskId === 'string' ? candidate.props.taskId.trim() : ''
        const candidateBlockId = typeof candidate.id === 'string' ? candidate.id : ''
        if (!candidateTaskId || !candidateBlockId) continue
        const task = await ensureAgentTaskLoaded(projectId, documentId, candidateTaskId)
        if (
          task &&
          wanted.has(task.agent_id) &&
          !matches.has(task.agent_id) &&
          !isActiveAgentTask(task.status)
        ) {
          matches.set(task.agent_id, {
            taskId: task.id,
            blockId: candidateBlockId,
            instruction: (task.instruction ?? '').trim(),
          })
        }
      }
      return matches
    },
    [projectId, documentId, findThreadContext],
  )

  React.useEffect(() => {
    setAgentMentionLabels({
      badge: t('agentMentionBadge'),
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
    if (!card || !currentUserId || card.userId === currentUserId || card.sending) return
    setMentionCard(current => (current ? { ...current, sending: true } : current))
    try {
      const conversation = await imApi.createDirectConversation(
        card.userId,
        { silent: true },
      )
      requestOpenConversation({
        conversationId: conversation.id,
      })
      setMentionCard(null)
    } catch {
      setMentionCard(current =>
        current ? { ...current, sending: false } : current,
      )
      toast.error(t('mentionCardSendFailed'))
    }
  }, [mentionCard, currentUserId, t])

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
        // Selecting an agent inserts a clean reference chip and opens the
        // bottom composer bar so the user can choose mode and send.
        handleMentionMenuClose()
        const agentId = item.agentId ?? item.id
        const currentBlockId = editor.getTextCursorPosition().block.id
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
          setActiveDraftBlockId(currentBlockId)
          setDraftCheckVersion(v => v + 1)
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
   * Insert one or more answer blocks with a single editor write. Result blocks
   * carry only task ids; each block renders the server's task projection.
   */
  const insertAgentTaskBlocks = React.useCallback(
    (
      items: ReadonlyArray<{ taskId: string; resultBlockId: string }>,
      anchorBlockId: string | null,
    ): boolean => {
      const seenTasks = new Set<string>()
      const seenBlockIds = new Set<string>()
      const toInsert = items.filter(item => {
        if (
          seenTasks.has(item.taskId) ||
          seenBlockIds.has(item.resultBlockId) ||
          documentHasBlockId(item.resultBlockId) ||
          documentHasAgentTask(item.taskId)
        ) {
          return false
        }
        seenTasks.add(item.taskId)
        seenBlockIds.add(item.resultBlockId)
        return true
      })
      if (toInsert.length === 0) return false
      const newBlocks = toInsert.map(item => ({
        id: item.resultBlockId,
        type: 'agentTask',
        props: { taskId: item.taskId },
      }))
      const anchor = anchorBlockId ? editor.getBlock(anchorBlockId) : undefined
      const insideThread = Boolean(anchorBlockId && findThreadContext(anchorBlockId)?.root)
      try {
        if (anchor && insideThread) {
          // Inside an existing conversation thread, keep follow-up replies flat
          // right after their prompt block to avoid staircase nesting.
          editor.insertBlocks(newBlocks as never, anchor, 'after')
        } else if (anchor) {
          editor.updateBlock(anchor, {
            ...(anchor.type === 'paragraph' ? { type: 'toggleListItem' }
              : anchor.type === 'heading' ? { props: { isToggleable: true } } : {}),
            children: [...anchor.children, ...newBlocks],
          } as never)
        } else if (editor.document.length) {
          editor.insertBlocks(
            newBlocks as never,
            editor.document.at(-1)!,
            'after',
          )
        } else {
          editor.insertBlocks(
            newBlocks as never,
            undefined as never,
            'before',
          )
        }
      } catch {
        return false
      }
      return true
    },
    [editor, documentHasAgentTask, documentHasBlockId, findThreadContext],
  )

  const agentRunPendingRef = React.useRef(false)
  const submitAgentRun = React.useCallback(
    async (draft: { blockId: string; mentions: AgentMentionRunRequest[] }) => {
      if (!projectId || agentRunPendingRef.current || !editable || historyOpen) return
      const fresh = inspectDraftAgentBlock(draft.blockId)
      if (!fresh || !fresh.hasInstruction || fresh.mentions.length === 0) {
        toast.error(t('agentRunInstructionRequired'))
        return
      }
      agentRunPendingRef.current = true
      setComposerSubmitting(true)
      try {
        const parents = await findPrecedingParentTasks(
          draft.blockId,
          fresh.mentions.map(mention => mention.agentId),
        )
        const usedIds = new Set(documentBlockIds())
        const requests = fresh.mentions.map(mention => {
          const resultBlockId = newAgentResultBlockId(usedIds)
          usedIds.add(resultBlockId)
          const parentTaskId = parents.get(mention.agentId)?.taskId
          return { mention, resultBlockId, parentTaskId }
        })
        const settled = await Promise.allSettled(
          requests.map(({ mention, resultBlockId, parentTaskId }) =>
            colslandApi
              .createDocumentAgentTask(projectId, documentId, {
                agent_id: mention.agentId,
                block_id: draft.blockId,
                mention_id: mention.mentionId,
                instruction: fresh.instruction,
                anchor_block_id: draft.blockId,
                result_block_id: resultBlockId,
                ...(parentTaskId ? { parent_task_id: parentTaskId } : {}),
              })
              .then(created => ({
                taskId: created.task_id,
                resultBlockId: created.result_block_id || resultBlockId,
              })),
          ),
        )
        const succeeded: Array<{ taskId: string; resultBlockId: string }> = []
        const errors: unknown[] = []
        for (const outcome of settled) {
          if (outcome.status === 'fulfilled') {
            succeeded.push(outcome.value)
          } else {
            errors.push(outcome.reason)
          }
        }
        if (succeeded.length > 0) {
          if (insertAgentTaskBlocks(succeeded, draft.blockId)) {
            setActiveDraftBlockId(prev => (prev === draft.blockId ? null : prev))
            setDraftCheckVersion(v => v + 1)
            onChange?.(editor.document as Record<string, unknown>[])
            editor.focus()
          }
          if (errors.length > 0) {
            toast.error(
              t('agentRunPartialFailed', {
                succeeded: succeeded.length,
                failed: errors.length,
              }),
            )
          } else if (succeeded.length > 1) {
            toast.success(t('agentRunStartedMulti', { count: succeeded.length }))
          } else {
            toast.success(t('agentRunStarted'))
          }
        } else {
          const error = errors[0]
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
        }
      } finally {
        agentRunPendingRef.current = false
        setComposerSubmitting(false)
      }
    },
    [
      projectId,
      documentId,
      editable,
      historyOpen,
      inspectDraftAgentBlock,
      documentBlockIds,
      findPrecedingParentTasks,
      insertAgentTaskBlocks,
      editor,
      onChange,
      t,
    ],
  )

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
        setActiveDraftBlockId(newBlockId)
        setDraftCheckVersion(v => v + 1)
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

  // Resolve whether the active draft block can continue preceding task(s).
  const activeDraftId = activeDraft?.blockId
  const activeDraftAgentIdsKey = activeDraft?.mentions.map(mention => mention.agentId).join(',') ?? ''
  React.useEffect(() => {
    if (!activeDraftId || !activeDraftAgentIdsKey || !projectId) {
      setActiveDraftParents(new Map())
      return
    }
    let cancelled = false
    const agentIds = activeDraftAgentIdsKey.split(',').filter(Boolean)
    void findPrecedingParentTasks(activeDraftId, agentIds).then(parents => {
      if (!cancelled) setActiveDraftParents(parents)
    })
    return () => {
      cancelled = true
    }
  }, [activeDraftId, activeDraftAgentIdsKey, projectId, findPrecedingParentTasks, draftCheckVersion])

  // Subtle left accent on the exact preceding reply block(s) being continued.
  React.useEffect(() => {
    const root = editor.domElement
    if (
      !root ||
      !activeDraftId ||
      !editable ||
      historyOpen ||
      activeDraftMode !== 'continue' ||
      activeDraftParents.size === 0
    ) {
      return
    }
    const touched: HTMLElement[] = []
    const seen = new Set<string>()
    for (const parent of activeDraftParents.values()) {
      if (seen.has(parent.blockId)) continue
      seen.add(parent.blockId)
      const el = root.querySelector<HTMLElement>(
        `[data-node-type="blockContainer"][data-id="${CSS.escape(parent.blockId)}"]`,
      )
      if (el) {
        el.dataset.agentComposerParent = 'true'
        touched.push(el)
      }
    }
    return () => {
      for (const el of touched) {
        delete el.dataset.agentComposerParent
      }
    }
  }, [editor, activeDraftId, editable, historyOpen, activeDraftMode, activeDraftParents])

  // Track cursor selection and clicks so the composer bar attaches to the
  // active draft @agent block and hides once the user moves away.
  React.useEffect(() => {
    if (!editable || historyOpen) {
      setActiveDraftBlockId(null)
      return
    }
    const syncFromCursor = () => {
      try {
        const blockId = editor.getTextCursorPosition().block.id
        if (inspectDraftAgentBlock(blockId)) {
          setActiveDraftBlockId(blockId)
          setDraftCheckVersion(v => v + 1)
        } else {
          setActiveDraftBlockId(null)
        }
      } catch {
        // Ignore transient selection states during mount/teardown.
      }
    }
    const unsubscribeSelection = editor.onSelectionChange(syncFromCursor)
    const root = editor.domElement
    const onClick = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null
      if (!target || target.closest('[data-agent-composer-bar]')) return
      const blockEl = target.closest<HTMLElement>('[data-node-type="blockContainer"]')
      const blockId = blockEl?.getAttribute('data-id') ?? null
      if (blockId && inspectDraftAgentBlock(blockId)) {
        setActiveDraftBlockId(blockId)
        setDraftCheckVersion(v => v + 1)
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Enter' || event.altKey) return
      // Shift+Enter on a selected agentTask reply creates a follow-up prompt below it.
      if (event.shiftKey && !event.metaKey && !event.ctrlKey) {
        if (!projectId || mentionPendingRef.current) return
        let selectedBlock: { id?: string; type?: string; props?: { taskId?: unknown } } | undefined
        try {
          selectedBlock = editor.getTextCursorPosition().block as typeof selectedBlock
        } catch {
          selectedBlock = undefined
        }
        if (selectedBlock?.type !== 'agentTask') {
          const selectedEl = root?.querySelector<HTMLElement>(
            '.ProseMirror-selectednode[data-node-type="blockContainer"], .ProseMirror-selectednode',
          )
          const containerId = selectedEl
            ?.closest<HTMLElement>('[data-node-type="blockContainer"]')
            ?.getAttribute('data-id')
          if (containerId) {
            selectedBlock = editor.getBlock(containerId) as typeof selectedBlock
          }
        }
        const taskId =
          selectedBlock?.type === 'agentTask' && typeof selectedBlock.props?.taskId === 'string'
            ? selectedBlock.props.taskId.trim()
            : ''
        const blockId = selectedBlock?.id
        if (!taskId || !blockId) return
        event.preventDefault()
        event.stopPropagation()
        void ensureAgentTaskLoaded(projectId, documentId, taskId).then(task => {
          if (!mountedRef.current || !task || isActiveAgentTask(task.status)) return
          window.dispatchEvent(
            new CustomEvent('colsland-agent-task-followup', {
              detail: {
                blockId,
                agentId: task.agent_id,
                agentName: task.agent_name || t('agentTaskAgentFallback'),
              },
            }),
          )
        })
        return
      }
      if (!(event.metaKey || event.ctrlKey) || event.shiftKey) {
        return
      }
      const draft = activeDraftRef.current
      if (!draft || !draft.hasInstruction || agentRunPendingRef.current || mentionPendingRef.current) {
        return
      }
      if (!projectId) {
        toast.error(t('agentRunUnavailable'))
        return
      }
      event.preventDefault()
      event.stopPropagation()
      void submitAgentRun(draft)
    }
    root?.addEventListener('click', onClick, true)
    root?.addEventListener('keydown', onKeyDown, true)
    return () => {
      unsubscribeSelection()
      root?.removeEventListener('click', onClick, true)
      root?.removeEventListener('keydown', onKeyDown, true)
    }
  }, [editor, editable, historyOpen, projectId, documentId, inspectDraftAgentBlock, submitAgentRun, t])

  // Apply transient card styling attribute and position the footer bar inside
  // the reserved bottom padding of the active draft block (no Yjs mutation,
  // zero overlap with blocks below).
  React.useEffect(() => {
    const root = editor.domElement
    const wrapper = dropRef.current
    const blockId = activeDraft?.blockId
    if (!root || !wrapper || !blockId) {
      setComposerPos(null)
      return
    }
    const blockEl = root.querySelector<HTMLElement>(
      `[data-node-type="blockContainer"][data-id="${CSS.escape(blockId)}"]`,
    )
    if (!blockEl) {
      setComposerPos(null)
      return
    }
    blockEl.dataset.agentComposerActive = 'true'
    const isCoarse =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(any-pointer: coarse)').matches
    const barHeight = isCoarse ? 52 : 44
    let rafId = 0
    const measure = () => {
      if (!blockEl.isConnected || !wrapper.isConnected) return
      const blockRect = blockEl.getBoundingClientRect()
      const wrapperRect = wrapper.getBoundingClientRect()
      setComposerPos({
        top: Math.max(0, blockRect.bottom - wrapperRect.top - barHeight - 2),
        left: blockRect.left - wrapperRect.left + 8,
        width: Math.max(0, blockRect.width - 16),
      })
    }
    const scheduleMeasure = () => {
      if (rafId) cancelAnimationFrame(rafId)
      rafId = requestAnimationFrame(measure)
    }
    measure()
    const resizeObserver =
      typeof ResizeObserver !== 'undefined' ? new ResizeObserver(scheduleMeasure) : null
    resizeObserver?.observe(blockEl)
    resizeObserver?.observe(wrapper)
    window.addEventListener('resize', scheduleMeasure)
    window.addEventListener('scroll', scheduleMeasure, true)
    return () => {
      if (rafId) cancelAnimationFrame(rafId)
      delete blockEl.dataset.agentComposerActive
      resizeObserver?.disconnect()
      window.removeEventListener('resize', scheduleMeasure)
      window.removeEventListener('scroll', scheduleMeasure, true)
    }
  }, [editor, activeDraft?.blockId, draftCheckVersion])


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
      requestDeleteBlocks([block])
    },
    [editor, requestDeleteBlocks],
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
      void insertMediaRowFromFiles(editor, files, target, documentId)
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
          documentId,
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
                setDraftCheckVersion(v => v + 1)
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
          {activeDraft && editable && !historyOpen && activeDraftTargets.length > 0 && (() => {
            const sep = locale === 'zh' ? '、' : ', '
            const isMulti = activeDraftTargets.length > 1
            const hasParent = activeDraftParents.size > 0
            const targetsLabel =
              activeDraftTargets.length === 1
                ? activeDraftTargets[0].name
                : activeDraftTargets.length === 2
                  ? activeDraftTargets.map(target => target.name).join(sep)
                  : t('agentComposerAgentsMore', {
                      names: activeDraftTargets.slice(0, 2).map(target => target.name).join(sep),
                      count: activeDraftTargets.length,
                    })
            let modeText: string
            if (!hasParent) {
              modeText = t('agentComposerStartOnSend')
            } else if (isMulti) {
              const continuedNames = activeDraftTargets
                .filter(target => activeDraftParents.has(target.agentId))
                .map(target => target.name)
              const freshNames = activeDraftTargets
                .filter(target => !activeDraftParents.has(target.agentId))
                .map(target => target.name)
              modeText =
                freshNames.length === 0
                  ? t('agentComposerMultiContinueAllDesc', { names: continuedNames.join(sep) })
                  : t('agentComposerMultiContinuePartialDesc', {
                      continued: continuedNames.join(sep),
                      fresh: freshNames.join(sep),
                    })
            } else {
              const parentInstruction = activeDraftParents.get(activeDraftTargets[0].agentId)?.instruction ?? ''
              const normalized = parentInstruction.replace(/\s+/g, ' ').trim()
              const chars = Array.from(normalized)
              const preview = chars.length > 24 ? `${chars.slice(0, 24).join('')}…` : normalized
              modeText = preview
                ? t('agentComposerContinueQuoted', { preview })
                : t('agentComposerContinueDesc')
            }
            return (
              <AgentComposerBar
                targets={activeDraftTargets}
                targetsLabel={targetsLabel}
                modeText={modeText}
                isContinue={hasParent}
                canSend={activeDraft.hasInstruction && Boolean(projectId) && !mentionPending}
                submitting={composerSubmitting}
                position={composerPos}
                sendLabel={t('agentComposerSend')}
                onSend={() => {
                  if (!projectId) {
                    toast.error(t('agentRunUnavailable'))
                    return
                  }
                  void submitAgentRun(activeDraft)
                }}
              />
            )
          })()}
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
      <ContextMenuContent className="min-w-48">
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
                <ContextMenuShortcut>⌘C</ContextMenuShortcut>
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
                    <ContextMenuShortcut>Del</ContextMenuShortcut>
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
          {contextMenu.kind === 'embed' && (
            <>
              {canEditDocument && contextMenu.blockId && (() => {
                const blockLike = editor.getBlock(contextMenu.blockId) as
                  | { type?: string; props?: Record<string, unknown> }
                  | undefined
                const info = getBlockAlign(blockLike)
                const canReset = hasResettableFormatting(blockLike)
                return info || canReset ? (
                  <>
                    {info && (
                      <ContextAlignmentSubmenu
                        value={info.value}
                        labels={alignLabels}
                        onSelect={next => applyBlockAlign(contextMenu.blockId, next)}
                      />
                    )}
                    {canReset && (
                      <ContextMenuItem onClick={() => resetBlockFormatting(contextMenu.blockId)}>
                        <RotateCcw aria-hidden="true" />
                        {t('resetFormatting')}
                      </ContextMenuItem>
                    )}
                    <ContextMenuSeparator />
                  </>
                ) : null
              })()}
              {canEditDocument && contextMenu.blockId && (
                <ContextMenuItem onClick={() => editEmbed(contextMenu.blockId)}>
                  <Pencil aria-hidden="true" />
                  {t('editLink')}
                </ContextMenuItem>
              )}
              <ContextMenuItem
                onClick={() => {
                  if (!contextMenu.embedUrl) return
                  window.open(contextMenu.embedUrl, '_blank', 'noopener,noreferrer')
                }}
              >
                <ExternalLink aria-hidden="true" />
                {t('openLink')}
              </ContextMenuItem>
              {contextMenu.embedUrl && (
                <ContextMenuItem
                  onClick={() => {
                    void navigator.clipboard
                      ?.writeText(contextMenu.embedUrl)
                      .catch(() => undefined)
                  }}
                >
                  <Copy aria-hidden="true" />
                  {t('copyLink')}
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
                    <ContextMenuShortcut>Del</ContextMenuShortcut>
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
          {contextMenu.kind === 'media' && contextMenu.media && (
            <>
              {canEditDocument && contextMenu.blockId && (() => {
                const blockLike = editor.getBlock(contextMenu.blockId) as
                  | { type?: string; props?: Record<string, unknown> }
                  | undefined
                const info = getBlockAlign(blockLike)
                const canReset = hasResettableFormatting(blockLike)
                return info || canReset ? (
                  <>
                    {info && (
                      <ContextAlignmentSubmenu
                        value={info.value}
                        labels={alignLabels}
                        onSelect={next => applyBlockAlign(contextMenu.blockId, next)}
                      />
                    )}
                    {canReset && (
                      <ContextMenuItem onClick={() => resetBlockFormatting(contextMenu.blockId)}>
                        <RotateCcw aria-hidden="true" />
                        {t('resetFormatting')}
                      </ContextMenuItem>
                    )}
                    <ContextMenuSeparator />
                  </>
                ) : null
              })()}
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
              {(contextMenu.rowItem || (canEditDocument && contextMenu.blockId)) && (
                <ContextMenuSeparator />
              )}
              {contextMenu.rowItem && (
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
              )}
              {canEditDocument && contextMenu.blockId && (
                <ContextMenuItem
                  variant="destructive"
                  onClick={() => deleteContextBlock(contextMenu.blockId)}
                >
                  <Trash2 aria-hidden="true" />
                  {t('deleteBlock')}
                  <ContextMenuShortcut>Del</ContextMenuShortcut>
                </ContextMenuItem>
              )}
            </>
          )}
          {contextMenu.kind === 'text' && (
            <>
              <ContextMenuItem onClick={() => applyStyle({ bold: true })}>
                <Bold aria-hidden="true" />
                {t('boldText')}
                <ContextMenuShortcut>⌘B</ContextMenuShortcut>
              </ContextMenuItem>
              <ContextMenuItem onClick={() => applyStyle({ italic: true })}>
                <Italic aria-hidden="true" />
                {t('italicText')}
                <ContextMenuShortcut>⌘I</ContextMenuShortcut>
              </ContextMenuItem>
              <ContextMenuItem onClick={() => applyStyle({ underline: true })}>
                <Underline aria-hidden="true" />
                {t('underlineText')}
                <ContextMenuShortcut>⌘U</ContextMenuShortcut>
              </ContextMenuItem>
              <ContextMenuItem onClick={() => applyStyle({ strike: true })}>
                <Strikethrough aria-hidden="true" />
                {t('strikethroughText')}
              </ContextMenuItem>
              {canEditDocument && contextMenu.blockId && (() => {
                const info = getBlockAlign(
                  editor.getBlock(contextMenu.blockId) as
                    | { type?: string; props?: Record<string, unknown> }
                    | undefined,
                )
                return info ? (
                  <ContextAlignmentSubmenu
                    value={info.value}
                    labels={alignLabels}
                    onSelect={next => applyBlockAlign(contextMenu.blockId, next)}
                  />
                ) : null
              })()}
              <ContextMenuSeparator />
              <ContextMenuItem onClick={copyText}>
                <Copy aria-hidden="true" />
                {t('copyText')}
                <ContextMenuShortcut>⌘C</ContextMenuShortcut>
              </ContextMenuItem>
              <ContextMenuItem onClick={() => void pasteText()}>
                <ClipboardPaste aria-hidden="true" />
                {t('pasteText')}
                <ContextMenuShortcut>⌘V</ContextMenuShortcut>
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
                    <ContextMenuShortcut>Del</ContextMenuShortcut>
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
          {contextMenu.kind === 'general' && (
            <>
              {canEditDocument && contextMenu.blockId && (() => {
                const blockLike = editor.getBlock(contextMenu.blockId) as
                  | { type?: string; props?: Record<string, unknown> }
                  | undefined
                const info = getBlockAlign(blockLike)
                const canReset = hasResettableFormatting(blockLike)
                return info || canReset ? (
                  <>
                    {info && (
                      <ContextAlignmentSubmenu
                        value={info.value}
                        labels={alignLabels}
                        onSelect={next => applyBlockAlign(contextMenu.blockId, next)}
                      />
                    )}
                    {canReset && (
                      <ContextMenuItem onClick={() => resetBlockFormatting(contextMenu.blockId)}>
                        <RotateCcw aria-hidden="true" />
                        {t('resetFormatting')}
                      </ContextMenuItem>
                    )}
                    <ContextMenuSeparator />
                  </>
                ) : null
              })()}
              <ContextMenuItem onClick={() => void pasteText()}>
                <ClipboardPaste aria-hidden="true" />
                {t('pasteText')}
                <ContextMenuShortcut>⌘V</ContextMenuShortcut>
              </ContextMenuItem>
              <ContextMenuItem onClick={selectAllText}>
                <SquareDashedMousePointer aria-hidden="true" />
                {t('selectAllText')}
                <ContextMenuShortcut>⌘A</ContextMenuShortcut>
              </ContextMenuItem>
              {canEditDocument && contextMenu.blockId && (
                <ContextMenuItem onClick={() => duplicateBlock(contextMenu.blockId)}>
                  <CopyPlus aria-hidden="true" />
                  {t('duplicateBlock')}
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
                    <ContextMenuShortcut>Del</ContextMenuShortcut>
                  </ContextMenuItem>
                </>
              )}
            </>
          )}
      </ContextMenuContent>
      <Dialog
        open={Boolean(pendingMediaDelete)}
        onOpenChange={open => {
          if (!open && !mediaDeleteBusy) setPendingMediaDelete(null)
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t('deleteBlockWithFileTitle')}</DialogTitle>
            <DialogDescription>
              {pendingMediaDelete
                ? pendingMediaDelete.otherDocumentCount > 0
                  ? t('deleteBlockWithFileSharedDescription', {
                      name: pendingMediaDelete.name,
                      count: pendingMediaDelete.otherDocumentCount,
                    })
                  : t('deleteBlockWithFileDescription', {
                      name: pendingMediaDelete.name,
                    })
                : null}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="grid grid-cols-1 gap-2 sm:flex sm:flex-row sm:items-center sm:justify-end">
            <Button
              type="button"
              variant="outline"
              size="default"
              className="h-9 min-w-24 whitespace-nowrap bg-clip-border px-4 shadow-none cursor-pointer"
              disabled={mediaDeleteBusy}
              onClick={() => setPendingMediaDelete(null)}
            >
              {t('deleteBlockCancel')}
            </Button>
            <Button
              type="button"
              variant={pendingMediaDelete?.otherDocumentCount ? 'destructive' : 'secondary'}
              size="default"
              className="h-9 min-w-24 whitespace-nowrap bg-clip-border px-4 cursor-pointer"
              disabled={mediaDeleteBusy}
              onClick={() => void confirmDeleteBlock(false)}
            >
              {t('deleteBlockOnly')}
            </Button>
            {pendingMediaDelete && pendingMediaDelete.otherDocumentCount === 0 && (
              <Button
                type="button"
                variant="destructive"
                size="default"
                className="h-9 min-w-24 whitespace-nowrap bg-clip-border px-4 cursor-pointer"
                disabled={mediaDeleteBusy}
                onClick={() => void confirmDeleteBlock(true)}
              >
                {t('deleteBlockAndFile')}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </ContextMenu>
  )
}
