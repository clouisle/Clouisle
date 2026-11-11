'use client'

import type { BlockNoteEditor } from '@blocknote/core'
import type {
  VersionError,
  VersionResult,
  VersionSelection,
  VersionSnapshot,
  VersionSnapshotPage,
  VersionStorage,
} from '@blocknote/core/extensions'
import { ForkYDocExtension, yDocToBlocks } from '@blocknote/core/yjs'
import * as Y from 'yjs'
import * as YH from '@y/y'

import {
  ApiError,
  colslandApi,
  type ProjectDocumentHistoryEntry,
  type ProjectDocumentHistorySession,
  type ProjectDocumentVersionMarker,
  type UserBrief,
} from '@/lib/api'
import { DOCUMENT_FRAGMENT } from './document-schema'
import {
  buildHistoryAttributions,
  decodeHistoryUpdateBase64,
  emptyHistoryContentMap,
  type HistoryContentMap,
  type HistoryEditSession,
  type HistoryUpdateEntry,
} from './history-attribution'
import type { HistoryDiffBridge } from './history-diff-extension'

/**
 * Version ids encode everything needed to render the state without another
 * metadata round-trip:
 *   v1|checkpoint|<through_update_id>
 *   v1|marker|<marker_id>|<through_update_id>
 */
const ID_VERSION = 'v1'
const UPDATE_PAGE_SIZE = 200
const MAX_UPDATE_PAGES = 50

interface ParsedVersionId {
  kind: 'checkpoint' | 'marker'
  markerId?: string
  throughUpdateId: number
}

function encodeVersionId(kind: 'checkpoint' | 'marker', throughUpdateId: number, markerId?: string) {
  return kind === 'marker'
    ? `${ID_VERSION}|marker|${markerId}|${throughUpdateId}`
    : `${ID_VERSION}|checkpoint|${throughUpdateId}`
}

function parseVersionId(id: string): ParsedVersionId | null {
  const parts = id.split('|')
  if (parts[0] !== ID_VERSION) return null
  if (parts[1] === 'checkpoint' && parts.length === 3) {
    const throughUpdateId = Number(parts[2])
    return Number.isFinite(throughUpdateId) ? { kind: 'checkpoint', throughUpdateId } : null
  }
  if (parts[1] === 'marker' && parts.length === 4) {
    const throughUpdateId = Number(parts[3])
    return Number.isFinite(throughUpdateId)
      ? { kind: 'marker', markerId: parts[2], throughUpdateId }
      : null
  }
  return null
}

function toVersionError(error: unknown): VersionError {
  if (error instanceof ApiError) {
    if (error.code === 404 || error.code === 6717) return { type: 'not-found' }
    if (error.code === 403 || error.code === 1004) return { type: 'forbidden' }
    if (error.code === 409 || error.code === 6708) return { type: 'conflict' }
    return { type: 'server', status: error.code >= 400 && error.code < 600 ? error.code : 500 }
  }
  return { type: 'network' }
}

function fail(error: unknown): VersionResult<never> {
  return { ok: false, error: toVersionError(error) }
}

function bytesEqual(left: Uint8Array, right: Uint8Array): boolean {
  return (
    left.length === right.length
    && left.every((value, index) => value === right[index])
  )
}

const HISTORY_PAGE_SIZE = 30

/**
 * Raw rows carry no trustworthy operation boundary, so they are grouped the
 * same way legacy history always has been: same author inside one five-minute
 * wall-clock bucket. A named version still cuts the bucket so no record
 * straddles a marker.
 */
const LEGACY_SESSION_MS = 5 * 60 * 1000

/** Raw rows also report verification, which the plain list type omits. */
interface RawHistoryEntry extends ProjectDocumentHistoryEntry {
  author_verified?: boolean
}

interface LegacyAggregate {
  key: string
  base: string
  author: UserBrief | null
  verified: boolean
  segment: number
  startUpdateId: number
  endUpdateId: number
  updateCount: number
  byteSize: number
  startedAt: number
  endedAt: number
}

function legacyBucketStart(createdAt: string): number {
  const parsed = Date.parse(createdAt)
  return Number.isFinite(parsed)
    ? Math.floor(parsed / LEGACY_SESSION_MS) * LEGACY_SESSION_MS
    : 0
}

