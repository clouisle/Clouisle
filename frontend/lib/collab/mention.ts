'use client'

import { createInlineContentSpec, type BlockNoteEditor } from '@blocknote/core'
import * as decoding from 'lib0/decoding'
import * as encoding from 'lib0/encoding'
import type { WebsocketProvider } from 'y-websocket'
import { ySyncPluginKey } from 'y-prosemirror'
import * as Y from 'yjs'

import { randomUuid, uuidToBytes } from './local-transaction'

/** Inline node type carrying one user-selected document mention. */
export const MENTION_TYPE = 'mention'
/** Display snapshot is a label, never an identity or permission credential. */
export const MENTION_LABEL_MAX_LENGTH = 50

/**
 * `@` opens the member menu at a word boundary.
 *
 * Only an ASCII email-like token before the `@` keeps it closed, so
 * `user@example.com` is never hijacked. CJK and other non-ASCII letters are
 * treated as boundaries: a Chinese writer types `你好@成员` without a space.
 */
export function canOpenMentionAfter(previous: string): boolean {
  return !previous || !/[A-Za-z0-9._%+-]/.test(previous)
}

const MESSAGE_SYNC = 0
export const MENTION_INTENT_SUBTYPE = 5
export const MENTION_ACK_SUBTYPE = 6
const MENTION_BARRIER_SUBTYPE = 7
const MENTION_BARRIER_ACK_SUBTYPE = 8
const MENTION_ID_BYTES = 16

export type MentionDeliveryState = 'pending' | 'rejected' | 'delivered'

interface MentionLabels {
  pending: string
}

let mentionLabels: MentionLabels = { pending: 'Pending confirmation' }

/** Localize the visible pending badge on mention nodes. */
export function setMentionLabels(labels: MentionLabels): void {
  mentionLabels = labels
}

const mentionStates = new Map<string, MentionDeliveryState>()
const mentionStateListeners = new Map<
  string,
  Set<(state: MentionDeliveryState) => void>
>()

export function getMentionState(mentionId: string): MentionDeliveryState {
  return mentionStates.get(mentionId) ?? 'delivered'
}

/**
 * Track the delivery state of one local mention node. Only pending and
 * rejected states need a visual marker; delivered mentions are unremarkable.
 */
export function setMentionState(
  mentionId: string,
  state: MentionDeliveryState,
): void {
  if (state === 'delivered') mentionStates.delete(mentionId)
  else mentionStates.set(mentionId, state)
  const listeners = mentionStateListeners.get(mentionId)
  if (!listeners) return
  for (const listener of listeners) listener(state)
}

function subscribeMentionState(
  mentionId: string,
  listener: (state: MentionDeliveryState) => void,
): () => void {
  let listeners = mentionStateListeners.get(mentionId)
  if (!listeners) {
    listeners = new Set()
    mentionStateListeners.set(mentionId, listeners)
  }
  listeners.add(listener)
  return () => {
    const current = mentionStateListeners.get(mentionId)
    if (!current) return
    current.delete(listener)
    if (current.size === 0) mentionStateListeners.delete(mentionId)
  }
}

function mentionText(label: string, userId: string): string {
  const value = label.trim() || userId
  return `@${value}`
}

function applyMentionState(
  dom: HTMLElement,
  state: MentionDeliveryState,
): void {
  dom.dataset.mentionState = state
  const status = dom.querySelector<HTMLElement>('.colsland-mention-status')
  const label =
    dom.querySelector<HTMLElement>('.colsland-mention-label')?.textContent ?? ''
  if (state === 'pending') {
    const badge = document.createElement('span')
    badge.className = 'colsland-mention-status'
    badge.dataset.mentionStatus = 'pending'
    badge.setAttribute('aria-hidden', 'true')
    badge.textContent = mentionLabels.pending
    if (status) status.replaceWith(badge)
    else dom.append(badge)
    dom.setAttribute('aria-label', `${label} ${mentionLabels.pending}`.trim())
    return
  }
  status?.remove()
  dom.removeAttribute('aria-label')
}

