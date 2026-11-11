import * as YH from '@y/y'

/**
 * Author attribution for one document-history comparison.
 *
 * The backend returns the raw Yjs update log in ascending id order together
 * with an explicit `author_verified` marker. We only trust that marker; the
 * message sender, the first client id in an update, and the shape of the state
 * delta are never used to guess an author.
 *
 * Content is attributed per Yjs struct id, so a comparison can show two
 * adjacent insertions by different users and a deletion by someone who did not
 * write the deleted text. Ranges that cannot be proven (unknown/legacy rows,
 * archived rows without provenance, ambiguous concurrent deletes) get no
 * attribute and therefore render as "unknown" in the UI.
 */
export interface HistoryUpdateAuthor {
  id: string
  username?: string | null
}

export interface HistoryUpdateEntry {
  /** Monotonic log id; the history stream must be consumed in ascending order. */
  id: number
  /** Unique accepted-operation id; two byte-identical operations from different users differ. */
  operation_id?: string | null
  /**
   * Client-declared edit-session group that accepted this update. Several
   * sessions of the same user can interleave in the log, so a per-session
   * comparison must select updates by this id, not only by author.
   */
  operation_group_id?: string | null
  /** Standard base64 encoded Yjs update (v1 or v2). */
  update: string
  author?: HistoryUpdateAuthor | null
  /**
   * `true` only when the backend can prove that every struct inserted by this
   * operation came from `author`. Never inferred on the client.
   */
  author_verified?: boolean | null
  /** Backend classification: `client_declared` | `ambiguous` | `unknown`. */
  attribution?: string | null
  source?: string | null
  client_ids?: number[]
  created_at?: string | null
}

export interface HistoryAttributionBoundaries {
  /** Exclusive lower bound (the baseline's `through_update_id`). */
  baselineThroughId: number
  /** Inclusive upper bound (the target's `through_update_id`). */
  targetThroughId: number
}

export interface HistoryAttributionResult {
  contentMap: HistoryContentMap
  /** User id -> current display name for the marks' author ids. */
  authorLabels: Record<string, string>
  /** Number of elementary id ranges that had conflicting verified authors. */
  ambiguousRanges: number
  /** Number of update rows that could not be decoded and were left unattributed. */
  undecodableRows: number
  /** Whether at least one range could be attributed to a real author. */
  hasAttribution: boolean
}

export type HistoryAttribution = YH.ContentAttribute<string>

export interface HistoryContentMap {
  inserts: YH.IdMap<HistoryAttribution>
  deletes: YH.IdMap<HistoryAttribution>
}

export function emptyHistoryContentMap(): HistoryContentMap {
  return { inserts: YH.createIdMap(), deletes: YH.createIdMap() }
}

/**
 * Proven lifecycle of an edit session.
 *
 * `open` still contains the newest retained update; `closed` is proven because
 * the same author later started another session; `unknown` means neither can be
 * proven (another author edited later, or the author is unproven) and no claim
 * about the end may be shown.
 */
export type HistorySessionStatus = 'open' | 'closed' | 'unknown'

/**
 * One edit session as the history timeline shows it: everything one user did
 * between entering and leaving the document.
 *
 * The bounds are update-log ids, not timestamps. `baselineThroughId` is the
 * last update *before* the session's first update and `targetThroughId` is its
 * last update, so a concurrent session interleaved between those rows can
 * never move the comparison window.
 */
export interface HistoryEditSession {
  /** Durable `operation_group_id` of the session. */
  sessionId: string
  /** Exclusive lower bound: state immediately before the session began. */
  baselineThroughId: number
  /** Inclusive upper bound: the session's last update at read time. */
  targetThroughId: number
  /**
   * Verified author of every update in the session. `null` when the backend
   * cannot prove it; a session comparison then keeps the ordinary unknown
   * attribution instead of guessing the record-level sender.
   */
  authorId: string | null
  /** Proven lifecycle; never guess `open`/`closed` from the row order. */
  status: HistorySessionStatus
}

interface Claim {
  clock: number
  len: number
  label: string
}

type ClaimSet = Map<number, Claim[]>

