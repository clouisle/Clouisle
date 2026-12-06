'use client'

import { createExtension, type Block, type BlockNoteEditor } from '@blocknote/core'
import {
  blocksToYDoc,
  blockNoteTransformer,
} from '@blocknote/core/y'
import { ynodeToPmnode } from '@y/prosemirror'
import * as YH from '@y/y'
import { Fragment, type Mark as PMMark, type Node as PMNode } from '@tiptap/pm/model'

import { DOCUMENT_FRAGMENT } from './document-schema'
import {
  type HistoryContentMap,
  type HistoryEditSession,
} from './history-attribution'

export type { HistoryEditSession } from './history-attribution'

/**
 * Rendering input prepared asynchronously by the version storage before the
 * controller calls the diff extension synchronously.
 */
export interface PreparedHistoryDiff {
  /** Yjs state at the comparison baseline (already gc-safe). */
  baseline: Uint8Array
  /** Yjs state at the selected version, with in-range deleted content retained. */
  target: Uint8Array
  attributions: HistoryContentMap
  /** User id -> display name for the ids stored in the attribution map. */
  authorLabels: Record<string, string>
  /**
   * Effective replay completeness: the stream finished without gaps/page caps
   * AND the replayed structs plus delete set reproduce the authoritative
   * target. False means the target came from the authoritative server state.
   */
  replayComplete: boolean
  /**
   * Selected edit session. When set, only that editor's net changes are
   * highlighted; concurrent edits by other people stay plain content. Without
   * it the comparison keeps labeling every verified author.
   */
  session?: HistoryEditSession | null
}

export interface HistoryDiffBridge {
  setPrepared(value: PreparedHistoryDiff | null): void
  /** Returns and clears the pending input so a stale diff cannot be replayed. */
  takePrepared(): PreparedHistoryDiff | null
  /** Display name for a mark's user id; survives prepared consumption. */
  resolveAuthor(userId: string): string | undefined
  /** Session scope of the displayed comparison; survives prepared consumption. */
  getSession(): HistoryEditSession | null
  /** Notifies the editor when the displayed session scope changes. */
  subscribe(listener: () => void): () => void
}