function createMentionDom(
  props: { mentionId: string; userId: string; label: string },
  withState: boolean,
): HTMLElement {
  const dom = document.createElement('span')
  dom.className = 'colsland-mention'
  dom.contentEditable = 'false'
  dom.dataset.mentionId = props.mentionId
  dom.dataset.userId = props.userId
  dom.dataset.label = props.label
  const text = mentionText(props.label, props.userId)
  dom.title = text
  if (withState) {
    // A compact user card: avatar + name, still inline so sentences read
    // naturally. The hover card is rendered by the editor, not exported.
    const avatar = document.createElement('span')
    avatar.className = 'colsland-mention-chip-avatar'
    avatar.setAttribute('aria-hidden', 'true')
    const displayName = (props.label.trim() || props.userId).trim()
    avatar.textContent = (Array.from(displayName)[0] ?? '?').toUpperCase()
    dom.append(avatar)
  }
  const label = document.createElement('span')
  label.className = 'colsland-mention-label'
  label.textContent = text
  dom.append(label)
  if (withState) applyMentionState(dom, getMentionState(props.mentionId))
  return dom
}

/**
 * Atomic inline mention node. It has no editable content, exports as plain
 * `@name` text, and never treats its snapshot label as an identity.
 */
export const mentionInlineSpec = createInlineContentSpec(
  {
    type: MENTION_TYPE,
    content: 'none',
    propSchema: {
      mentionId: { default: '' },
      userId: { default: '' },
      label: { default: '' },
    },
  },
  {
    // A pasted mention becomes ordinary text: delivery is only ever started by
    // an explicit menu selection, never by paste or HTML import.
    parse: () => undefined,
    render: inlineContent => {
      const props = inlineContent.props as {
        mentionId: string
        userId: string
        label: string
      }
      const dom = createMentionDom(props, true)
      const unsubscribe = subscribeMentionState(props.mentionId, state => {
        applyMentionState(dom, state)
      })
      return { dom, destroy: unsubscribe }
    },
    toExternalHTML: inlineContent => {
      const props = inlineContent.props as {
        mentionId: string
        userId: string
        label: string
      }
      return { dom: createMentionDom(props, false) }
    },
  },
)

export interface MentionIntent {
  operationId: string
  operationGroupId: string
  mentionId: string
  recipientId: string
  update: Uint8Array
}

/**
 * Frame one isolated mention update for the collaboration server.
 *
 * `[0, 5, operation UUID, operation-group UUID, mention UUID, recipient UUID,
 * varUint8Array(update)]` — the server derives the initiator from the
 * authenticated socket, so no actor id is sent.
 */
export function encodeMentionIntent(
  intent: MentionIntent,
): Uint8Array<ArrayBuffer> {
  const encoder = encoding.createEncoder()
  encoding.writeVarUint(encoder, MESSAGE_SYNC)
  encoding.writeVarUint(encoder, MENTION_INTENT_SUBTYPE)
  encoding.writeUint8Array(encoder, uuidToBytes(intent.operationId))
  encoding.writeUint8Array(encoder, uuidToBytes(intent.operationGroupId))
  encoding.writeUint8Array(encoder, uuidToBytes(intent.mentionId))
  encoding.writeUint8Array(encoder, uuidToBytes(intent.recipientId))
  encoding.writeVarUint8Array(encoder, intent.update)
  return new Uint8Array(encoding.toUint8Array(encoder))
}

export type MentionAck =
  | { operationId: string; accepted: true; update: Uint8Array }
  | { operationId: string; accepted: false; errorCode: number }

