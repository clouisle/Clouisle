import { afterEach, expect, test } from 'bun:test'
import * as Y from 'yjs'

import { colslandApi } from '@/lib/api'
import type { ProjectDocumentHistoryUpdatePage } from '@/lib/api/colsland'
import { createHistoryDiffBridge } from './history-diff-extension'
import { createHistoryVersionStorage } from './version-storage'

const originals = {
  listDocumentHistorySessions: colslandApi.listDocumentHistorySessions,
  listDocumentVersionMarkers: colslandApi.listDocumentVersionMarkers,
  listDocumentHistoryUpdates: colslandApi.listDocumentHistoryUpdates,
  getDocumentHistoryState: colslandApi.getDocumentHistoryState,
  resolveDocumentHistoryTarget: colslandApi.resolveDocumentHistoryTarget,
}

afterEach(() => {
  Object.assign(colslandApi, originals)
})

const BASELINE_ID = 'v1|checkpoint|100'
const TARGET_ID = 'v1|checkpoint|200'

function buildUpdatePage(
  overrides: Partial<ProjectDocumentHistoryUpdatePage> = {},
): ProjectDocumentHistoryUpdatePage {
  return {
    items: [],
    has_more: false,
    next_after_id: 200,
    through_update_id: 200,
    missing_ranges: [],
    ...overrides,
  }
}

function targetText(state: Uint8Array): string {
  const doc = new Y.Doc()
  try {
    Y.applyUpdate(doc, state)
    return doc.getText('body').toString()
  } finally {
    doc.destroy()
  }
}

test('a missing delete-only update is not mistaken for a complete replay', async () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  text.insert(0, 'hello')
  const baselineState = Y.encodeStateAsUpdate(doc)
  text.delete(0, 5)
  const targetState = Y.encodeStateAsUpdate(doc)

  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => ({
    bytes: at === 100 ? baselineState : targetState,
    updateId: Number(at),
  })) as typeof colslandApi.getDocumentHistoryState
  // The deletion update is absent, yet the server claims a complete, gap-free
  // range. State vectors would match; the delete set does not.
  colslandApi.listDocumentHistoryUpdates = (async () =>
    buildUpdatePage()) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })

  const result = await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    BASELINE_ID,
    Date.now(),
    new AbortController().signal,
  )

  expect(result.ok).toBe(true)
  const prepared = bridge.takePrepared()
  expect(prepared).not.toBeNull()
  // Consumer-visible: the prepared target must show the authoritative deleted
  // text, not the pre-deletion replay.
  expect(targetText(prepared!.target)).toBe('')
  expect(prepared!.attributions.deletes.isEmpty()).toBe(true)
  // The stream claimed completeness, but the delete set proved otherwise.
  expect(prepared!.replayComplete).toBe(false)
})

test('a complete stream that includes the delete may keep the replay', async () => {
  const doc = new Y.Doc()
  const text = doc.getText('body')
  text.insert(0, 'hello')
  const baselineState = Y.encodeStateAsUpdate(doc)
  const updates: Uint8Array[] = []
  doc.on('update', (update: Uint8Array) => updates.push(update))
  text.delete(0, 5)
  const [deleteUpdate] = updates
  const targetState = Y.encodeStateAsUpdate(doc)

  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => ({
    bytes: at === 100 ? baselineState : targetState,
    updateId: Number(at),
  })) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async () =>
    buildUpdatePage({
      items: [
        {
          id: 200,
          operation_id: 'op-delete',
          update: btoa(String.fromCharCode(...deleteUpdate)),
          author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
          author_verified: true,
          attribution: 'client_declared',
        },
      ],
    })) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    BASELINE_ID,
    Date.now(),
    new AbortController().signal,
  )

  const prepared = bridge.takePrepared()
  expect(prepared?.replayComplete).toBe(true)
  expect(targetText(prepared!.target)).toBe('')
})

test('reaching the page cap keeps the authoritative state instead of a partial replay', async () => {
  const doc = new Y.Doc()
  doc.getText('body').insert(0, 'abc')
  const targetState = Y.encodeStateAsUpdate(doc)
  const emptyBaseline = Y.encodeStateAsUpdate(new Y.Doc())

  let calls = 0
  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => ({
    bytes: at === 100 ? emptyBaseline : targetState,
    updateId: Number(at),
  })) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async () => {
    calls += 1
    return buildUpdatePage({
      has_more: true,
      next_after_id: 100 + calls,
      through_update_id: 200,
    })
  }) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
    maxUpdatePages: 2,
  })

  await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    BASELINE_ID,
    Date.now(),
    new AbortController().signal,
  )

  const prepared = bridge.takePrepared()
  expect(calls).toBe(2)
  expect(prepared?.replayComplete).toBe(false)
  expect(targetText(prepared!.target)).toBe('abc')
})

