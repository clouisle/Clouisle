import { expect, test } from 'bun:test'
import * as Y from 'yjs'
import * as YH from '@y/y'
import {
  buildHistoryAttributions,
  formatAuthorLabels,
  type HistoryUpdateAuthor,
  type HistoryUpdateEntry,
} from './history-attribution'

const toBase64 = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes))

function captureUpdates(doc: Y.Doc) {
  const updates: Uint8Array[] = []
  doc.on('update', (update: Uint8Array) => updates.push(update))
  return updates
}

function author(id: string, username: string): HistoryUpdateAuthor {
  return { id, username }
}

function entry(
  id: number,
  update: Uint8Array,
  who: HistoryUpdateAuthor | null,
  verified = true,
  operationId: string | null = null,
): HistoryUpdateEntry {
  return {
    id,
    operation_id: operationId,
    update: toBase64(update),
    author: who,
    author_verified: verified,
  }
}

function attrsFor(
  map: YH.IdMap<YH.ContentAttribute<string>>,
  client: number,
  clock: number,
  len: number,
): string[] {
  return map
    .slice(client, clock, len)
    .flatMap(range => range.attrs ?? [])
    .map(attr => (typeof attr.val === 'string' ? attr.val : JSON.stringify(attr.val)))
}

test('attributes adjacent insertions to their real authors', () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  const updates = captureUpdates(doc)
  text.insert(0, 'ab')
  text.insert(2, 'cd')
  const [first, second] = updates
  const firstStruct = YH.decodeUpdate(first).structs[0]
  const secondStruct = YH.decodeUpdate(second).structs[0]

  const result = buildHistoryAttributions(
    [
      entry(101, second, author('lin', 'Lin'), true, 'op-lin'),
      entry(100, first, author('ada', 'Ada'), true, 'op-ada'),
    ],
    { baselineThroughId: 0, targetThroughId: 200 },
  )

  expect(attrsFor(result.contentMap.inserts, firstStruct.id.client, firstStruct.id.clock, firstStruct.length)).toEqual(['ada'])
  expect(attrsFor(result.contentMap.inserts, secondStruct.id.client, secondStruct.id.clock, secondStruct.length)).toEqual(['lin'])
  expect(result.hasAttribution).toBe(true)
  expect(result.authorLabels).toEqual({ ada: 'Ada', lin: 'Lin' })
  expect(result.ambiguousRanges).toBe(0)
})

test('attributes a deletion to the verified deleter, not the original inserter', () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  const updates = captureUpdates(doc)
  text.insert(0, 'hello')
  text.delete(0, 5)
  const [insertion, deletion] = updates
  const inserted = YH.decodeUpdate(insertion).structs[0]
  const deleted = YH.decodeUpdate(deletion).ds.clients.get(inserted.id.client)?.getIds()[0]

  const result = buildHistoryAttributions(
    [
      entry(110, insertion, author('ada', 'Ada'), true, 'op-ins'),
      entry(120, deletion, author('bob', 'Bob'), true, 'op-del'),
    ],
    { baselineThroughId: 100, targetThroughId: 200 },
  )

  const deleteRanges = result.contentMap.deletes.slice(
    inserted.id.client,
    deleted!.clock,
    deleted!.len,
  )
  expect(deleteRanges.flatMap(range => range.attrs ?? []).map(attr => (typeof attr.val === 'string' ? attr.val : JSON.stringify(attr.val)))).toEqual(['bob'])
})

test('an unverified record-level author is never used for attribution', () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  const updates = captureUpdates(doc)
  text.insert(0, 'secret')
  const inserted = YH.decodeUpdate(updates[0]).structs[0]

  const result = buildHistoryAttributions(
    [entry(100, updates[0], author('ada', 'Ada'), false, 'op-relay')],
    { baselineThroughId: 0, targetThroughId: 200 },
  )

  expect(result.contentMap.inserts.has(inserted.id.client, inserted.id.clock)).toBe(false)
  expect(result.hasAttribution).toBe(false)
})

