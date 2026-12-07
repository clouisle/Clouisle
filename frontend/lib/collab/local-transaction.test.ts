import { expect, jest, test } from 'bun:test'
import * as decoding from 'lib0/decoding'
import * as Y from 'yjs'
import type { WebsocketProvider } from 'y-websocket'
import {
  encodeLocalTransactionFrame,
  installLocalTransactionAttribution,
} from './local-transaction'

const WEBSOCKET_OPEN = 1
const WEBSOCKET_CLOSED = 3

function fakeProvider(wsconnected = true) {
  const sent: Uint8Array[] = []
  const listeners = new Map<string, (payload: unknown) => void>()
  const socket = {
    readyState: wsconnected ? WEBSOCKET_OPEN : WEBSOCKET_CLOSED,
    send: (payload: Uint8Array) => sent.push(payload),
  }
  const internal = {
    _updateHandler: undefined as undefined | ((update: Uint8Array, origin: unknown) => void),
    ws: socket,
    wsconnected,
    bcChannel: 'test-room',
    bcconnected: false,
    on: (event: string, handler: (payload: unknown) => void) => {
      listeners.set(event, handler)
    },
  }
  return {
    provider: internal as unknown as WebsocketProvider,
    internal,
    sent,
    setConnected: (connected: boolean) => {
      internal.wsconnected = connected
      socket.readyState = connected ? WEBSOCKET_OPEN : WEBSOCKET_CLOSED
    },
    connect: () => listeners.get('status')?.({ status: 'connected' }),
    disconnect: () => listeners.get('status')?.({ status: 'disconnected' }),
    sync: (isSynced: boolean) => listeners.get('sync')?.(isSynced),
  }
}

function groupIdOf(frame: Uint8Array): string {
  const hex = Array.from(frame.slice(2, 18), value => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

function updateOf(frame: Uint8Array): Uint8Array {
  const decoder = decoding.createDecoder(frame)
  expect(decoding.readVarUint(decoder)).toBe(0)
  expect(decoding.readVarUint(decoder)).toBe(4)
  expect(decoding.readUint8Array(decoder, 16).length).toBe(16)
  return decoding.readVarUint8Array(decoder)
}

test('frames every local transaction with the edit-session subtype and a UUID', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent } = fakeProvider()
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  ydoc.getText('body').insert(0, 'hi')

  expect(sent).toHaveLength(1)
  const frame = sent[0]
  expect(frame[0]).toBe(0) // messageSync
  expect(frame[1]).toBe(4) // OPERATION_GROUP_SUBTYPE
  expect(groupIdOf(frame)).toMatch(
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
  )

  // The payload is the untouched Yjs update, wrapped in lib0 varUint8Array.
  const replay = new Y.Doc()
  Y.applyUpdate(replay, updateOf(frame))
  expect(replay.getText('body').toString()).toBe('hi')

  attribution.dispose()
  ydoc.destroy()
  replay.destroy()
})

test('one continuous edit session reuses its group id', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent } = fakeProvider()
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  const text = ydoc.getText('body')
  text.insert(0, 'a')
  text.insert(1, 'b')
  text.insert(2, 'c')

  expect(sent).toHaveLength(3)
  const group = groupIdOf(sent[0])
  expect(sent.map(groupIdOf)).toEqual([group, group, group])

  attribution.dispose()
  ydoc.destroy()
})

test('a long typing pause stays inside the same page session', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent } = fakeProvider()
  internal._updateHandler = () => undefined
  jest.useFakeTimers()
  try {
    const attribution = installLocalTransactionAttribution(provider, ydoc)

    ydoc.getText('body').insert(0, 'a')
    const first = groupIdOf(sent[0])

    // A pause is not a session boundary: only leaving the page (dispose) or
    // an explicit version boundary starts a new operation group.
    jest.advanceTimersByTime(60 * 60 * 1000)
    ydoc.getText('body').insert(1, 'b')

    expect(groupIdOf(sent[1])).toBe(first)

    attribution.dispose()
  } finally {
    jest.useRealTimers()
    ydoc.destroy()
  }
})