/** Decode a standard-base64 Yjs update; malformed payloads are unattributed. */
export function decodeHistoryUpdateBase64(value: string): Uint8Array | null {
  try {
    const binary = atob(value)
    const bytes = new Uint8Array(binary.length)
    for (let index = 0; index < binary.length; index += 1) {
      bytes[index] = binary.charCodeAt(index)
    }
    return bytes
  } catch {
    return null
  }
}

interface DecodedUpdate {
  structs: Array<YH.Item | YH.GC | YH.Skip>
  ds: YH.IdSet
}

function decodeStructures(update: Uint8Array): DecodedUpdate | null {
  try {
    return YH.decodeUpdate(update)
  } catch {
    // Fall back to the v2 encoding; a malformed row is simply unattributed.
  }
  try {
    return YH.decodeUpdateV2(update)
  } catch {
    return null
  }
}

function addClaim(claims: ClaimSet, client: number, clock: number, len: number, label: string) {
  if (!Number.isFinite(client) || !Number.isFinite(clock) || !Number.isFinite(len) || len <= 0) {
    return
  }
  const ranges = claims.get(client)
  if (ranges) ranges.push({ clock, len, label })
  else claims.set(client, [{ clock, len, label }])
}

interface AttributionSegment {
  clock: number
  len: number
  label: string
}

/**
 * Resolve overlapping claims for one client into elementary ranges.
 *
 * A range with a single distinct verified author gets that author. A range with
 * two or more distinct verified authors (the concurrent-identical-delete case)
 * is ambiguous and deliberately gets no attribution. Rows marked unverified
 * contribute no claim at all, so unproven content stays unknown even if a
 * record-level author is present.
 */
function resolveClaims(claims: Claim[], onAmbiguous: () => void): AttributionSegment[] {
  if (claims.length === 0) return []
  type Event = { pos: number; kind: 0 | 1; label?: string }
  const events: Event[] = []
  for (const claim of claims) {
    events.push({ pos: claim.clock, kind: 1, label: claim.label })
    events.push({ pos: claim.clock + claim.len, kind: 0, label: claim.label })
  }
  events.sort((left, right) => left.pos - right.pos || left.kind - right.kind)

  const active = new Map<string, number>()
  const segments: AttributionSegment[] = []
  let position = 0
  let index = 0
  while (index < events.length) {
    const pos = events[index].pos
    if (active.size === 1 && position < pos) {
      const label = active.keys().next().value as string
      if (segments.length > 0) {
        const last = segments[segments.length - 1]
        if (last.label === label && last.clock + last.len === position) {
          last.len += pos - position
        } else {
          segments.push({ clock: position, len: pos - position, label })
        }
      } else {
        segments.push({ clock: position, len: pos - position, label })
      }
    } else if (active.size > 1 && position < pos) {
      onAmbiguous()
    }
    while (index < events.length && events[index].pos === pos) {
      const event = events[index]
      if (event.kind === 1 && event.label) {
        active.set(event.label, (active.get(event.label) ?? 0) + 1)
      } else if (event.kind === 0 && event.label) {
        const count = active.get(event.label) ?? 0
        if (count <= 1) active.delete(event.label)
        else active.set(event.label, count - 1)
      }
      index += 1
    }
    position = pos
  }
  return segments
}

function buildIdMap(kind: 'insert' | 'delete', claims: ClaimSet, statistics: { ambiguous: number }) {
  const map = YH.createIdMap()
  for (const [client, clientClaims] of claims) {
    const segments = resolveClaims(clientClaims, () => {
      statistics.ambiguous += 1
    })
    for (const segment of segments) {
      map.add(client, segment.clock, segment.len, [
        YH.createContentAttribute(kind, segment.label),
      ])
    }
  }
  return map
}

/**
 * Build per-struct-id attribution maps for the `(baseline, target]` update
 * range. Entries are sorted defensively; the caller is expected to have fetched
 * the complete ascending stream. Duplicate replays of the same
 * `operation_id` are collapsed, while two byte-identical operations with
 * different operation ids stay distinct so their overlapping delete ranges are
 * detected as ambiguous.
 */
export interface HistoryAttributionOptions {
  /**
   * Select one edit session by its `operation_group_id`. Only updates that
   * accepted into that session contribute insert/delete attribution; rows of
   * another session by the same user, sync relays and legacy rows contribute
   * none, so an interleaved second session can never be folded into the
   * selected one.
   */
  sessionGroupId?: string | null
}