test('a non-advancing cursor is treated as an incomplete stream', async () => {
  const baselineState = Y.encodeStateAsUpdate(new Y.Doc())
  colslandApi.getDocumentHistoryState = (async () => ({
    bytes: baselineState,
    updateId: 100,
  })) as typeof colslandApi.getDocumentHistoryState
  let calls = 0
  colslandApi.listDocumentHistoryUpdates = (async () => {
    calls += 1
    return buildUpdatePage({ has_more: true, next_after_id: 100 })
  }) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    BASELINE_ID,
    Date.now(),
    new AbortController().signal,
  )

  expect(calls).toBe(1)
  expect(bridge.takePrepared()?.replayComplete).toBe(false)
})

test('reported missing archive ranges mark the stream incomplete', async () => {
  const baselineState = Y.encodeStateAsUpdate(new Y.Doc())
  colslandApi.getDocumentHistoryState = (async () => ({
    bytes: baselineState,
    updateId: 100,
  })) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async () =>
    buildUpdatePage({
      missing_ranges: [{ from_update_id: 150, to_update_id: 160 }],
    })) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    BASELINE_ID,
    Date.now(),
    new AbortController().signal,
  )

  expect(bridge.takePrepared()?.replayComplete).toBe(false)
})

test('an aborted selection publishes no prepared replay', async () => {
  const controller = new AbortController()
  controller.abort()
  colslandApi.listDocumentHistoryUpdates = (async () =>
    buildUpdatePage()) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    BASELINE_ID,
    Date.now(),
    controller.signal,
  )

  expect(bridge.takePrepared()).toBeNull()
})

test('a session comparison starts from the state before its first update', async () => {
  const doc = new Y.Doc()
  doc.getText('body').insert(0, 'session')
  const targetState = Y.encodeStateAsUpdate(doc)
  const baselineDoc = new Y.Doc()
  baselineDoc.getText('body').insert(0, 'before')
  const baselineState = Y.encodeStateAsUpdate(baselineDoc)

  const stateRequests: number[] = []
  let streamParams: { after_id?: number; through_id?: number } | undefined
  colslandApi.listDocumentHistorySessions = (async () => ({
    items: [
      {
        id: 'group:session-1',
        operation_group_id: 'session-1',
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        attribution: 'client_declared',
        author_verified: true,
        legacy: false,
        start_update_id: 150,
        end_update_id: 200,
        through_update_id: 200,
        update_count: 3,
        byte_size: 9,
        started_at: '2026-01-02T10:00:00Z',
        ended_at: '2026-01-02T10:05:00Z',
        status: 'closed',
        status_known: true,
      },
    ],
    has_more: false,
    next_before_id: null,
    total_sessions: 1,
    through_update_id: 200,
    latest_update_id: 200,
  })) as typeof colslandApi.listDocumentHistorySessions
  colslandApi.listDocumentVersionMarkers = (async () =>
    []) as typeof colslandApi.listDocumentVersionMarkers
  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => {
    const id = Number(at)
    stateRequests.push(id)
    return { bytes: id === 200 ? targetState : baselineState, updateId: id }
  }) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async (_project, _document, params) => {
    streamParams = params
    return buildUpdatePage({ through_update_id: 200 })
  }) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  // The panel lists first; that is what records the session bounds for the id.
  await storage.list(new AbortController().signal)

  const result = await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    // Another user's session ended at 180, after this session started at 150.
    // It must not become the comparison baseline.
    'v1|checkpoint|180',
    Date.now(),
    new AbortController().signal,
  )

  expect(result.ok).toBe(true)
  expect(streamParams).toMatchObject({ after_id: 149, through_id: 200 })
  expect(stateRequests).toEqual([149, 200])
  const prepared = bridge.takePrepared()
  expect(prepared?.session).toEqual({
    sessionId: 'session-1',
    baselineThroughId: 149,
    targetThroughId: 200,
    authorId: 'user-1',
    status: 'closed',
  })
  expect(prepared?.authorLabels['user-1']).toBe('Ada')

  doc.destroy()
  baselineDoc.destroy()
})

test('a legacy timeline row keeps the ordinary comparison baseline', async () => {
  const state = Y.encodeStateAsUpdate(new Y.Doc())
  const stateRequests: number[] = []
  let streamParams: { after_id?: number; through_id?: number } | undefined
  colslandApi.listDocumentHistorySessions = (async () => ({
    items: [
      {
        id: 'bucket:unknown:1767355200000',
        operation_group_id: null,
        author: null,
        attribution: 'unknown',
        author_verified: false,
        legacy: true,
        start_update_id: 150,
        end_update_id: 200,
        through_update_id: 200,
        update_count: 4,
        byte_size: 12,
        started_at: '2026-01-02T10:00:00Z',
        ended_at: '2026-01-02T10:05:00Z',
        status: 'unknown',
        status_known: false,
      },
    ],
    has_more: false,
    next_before_id: null,
    total_sessions: 1,
    through_update_id: 200,
    latest_update_id: 200,
  })) as typeof colslandApi.listDocumentHistorySessions
  colslandApi.listDocumentVersionMarkers = (async () =>
    []) as typeof colslandApi.listDocumentVersionMarkers
  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => {
    stateRequests.push(Number(at))
    return { bytes: state, updateId: Number(at) }
  }) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async (_project, _document, params) => {
    streamParams = params
    return buildUpdatePage({ through_update_id: 200 })
  }) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  await storage.list(new AbortController().signal)

  await storage.getAttributions(
    { type: 'snapshot', id: TARGET_ID },
    'v1|checkpoint|100',
    Date.now(),
    new AbortController().signal,
  )

  expect(streamParams).toMatchObject({ after_id: 100, through_id: 200 })
  expect(stateRequests).toEqual([100, 200])
  expect(bridge.takePrepared()?.session ?? null).toBeNull()
})

