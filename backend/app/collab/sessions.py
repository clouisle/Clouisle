"""Aggregate the Colsland update log into user editing sessions.

One history entry per user session, not per Yjs transaction. The primary key
is the client-declared ``operation_group_id`` together with the verified
author, so continuous typing is one record while an interleaved collaborator's
rows can never be folded into somebody else's session. Rows that predate the
group protocol have no trustworthy boundary and fall back to author-scoped
time buckets; they stay separate from grouped sessions.

The raw log remains the source of truth. This module only derives a read view
over it, so replay, restore and retention are unaffected by how sessions are
grouped.

A session is reported closed only from durable evidence: an explicit end event
persisted by the client on a normal leave (``ProjectDocumentOperationGroup``
``ended_at``/``ended_update_id``), or a later session started by the same
author. A crashed tab, a dropped socket or a failed unload request leaves the
session ``unknown``; socket close and idle time are never treated as a leave.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from tortoise.expressions import Q

from app.collab.protocol import YUpdateSource
from app.collab.store import (
    ATTRIBUTION_CLIENT_DECLARED,
    ATTRIBUTION_UNKNOWN,
    HistoryArchiveUnavailable,
    latest_available_update_id,
    read_archive_metadata,
)
from app.core.timezone import now_utc
from app.models.colsland import (
    ProjectDocumentOperationGroup,
    ProjectDocumentUpdateActor,
    ProjectDocumentUpdateArchive,
    ProjectDocumentVersionMarker,
    ProjectDocumentYUpdate,
)

# A legacy row has no declared operation boundary. Five minutes is the same
# idle window the history UI has always used for such entries; it keeps old
# history readable without pretending the boundary is real.
LEGACY_SESSION_SECONDS = 5 * 60

# Actor lookups are chunked to stay below database parameter limits while
# still only touching hashes present in the requested snapshot.
CONFLICT_HASH_CHUNK = 5000

STATUS_OPEN = "open"
STATUS_CLOSED = "closed"
STATUS_UNKNOWN = "unknown"

BOUNDARY_MARKER = "marker"


@dataclass(frozen=True)
class SessionRow:
    """Row metadata needed for grouping, deliberately without update bytes."""

    id: int
    author_id: UUID | None
    source: str | None
    operation_group_id: UUID | None
    update_hash: str | None
    byte_size: int
    created_at: datetime
    operation_conflict: bool


@dataclass(frozen=True)
class EditSession:
    """One user's editing session over a contiguous span of the log."""

    id: str
    operation_group_id: UUID | None
    author_id: UUID | None
    attribution: str
    legacy: bool
    start_update_id: int
    end_update_id: int
    update_count: int
    byte_size: int
    started_at: datetime
    ended_at: datetime
    status: str
    status_known: bool
    boundaries: tuple[str, ...]
    part: int
    parts: int


@dataclass(frozen=True)
class EditSessionPage:
    items: list[EditSession]
    has_more: bool
    total: int
    through_update_id: int
    latest_update_id: int


@dataclass(frozen=True)
class _SessionKey:
    """Grouping key of one session, hashable and independent of display.

    ``verified`` distinguishes a proven author from a claimed sender kept only
    to prevent unrelated withheld rows from collapsing into one record. A key
    with ``verified=False`` never exposes its ``author_id``.
    """

    kind: str
    group_id: UUID | None = None
    bucket: int | None = None
    author_id: UUID | None = None
    verified: bool = False


@dataclass
class _Aggregate:
    start_update_id: int
    end_update_id: int
    update_count: int
    byte_size: int
    started_at: datetime
    ended_at: datetime