/**
 * Client-side equivalent of the server's degraded session view, used only
 * when the session endpoint is unavailable. Pages stay independent: a bucket
 * split by the page cursor must not produce a second timeline record, so
 * aggregates already emitted are dropped. Attribution is never guessed — an
 * unverified sender only separates buckets and stays hidden.
 */
function legacySessions(
  entries: RawHistoryEntry[],
  markerThroughIds: number[],
  emitted: Set<string>,
): ProjectDocumentHistorySession[] {
  const aggregates = new Map<string, LegacyAggregate>()
  for (const entry of entries) {
    if (!Number.isFinite(entry.id)) continue
    const verified = entry.author_verified === true && entry.author != null
    const authorKey = verified
      ? entry.author!.id
      : entry.author
        ? `unknown-${entry.author.id}`
        : 'unknown'
    const bucket = legacyBucketStart(entry.created_at)
    // bisect_left: a row at the marker id stays on the old side because the
    // marker names the state *through* that update.
    const segment = markerThroughIds.filter(
      through => through > 0 && through < entry.id,
    ).length
    const key = `${authorKey}:${bucket}:${segment}`
    const createdAt = Date.parse(entry.created_at)
    const timestamp = Number.isFinite(createdAt) ? createdAt : 0
    const existing = aggregates.get(key)
    if (existing) {
      existing.startUpdateId = Math.min(existing.startUpdateId, entry.id)
      existing.endUpdateId = Math.max(existing.endUpdateId, entry.id)
      existing.updateCount += 1
      existing.byteSize += entry.byte_size ?? 0
      existing.startedAt = Math.min(existing.startedAt, timestamp)
      existing.endedAt = Math.max(existing.endedAt, timestamp)
      continue
    }
    aggregates.set(key, {
      key,
      base: `${authorKey}:${bucket}`,
      author: verified ? entry.author! : null,
      verified,
      segment,
      startUpdateId: entry.id,
      endUpdateId: entry.id,
      updateCount: 1,
      byteSize: entry.byte_size ?? 0,
      startedAt: timestamp,
      endedAt: timestamp,
    })
  }

  const segmentsByBase = new Map<string, number[]>()
  for (const aggregate of aggregates.values()) {
    const segments = segmentsByBase.get(aggregate.base)
    if (segments) segments.push(aggregate.segment)
    else segmentsByBase.set(aggregate.base, [aggregate.segment])
  }
  for (const segments of segmentsByBase.values()) segments.sort((a, b) => a - b)

  const sessions: ProjectDocumentHistorySession[] = []
  const ordered = [...aggregates.values()].sort(
    (left, right) => right.endUpdateId - left.endUpdateId,
  )
  for (const aggregate of ordered) {
    if (emitted.has(aggregate.key)) continue
    emitted.add(aggregate.key)
    const segments = segmentsByBase.get(aggregate.base) ?? [aggregate.segment]
    const parts = segments.length
    const part = segments.indexOf(aggregate.segment) + 1
    sessions.push({
      id: `bucket:${aggregate.base}${parts > 1 ? `:${part}` : ''}`,
      operation_group_id: null,
      author: aggregate.author,
      attribution: aggregate.verified ? 'client_declared' : 'unknown',
      author_verified: aggregate.verified,
      legacy: true,
      start_update_id: aggregate.startUpdateId,
      end_update_id: aggregate.endUpdateId,
      through_update_id: aggregate.endUpdateId,
      update_count: aggregate.updateCount,
      byte_size: aggregate.byteSize,
      started_at: new Date(aggregate.startedAt).toISOString(),
      ended_at: new Date(aggregate.endedAt).toISOString(),
      status: 'unknown',
      status_known: false,
      boundaries: part < parts ? ['marker'] : [],
      part,
      parts,
    })
  }
  return sessions
}

interface VersionSessionScope {
  session: HistoryEditSession
  authorName?: string
}

function sessionAuthors(item: ProjectDocumentHistorySession): UserBrief[] {
  // Only a backend-verified author may be shown. A group id alone, a legacy
  // bucket or an ambiguous duplicate operation stays unknown.
  return item.author && item.author_verified === true ? [item.author] : []
}

/**
 * One user edit session is one timeline record. The backend aggregates before
 * pagination, so rows of the same session stay together even when another
 * author's updates interleave with them in the raw log.
 */