export function buildHistoryAttributions(
  entries: readonly HistoryUpdateEntry[],
  { baselineThroughId, targetThroughId }: HistoryAttributionBoundaries,
  { sessionGroupId = null }: HistoryAttributionOptions = {},
): HistoryAttributionResult {
  const inserts: ClaimSet = new Map()
  const deletes: ClaimSet = new Map()
  const authorLabels: Record<string, string> = {}
  const statistics = { ambiguous: 0 }
  let undecodableRows = 0
  let hasAttribution = false

  const sorted = [...entries].sort((left, right) => left.id - right.id)
  // Dedupe replays of one accepted operation. If a malformed stream reuses an
  // operation id for different authors, keep both so the range is ambiguous
  // instead of silently picking the first sender.
  const seenOperations = new Map<string, string>()

  for (const entry of sorted) {
    if (!Number.isFinite(entry.id)) continue
    if (entry.id <= baselineThroughId || entry.id > targetThroughId) continue
    // A selected edit session must consume only its own accepted updates. The
    // same user can have several concurrent sessions (two tabs) whose rows
    // interleave; selecting one must never fold the other's claims into it.
    if (sessionGroupId && entry.operation_group_id !== sessionGroupId) continue

    const update = entry.update
    if (!update) continue
    const bytes = decodeHistoryUpdateBase64(update)
    if (!bytes) {
      undecodableRows += 1
      continue
    }
    const decoded = decodeStructures(bytes)
    if (!decoded) {
      undecodableRows += 1
      continue
    }

    // Only the explicit server proof counts. `attribution` is informational:
    // an `ambiguous`/`unknown` row must stay unattributed even if a record-level
    // author leaked into the payload.
    const verified =
      entry.author_verified === true
      && entry.attribution !== 'ambiguous'
      && entry.attribution !== 'unknown'
    const authorId = verified ? entry.author?.id ?? null : null
    const authorName = verified ? entry.author?.username?.trim() || authorId : null
    if (authorId) {
      hasAttribution = true
      if (authorName) authorLabels[authorId] = authorName
    }

    if (entry.operation_id) {
      const operationKey = `${verified ? 'v' : 'u'}:${authorId ?? ''}`
      const seen = seenOperations.get(entry.operation_id)
      if (seen === operationKey) continue
      seenOperations.set(entry.operation_id, operationKey)
    }

    // Only real inserted structs are attributed. GC/Skip structs in an update
    // represent already-known/deleted ranges and must not be re-attributed to
    // the sender.
    for (const struct of decoded.structs) {
      if (!(struct instanceof YH.Item)) continue
      // Formatting and already-deleted payloads are not inserted text; only
      // content structs participate in character attribution.
      if (struct.content instanceof YH.ContentFormat || struct.content instanceof YH.ContentDeleted) {
        continue
      }
      const length = typeof struct.length === 'number' ? struct.length : 0
      if (authorId) {
        addClaim(inserts, struct.id.client, struct.id.clock, length, authorId)
      }
    }

    // The delete set only proves *which ids* were deleted. The author comes
    // from the verified operation marker, never from the delete set itself.
    decoded.ds.clients.forEach((ranges, client) => {
      for (const range of ranges.getIds()) {
        if (authorId) addClaim(deletes, client, range.clock, range.len, authorId)
      }
    })
  }

  return {
    contentMap: {
      inserts: buildIdMap('insert', inserts, statistics),
      deletes: buildIdMap('delete', deletes, statistics),
    },
    authorLabels,
    ambiguousRanges: statistics.ambiguous,
    undecodableRows,
    hasAttribution,
  }
}

/**
 * Turn mark user ids into a human-readable author list. User ids stay the
 * attribution key (so `resolveUsers` and per-user colors work); names are
 * resolved here and joined with the locale's list rules.
 */
export function formatAuthorLabels(
  userIds: readonly string[],
  resolveUser: (userId: string) => string | undefined,
  listFormat: Intl.ListFormat,
): string | null {
  const names = new Set<string>()
  for (const userId of userIds) {
    if (!userId) continue
    names.add(resolveUser(userId) ?? userId)
  }
  return names.size > 0 ? listFormat.format([...names]) : null
}