test('byte-identical deletes by two verified authors stay unknown', () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  const updates = captureUpdates(doc)
  text.insert(0, 'x')
  text.delete(0, 1)
  const [insertion, deletion] = updates
  const inserted = YH.decodeUpdate(insertion).structs[0]
  const deleted = YH.decodeUpdate(deletion).ds.clients.get(inserted.id.client)?.getIds()[0]

  const result = buildHistoryAttributions(
    [
      entry(100, insertion, author('ada', 'Ada'), true, 'op-ins'),
      // Two distinct accepted operations produced identical bytes. Arrival
      // order (and therefore "first sender") must not pick a winner.
      entry(110, deletion, author('ada', 'Ada'), true, 'op-del-ada'),
      entry(111, deletion, author('bob', 'Bob'), true, 'op-del-bob'),
    ],
    { baselineThroughId: 0, targetThroughId: 200 },
  )

  const ranges = result.contentMap.deletes.slice(
    inserted.id.client,
    deleted!.clock,
    deleted!.len,
  )
  expect(ranges.flatMap(range => range.attrs ?? [])).toEqual([])
  expect(result.ambiguousRanges).toBeGreaterThan(0)
})

test('replays the same operation id once and ignores out-of-order rows', () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  const updates = captureUpdates(doc)
  text.insert(0, 'ok')
  const inserted = YH.decodeUpdate(updates[0]).structs[0]

  const result = buildHistoryAttributions(
    [
      entry(120, updates[0], author('ada', 'Ada'), true, 'op-same'),
      entry(100, updates[0], author('ada', 'Ada'), true, 'op-same'),
      entry(300, updates[0], author('bob', 'Bob'), true, 'op-outside'),
    ],
    { baselineThroughId: 0, targetThroughId: 200 },
  )

  expect(attrsFor(result.contentMap.inserts, inserted.id.client, inserted.id.clock, inserted.length)).toEqual(['ada'])
  expect(result.ambiguousRanges).toBe(0)
})

test('malformed and missing updates leave the range unknown without throwing', () => {
  const result = buildHistoryAttributions(
    [
      { id: 101, update: 'not-base64!!', author: author('ada', 'Ada'), author_verified: true },
      { id: 102, update: '', author: author('lin', 'Lin'), author_verified: true },
    ],
    { baselineThroughId: 0, targetThroughId: 200 },
  )

  expect(result.undecodableRows).toBe(1)
  expect(result.hasAttribution).toBe(false)
  expect(result.contentMap.inserts.isEmpty()).toBe(true)
  expect(result.contentMap.deletes.isEmpty()).toBe(true)
})

test('a session group excludes another session by the same author', () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  const updates = captureUpdates(doc)
  text.insert(0, 'a')
  text.insert(1, 'b')
  text.insert(2, 'c')
  const first = YH.decodeUpdate(updates[0]).structs[0]
  const other = YH.decodeUpdate(updates[1]).structs[0]
  const last = YH.decodeUpdate(updates[2]).structs[0]
  const rows: HistoryUpdateEntry[] = [
    { ...entry(100, updates[0], author('ada', 'Ada'), true, 'op-a'), operation_group_id: 'session-a' },
    { ...entry(110, updates[1], author('ada', 'Ada'), true, 'op-b'), operation_group_id: 'session-b' },
    { ...entry(120, updates[2], author('ada', 'Ada'), true, 'op-c'), operation_group_id: 'session-a' },
  ]

  // Both sessions belong to the same verified user; only the group id proves
  // which updates the selected session actually produced.
  const all = buildHistoryAttributions(rows, { baselineThroughId: 0, targetThroughId: 200 })
  const selected = buildHistoryAttributions(
    rows,
    { baselineThroughId: 0, targetThroughId: 200 },
    { sessionGroupId: 'session-a' },
  )

  expect(attrsFor(all.contentMap.inserts, other.id.client, other.id.clock, other.length)).toEqual(['ada'])
  expect(attrsFor(selected.contentMap.inserts, first.id.client, first.id.clock, first.length)).toEqual(['ada'])
  expect(attrsFor(selected.contentMap.inserts, other.id.client, other.id.clock, other.length)).toEqual([])
  expect(attrsFor(selected.contentMap.inserts, last.id.client, last.id.clock, last.length)).toEqual(['ada'])
})

test('formats multiple authors with the locale list rules', () => {
  const labels = { ada: 'Ada', lin: 'Lin' }
  const english = new Intl.ListFormat('en', { type: 'conjunction' })
  const chinese = new Intl.ListFormat('zh', { type: 'conjunction' })

  expect(formatAuthorLabels(['ada', 'lin'], id => labels[id], english)).toBe('Ada and Lin')
  expect(formatAuthorLabels(['ada', 'lin'], id => labels[id], chinese)).toContain('Ada')
  expect(formatAuthorLabels(['unknown-id'], () => undefined, english)).toBe('unknown-id')
  expect(formatAuthorLabels([], () => undefined, english)).toBeNull()
})