function sessionSnapshot(
  item: ProjectDocumentHistorySession,
): { through: number; snapshot: VersionSnapshot } {
  const authors = sessionAuthors(item)
  return {
    through: item.end_update_id,
    snapshot: {
      id: encodeVersionId('checkpoint', item.end_update_id),
      createdAt: Date.parse(item.ended_at),
      by: authors.map(author => author.id),
      metadata: {
        kind: 'operation',
        through_update_id: item.end_update_id,
        start_update_id: item.start_update_id,
        end_update_id: item.end_update_id,
        session_id: item.id,
        operation_group_id: item.operation_group_id,
        update_count: item.update_count,
        status: item.status,
        status_known: item.status_known,
        legacy: item.legacy,
        part: item.part,
        parts: item.parts,
        authors,
      },
    },
  }
}

function markerSnapshot(
  marker: ProjectDocumentVersionMarker,
): { through: number; snapshot: VersionSnapshot } {
  // Naming a version is its own authoring act: never fall back to the session
  // editor when the marker creator is unknown.
  const authors = marker.created_by ? [marker.created_by] : []
  return {
    through: marker.through_update_id,
    snapshot: {
      id: encodeVersionId('marker', marker.through_update_id, marker.id),
      createdAt: Date.parse(marker.created_at),
      name: marker.name,
      by: authors.map(author => author.id),
      metadata: {
        kind: 'marker',
        through_update_id: marker.through_update_id,
        marker_id: marker.id,
        authors,
      },
    },
  }
}

export interface VersionStorageOptions {
  projectId: string
  documentId: string
  /** Receives the replay state the diff extension renders synchronously. */
  bridge?: HistoryDiffBridge
  /**
   * Resolved after `useCreateBlockNote` returns; the versioning extension is
   * registered while the editor is being created, so the adapter must read the
   * editor lazily.
   */
  getEditor: () => BlockNoteEditor | null
  canWrite?: boolean
  onRestored?: () => void
  /**
   * Ends the live edit session. Manual naming and restore are version
   * boundaries, so the next local update must not join the previous group.
   */
  onVersionBoundary?: () => void
  /** Test/ops seam; production uses the module default. */
  maxUpdatePages?: number
}

export type HistoryVersionStorage = Omit<VersionStorage<Uint8Array>, 'getAttributions'> & {
  getAttributions: (
    target: VersionSelection,
    baselineId: string,
    capturedAt: number,
    signal: AbortSignal,
  ) => Promise<VersionResult<HistoryContentMap>>
}

