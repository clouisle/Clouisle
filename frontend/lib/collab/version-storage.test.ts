import { afterEach, describe, expect, test } from 'bun:test'

import {
  ApiError,
  colslandApi,
  type ProjectDocumentHistoryEntry,
  type ProjectDocumentHistorySession,
  type ProjectDocumentHistorySessionPage,
  type ProjectDocumentVersionMarker,
} from '@/lib/api'
import {
  createHistoryVersionStorage,
  type HistoryVersionStorage,
} from './version-storage'

const HISTORY_PAGE_SIZE = 30

const originals = {
  listDocumentHistory: colslandApi.listDocumentHistory,
  listDocumentHistorySessions: colslandApi.listDocumentHistorySessions,
  listDocumentVersionMarkers: colslandApi.listDocumentVersionMarkers,
  getDocumentHistoryState: colslandApi.getDocumentHistoryState,
  resolveDocumentHistoryTarget: colslandApi.resolveDocumentHistoryTarget,
  createDocumentVersionMarker: colslandApi.createDocumentVersionMarker,
  renameDocumentVersionMarker: colslandApi.renameDocumentVersionMarker,
  deleteDocumentVersionMarker: colslandApi.deleteDocumentVersionMarker,
}

afterEach(() => {
  Object.assign(colslandApi, originals)
})

function marker(
  through: number,
  name: string,
  createdAt = '2026-01-02T00:00:00Z',
): ProjectDocumentVersionMarker {
  return {
    id: `marker-${through}`,
    document_id: 'doc-1',
    through_update_id: through,
    name,
    created_at: createdAt,
    created_by: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
  }
}

function session(
  overrides: Partial<ProjectDocumentHistorySession> & { end_update_id: number },
): ProjectDocumentHistorySession {
  const end = overrides.end_update_id
  return {
    id: `group:session-${end}`,
    operation_group_id: `session-${end}`,
    author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
    attribution: 'client_declared',
    author_verified: true,
    legacy: false,
    start_update_id: end,
    end_update_id: end,
    through_update_id: end,
    update_count: 1,
    byte_size: 4,
    started_at: '2026-01-02T00:00:00Z',
    ended_at: '2026-01-02T00:00:00Z',
    status: 'closed',
    status_known: true,
    boundaries: [],
    part: 1,
    parts: 1,
    ...overrides,
  }
}

function sessionPage(
  items: ProjectDocumentHistorySession[],
  overrides: Partial<ProjectDocumentHistorySessionPage> = {},
): ProjectDocumentHistorySessionPage {
  const newest = items[0]?.end_update_id ?? 0
  return {
    items,
    has_more: false,
    next_before_id: null,
    total_sessions: items.length,
    through_update_id: newest,
    latest_update_id: newest,
    ...overrides,
  }
}

async function listPage(
  storage: HistoryVersionStorage,
  cursor?: string,
) {
  const result = await storage.list(new AbortController().signal, cursor)
  expect(result.ok).toBe(true)
  if (!result.ok) throw new Error('history listing failed')
  return result.value
}