def _parse_uuid(value: object) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _parse_created_at(value: object) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return now_utc()
    else:
        return now_utc()
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _row_from_record(record: dict) -> SessionRow:
    try:
        update_id = int(record["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("archive record without a usable update id") from exc
    try:
        byte_size = int(record.get("byte_size") or 0)
    except (TypeError, ValueError):
        byte_size = 0
    return SessionRow(
        id=update_id,
        author_id=_parse_uuid(record.get("author_id")),
        source=record.get("source") or None,
        operation_group_id=_parse_uuid(record.get("operation_group_id")),
        update_hash=record.get("update_hash") or None,
        byte_size=byte_size,
        created_at=_parse_created_at(record.get("created_at")),
        operation_conflict=bool(record.get("operation_conflict")),
    )


async def _load_rows(document_id: UUID, through_update_id: int) -> list[SessionRow]:
    """Every retained row at or below the snapshot, hot and archived."""
    # Sync handshake payloads (``sync_content``) and plain relay updates are
    # transport artifacts: a reconnect re-sends state the document already has,
    # so every page load would add an "unknown editor" record. They stay in the
    # update log (replay needs them) but never form a history session. Legacy
    # rows keep ``source`` NULL and remain visible.
    hot = (
        await ProjectDocumentYUpdate.filter(
            document_id=document_id, id__lte=through_update_id
        )
        .filter(
            Q(source__isnull=True) | Q(source=YUpdateSource.LOCAL_TRANSACTION.value)
        )
        .values(
            "id",
            "author_id",
            "source",
            "operation_group_id",
            "update_hash",
            "byte_size",
            "created_at",
            "operation_conflict",
        )
    )
    rows: dict[int, SessionRow] = {}
    for item in hot:
        update_id = int(item["id"])
        rows[update_id] = SessionRow(
            id=update_id,
            author_id=item["author_id"],
            source=item["source"],
            operation_group_id=item["operation_group_id"],
            update_hash=item["update_hash"],
            byte_size=int(item["byte_size"] or 0),
            created_at=_parse_created_at(item["created_at"]),
            operation_conflict=bool(item["operation_conflict"]),
        )

    archives = await ProjectDocumentUpdateArchive.filter(
        document_id=document_id, from_update_id__lte=through_update_id
    ).order_by("from_update_id")
    for archive in archives:
        records = await read_archive_metadata(archive)
        if records is None:
            # Sessions must not silently drop retained history; the caller
            # turns this into a service error instead of a short page.
            raise HistoryArchiveUnavailable(document_id, archive.id)
        for record in records:
            try:
                row = _row_from_record(record)
            except ValueError as exc:
                raise HistoryArchiveUnavailable(document_id, archive.id) from exc
            if row.id > through_update_id:
                continue
            if row.source not in (
                None,
                YUpdateSource.LOCAL_TRANSACTION.value,
            ):
                continue
            # A row that raced between the log and retention exists in both;
            # the hot copy is authoritative.
            rows.setdefault(row.id, row)
    return sorted(rows.values(), key=lambda row: row.id)


async def _conflicted_hashes(document_id: UUID, rows: list[SessionRow]) -> set[str]:
    """Hashes that arrived from more than one declared sender.

    A byte-identical operation (two clients deleting the same character, for
    example) cannot be credited to one person, so every row carrying such a
    hash is withheld from a user session. Actor rows outlive the log archive,
    which is why the stored row flag alone is not enough.
    """
    conflicted = {
        row.update_hash for row in rows if row.operation_conflict and row.update_hash
    }
    hashes = {row.update_hash for row in rows if row.update_hash}
    if not hashes:
        return conflicted

    authors: dict[str, set[UUID]] = defaultdict(set)
    # Only the hashes present in this snapshot matter; scanning every actor
    # row of the document would grow with unrelated history. Chunked so a
    # long log cannot exceed the database parameter limit.
    hash_list = list(hashes)
    for start in range(0, len(hash_list), CONFLICT_HASH_CHUNK):
        pairs = await ProjectDocumentUpdateActor.filter(
            document_id=document_id,
            update_hash__in=hash_list[start : start + CONFLICT_HASH_CHUNK],
        ).values_list("update_hash", "author_id")
        for update_hash, author_id in pairs:
            if author_id is not None:
                authors[update_hash].add(author_id)
    for update_hash, author_ids in authors.items():
        if len(author_ids) > 1:
            conflicted.add(update_hash)
    return conflicted


def _verified_author(row: SessionRow, conflicted: set[str]) -> UUID | None:
    if row.source != YUpdateSource.LOCAL_TRANSACTION.value:
        return None
    if row.author_id is None:
        return None
    if row.update_hash and row.update_hash in conflicted:
        return None
    return row.author_id


def _legacy_bucket(created_at: datetime) -> int:
    return (
        int(created_at.timestamp() // LEGACY_SESSION_SECONDS) * LEGACY_SESSION_SECONDS
    )


def _accumulate(aggregate: _Aggregate, row: SessionRow) -> None:
    aggregate.start_update_id = min(aggregate.start_update_id, row.id)
    aggregate.end_update_id = max(aggregate.end_update_id, row.id)
    aggregate.update_count += 1
    aggregate.byte_size += row.byte_size
    aggregate.started_at = min(aggregate.started_at, row.created_at)
    aggregate.ended_at = max(aggregate.ended_at, row.created_at)


def _session_id(base: _SessionKey, part: int, parts: int) -> str:
    if base.kind == "group":
        value = f"group:{base.group_id}"
    else:
        if base.author_id is None:
            author = "unknown"
        elif base.verified:
            author = str(base.author_id)
        else:
            # The claimed sender is only a grouping key; keep it out of the
            # human-readable author position while still separating records.
            author = f"unknown-{base.author_id}"
        value = f"bucket:{author}:{base.bucket}"
    return f"{value}:{part}" if parts > 1 else value


def _build_sessions(
    rows: list[SessionRow],
    *,
    owners: dict[UUID, UUID | None],
    group_ends: dict[UUID, int | None],
    conflicted: set[str],
    markers: list[int],
    latest_update_id: int,
) -> list[EditSession]:
    aggregates: dict[tuple[_SessionKey, int], _Aggregate] = {}
    for row in rows:
        author_id = _verified_author(row, conflicted)
        if author_id is not None and row.operation_group_id is not None:
            owner = owners.get(row.operation_group_id)
            if owner is not None and owner == author_id:
                base = _SessionKey(
                    kind="group",
                    group_id=row.operation_group_id,
                    author_id=author_id,
                    verified=True,
                )
            else:
                # The group id is not provably this author's (unknown owner,
                # deleted owner or a rejected claim). Never attach the row to
                # the claimed owner; degrade its grouping to a legacy bucket.
                base = _SessionKey(
                    kind="bucket",
                    bucket=_legacy_bucket(row.created_at),
                    author_id=author_id,
                    verified=True,
                )
        elif author_id is not None:
            base = _SessionKey(
                kind="bucket",
                bucket=_legacy_bucket(row.created_at),
                author_id=author_id,
                verified=True,
            )
        else:
            # Ambiguous or plain rows are never shown as anybody's session.
            # Keeping the claimed sender in the grouping key only prevents two
            # different senders' withheld rows from collapsing into one
            # record; it is not an attribution.
            base = _SessionKey(
                kind="bucket",
                bucket=_legacy_bucket(row.created_at),
                author_id=row.author_id,
                verified=False,
            )
        # A named version is a hard boundary: no session may straddle one.
        # bisect_left puts a row at exactly the marker id on the old side,
        # because the marker names the state *through* that update.
        segment = bisect_left(markers, row.id)
        key = (base, segment)
        aggregate = aggregates.get(key)
        if aggregate is None:
            aggregates[key] = _Aggregate(
                start_update_id=row.id,
                end_update_id=row.id,
                update_count=1,
                byte_size=row.byte_size,
                started_at=row.created_at,
                ended_at=row.created_at,
            )
        else:
            _accumulate(aggregate, row)

    segments_by_base: dict[_SessionKey, list[tuple[int, _Aggregate]]] = defaultdict(
        list
    )
    for (base, segment), aggregate in aggregates.items():
        segments_by_base[base].append((segment, aggregate))

    # The newest start of each verified author's sessions. A later session of
    # the same author is the only durable proof that an earlier one finished;
    # edits by other people interleaved in the log prove nothing about someone
    # leaving.
    author_max_start: dict[UUID, int] = {}
    for base, segments in segments_by_base.items():
        if not base.verified or base.author_id is None:
            continue
        for _segment, aggregate in segments:
            current = author_max_start.get(base.author_id)
            if current is None or aggregate.start_update_id > current:
                author_max_start[base.author_id] = aggregate.start_update_id

    sessions: list[EditSession] = []
    for base, segments in segments_by_base.items():
        ordered = sorted(segments, key=lambda item: item[0])
        parts = len(ordered)
        author_id = base.author_id if base.verified else None
        # Only an explicit normal-leave event persisted for this group can
        # prove it ended. It must cover every included row: a later update
        # (reconnect retransmit, delayed offline flush) falls beyond the end
        # and reopens the session rather than being hidden under a stale close.
        persisted_end = (
            group_ends.get(base.group_id)
            if base.kind == "group" and base.group_id is not None
            else None
        )
        for index, (_segment, aggregate) in enumerate(ordered):
            part = index + 1
            if author_id is None:
                status = STATUS_UNKNOWN
            elif persisted_end is not None and persisted_end >= aggregate.end_update_id:
                status = STATUS_CLOSED
            elif author_max_start.get(author_id, 0) > aggregate.end_update_id:
                # This author demonstrably started another session afterwards.
                status = STATUS_CLOSED
            elif latest_update_id and aggregate.end_update_id == latest_update_id:
                # Holds the document's newest retained operation; it may still
                # be open. Leaving is never inferred from a socket event.
                status = STATUS_OPEN
            else:
                # Someone else edited later. That does not mean this author
                # left, so the state is not determinable from the log.
                status = STATUS_UNKNOWN
            sessions.append(
                EditSession(
                    id=_session_id(base, part, parts),
                    operation_group_id=base.group_id,
                    author_id=author_id,
                    attribution=(
                        ATTRIBUTION_CLIENT_DECLARED
                        if author_id is not None
                        else ATTRIBUTION_UNKNOWN
                    ),
                    legacy=base.kind == "bucket",
                    start_update_id=aggregate.start_update_id,
                    end_update_id=aggregate.end_update_id,
                    update_count=aggregate.update_count,
                    byte_size=aggregate.byte_size,
                    started_at=aggregate.started_at,
                    ended_at=aggregate.ended_at,
                    status=status,
                    status_known=status != STATUS_UNKNOWN,
                    boundaries=((BOUNDARY_MARKER,) if index < parts - 1 else ()),
                    part=part,
                    parts=parts,
                )
            )

    # end_update_id is a row id, and every row belongs to exactly one
    # aggregate, so session ends are unique and a strict cursor is stable.
    sessions.sort(key=lambda item: item.end_update_id, reverse=True)
    return sessions


async def load_edit_sessions(
    document_id: UUID,
    *,
    before_end_id: int | None = None,
    through_update_id: int | None = None,
    limit: int = 30,
) -> EditSessionPage:
    """Load user editing sessions newest first, complete across archives.

    ``through_update_id`` pins the snapshot so later pages of the same list
    ignore rows that arrive while the client is paging. ``before_end_id`` is
    an exclusive cursor on the previous page's last ``end_update_id``.
    """
    latest = await latest_available_update_id(document_id) or 0
    snapshot = latest if through_update_id is None else min(through_update_id, latest)
    if snapshot <= 0:
        return EditSessionPage(
            items=[],
            has_more=False,
            total=0,
            through_update_id=snapshot,
            latest_update_id=latest,
        )

    rows = await _load_rows(document_id, snapshot)
    conflicted = await _conflicted_hashes(document_id, rows)
    groups = await ProjectDocumentOperationGroup.filter(document_id=document_id).values(
        "group_id", "user_id", "ended_update_id"
    )
    owners = {item["group_id"]: item["user_id"] for item in groups}
    group_ends = {item["group_id"]: item["ended_update_id"] for item in groups}
    markers = sorted(
        {
            int(value)
            for value in await ProjectDocumentVersionMarker.filter(
                document_id=document_id, through_update_id__lte=snapshot
            ).values_list("through_update_id", flat=True)
            if value and int(value) > 0
        }
    )
    sessions = _build_sessions(
        rows,
        owners=owners,
        group_ends=group_ends,
        conflicted=conflicted,
        markers=markers,
        # Openness is decided on the newest row a session can own. Transport
        # rows recorded after it (sync handshakes) move the document head but
        # are not an editing session, so they must not turn the newest real
        # session into an unknown one.
        latest_update_id=rows[-1].id if rows else 0,
    )
    total = len(sessions)
    if before_end_id is not None:
        sessions = [
            session for session in sessions if session.end_update_id < before_end_id
        ]
    page = sessions[:limit]
    has_more = len(sessions) > limit
    return EditSessionPage(
        items=page,
        has_more=has_more,
        total=total,
        through_update_id=snapshot,
        latest_update_id=latest,
    )