export function createHistoryVersionStorage({
  projectId,
  documentId,
  bridge,
  getEditor,
  canWrite = true,
  onRestored,
  onVersionBoundary,
  maxUpdatePages = MAX_UPDATE_PAGES,
}: VersionStorageOptions): HistoryVersionStorage {
  const stateCache = new Map<number, Promise<Uint8Array>>()
  let attributionGeneration = 0
  // The history panel pages backwards through one pinned snapshot of the
  // session list. A fresh listing (no cursor) starts a new snapshot.
  let pinnedThrough: number | undefined
  const emittedMarkerIds = new Set<string>()
  const emittedSessionIds = new Set<string>()
  // A time bucket can straddle the raw page cursor; keep it from appearing
  // twice as two timeline records.
  const emittedLegacyBuckets = new Set<string>()
  // Selecting a version only passes its id to getAttributions, so remember
  // the session bounds and verified author captured while listing it.
  const sessionsByVersionId = new Map<string, VersionSessionScope>()

  const loadState = (at: number): Promise<Uint8Array> => {
    const cached = stateCache.get(at)
    if (cached) return cached
    const request = colslandApi
      .getDocumentHistoryState(projectId, documentId, at)
      .then(({ bytes }) => bytes)
    stateCache.set(at, request)
    request.catch(() => stateCache.delete(at))
    return request
  }

  async function loadUpdateStream(
    afterId: number,
    throughId: number,
    signal: AbortSignal,
  ): Promise<{ entries: HistoryUpdateEntry[]; complete: boolean }> {
    const entries: HistoryUpdateEntry[] = []
    let cursor = afterId
    for (let page = 0; page < Math.max(1, maxUpdatePages); page += 1) {
      if (signal.aborted) return { entries, complete: false }
      const result = await colslandApi.listDocumentHistoryUpdates(projectId, documentId, {
        after_id: cursor,
        through_id: throughId,
        limit: UPDATE_PAGE_SIZE,
      })
      const items = result.items ?? []
      entries.push(...items)

      // The backend clips these ranges to our query, so any non-empty list
      // means the replay can silently miss deletes/structs. Never treat it as
      // a complete log.
      const hasGaps = (result.missing_ranges?.length ?? 0) > 0
      const belowRequestedCutoff =
        typeof result.through_update_id === 'number'
        && result.through_update_id < throughId

      if (!result.has_more) {
        return { entries, complete: !hasGaps && !belowRequestedCutoff }
      }

      const next =
        result.next_after_id
        ?? (items.length > 0 ? items[items.length - 1].id : undefined)
      if (next === undefined || next === null || !Number.isFinite(next) || next <= cursor) {
        // A non-advancing cursor must not be mistaken for exhaustion.
        return { entries, complete: false }
      }
      cursor = next
    }
    // Reached the page cap while the server still says there is more.
    return { entries, complete: false }
  }

  function replayState(
    baselineState: Uint8Array,
    targetState: Uint8Array,
    entries: HistoryUpdateEntry[],
    streamComplete: boolean,
  ): { state: Uint8Array; complete: boolean } {
    const doc = new YH.Doc({ gc: false })
    const authoritative = new YH.Doc({ gc: false })
    try {
      YH.applyUpdate(doc, baselineState)
      // Replay the real update bytes with gc disabled: content inserted and
      // then deleted inside the compared range must remain readable so the
      // diff renderer can draw the deleted text.
      for (const entry of entries) {
        const bytes = entry.update ? decodeHistoryUpdateBase64(entry.update) : null
        if (!bytes) continue
        try {
          YH.applyUpdate(doc, bytes)
        } catch {
          try {
            YH.applyUpdateV2(doc, bytes)
          } catch {
            // A row that cannot be applied is left to the authoritative state.
          }
        }
      }
      YH.applyUpdate(authoritative, targetState)

      // A state vector only tracks struct clocks: delete-only updates change
      // the delete set without moving it. Compare both, otherwise a missing
      // delete update would look "complete" and render the old text as alive.
      const structsMatch =
        bytesEqual(YH.encodeStateVector(doc), YH.encodeStateVector(authoritative))
      const deletesMatch = YH.equalIdSets(
        YH.createDeleteSetFromStructStore(doc.store),
        YH.createDeleteSetFromStructStore(authoritative.store),
      )
      // Applying the authoritative state would re-introduce GC structs and
      // erase the deleted content we just preserved, so only use it when the
      // log was incomplete or does not reproduce the authoritative state.
      const effectiveComplete = streamComplete && structsMatch && deletesMatch
      if (!effectiveComplete) {
        YH.applyUpdate(doc, targetState)
      }
      return { state: YH.encodeStateAsUpdate(doc), complete: effectiveComplete }
    } finally {
      authoritative.destroy()
      doc.destroy()
    }
  }

  return {
    historyIncludesBeginning: false,

    async list(_signal, cursor): Promise<VersionResult<VersionSnapshotPage>> {
      try {
        const parsedCursor = cursor ? Number(cursor) : undefined
        const before =
          parsedCursor === undefined || Number.isFinite(parsedCursor)
            ? parsedCursor
            : undefined
        const isRefresh = before === undefined
        if (isRefresh) {
          pinnedThrough = undefined
          emittedMarkerIds.clear()
          emittedSessionIds.clear()
          emittedLegacyBuckets.clear()
          sessionsByVersionId.clear()
        }

        let items: ProjectDocumentHistorySession[] = []
        let hasMore = false
        let nextBeforeId: number | null | undefined
        let fallbackListing = false
        let latestThrough = 0
        // A marker listing failure only loses labels, never the history, and
        // it runs alongside the session request to keep the panel responsive.
        const markersRequest = colslandApi
          .listDocumentVersionMarkers(projectId, documentId)
          .catch(() => [])
        try {
          const page = await colslandApi.listDocumentHistorySessions(
            projectId,
            documentId,
            {
              before_id: before,
              limit: HISTORY_PAGE_SIZE,
              ...(pinnedThrough === undefined
                ? {}
                : { through_update_id: pinnedThrough }),
            },
          )
          // Pin the snapshot on the first page so a concurrent write cannot
          // shift later pages and duplicate or skip a session.
          pinnedThrough ??= page.through_update_id
          latestThrough = page.latest_update_id
          items = page.items
          hasMore = page.has_more
          nextBeforeId = page.next_before_id
        } catch {
          // A degraded or older backend must not erase the whole timeline.
          // Rebuild the same view from the raw update log: five-minute,
          // author-scoped buckets, merged with named versions below.
          fallbackListing = true
        }
        // A marker listing failure only loses labels, never the history.
        const markers = await markersRequest
        if (fallbackListing) {
          const raw = await colslandApi.listDocumentHistory(
            projectId,
            documentId,
            {
              ...(before === undefined ? {} : { before_id: before }),
              limit: HISTORY_PAGE_SIZE,
            },
          )
          const entries = (raw.items ?? []) as RawHistoryEntry[]
          // A refresh must rebuild the whole first page. Use a call-local set
          // so two concurrent refreshes cannot each skip what the other
          // emitted, then merge the keys into the shared set so continuation
          // pages still deduplicate.
          const emittedForCall = isRefresh
            ? new Set<string>()
            : emittedLegacyBuckets
          items = legacySessions(
            entries,
            markers.map(marker => marker.through_update_id),
            emittedForCall,
          )
          if (isRefresh) {
            for (const key of emittedForCall) emittedLegacyBuckets.add(key)
          }
          const lastEntry = entries[entries.length - 1]
          latestThrough = Math.max(
            latestThrough,
            ...entries.map(entry => entry.id),
          )
          hasMore = entries.length >= HISTORY_PAGE_SIZE && lastEntry !== undefined
          nextBeforeId = hasMore ? lastEntry.id : null
        }

        const markersByThrough = new Map<number, ProjectDocumentVersionMarker[]>()
        for (const marker of markers) {
          if (!isRefresh && emittedMarkerIds.has(marker.id)) continue
          const existing = markersByThrough.get(marker.through_update_id)
          if (existing) existing.push(marker)
          else markersByThrough.set(marker.through_update_id, [marker])
        }

        // The newest record is the document's HEAD. Trailing transport rows
        // (a reloaded client pushing its state) are not their own history
        // entry, but they can still move the document forward. Point the
        // newest record at the live snapshot so its preview matches the actual
        // document instead of stopping at the last local transaction.
        const newestEnd = items.reduce(
          (max, item) => Math.max(max, item.end_update_id),
          0,
        )
        const records: Array<{ through: number; snapshot: VersionSnapshot }> = []
        for (const rawItem of items) {
          const extendsToLive =
            isRefresh
            && rawItem.end_update_id === newestEnd
            && latestThrough > rawItem.end_update_id
            && !markersByThrough.has(rawItem.end_update_id)
          const item = extendsToLive
            ? {
                ...rawItem,
                end_update_id: latestThrough,
                through_update_id: latestThrough,
              }
            : rawItem
          const versionId = encodeVersionId('checkpoint', item.end_update_id)
          // Concurrent refreshes share these sets; only continuation pages may
          // skip already-emitted ids or the last refresh would render nothing.
          if (!isRefresh && emittedSessionIds.has(versionId)) continue
          emittedSessionIds.add(versionId)
          const hosted = markersByThrough.get(item.end_update_id)
          if (hosted?.length) {
            // A named version labels the session segment that ends at its
            // through id. Emit the marker instead of an anonymous duplicate
            // record for the same state.
            for (const marker of hosted) {
              records.push(markerSnapshot(marker))
              emittedMarkerIds.add(marker.id)
            }
            continue
          }
          const snapshot = sessionSnapshot(item)
          records.push(snapshot)
          const operationGroupId = item.operation_group_id
          if (!item.legacy && operationGroupId != null) {
            const authors = sessionAuthors(item)
            sessionsByVersionId.set(snapshot.snapshot.id, {
              session: {
                sessionId: operationGroupId,
                // State immediately before the session, even when another
                // author's updates interleave with its rows.
                baselineThroughId:
                  item.start_update_id > 0 ? item.start_update_id - 1 : 0,
                targetThroughId: item.end_update_id,
                // More than one distinct author means the backend could not
                // prove a single editor; never guess one.
                authorId: authors.length === 1 ? authors[0].id : null,
                // `unknown` is not a lifecycle claim; the backend sets it
                // whenever another author's later edit or an unproven author
                // prevents proving the session ended.
                status: item.status_known ? item.status : 'unknown',
              },
              authorName: authors.length === 1 ? authors[0].username : undefined,
            })
          }
        }
        // A named version on a document with no updates has through id 0 and
        // therefore no session item to host it. Include it once the listing is
        // exhausted so an otherwise empty timeline still shows the version.
        // The fallback cannot prove every marker lands exactly on a bucket
        // end, so it shows every marker that no record hosted.
        if (!hasMore) {
          const leftovers = fallbackListing
            ? markers.filter(marker => !emittedMarkerIds.has(marker.id))
            : markersByThrough.get(0) ?? []
          for (const marker of leftovers) {
            if (emittedMarkerIds.has(marker.id)) continue
            records.push(markerSnapshot(marker))
            emittedMarkerIds.add(marker.id)
          }
        }
        const snapshots = records
          .sort((left, right) => right.through - left.through)
          .map(item => item.snapshot)
        return {
          ok: true,
          value: {
            snapshots,
            nextCursor:
              hasMore && nextBeforeId != null
                ? String(nextBeforeId)
                : undefined,
          },
        }
      } catch (error) {
        return fail(error)
      }
    },

    async getAttributions(
      target: VersionSelection,
      baselineId: string,
      capturedAt: number,
      signal: AbortSignal,
    ): Promise<VersionResult<HistoryContentMap>> {
      const generation = ++attributionGeneration
      const unattributed = { ok: true as const, value: emptyHistoryContentMap() }
      const selectedSession =
        target.type === 'snapshot' ? sessionsByVersionId.get(target.id) : undefined
      const parsedBaseline = parseVersionId(baselineId)
      // A selected edit session is compared against the state immediately
      // before its first update, not against the previous timeline row (which
      // may be another author's session ending after this one started).
      const baselineThrough =
        selectedSession?.session.baselineThroughId ?? parsedBaseline?.throughUpdateId
      if (baselineThrough === undefined) {
        bridge?.setPrepared(null)
        return unattributed
      }
      try {
        const targetThrough =
          selectedSession?.session.targetThroughId
          ?? (
            target.type === 'snapshot'
              ? parseVersionId(target.id)?.throughUpdateId
              : (
                  await colslandApi.resolveDocumentHistoryTarget(
                    projectId,
                    documentId,
                    new Date(capturedAt).toISOString(),
                  )
                ).through_update_id
          )
        if (
          !targetThrough
          || targetThrough <= baselineThrough
          || signal.aborted
        ) {
          if (generation === attributionGeneration) bridge?.setPrepared(null)
          return unattributed
        }

        let entries: HistoryUpdateEntry[] = []
        let streamComplete = false
        try {
          const stream = await loadUpdateStream(
            baselineThrough,
            targetThrough,
            signal,
          )
          entries = stream.entries
          streamComplete = stream.complete
        } catch {
          // Attribution is optional; history comparison still renders with
          // every changed range marked unknown and the authoritative state.
        }
        if (signal.aborted || generation !== attributionGeneration) return unattributed

        const attribution = buildHistoryAttributions(entries, {
          baselineThroughId: baselineThrough,
          targetThroughId: targetThrough,
        }, {
          // Same-user tabs get different operation groups. Only rows accepted
          // into the selected group may contribute claims; replay still uses
          // the full stream below.
          sessionGroupId: selectedSession?.session.sessionId ?? null,
        })

        const authorLabels = { ...attribution.authorLabels }
        if (
          selectedSession?.session.authorId
          && selectedSession.authorName
        ) {
          authorLabels[selectedSession.session.authorId] =
            selectedSession.authorName
        }

        try {
          const [baselineState, targetState] = await Promise.all([
            loadState(baselineThrough),
            loadState(targetThrough),
          ])
          if (signal.aborted || generation !== attributionGeneration) return unattributed
          const replay = replayState(
            baselineState,
            targetState,
            entries,
            streamComplete,
          )
          bridge?.setPrepared({
            baseline: baselineState,
            target: replay.state,
            attributions: attribution.contentMap,
            authorLabels,
            replayComplete: replay.complete,
            session: selectedSession?.session ?? null,
          })
        } catch {
          // Without authoritative states the blocks-based fallback keeps the
          // preview content correct and all authors unknown.
          if (generation === attributionGeneration) bridge?.setPrepared(null)
        }
        return { ok: true, value: attribution.contentMap }
      } catch {
        if (generation === attributionGeneration) bridge?.setPrepared(null)
        return unattributed
      }
    },

    async getContent(id): Promise<VersionResult<Uint8Array>> {
      const parsed = parseVersionId(id)
      if (!parsed) return { ok: false, error: { type: 'not-found' } }
      try {
        return { ok: true, value: await loadState(parsed.throughUpdateId) }
      } catch (error) {
        return fail(error)
      }
    },

    async create(_content, name, capturedAt): Promise<VersionResult<VersionSnapshot>> {
      if (!canWrite) return { ok: false, error: { type: 'forbidden' } }
      try {
        const at = capturedAt === undefined ? undefined : new Date(capturedAt).toISOString()
        const { through_update_id } = await colslandApi.resolveDocumentHistoryTarget(
          projectId,
          documentId,
          at,
        )
        const marker = await colslandApi.createDocumentVersionMarker(projectId, documentId, {
          name: name?.trim() || new Date().toLocaleString(),
          through_update_id,
        })
        // Naming a version is an edit-session boundary: later keystrokes must
        // not join the operation that was just named.
        onVersionBoundary?.()
        return {
          ok: true,
          value: {
            id: encodeVersionId('marker', marker.through_update_id, marker.id),
            createdAt: Date.parse(marker.created_at),
            name: marker.name,
            by: marker.created_by?.id,
            metadata: {
              kind: 'marker',
              through_update_id: marker.through_update_id,
              marker_id: marker.id,
            },
          },
        }
      } catch (error) {
        return fail(error)
      }
    },

    async restore(id): Promise<VersionResult<void>> {
      if (!canWrite) return { ok: false, error: { type: 'forbidden' } }
      const parsed = parseVersionId(id)
      if (!parsed) return { ok: false, error: { type: 'not-found' } }
      const editor = getEditor()
      if (!editor) return { ok: false, error: { type: 'server', status: 500 } }
      try {
        const state = await loadState(parsed.throughUpdateId)
        const target = new Y.Doc()
        try {
          Y.applyUpdate(target, state)
          const blocks = yDocToBlocks(editor, target, DOCUMENT_FRAGMENT)
          // A restore starts a new edit session; the restore update itself and
          // everything after it must not extend the session being replaced.
          onVersionBoundary?.()
          // While history preview is open the editor is bound to a forked Yjs
          // document. Apply the target blocks there, then merge the fork back
          // into the live document so the restore becomes an ordinary update.
          editor.replaceBlocks(editor.document, blocks)
          editor.getExtension(ForkYDocExtension)?.merge({ keepChanges: true })
        } finally {
          target.destroy()
        }
        try {
          await colslandApi.recordDocumentRestore(projectId, documentId, {
            through_update_id: parsed.throughUpdateId,
            marker_id: parsed.markerId,
          })
        } catch {
          // The document is already restored; the audit call is best-effort.
        }
        onRestored?.()
        return { ok: true, value: undefined }
      } catch (error) {
        return fail(error)
      }
    },

    async rename(id, name): Promise<VersionResult<void>> {
      if (!canWrite) return { ok: false, error: { type: 'forbidden' } }
      const parsed = parseVersionId(id)
      if (!parsed?.markerId) return { ok: false, error: { type: 'forbidden' } }
      if (!name?.trim()) return { ok: false, error: { type: 'server', status: 400 } }
      try {
        await colslandApi.renameDocumentVersionMarker(
          projectId,
          documentId,
          parsed.markerId,
          name.trim(),
        )
        return { ok: true, value: undefined }
      } catch (error) {
        return fail(error)
      }
    },

    async remove(id): Promise<VersionResult<void>> {
      if (!canWrite) return { ok: false, error: { type: 'forbidden' } }
      const parsed = parseVersionId(id)
      if (!parsed?.markerId) return { ok: false, error: { type: 'forbidden' } }
      try {
        await colslandApi.deleteDocumentVersionMarker(projectId, documentId, parsed.markerId)
        return { ok: true, value: undefined }
      } catch (error) {
        return fail(error)
      }
    },
  }
}