describe('history version storage', () => {
  test('lists user sessions merged with named versions and loads state by id', async () => {
    const requested: Array<number | undefined> = []
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        session({ end_update_id: 200 }),
        session({
          end_update_id: 100,
          id: 'group:lin',
          operation_group_id: 'lin-session',
          author: { id: 'user-2', username: 'Lin', email: 'lin@example.com' },
        }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () => [
      marker(200, 'Launch copy', '2026-02-01T09:30:00Z'),
    ]) as typeof colslandApi.listDocumentVersionMarkers
    colslandApi.getDocumentHistoryState = (async (_project, _document, at) => {
      requested.push(typeof at === 'number' ? at : undefined)
      return { bytes: new Uint8Array([at as number]), updateId: at as number }
    }) as typeof colslandApi.getDocumentHistoryState

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const page = await listPage(storage)
    // The marker labels the session that ends at its through id instead of
    // adding a duplicate anonymous record for the same state.
    expect(page.snapshots.map(snapshot => snapshot.name ?? snapshot.id)).toEqual([
      'Launch copy',
      'v1|checkpoint|100',
    ])
    expect(page.snapshots.map(snapshot => snapshot.by)).toEqual([
      ['user-1'],
      ['user-2'],
    ])
    // A named version keeps its own creation time; it must not borrow the
    // current session row's timestamp.
    expect(page.snapshots[0].createdAt).toBe(
      Date.parse('2026-02-01T09:30:00Z'),
    )
    expect(page.nextCursor).toBeUndefined()

    const content = await storage.getContent('v1|checkpoint|100')
    expect(content).toEqual({ ok: true, value: new Uint8Array([100]) })
    expect(requested).toEqual([100])
  })

  test('shows a named version on a document with no updates', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([], {
        through_update_id: 0,
        latest_update_id: 0,
      })) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () => [
      marker(0, 'Empty document', '2026-03-01T08:00:00Z'),
    ]) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const page = await listPage(storage)
    expect(page.snapshots).toHaveLength(1)
    expect(page.snapshots[0]).toMatchObject({
      id: 'v1|marker|marker-0|0',
      name: 'Empty document',
      createdAt: Date.parse('2026-03-01T08:00:00Z'),
      by: ['user-1'],
    })
    expect(page.nextCursor).toBeUndefined()
  })

  test('a legacy session renders one record with an unknown author', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        session({
          end_update_id: 303,
          id: 'bucket:unknown:1767355200000',
          operation_group_id: null,
          author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
          attribution: 'unknown',
          author_verified: false,
          legacy: true,
        }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const page = await listPage(storage)
    expect(page.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|303',
    ])
    // A legacy row is not proven to belong to the user the client happened to
    // send it from.
    expect(page.snapshots[0].by).toEqual([])
    expect(page.snapshots[0].metadata).toMatchObject({
      kind: 'operation',
      legacy: true,
      start_update_id: 303,
      end_update_id: 303,
    })
  })

  test('pages sessions with a pinned snapshot and a strict end-update cursor', async () => {
    const calls: Array<{
      before_id?: number
      through_update_id?: number
      limit?: number
    }> = []
    colslandApi.listDocumentHistorySessions = (async (_project, _document, params = {}) => {
      calls.push(params)
      if (params.before_id === undefined) {
        return sessionPage(
          Array.from({ length: 30 }, (_, index) =>
            session({ end_update_id: 600 - index }),
          ),
          {
            has_more: true,
            next_before_id: 571,
            total_sessions: 31,
            through_update_id: 600,
            latest_update_id: 700,
          },
        )
      }
      return sessionPage([session({ end_update_id: 570 })], {
        through_update_id: 600,
        latest_update_id: 700,
      })
    }) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const first = await listPage(storage)
    expect(first.snapshots).toHaveLength(30)
    expect(first.nextCursor).toBe('571')
    expect(calls[0].limit).toBe(30)
    expect(calls[0].before_id).toBeUndefined()
    expect(calls[0].through_update_id).toBeUndefined()

    const second = await listPage(storage, first.nextCursor)
    expect(second.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|570',
    ])
    expect(second.nextCursor).toBeUndefined()
    // Later pages pin the first page's snapshot so concurrent writes cannot
    // shift the window and repeat or skip a session.
    expect(calls[1]).toMatchObject({
      before_id: 571,
      limit: 30,
      through_update_id: 600,
    })
  })

  test('creates, renames and deletes named markers only', async () => {
    const created: Array<{ name: string; through_update_id?: number }> = []
    const renamed: string[] = []
    const deleted: string[] = []
    colslandApi.resolveDocumentHistoryTarget = (async () => ({
      through_update_id: 42,
    })) as typeof colslandApi.resolveDocumentHistoryTarget
    colslandApi.createDocumentVersionMarker = (async (_project, _document, input) => {
      created.push(input)
      return marker(42, input.name)
    }) as typeof colslandApi.createDocumentVersionMarker
    colslandApi.renameDocumentVersionMarker = (async (_project, _document, id, name) => {
      renamed.push(`${id}:${name}`)
      return marker(42, name)
    }) as typeof colslandApi.renameDocumentVersionMarker
    colslandApi.deleteDocumentVersionMarker = (async (_project, _document, id) => {
      deleted.push(id)
      return { id }
    }) as typeof colslandApi.deleteDocumentVersionMarker

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const createdSnapshot = await storage.create?.(new Uint8Array(), 'Checkpoint')
    expect(createdSnapshot?.ok).toBe(true)
    if (createdSnapshot?.ok) {
      expect(createdSnapshot.value.id).toBe('v1|marker|marker-42|42')
    }
    expect(created).toEqual([{ name: 'Checkpoint', through_update_id: 42 }])

    expect(await storage.rename?.('v1|marker|marker-42|42', 'Renamed')).toEqual({
      ok: true,
      value: undefined,
    })
    expect(renamed).toEqual(['marker-42:Renamed'])
    expect(await storage.remove?.('v1|marker|marker-42|42')).toEqual({
      ok: true,
      value: undefined,
    })
    expect(deleted).toEqual(['marker-42'])
    expect(await storage.remove?.('v1|checkpoint|42')).toEqual({
      ok: false,
      error: { type: 'forbidden' },
    })
  })

  test('viewers cannot mutate history', async () => {
    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
      canWrite: false,
    })
    expect(await storage.create?.(new Uint8Array(), 'x')).toEqual({
      ok: false,
      error: { type: 'forbidden' },
    })
    expect(await storage.restore?.('v1|checkpoint|42')).toEqual({
      ok: false,
      error: { type: 'forbidden' },
    })
  })

  test('every named version inside one session replaces its own segment label', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        session({ end_update_id: 303 }),
        session({ end_update_id: 302, start_update_id: 302 }),
        session({ end_update_id: 301 }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () => [
      marker(302, 'Alpha'),
      {
        ...marker(301, 'Beta'),
        created_by: { id: 'user-2', username: 'Lin', email: 'lin@example.com' },
      },
    ] as ProjectDocumentVersionMarker[]) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })
    const page = await listPage(storage)

    expect(page.snapshots.map(snapshot => snapshot.name ?? snapshot.id)).toEqual([
      'v1|checkpoint|303',
      'Alpha',
      'Beta',
    ])
    expect(page.snapshots.map(snapshot => snapshot.by)).toEqual([
      ['user-1'],
      ['user-1'],
      ['user-2'],
    ])
  })

  test('one server session is one timeline record with its full range', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        session({
          end_update_id: 305,
          start_update_id: 303,
          update_count: 3,
        }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })
    const page = await listPage(storage)

    expect(page.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|305',
    ])
    expect(page.snapshots[0].by).toEqual(['user-1'])
    expect(page.snapshots[0].metadata).toMatchObject({
      kind: 'operation',
      start_update_id: 303,
      end_update_id: 305,
      update_count: 3,
      operation_group_id: 'session-305',
    })
    expect(page.nextCursor).toBeUndefined()
  })

  test('a new page visit is a separate timeline record', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        session({ end_update_id: 305, operation_group_id: 'session-2' }),
        session({ end_update_id: 304, operation_group_id: 'session-1' }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })
    const page = await listPage(storage)

    expect(page.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|305',
      'v1|checkpoint|304',
    ])
  })

  test('another author interleaved inside a session neither splits nor absorbs it', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        // Ada's session spans rows 302..305; Lin wrote row 304 in between.
        session({
          end_update_id: 305,
          start_update_id: 302,
          update_count: 3,
        }),
        session({
          end_update_id: 304,
          start_update_id: 304,
          id: 'group:lin',
          operation_group_id: 'lin-session',
          author: { id: 'user-2', username: 'Lin', email: 'lin@example.com' },
        }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })
    const page = await listPage(storage)

    expect(page.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|305',
      'v1|checkpoint|304',
    ])
    expect(page.snapshots.map(snapshot => snapshot.by)).toEqual([
      ['user-1'],
      ['user-2'],
    ])
    // The server session end is authoritative; the client must not re-derive
    // contiguous runs from adjacent raw rows.
    expect(page.snapshots[0].metadata).toMatchObject({
      start_update_id: 302,
      end_update_id: 305,
    })
  })

  test('a marker splits one session into two parts and labels the older part', async () => {
    colslandApi.listDocumentHistorySessions = (async () =>
      sessionPage([
        session({
          end_update_id: 303,
          start_update_id: 303,
          id: 'group:session-1:2',
          operation_group_id: 'session-1',
          part: 2,
          parts: 2,
        }),
        session({
          end_update_id: 302,
          start_update_id: 301,
          id: 'group:session-1:1',
          operation_group_id: 'session-1',
          boundaries: ['marker'],
          part: 1,
          parts: 2,
        }),
      ])) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () => [
      marker(302, 'Alpha'),
    ]) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })
    const page = await listPage(storage)

    expect(page.snapshots.map(snapshot => snapshot.name ?? snapshot.id)).toEqual([
      'v1|checkpoint|303',
      'Alpha',
    ])
  })

  test('re-listing and later pages never duplicate a session or its marker', async () => {
    let call = 0
    colslandApi.listDocumentHistorySessions = (async () => {
      call += 1
      if (call === 1) {
        return sessionPage([session({ end_update_id: 100 })], {
          has_more: true,
          next_before_id: 100,
        })
      }
      return sessionPage([session({ end_update_id: 70 })], {
        through_update_id: 100,
      })
    }) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentVersionMarkers = (async () => [
      marker(100, 'One'),
      marker(70, 'Two'),
    ]) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const first = await listPage(storage)
    expect(first.snapshots.map(snapshot => snapshot.name)).toEqual(['One'])
    expect(first.nextCursor).toBe('100')

    const second = await listPage(storage, first.nextCursor)
    expect(second.snapshots.map(snapshot => snapshot.name)).toEqual(['Two'])

    // A fresh listing is a new snapshot and may show the same markers again.
    call = 0
    const fresh = await listPage(storage)
    expect(fresh.snapshots.map(snapshot => snapshot.name)).toEqual(['One'])
  })

  test('naming a version ends the live edit session', async () => {
    const boundaries: string[] = []
    colslandApi.resolveDocumentHistoryTarget = (async () => ({
      through_update_id: 42,
    })) as typeof colslandApi.resolveDocumentHistoryTarget
    colslandApi.createDocumentVersionMarker = (async (_project, _document, input) =>
      marker(42, input.name)) as typeof colslandApi.createDocumentVersionMarker

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
      onVersionBoundary: () => boundaries.push('boundary'),
    })

    const result = await storage.create?.(new Uint8Array(), 'Named')
    expect(result?.ok).toBe(true)
    expect(boundaries).toEqual(['boundary'])
  })

  test('a 503 session listing still lists raw records and their marker', async () => {
    const rawCalls: Array<{ before_id?: number; limit?: number }> = []
    colslandApi.listDocumentHistorySessions = (async () => {
      throw new ApiError(503, 'unavailable')
    }) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentHistory = (async (_project, _document, params = {}) => {
      rawCalls.push(params)
      return {
        items: [
          {
            id: 100,
            operation_group_id: 'session-1',
            author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
            author_verified: true,
            client_id: null,
            byte_size: 4,
            created_at: '2026-01-02T10:04:00Z',
          },
          {
            id: 99,
            operation_group_id: 'session-1',
            author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
            author_verified: true,
            client_id: null,
            byte_size: 4,
            created_at: '2026-01-02T10:01:00Z',
          },
          {
            id: 50,
            operation_group_id: null,
            author: { id: 'user-2', username: 'Lin', email: 'lin@example.com' },
            author_verified: true,
            client_id: null,
            byte_size: 4,
            created_at: '2026-01-02T09:58:00Z',
          },
        ],
        total: 3,
        page: 1,
        page_size: HISTORY_PAGE_SIZE,
      } as { items: ProjectDocumentHistoryEntry[]; total: number; page: number; page_size: number }
    }) as unknown as typeof colslandApi.listDocumentHistory
    colslandApi.listDocumentVersionMarkers = (async () => [
      marker(100, 'Launch copy', '2026-02-01T09:30:00Z'),
    ]) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const page = await listPage(storage)
    expect(rawCalls).toEqual([{ limit: HISTORY_PAGE_SIZE }])
    // The newest bucket is hosted by the named version instead of an
    // anonymous duplicate; the older bucket is still one raw-log record.
    expect(page.snapshots.map(snapshot => snapshot.name ?? snapshot.id)).toEqual([
      'Launch copy',
      'v1|checkpoint|50',
    ])
    expect(page.snapshots.map(snapshot => snapshot.by)).toEqual([
      ['user-1'],
      ['user-2'],
    ])
    expect(page.snapshots[1].metadata).toMatchObject({
      kind: 'operation',
      legacy: true,
      start_update_id: 50,
      end_update_id: 50,
      update_count: 1,
    })
    expect(page.nextCursor).toBeUndefined()
  })

  test('a 404 session listing degrades to time buckets without inventing authors', async () => {
    colslandApi.listDocumentHistorySessions = (async () => {
      throw new ApiError(404, 'not found')
    }) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentHistory = (async () => ({
      items: [
        {
          id: 200,
          operation_group_id: 'session-2',
          author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
          author_verified: true,
          client_id: null,
          byte_size: 8,
          created_at: '2026-01-02T10:00:00Z',
        },
        {
          id: 150,
          operation_group_id: 'session-1',
          author: { id: 'user-2', username: 'Lin', email: 'lin@example.com' },
          author_verified: false,
          client_id: null,
          byte_size: 4,
          created_at: '2026-01-02T09:00:00Z',
        },
      ],
      total: 2,
      page: 1,
      page_size: HISTORY_PAGE_SIZE,
    })) as unknown as typeof colslandApi.listDocumentHistory
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const page = await listPage(storage)
    expect(page.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|200',
      'v1|checkpoint|150',
    ])
    // An unverified sender separates records but is never shown as author.
    expect(page.snapshots.map(snapshot => snapshot.by)).toEqual([
      ['user-1'],
      [],
    ])
  })

  test('fallback pages advance a strict cursor and never repeat a bucket', async () => {
    const rawCalls: Array<{ before_id?: number; limit?: number }> = []
    const firstPage = Array.from({ length: HISTORY_PAGE_SIZE }, (_, index) => {
      const id = 130 - index
      const createdAt = new Date(
        Date.parse('2026-01-02T13:00:00Z') - index * 6 * 60 * 1000,
      ).toISOString()
      return {
        id,
        operation_group_id: null,
        author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
        author_verified: true,
        client_id: null,
        byte_size: 4,
        created_at: id === 101 ? '2026-01-02T10:07:00Z' : createdAt,
      }
    })
    colslandApi.listDocumentHistorySessions = (async () => {
      throw new ApiError(503, 'unavailable')
    }) as typeof colslandApi.listDocumentHistorySessions
    colslandApi.listDocumentHistory = (async (_project, _document, params = {}) => {
      rawCalls.push(params)
      if (params.before_id === undefined) {
        return {
          items: firstPage,
          total: firstPage.length + 2,
          page: 1,
          page_size: HISTORY_PAGE_SIZE,
        }
      }
      return {
        // 100 continues the bucket that ended at 101 on the previous page.
        items: [
          {
            id: 100,
            operation_group_id: null,
            author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
            author_verified: true,
            client_id: null,
            byte_size: 4,
            created_at: '2026-01-02T10:06:00Z',
          },
          {
            id: 90,
            operation_group_id: null,
            author: { id: 'user-1', username: 'Ada', email: 'ada@example.com' },
            author_verified: true,
            client_id: null,
            byte_size: 4,
            created_at: '2026-01-02T09:00:00Z',
          },
        ],
        total: firstPage.length + 2,
        page: 1,
        page_size: HISTORY_PAGE_SIZE,
      }
    }) as unknown as typeof colslandApi.listDocumentHistory
    colslandApi.listDocumentVersionMarkers = (async () =>
      []) as typeof colslandApi.listDocumentVersionMarkers

    const storage = createHistoryVersionStorage({
      projectId: 'project-1',
      documentId: 'doc-1',
      getEditor: () => null,
    })

    const first = await listPage(storage)
    expect(first.snapshots).toHaveLength(HISTORY_PAGE_SIZE)
    expect(first.nextCursor).toBe('101')

    const second = await listPage(storage, first.nextCursor)
    expect(rawCalls).toEqual([
      { limit: HISTORY_PAGE_SIZE },
      { before_id: 101, limit: HISTORY_PAGE_SIZE },
    ])
    // The bucket split by the page cursor stays one record.
    expect(second.snapshots.map(snapshot => snapshot.id)).toEqual([
      'v1|checkpoint|90',
    ])
    const ids = [...first.snapshots, ...second.snapshots].map(snapshot => snapshot.id)
    expect(new Set(ids).size).toBe(ids.length)
  })
})