test('a selected session does not claim another tab of the same user', async () => {
  const toBase64 = (bytes: Uint8Array) =>
    btoa(String.fromCharCode(...bytes))

  const baselineDoc = new Y.Doc()
  const baselineState = Y.encodeStateAsUpdate(baselineDoc)

  const tabA = new Y.Doc()
  tabA.clientID = 101
  Y.applyUpdate(tabA, baselineState)
  const aUpdates: Uint8Array[] = []
  tabA.on('update', (update: Uint8Array) => aUpdates.push(update))
  tabA.getText('body').insert(0, 'A')
  tabA.getText('body').insert(1, 'C')

  const tabB = new Y.Doc()
  tabB.clientID = 202
  Y.applyUpdate(tabB, baselineState)
  const bUpdates: Uint8Array[] = []
  tabB.on('update', (update: Uint8Array) => bUpdates.push(update))
  tabB.getText('body').insert(0, 'B')

  const targetDoc = new Y.Doc()
  Y.applyUpdate(targetDoc, baselineState)
  for (const update of [aUpdates[0], bUpdates[0], aUpdates[1]]) {
    Y.applyUpdate(targetDoc, update)
  }
  const targetState = Y.encodeStateAsUpdate(targetDoc)

  colslandApi.listDocumentHistorySessions = (async () => ({
    items: [
      {
        id: 'group:session-a',
        operation_group_id: 'session-a',
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        attribution: 'client_declared',
        author_verified: true,
        legacy: false,
        start_update_id: 10,
        end_update_id: 30,
        through_update_id: 30,
        update_count: 2,
        byte_size: 4,
        started_at: '2026-01-02T10:00:00Z',
        ended_at: '2026-01-02T10:05:00Z',
        status: 'closed',
        status_known: true,
      },
    ],
    has_more: false,
    next_before_id: null,
    total_sessions: 1,
    through_update_id: 30,
    latest_update_id: 30,
  })) as typeof colslandApi.listDocumentHistorySessions
  colslandApi.listDocumentVersionMarkers = (async () =>
    []) as typeof colslandApi.listDocumentVersionMarkers
  colslandApi.getDocumentHistoryState = (async (_project, _document, at) => ({
    bytes: Number(at) === 30 ? targetState : baselineState,
    updateId: Number(at),
  })) as typeof colslandApi.getDocumentHistoryState
  colslandApi.listDocumentHistoryUpdates = (async () => ({
    items: [
      {
        id: 10,
        operation_id: 'op-a1',
        update: toBase64(aUpdates[0]),
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        author_verified: true,
        operation_group_id: 'session-a',
      },
      {
        id: 20,
        operation_id: 'op-b1',
        update: toBase64(bUpdates[0]),
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        author_verified: true,
        operation_group_id: 'session-b',
      },
      {
        id: 30,
        operation_id: 'op-a2',
        update: toBase64(aUpdates[1]),
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        author_verified: true,
        operation_group_id: 'session-a',
      },
    ],
    has_more: false,
    next_after_id: 30,
    through_update_id: 30,
    missing_ranges: [],
  })) as typeof colslandApi.listDocumentHistoryUpdates

  const bridge = createHistoryDiffBridge()
  const storage = createHistoryVersionStorage({
    projectId: 'project-1',
    documentId: 'doc-1',
    bridge,
    getEditor: () => null,
  })
  await storage.list(new AbortController().signal)
  await storage.getAttributions(
    { type: 'snapshot', id: 'v1|checkpoint|30' },
    // The other tab's session happens to be the previous timeline row.
    'v1|checkpoint|20',
    Date.now(),
    new AbortController().signal,
  )

  const prepared = bridge.takePrepared()
  expect(prepared?.session).toMatchObject({
    sessionId: 'session-a',
    baselineThroughId: 9,
    targetThroughId: 30,
  })
  // Tab A's two structs keep their author; tab B's concurrent struct from the
  // same user is not folded into the selected session.
  expect(prepared!.attributions.inserts.has(101, 0)).toBe(true)
  expect(prepared!.attributions.inserts.has(101, 1)).toBe(true)
  expect(prepared!.attributions.inserts.has(202, 0)).toBe(false)

  baselineDoc.destroy()
  tabA.destroy()
  tabB.destroy()
  targetDoc.destroy()
})
