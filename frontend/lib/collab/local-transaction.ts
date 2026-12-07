'use client'

import * as bc from 'lib0/broadcastchannel'
import * as encoding from 'lib0/encoding'
import * as syncProtocol from 'y-protocols/sync'
import type { WebsocketProvider } from 'y-websocket'
import type * as Y from 'yjs'

const MESSAGE_SYNC = 0
/** Provenance subtype for a single local transaction (kept for legacy senders). */
export const LOCAL_TRANSACTION_SUBTYPE = 3
/**
 * Provenance subtype carrying an edit-session (operation group) id.
 *
 * Wire format: `[0, 4, <16 raw UUID bytes>, varUint8Array(original update)]`.
 * Consecutive local transactions produced by one continuous edit session share
 * the UUID, so the server can persist one logical operation without delaying
 * or coalescing the realtime updates themselves.
 */
export const OPERATION_GROUP_SUBTYPE = 4
const WEBSOCKET_OPEN = 1
const MAX_PENDING_UPDATES = 1000

export interface OperationGroup {
  /** Canonical UUID string, the same value the history API echoes back. */
  id: string
  /** Network-order bytes sent on the wire. */
  bytes: Uint8Array
}

export interface LocalTransactionAttribution {
  /**
   * End the page's edit session. Connected updates were already sent frame by
   * frame; disposal only guarantees no later update (for example from a
   * teardown callback) joins the closed session. Frames still queued because
   * the socket was down cannot be delivered after the page is gone.
   */
  dispose: () => void
  /**
   * End the current edit session so the next local update starts a new
   * operation group. Call this at an explicit version boundary (naming or
   * restoring a version). Ordinary pauses, reconnects and retransmissions
   * must NOT call it: one page visit is one edit session.
   */
  endGroup: () => void
  /** Canonical UUID of the current edit session, sent to the end endpoint. */
  getGroupId: () => string
}

interface ProviderInternals {
  _updateHandler?: (update: Uint8Array, origin: unknown) => void
  ws: WebSocket | null
  wsconnected: boolean
  bcChannel: string
  bcconnected: boolean
  on?: (event: string, handler: (payload: unknown) => void) => void
}

interface PendingFrame {
  update: Uint8Array
  group: Uint8Array
}

/** Canonical UUID string → the network-order bytes used by application frames. */
export function uuidToBytes(id: string): Uint8Array {
  const hex = id.replace(/-/g, '')
  const bytes = new Uint8Array(16)
  for (let index = 0; index < 16; index += 1) {
    const value = Number.parseInt(hex.slice(index * 2, index * 2 + 2), 16)
    bytes[index] = Number.isFinite(value) ? value : 0
  }
  return bytes
}

function randomUuidFallback(): string {
  const bytes = new Uint8Array(16)
  if (globalThis.crypto?.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes)
  } else {
    for (let index = 0; index < 16; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256)
    }
  }
  // RFC 4122 version 4 layout.
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** Generate one canonical UUID (v4 fallback when `crypto.randomUUID` is absent). */
export function randomUuid(): string {
  return globalThis.crypto?.randomUUID?.() ?? randomUuidFallback()
}

/** Create one edit-session id. A new page load always starts a fresh session. */
export function createOperationGroup(): OperationGroup {
  const id = randomUuid()
  return { id, bytes: uuidToBytes(id) }
}

/**
 * Frame a local Yjs transaction for the collaboration server.
 *
 * The server persists ordinary `SYNC_UPDATE`/`SYNC_STEP2` payloads as
 * unattributed because they may contain structures authored by other clients
 * (a sync handshake, a relay, a merged state). Only this explicit local-
 * transaction subtype lets it bind every struct in the payload to the
 * authenticated socket user and group the event into an edit session. Never
 * wrap `encodeStateAsUpdate(doc)`: that is a merged state containing other
 * users' structs.
 *
 * Passing no `group` emits the legacy subtype-3 frame (ungrouped history).
 */