test('a new page visit is a new session', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent } = fakeProvider()
  internal._updateHandler = () => undefined
  const first = installLocalTransactionAttribution(provider, ydoc)

  ydoc.getText('body').insert(0, 'a')
  first.dispose()

  // The component remounts (leaves the document and comes back later).
  const second = installLocalTransactionAttribution(provider, ydoc)
  ydoc.getText('body').insert(1, 'b')

  expect(groupIdOf(sent[1])).not.toBe(groupIdOf(sent[0]))

  second.dispose()
  ydoc.destroy()
})

test('an explicit version boundary starts a new session', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent } = fakeProvider()
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  ydoc.getText('body').insert(0, 'a')
  expect(attribution.getGroupId()).toBe(groupIdOf(sent[0]))
  attribution.endGroup()
  expect(attribution.getGroupId()).not.toBe(groupIdOf(sent[0]))
  ydoc.getText('body').insert(1, 'b')

  expect(groupIdOf(sent[1])).toBe(attribution.getGroupId())
  expect(groupIdOf(sent[1])).not.toBe(groupIdOf(sent[0]))

  attribution.dispose()
  ydoc.destroy()
})

test('provider-origin updates are never re-broadcast as local transactions', () => {
  const ydoc = new Y.Doc()
  const remote = new Y.Doc()
  const { provider, internal, sent } = fakeProvider()
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(remote), provider)

  expect(sent).toHaveLength(0)
  attribution.dispose()
  ydoc.destroy()
  remote.destroy()
})

test('offline edits queue with their group and flush on reconnect', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent, setConnected, connect } = fakeProvider(false)
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  ydoc.getText('body').insert(0, 'offline')
  expect(sent).toHaveLength(0)

  setConnected(true)
  connect()
  expect(sent).toHaveLength(1)
  expect(sent[0][1]).toBe(4)
  const replay = new Y.Doc()
  Y.applyUpdate(replay, updateOf(sent[0]))
  expect(replay.getText('body').toString()).toBe('offline')
  replay.destroy()

  attribution.dispose()
  ydoc.destroy()
})

test('reconnect retransmits and keeps the same page session for new edits', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent, setConnected, connect, disconnect } = fakeProvider()
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  ydoc.getText('body').insert(0, 'x')
  expect(sent).toHaveLength(1)
  const original = groupIdOf(sent[0])

  // The connection drops before the server acknowledges the frame.
  setConnected(false)
  disconnect()
  setConnected(true)
  connect()

  expect(sent).toHaveLength(2)
  expect(groupIdOf(sent[1])).toBe(original)

  // A normal reconnect is not a session boundary.
  ydoc.getText('body').insert(1, 'y')
  expect(sent).toHaveLength(3)
  expect(groupIdOf(sent[2])).toBe(original)

  attribution.dispose()
  ydoc.destroy()
})

test('a completed handshake stops retransmitting queued frames', () => {
  const ydoc = new Y.Doc()
  const { provider, internal, sent, setConnected, connect, disconnect, sync } = fakeProvider()
  internal._updateHandler = () => undefined
  const attribution = installLocalTransactionAttribution(provider, ydoc)

  ydoc.getText('body').insert(0, 'x')
  expect(sent).toHaveLength(1)

  setConnected(false)
  disconnect()
  setConnected(true)
  connect()
  expect(sent).toHaveLength(2)
  expect(sent[1]).toEqual(sent[0])

  sync(true)
  setConnected(false)
  disconnect()
  setConnected(true)
  connect()
  expect(sent).toHaveLength(2)

  attribution.dispose()
  ydoc.destroy()
})

test('frame encoding matches the documented wire format', () => {
  const group = new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16])
  const update = new Uint8Array([9, 8, 7])
  expect([...encodeLocalTransactionFrame(update, group)]).toEqual([
    0, 4,
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16,
    3, 9, 8, 7,
  ])
})

test('legacy ungrouped frames keep subtype 3', () => {
  const update = new Uint8Array([9, 8, 7])
  expect([...encodeLocalTransactionFrame(update)]).toEqual([0, 3, 3, 9, 8, 7])
})