function bytesToUuid(bytes: Uint8Array): string {
  const hex = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/**
 * Decode an ACK body from a decoder positioned at the subtype varUint, i.e.
 * after y-websocket has consumed the outer sync message type.
 */
export function readMentionAck(decoder: decoding.Decoder): MentionAck | null {
  if (decoding.readVarUint(decoder) !== MENTION_ACK_SUBTYPE) return null
  const operationId = bytesToUuid(decoding.readUint8Array(decoder, MENTION_ID_BYTES))
  const status = decoding.readUint8(decoder)
  if (status === 1) {
    return {
      operationId,
      accepted: true,
      update: decoding.readVarUint8Array(decoder),
    }
  }
  if (status === 0) {
    return {
      operationId,
      accepted: false,
      errorCode: decoding.readUint8(decoder),
    }
  }
  return null
}

/**
 * Decode `[0, 6, operation UUID, 1, varUint8Array(committed update)]` or
 * `[0, 6, operation UUID, 0, error byte]`.
 */
export function parseMentionAck(frame: Uint8Array): MentionAck | null {
  if (frame.length < 2 + MENTION_ID_BYTES + 2) return null
  const decoder = decoding.createDecoder(frame)
  if (decoding.readVarUint(decoder) !== MESSAGE_SYNC) return null
  return readMentionAck(decoder)
}

export type MentionDeliveryResult =
  | { status: 'accepted'; update: Uint8Array }
  | { status: 'rejected'; code: number }
  | { status: 'unavailable' }

export interface MentionDeliveryInput {
  mentionId: string
  recipientId: string
  update: Uint8Array
}

export type DeliverMention = (
  input: MentionDeliveryInput,
) => Promise<MentionDeliveryResult>

export interface MentionDelivery {
  deliver: DeliverMention
  barrier: (mentionId: string) => Promise<boolean>
  dispose: () => void
}

/**
 * Resend interval for an intent whose ACK never arrived.
 *
 * A dropped ACK is not a dropped connection: the socket can stay healthy
 * while no reconnect event ever fires. Retrying the byte-identical frame is
 * safe because the server replays the committed operation by id, so a pending
 * intent must not stay unconfirmed for the lifetime of the page.
 */
export const MENTION_ACK_RETRY_MS = 3000

interface YSyncState {
  doc: Y.Doc
  type: Y.XmlFragment
}

interface ForkController {
  fork: (options?: { initialUpdate?: Uint8Array }) => void
  merge: (options: { keepChanges: boolean }) => void
}

/**
 * One isolated local mention insertion.
 *
 * `update` is the fork-relative delta sent to the server; nothing in it is
 * present in the provider's main document until the caller commits an
 * acknowledged update. While pending, subsequent edits stay in the fork too,
 * so they can never be mistaken for content the server has accepted.
 */
export interface MentionPreview {
  update: Uint8Array
  /** Discard the fork and apply the committed update with undo provenance. */
  commit: (committed: Uint8Array) => void
  /** Keep later edits but remove the rejected mention node. */
  rollback: () => void
}

function syncStateOf(editor: BlockNoteEditor): YSyncState | null {
  const view = editor.prosemirrorView
  if (!view) return null
  return (ySyncPluginKey.getState(view.state) as YSyncState | undefined) ?? null
}

function removeMentionNode(editor: BlockNoteEditor, mentionId: string): void {
  const view = editor.prosemirrorView
  if (!view) return
  let target: number | null = null
  view.state.doc.descendants((node, pos) => {
    if (target !== null) return false
    if (node.type.name === MENTION_TYPE && node.attrs.mentionId === mentionId) {
      target = pos
      return false
    }
    return true
  })
  if (target === null) return
  const node = view.state.doc.nodeAt(target)
  if (!node) return
  view.dispatch(
    view.state.tr.delete(target, target + node.nodeSize).scrollIntoView(),
  )
}

/**
 * Insert a mention into a forked copy of the editor's Yjs document.
 *
 * The main document, provider, BroadcastChannel and ordinary local-transaction
 * frames never observe this insertion. The fork's client id is new, so the
 * returned delta contains exactly the inserted mention and can be replayed by
 * the server as one mention intent.
 */
export function beginMentionPreview(
  editor: BlockNoteEditor,
  mention: { mentionId: string; userId: string; label: string },
): MentionPreview | null {
  const collaboration = editor.getExtension('collaboration') as
    | { fragment?: Y.XmlFragment }
    | undefined
  const mainFragment = collaboration?.fragment
  if (!mainFragment) return null
  const mainDoc = mainFragment.doc
  const before = syncStateOf(editor)
  if (!before || before.doc !== mainDoc) return null

  const fork = editor.getExtension('yForkDoc') as
    | ForkController
    | undefined
  if (!fork) return null

  const mainStateVector = Y.encodeStateVector(mainDoc)
  fork.fork()
  const forked = syncStateOf(editor)
  if (!forked || forked.doc === mainDoc) {
    fork.merge({ keepChanges: false })
    return null
  }

  const forkDoc = forked.doc
  try {
    editor.insertInlineContent([
      {
        type: MENTION_TYPE,
        props: {
          mentionId: mention.mentionId,
          userId: mention.userId,
          label: mention.label.slice(0, MENTION_LABEL_MAX_LENGTH),
        },
      },
    ] as never)
  } catch {
    fork.merge({ keepChanges: false })
    return null
  }

  const update = Y.encodeStateAsUpdate(forkDoc, mainStateVector)
  if (update.length === 0) {
    fork.merge({ keepChanges: false })
    return null
  }
  const postInsertStateVector = Y.encodeStateVector(forkDoc)
  let settled = false

  return {
    update,
    commit: committed => {
      if (settled) return
      settled = true
      // Later edits are replayed after the committed mention so they keep
      // their causal dependency on the node the server accepted.
      const tail = Y.encodeStateAsUpdate(forkDoc, postInsertStateVector)
      fork.merge({ keepChanges: false })
      const live = syncStateOf(editor)
      if (!live) return
      Y.applyUpdate(live.doc, committed, ySyncPluginKey)
      if (tail.length > 0) Y.applyUpdate(live.doc, tail, ySyncPluginKey)
    },
    rollback: () => {
      if (settled) return
      settled = true
      // Keep anything typed after the mention; only the rejected node goes.
      fork.merge({ keepChanges: true })
      removeMentionNode(editor, mention.mentionId)
    },
  }
}

interface PendingMention {
  frame: Uint8Array<ArrayBuffer>
  resolve: (result: MentionDeliveryResult) => void
  cancelRetry: () => void
}

/**
 * Own the mention-intent wire path for one collaboration provider.
 *
 * Frames are sent verbatim, so a retry after an unacknowledged send carries
 * the same operation, group, mention and recipient ids. Only an explicit ACK
 * resolves the delivery: a reconnect or a successful Yjs sync step is not
 * evidence that the server committed the mention event. Unacknowledged frames
 * are resent on a reconnect and also on a timer while the socket stays
 * connected, because a single dropped ACK does not close the connection.
 */
export function installMentionDelivery(
  provider: WebsocketProvider,
  operationGroupId: () => string,
  ackRetryMs: number = MENTION_ACK_RETRY_MS,
): MentionDelivery {
  const handlers = provider.messageHandlers
  if (!handlers) {
    // A provider without the y-websocket message pipeline cannot prove a
    // durable ACK, so it must never report a mention as delivered.
    return {
      deliver: () => Promise.resolve({ status: 'unavailable' }),
      barrier: () => Promise.resolve(false),
      dispose: () => undefined,
    }
  }
  const pending = new Map<string, PendingMention>()
  const barriers = new Map<string, { resolve: (durable: boolean) => void; cancel: () => void }>()
  const original = handlers[MESSAGE_SYNC]
  let disposed = false

  const send = (frame: Uint8Array<ArrayBuffer>) => {
    const socket = provider.ws
    if (!provider.wsconnected || !socket || socket.readyState !== 1) return
    socket.send(frame)
  }

  const resend = () => {
    if (disposed) return
    for (const record of pending.values()) send(record.frame)
  }

  const settle = (operationId: string, result: MentionDeliveryResult) => {
    const record = pending.get(operationId)
    if (!record) return
    pending.delete(operationId)
    record.cancelRetry()
    record.resolve(result)
  }

  const syncHandler: typeof original = (
    encoder,
    decoder,
    activeProvider,
    emitSynced,
    messageType,
  ) => {
    if (decoding.peekVarUint(decoder) === MENTION_BARRIER_ACK_SUBTYPE) {
      try {
        decoding.readVarUint(decoder)
        const mentionId = bytesToUuid(decoding.readUint8Array(decoder, MENTION_ID_BYTES))
        const durable = decoding.readUint8(decoder) === 1
        const pendingBarrier = barriers.get(mentionId)
        if (pendingBarrier) {
          barriers.delete(mentionId)
          pendingBarrier.cancel()
          pendingBarrier.resolve(durable)
        }
      } catch {
        // Ignore malformed frames and let the timeout fall back to idle delivery.
      }
      return
    }
    if (decoding.peekVarUint(decoder) === MENTION_ACK_SUBTYPE) {
      let ack: MentionAck | null = null
      try {
        ack = readMentionAck(decoder)
      } catch {
        // A malformed ACK must not tear down the provider's message loop.
        return
      }
      if (!ack) return
      if (ack.accepted) {
        settle(ack.operationId, { status: 'accepted', update: ack.update })
      } else {
        settle(ack.operationId, { status: 'rejected', code: ack.errorCode })
      }
      return
    }
    original?.(encoder, decoder, activeProvider, emitSynced, messageType)
  }

  const onStatus = (payload: {
    status: 'connected' | 'disconnected' | 'connecting'
  }) => {
    if (!disposed && payload.status === 'connected') resend()
  }

  handlers[MESSAGE_SYNC] = syncHandler
  provider.on('status', onStatus)

  return {
    barrier: mentionId => {
      if (disposed || !provider.wsconnected || !provider.ws || provider.ws.readyState !== 1 || barriers.has(mentionId)) {
        return Promise.resolve(false)
      }
      const { promise, resolve } = Promise.withResolvers<boolean>()
      const timer = setTimeout(() => {
        barriers.delete(mentionId)
        resolve(false)
      }, 3000)
      barriers.set(mentionId, { resolve, cancel: () => clearTimeout(timer) })
      const encoder = encoding.createEncoder()
      encoding.writeVarUint(encoder, MESSAGE_SYNC)
      encoding.writeVarUint(encoder, MENTION_BARRIER_SUBTYPE)
      encoding.writeUint8Array(encoder, uuidToBytes(mentionId))
      send(new Uint8Array(encoding.toUint8Array(encoder)))
      return promise
    },
    deliver: input => {
      if (disposed) return Promise.resolve({ status: 'unavailable' })
      const operationId = randomUuid()
      const frame = encodeMentionIntent({
        operationId,
        operationGroupId: operationGroupId(),
        mentionId: input.mentionId,
        recipientId: input.recipientId,
        update: input.update,
      })
      const { promise, resolve } = Promise.withResolvers<MentionDeliveryResult>()
      const record: PendingMention = { frame, resolve, cancelRetry: () => undefined }
      const scheduleRetry = () => {
        const timer = setTimeout(() => {
          if (disposed || !pending.has(operationId)) return
          // A lost ACK can happen without a reconnect; resend the same frame
          // until the server answers or this page goes away.
          send(frame)
          scheduleRetry()
        }, ackRetryMs)
        record.cancelRetry = () => clearTimeout(timer)
      }
      pending.set(operationId, record)
      send(frame)
      scheduleRetry()
      return promise
    },
    dispose: () => {
      disposed = true
      provider.off('status', onStatus)
      if (handlers[MESSAGE_SYNC] === syncHandler) {
        handlers[MESSAGE_SYNC] = original
      }
      for (const barrier of barriers.values()) {
        barrier.cancel()
        barrier.resolve(false)
      }
      barriers.clear()
      const records = [...pending.values()]
      pending.clear()
      for (const record of records) {
        record.cancelRetry()
        record.resolve({ status: 'unavailable' })
      }
    },
  }
}