export function encodeLocalTransactionFrame(
  update: Uint8Array,
  group?: Uint8Array | null,
): Uint8Array<ArrayBuffer> {
  const encoder = encoding.createEncoder()
  encoding.writeVarUint(encoder, MESSAGE_SYNC)
  if (group) {
    encoding.writeVarUint(encoder, OPERATION_GROUP_SUBTYPE)
    encoding.writeUint8Array(encoder, group)
    encoding.writeVarUint8Array(encoder, update)
  } else {
    encoding.writeVarUint(encoder, LOCAL_TRANSACTION_SUBTYPE)
    encoding.writeVarUint8Array(encoder, update)
  }
  return new Uint8Array(encoding.toUint8Array(encoder))
}

/**
 * Replace y-websocket's local-update broadcast with attributed local
 * transactions while keeping cross-tab sync intact.
 *
 * Every update still goes out immediately as its own frame; only the
 * operation-group id is shared across the page's edit session. A page visit
 * is exactly one session: the group is created when the provider is installed
 * and lasts until {@link LocalTransactionAttribution.dispose} or an explicit
 * version boundary ({@link LocalTransactionAttribution.endGroup}). Typing
 * pauses, reconnects and retransmissions never split it, so a collabadocument
 * opened once and edited intermittently still appears as one user session in
 * history. Frames queued while offline keep the group they were created in.
 *
 * Updates applied by the provider (server relay, sync step 2, another tab) are
 * left alone. Updates produced while the socket is down are queued and flushed
 * on reconnect under their original group; if the page reloads before
 * reconnecting the server can only learn them from a merged step-2 state,
 * which stays unattributed by design.
 */
export function installLocalTransactionAttribution(
  provider: WebsocketProvider,
  ydoc: Y.Doc,
): LocalTransactionAttribution {
  const internals = provider as unknown as ProviderInternals
  const original = internals._updateHandler
  if (!original) {
    const fallback = createOperationGroup()
    return {
      dispose: () => undefined,
      endGroup: () => undefined,
      getGroupId: () => fallback.id,
    }
  }

  let disposed = false
  let group = createOperationGroup()

  ydoc.off('update', original)

  const startNewGroup = () => {
    group = createOperationGroup()
  }

  // Frames sent on the current connection that the server may not have
  // persisted (the server fails closed with close code 1011). There is no
  // per-frame ACK, so keep everything since the last completed handshake and
  // retransmit it after reconnect. Yjs updates are idempotent, the server
  // deduplicates the operation id, and the group id is preserved so a retried
  // frame joins the edit session it was authored in.
  let pending: PendingFrame[] = []
  const remember = (frame: PendingFrame) => {
    pending.push(frame)
    if (pending.length > MAX_PENDING_UPDATES) pending = pending.slice(-MAX_PENDING_UPDATES)
  }

  const flush = () => {
    const socket = internals.ws
    if (!internals.wsconnected || !socket || socket.readyState !== WEBSOCKET_OPEN) return
    for (const frame of pending) socket.send(encodeLocalTransactionFrame(frame.update, frame.group))
  }

  const handler = (update: Uint8Array, origin: unknown) => {
    if (origin === provider) return
    // Other tabs consume the ordinary sync message and never see the
    // server-only local-transaction subtype.
    if (internals.bcconnected) {
      const encoder = encoding.createEncoder()
      encoding.writeVarUint(encoder, MESSAGE_SYNC)
      syncProtocol.writeUpdate(encoder, update)
      bc.publish(internals.bcChannel, encoding.toUint8Array(encoder), provider)
    }
    const frame: PendingFrame = { update, group: group.bytes }
    remember(frame)
    const socket = internals.ws
    if (internals.wsconnected && socket && socket.readyState === WEBSOCKET_OPEN) {
      socket.send(encodeLocalTransactionFrame(frame.update, frame.group))
    }
  }

  internals._updateHandler = handler
  ydoc.on('update', handler)
  internals.on?.('status', payload => {
    if (disposed) return
    const status = (payload as { status?: string } | null)?.status
    if (status === 'connected') {
      // Reconnect is not a session boundary: pending frames and any new edit
      // stay in the group that was opened when this page mounted.
      flush()
    }
  })
  internals.on?.('sync', payload => {
    if (disposed) return
    // Receiving the server's state after our retransmit means it processed
    // every frame sent before the handshake reply.
    if (payload === true) pending = []
  })

  return {
    dispose: () => {
      disposed = true
      ydoc.off('update', handler)
      pending = []
    },
    endGroup: () => {
      if (disposed) return
      startNewGroup()
    },
    getGroupId: () => group.id,
  }
}