export function createHistoryDiffBridge(): HistoryDiffBridge {
  let prepared: PreparedHistoryDiff | null = null
  let authorLabels: Record<string, string> = {}
  let session: HistoryEditSession | null = null
  const listeners = new Set<() => void>()
  const publishSession = (next: HistoryEditSession | null) => {
    if (next === session) return
    session = next
    for (const listener of [...listeners]) listener()
  }
  return {
    setPrepared(value) {
      prepared = value
      authorLabels = value?.authorLabels ?? {}
      // The session outlives `takePrepared`, exactly like the author labels:
      // the preview keeps its session caption while the diff is displayed.
      publishSession(value?.session ?? null)
    },
    takePrepared() {
      const value = prepared
      prepared = null
      return value
    },
    resolveAuthor(userId) {
      return authorLabels[userId]
    },
    getSession() {
      return session
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
  }
}

const INSERT_MARK = 'y-attributed-insert'
const DELETE_MARK = 'y-attributed-delete'
const ATTRIBUTION_MARKS = new Set([INSERT_MARK, DELETE_MARK])
/**
 * Private attribution value for structs inserted and deleted inside the
 * compared window. The renderer always fills unclaimed diff ids with an empty
 * attribution — which would still draw a tombstone — so churn has to carry an
 * identifiable value that the layout pass removes. It is never shown: no user
 * id or label can contain it.
 */
const CHURN_AUTHOR = '\u0000colsland:churn'
const CHURN_ATTRIBUTION = YH.createContentAttribute('delete', CHURN_AUTHOR)

/**
 * Structs the compared window inserted and deleted again. Such content never
 * existed at the baseline and is gone from the target, so a net comparison
 * must neither draw it as an insertion nor as a deletion. The set is derived
 * from the two documents (not from the update rows), so a merged/sync payload
 * that merely replays older structs can never mark pre-existing content as
 * churn.
 */
function netZeroIds(previous: YH.Doc, next: YH.Doc): YH.IdSet {
  const inserted = YH.diffIdSet(
    YH.createInsertSetFromStructStore(next.store, false),
    YH.createInsertSetFromStructStore(previous.store, false),
  )
  const deleted = YH.diffIdSet(
    YH.createDeleteSetFromStructStore(next.store),
    YH.createDeleteSetFromStructStore(previous.store),
  )
  return YH.intersectSets(inserted, deleted)
}

/** Tag churn ids so the rendered layout can drop exactly those tombstones. */
/**
 * Fill attribution gaps for content that changed inside the compared window but
 * has no verified author. The diff renderer only emits content covered by an
 * attribution range, so without this an unverified handshake row (a reloaded
 * client pushing its state) would silently disappear from the preview. Those
 * ranges are labelled with an empty author and render as "unknown".
 */
function addUnknownAttributions(
  existing: HistoryContentMap['inserts'] | HistoryContentMap['deletes'] | null,
  diff: YH.IdSet,
  kind: 'insert' | 'delete',
  exclude: YH.IdSet,
): HistoryContentMap['inserts'] {
  const result = YH.createIdMap()
  existing?.forEach((range, client) => {
    result.add(client, range.clock, range.len, range.attrs ?? [])
  })
  diff.forEach((range, client) => {
    let cursor = range.clock
    const end = range.clock + range.len
    while (cursor < end) {
      if (exclude.has(client, cursor) || result.has(client, cursor)) {
        cursor += 1
        continue
      }
      let runEnd = cursor + 1
      while (
        runEnd < end
        && !exclude.has(client, runEnd)
        && !result.has(client, runEnd)
      ) {
        runEnd += 1
      }
      // An empty attribute set marks the range as changed without claiming an
      // author; the UI renders it as unknown.
      result.add(client, cursor, runEnd - cursor, [])
      cursor = runEnd
    }
  })
  return result
}

function markChurnAttributions(
  contentMap: HistoryContentMap,
  churn: YH.IdSet,
): HistoryContentMap {
  if (churn.isEmpty()) return contentMap
  // The prepared maps are shared with the storage result; tag a copy.
  const deletes = YH.createIdMap()
  contentMap.deletes.forEach((range, client) => {
    deletes.add(client, range.clock, range.len, range.attrs ?? [])
  })
  churn.forEach((range, client) => {
    deletes.add(client, range.clock, range.len, [CHURN_ATTRIBUTION])
  })
  return { inserts: contentMap.inserts, deletes }
}

function markHasAuthor(mark: PMMark, authorId: string): boolean {
  const ids: unknown = mark.attrs?.userIds
  return Array.isArray(ids) && ids.includes(authorId)
}

/** Sorted author-set key of a suggestion mark; empty when unproven. */
function markAuthorKey(mark: PMMark): string {
  const ids: unknown = mark.attrs?.userIds
  if (!Array.isArray(ids)) return ''
  return ids
    .filter((id): id is string => typeof id === 'string' && id.length > 0)
    .sort()
    .join('\u0000')
}

function isChurnNode(node: PMNode): boolean {
  return node.marks.some(
    mark => mark.type.name === DELETE_MARK && markHasAuthor(mark, CHURN_AUTHOR),
  )
}

function dropMark(node: PMNode, markName: string): PMNode {
  const marks = node.marks.filter(mark => mark.type.name !== markName)
  return marks.length === node.marks.length ? node : node.mark(marks)
}

/**
 * Whether a rendered node must be dropped because it is a deletion the
 * session's editor did not make. A session comparison only explains the
 * document with that editor's changes; everyone else's removed text is simply
 * absent from the target, exactly like it is in the document itself.
 */
function isForeignDeletion(node: PMNode, sessionAuthorId: string | null): boolean {
  if (!sessionAuthorId) return false
  const deletion = node.marks.find(mark => mark.type.name === DELETE_MARK)
  return Boolean(deletion && !markHasAuthor(deletion, sessionAuthorId))
}

interface RenderedRun {
  kind: 'insert' | 'delete' | 'plain' | 'other'
  authorKey: string
  text: string
  nodes: PMNode[]
}

function renderedRunKind(node: PMNode): { kind: RenderedRun['kind']; authorKey: string } {
  if (!node.isText) return { kind: 'other', authorKey: '' }
  const deletion = node.marks.find(mark => mark.type.name === DELETE_MARK)
  if (deletion) return { kind: 'delete', authorKey: markAuthorKey(deletion) }
  const insertion = node.marks.find(mark => mark.type.name === INSERT_MARK)
  if (insertion) return { kind: 'insert', authorKey: markAuthorKey(insertion) }
  return { kind: 'plain', authorKey: '' }
}

/**
 * One inline child after net filtering. Churn disappears; a deletion by
 * someone other than the session editor disappears (the target does not hold
 * that text any more); an insertion by someone else stays in the document but
 * loses its mark, so it is never highlighted as this session's work.
 */
function netInlineNode(
  node: PMNode,
  sessionAuthorId: string | null,
): PMNode | null {
  if (isChurnNode(node) || isForeignDeletion(node, sessionAuthorId)) return null
  if (!sessionAuthorId) return node
  const insertion = node.marks.find(mark => mark.type.name === INSERT_MARK)
  return insertion && !markHasAuthor(insertion, sessionAuthorId)
    ? dropMark(node, INSERT_MARK)
    : node
}

/**
 * Net layout of one text block: drop churn and foreign deletions, then cancel
 * delete-then-undo pairs.
 *
 * Undoing a deletion makes Yjs re-insert a copy of the deleted content next to
 * the tombstone; the comparison window then contains a delete run and an
 * insert run with identical text by the same editor. The net change is zero,
 * so the tombstone copy is removed and the restored copy loses its insertion
 * mark. Anything that is not provably the same text by the same verified
 * editor stays untouched — an unknown author is never assumed to be the one
 * who restored the text.
 */
function netTextblock(node: PMNode, sessionAuthorId: string | null): PMNode {
  let changed = false
  const runs: RenderedRun[] = []
  node.forEach(child => {
    const kept = netInlineNode(child, sessionAuthorId)
    if (kept === null) {
      changed = true
      return
    }
    if (kept !== child) changed = true
    const { kind, authorKey } = renderedRunKind(kept)
    const previous = runs.at(-1)
    if (previous && previous.kind === kind && previous.authorKey === authorKey) {
      previous.nodes.push(kept)
      if (kept.isText) previous.text += kept.text ?? ''
      return
    }
    runs.push({
      kind,
      authorKey,
      text: kept.isText ? kept.text ?? '' : '',
      nodes: [kept],
    })
  })

  const removed = new Set<RenderedRun>()
  for (let index = 0; index + 1 < runs.length; index += 1) {
    const left = runs[index]
    const right = runs[index + 1]
    const deletion = left.kind === 'delete' ? left : right.kind === 'delete' ? right : null
    const insertion = left.kind === 'insert' ? left : right.kind === 'insert' ? right : null
    if (
      !deletion
      || !insertion
      || removed.has(deletion)
      || deletion.text.length === 0
      || deletion.text !== insertion.text
      || deletion.authorKey === ''
      || deletion.authorKey !== insertion.authorKey
    ) {
      continue
    }
    removed.add(deletion)
    const restored: RenderedRun = {
      ...insertion,
      kind: 'plain',
      authorKey: '',
      nodes: insertion.nodes.map(node => dropMark(node, INSERT_MARK)),
    }
    runs[insertion === left ? index : index + 1] = restored
  }

  if (!changed && removed.size === 0) return node
  return node.copy(Fragment.from(runs.flatMap(run => (removed.has(run) ? [] : run.nodes))))
}

/** Block types whose presence makes an otherwise textless block meaningful. */
const CONTENT_BEARING_TYPES = new Set([
  'image',
  'audio',
  'video',
  'file',
  'mediaRow',
  'embed',
  'table',
  'divider',
  'codeBlock',
])

function hasVisibleContent(node: PMNode): boolean {
  // The media node itself carries the content; it has no descendants to find.
  if (CONTENT_BEARING_TYPES.has(node.type.name)) return true
  if (node.textContent.trim().length > 0) return true
  let found = false
  node.descendants(child => {
    if (found) return false
    if (CONTENT_BEARING_TYPES.has(child.type.name)) found = true
    return true
  })
  return found
}

function isDeletionMarked(node: PMNode): boolean {
  return node.marks.some(mark => mark.type.name === DELETE_MARK)
}

/** Remove churn/foreign nodes and attribution marks from the rendered target. */
function netRenderedNode(node: PMNode, sessionAuthorId: string | null): PMNode {
  if (node.isTextblock) return netTextblock(node, sessionAuthorId)

  let changed = false
  const children: PMNode[] = []
  node.forEach(child => {
    if (isChurnNode(child) || isForeignDeletion(child, sessionAuthorId)) {
      changed = true
      return
    }
    // A tombstone with nothing readable inside only produced a placeholder
    // label; the preview shows deleted content as a mask, and empty deletions
    // are omitted entirely.
    if (isDeletionMarked(child) && !hasVisibleContent(child)) {
      changed = true
      return
    }
    let next = netRenderedNode(child, sessionAuthorId)
    if (sessionAuthorId) {
      const insertion = child.marks.find(mark => mark.type.name === INSERT_MARK)
      if (insertion && !markHasAuthor(insertion, sessionAuthorId)) {
        next = dropMark(next, INSERT_MARK)
      }
    }
    if (next !== child) changed = true
    children.push(next)
  })

  // Block-level undo: Yjs re-inserts a copy of a deleted block next to its
  // tombstone. When both siblings carry the opposite suggestion mark from the
  // same verified editor and their content (ignoring suggestion marks) is
  // identical, the pair is a net-zero detour. Inline runs are handled in
  // `netTextblock`; this covers whole paragraphs/blocks.
  const dropped = new Set<number>()
  for (let index = 0; index + 1 < children.length; index += 1) {
    if (dropped.has(index) || dropped.has(index + 1)) continue
    const left = children[index]
    const right = children[index + 1]
    const leftDelete = left.marks.find(mark => mark.type.name === DELETE_MARK)
    const rightDelete = right.marks.find(mark => mark.type.name === DELETE_MARK)
    const leftInsert = left.marks.find(mark => mark.type.name === INSERT_MARK)
    const rightInsert = right.marks.find(mark => mark.type.name === INSERT_MARK)
    let deletion: { index: number; mark: PMMark } | null = null
    let insertion: { index: number; mark: PMMark } | null = null
    if (leftDelete && rightInsert) {
      deletion = { index, mark: leftDelete }
      insertion = { index: index + 1, mark: rightInsert }
    } else if (rightDelete && leftInsert) {
      deletion = { index: index + 1, mark: rightDelete }
      insertion = { index, mark: leftInsert }
    }
    if (!deletion || !insertion) continue
    const authorKey = markAuthorKey(deletion.mark)
    if (
      !authorKey
      || authorKey !== markAuthorKey(insertion.mark)
      || blockSignature(children[deletion.index]) !== blockSignature(children[insertion.index])
    ) {
      continue
    }
    dropped.add(deletion.index)
    children[insertion.index] = stripInsertMarks(children[insertion.index])
    changed = true
  }

  if (!changed) return node
  return node.copy(Fragment.from(children.filter((_, index) => !dropped.has(index))))
}

const BLOCK_CONTAINER = 'blockContainer'
const BLOCK_GROUP = 'blockGroup'

/**
 * Split a container that holds more than one content block.
 *
 * BlockNote's `blockContainer` holds exactly one content block plus an
 * optional `blockGroup` of nested blocks, and it rejects anything else
 * ("blockContainer may only have a blockGroup after its content"). When a
 * block's content was replaced in place, the Yjs diff renderer keeps the
 * deleted content and the inserted content next to each other, so the
 * rendered target can put two content nodes in one container. Splitting them
 * into sibling containers keeps both the target block and its tombstone, and
 * the result is a document the editor can load.
 */
function splitContainer(container: PMNode): PMNode[] {
  const content: PMNode[] = []
  const nested: PMNode[] = []
  container.forEach(child => {
    if (child.type.name === BLOCK_GROUP) nested.push(child)
    else content.push(child)
  })
  if (content.length === 1) return [container]
  if (content.length === 0) {
    // The container's own content was dropped (churn) but its nested blocks
    // survived: BlockNote cannot express a container without content, so the
    // nested blocks move up as siblings instead of disappearing.
    const promoted: PMNode[] = []
    for (const group of nested) group.forEach(child => promoted.push(child))
    return promoted
  }
  // The live content is the one the diff renderer left without a deletion
  // mark; anything else in the container is a tombstone of what it replaced.
  const alive = content.filter(
    child => !child.marks.some(mark => mark.type.name === DELETE_MARK),
  )
  const ordered = alive.length === 1
    ? [alive[0], ...content.filter(child => child !== alive[0])]
    : content
  // Nested blocks belong to the block that is in the document, so the block
  // group follows the live content, not a tombstone.
  const [head, ...rest] = ordered
  const first = container.copy(Fragment.from([head, ...nested]))
  const extra = rest.map(child => (
    container.type.create(container.attrs, Fragment.from([child]), container.marks)
  ))
  return [first, ...extra]
}

/**
 * Rebuild the rendered target so every container satisfies BlockNote's
 * schema. A nested container that splits returns extra siblings to its
 * parent, which is why this walks depth-first and re-assembles each level.
 */
export function normalizeBlockContainers(node: PMNode): PMNode {
  if (node.isText || node.childCount === 0) return node
  let changed = false
  const children: PMNode[] = []
  node.forEach(child => {
    const replacement = normalizeBlockContainers(child)
    children.push(replacement)
    if (replacement !== child) changed = true
    if (child.type.name === BLOCK_CONTAINER) {
      const split = splitContainer(replacement)
      if (split.length !== 1 || split[0] !== replacement) {
        children.splice(children.length - 1, 1, ...split)
        changed = true
      }
    }
  })
  return changed ? node.copy(Fragment.from(children)) : node
}

/** Remove every insertion mark from a restored subtree (undo re-inserts copies). */
function stripInsertMarks(node: PMNode): PMNode {
  const unmarked = dropMark(node, INSERT_MARK)
  if (node.isText) return unmarked
  let changed = unmarked !== node
  const children: PMNode[] = []
  node.forEach(child => {
    const next = stripInsertMarks(child)
    if (next !== child) changed = true
    children.push(next)
  })
  return changed ? unmarked.copy(Fragment.from(children)) : node
}

/**
 * Comparable shape of a block, ignoring suggestion marks and their internal
 * variant flag. A restored copy of a deleted block has identical type, attrs
 * and content, but carries opposite attribution marks.
 */
function blockSignature(node: PMNode): string {
  return JSON.stringify(node.toJSON(), (key, value) => {
    if (key === 'marks' && Array.isArray(value)) {
      return value.filter(mark => !ATTRIBUTION_MARKS.has(mark?.type))
    }
    if (key === 'attrs' && value && typeof value === 'object') {
      const rest = { ...(value as Record<string, unknown>) }
      delete rest['y-attributed']
      return rest
    }
    return value
  })
}

function applyDiff(
  editor: BlockNoteEditor,
  previous: YH.Doc,
  next: YH.Doc,
  attributions: HistoryContentMap | null,
  session: HistoryEditSession | null,
) {
  // Net comparison: in-window churn is never a change, for anyone. A proven
  // session additionally shows only its own editor's changes; other people's
  // concurrent edits stay in the document as plain content and are never
  // highlighted as this user's. Without reliable attribution every diff id is
  // already unknown, so the session filter must not rewrite those marks.
  const churn = netZeroIds(previous, next)
  const insertDiff = YH.diffIdSet(
    YH.createInsertSetFromStructStore(next.store, false),
    YH.createInsertSetFromStructStore(previous.store, false),
  )
  const deleteDiff = YH.diffIdSet(
    YH.createDeleteSetFromStructStore(next.store),
    YH.createDeleteSetFromStructStore(previous.store),
  )
  const contentMap = markChurnAttributions(
    {
      inserts: addUnknownAttributions(attributions?.inserts ?? null, insertDiff, 'insert', churn),
      deletes: addUnknownAttributions(attributions?.deletes ?? null, deleteDiff, 'delete', churn),
    },
    churn,
  )
  const renderer = YH.createDiffRenderer(previous, next, { attributions: contentMap })
  const fragment = next.get(DOCUMENT_FRAGMENT) as unknown as YH.Node
  const rendered = normalizeBlockContainers(
    netRenderedNode(
      ynodeToPmnode(fragment, editor.pmSchema, {
        renderer,
        transformer: blockNoteTransformer,
      }),
      // Without a complete, attributed replay every range is unknown; dropping
      // those ranges because they are "not this editor's" would silently claim
      // the session author produced nothing.
      attributions ? session?.authorId ?? null : null,
    ),
  )
  editor.exec((state, dispatch) => {
    if (!dispatch) return false
    const tr = state.tr
    // The preview is read-only: replace it with the already-filtered tree.
    // Incremental patches can lose blocks, and re-rendering raw attributions
    // as a fallback would resurrect in-session deletions (including IME text).
    tr.replaceWith(0, tr.doc.content.size, rendered.content)
    tr.setMeta('blocknoteVersionPreview', true)
    dispatch(tr)
    return true
  })
}

function stateFromBlocks(
  editor: BlockNoteEditor,
  blocks: Block[],
): Uint8Array {
  const doc = blocksToYDoc(editor, blocks as never, DOCUMENT_FRAGMENT)
  try {
    return YH.encodeStateAsUpdate(doc)
  } finally {
    doc.destroy()
  }
}

function diffFromBlocks(
  editor: BlockNoteEditor,
  snapshotBlocks: Block[],
  baselineBlocks: Block[],
) {
  const previous = new YH.Doc({ gc: false })
  const next = new YH.Doc({ gc: false })
  try {
    YH.applyUpdate(previous, stateFromBlocks(editor, baselineBlocks))
    YH.applyUpdate(next, stateFromBlocks(editor, snapshotBlocks))
    applyDiff(editor, previous, next, null, null)
  } finally {
    previous.destroy()
    next.destroy()
  }
}

/**
 * Drop-in replacement for BlockNote's `diffVersioning` extension.
 *
 * The v13 collaboration adapter (`YjsVersioningExtension`) only knows how to
 * call `renderDiff(snapshotBlocks, baselineBlocks)`; it discards the
 * `getAttributions` payload. This extension keeps the same key and method so
 * the adapter keeps working, but renders from the prepared update-log replay
 * whenever it is available and falls back to a plain block diff otherwise.
 * Neither path ever invents an author.
 */
export const HistoryDiffExtension = createExtension(
  ({ editor, options }: { editor: BlockNoteEditor; options: { bridge: HistoryDiffBridge } }) => {
    const bridge = options.bridge
    return {
      key: 'diffVersioning' as const,
      renderDiff(
        snapshotBlocks: Block[],
        baselineBlocks: Block[],
      ) {
        const prepared = bridge.takePrepared()
        if (!prepared) {
          diffFromBlocks(editor, snapshotBlocks, baselineBlocks)
          return
        }
        const previous = new YH.Doc({ gc: false })
        const next = new YH.Doc({ gc: false })
        try {
          YH.applyUpdate(previous, prepared.baseline)
          YH.applyUpdate(next, prepared.target)
          // An incomplete stream may hide a concurrent/forwarded operation
          // that would make a claim ambiguous, so no proven attribution can be
          // trusted across a gap. Prefer unknown over a possibly wrong author.
          applyDiff(
            editor,
            previous,
            next,
            prepared.replayComplete ? prepared.attributions : null,
            prepared.session ?? null,
          )
        } catch {
          // A corrupt/unsupported state must not blank the preview. Fall back
          // to the target blocks so the content is never wrong.
          editor.replaceBlocks(editor.document, snapshotBlocks)
        } finally {
          previous.destroy()
          next.destroy()
        }
      },
    }
  },
)
