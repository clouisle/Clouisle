"""Merge team-scoped IM conversations into personal (user-scoped) ones.

The message center no longer uses ``team_id`` as part of a conversation's
identity. Existing databases may hold one system conversation per team for a
user and one direct conversation per team for a user pair; this migration
merges each group into a single personal conversation, re-sequencing messages
by creation time, deriving conservative read cursors so unread messages stay
unread, merging attachment scope references without collisions, reconciling
Redis sequence counters, and finally dropping the retired ``team_id`` column.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any
from uuid import UUID

from tortoise import Tortoise
from tortoise.transactions import in_transaction

from app.models.im import (
    ImConversation,
    ImConversationParticipant,
    ImConversationType,
    ImMessage,
)
from app.services.im_redis import (
    invalidate_user_unread_caches,
    reconcile_conversation_sequences,
)

logger = logging.getLogger(__name__)

DIRECT_PAIR_INDEX = "uniq_im_conversations_direct_pair"
SYSTEM_USER_INDEX = "uniq_im_conversations_system_user"


async def _column_exists(conn: Any, table: str, column: str) -> bool:
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect == "sqlite":
        _, rows = await conn.execute_query(f"PRAGMA table_info({table})")
        return any(
            (row.get("name") if isinstance(row, dict) else row[1]) == column
            for row in rows
        )
    _, rows = await conn.execute_query(
        "SELECT column_name FROM information_schema.columns "
        f"WHERE table_schema = current_schema() AND table_name = '{table}' "
        f"AND column_name = '{column}'"
    )
    return bool(rows)


def _group_key(conv: ImConversation) -> tuple[Any, ...] | None:
    if conv.type == ImConversationType.SYSTEM:
        if conv.user1_id is None:
            return None
        return ("system", conv.user1_id)
    if conv.user1_id is None or conv.user2_id is None:
        return None
    u1, u2 = sorted((conv.user1_id, conv.user2_id), key=str)
    return ("direct", u1, u2)


def _next_scoped_ref(used_refs: set[str], preferred_ref: str) -> str:
    start = int(preferred_ref, 16)
    candidates = (f"{(start + offset) & 0xFFFF:04x}" for offset in range(1, 0x10000))
    return next(candidate for candidate in candidates if candidate not in used_refs)


async def _merge_asset_scope_refs(
    conn: Any, *, target_id: UUID, scope_ids: list[UUID]
) -> None:
    from app.models.asset import AssetScopeRef, AssetScopeType

    refs = (
        await AssetScopeRef.filter(
            scope_type=AssetScopeType.IM_CONVERSATION,
            scope_id__in=scope_ids,
        )
        .using_db(conn)
        .order_by("created_at", "id")
        .all()
    )
    claimed_assets = {
        binding.asset_id for binding in refs if binding.scope_id == target_id
    }
    claimed_refs = {binding.ref for binding in refs if binding.scope_id == target_id}
    for binding in refs:
        if binding.scope_id == target_id:
            continue
        if binding.asset_id in claimed_assets:
            await AssetScopeRef.filter(id=binding.id).using_db(conn).delete()
            continue
        ref = binding.ref
        if ref in claimed_refs:
            ref = _next_scoped_ref(claimed_refs, ref)
        updates: dict[str, Any] = {"scope_id": target_id}
        if ref != binding.ref:
            updates["ref"] = ref
        await AssetScopeRef.filter(id=binding.id).using_db(conn).update(**updates)
        claimed_assets.add(binding.asset_id)
        claimed_refs.add(ref)


async def _reconcile_sequence_counters() -> None:
    conversations = await ImConversation.all().only("id", "latest_seq")
    await reconcile_conversation_sequences(
        [(conv.id, int(conv.latest_seq or 0)) for conv in conversations]
    )


async def _invalidate_unread_caches(connection: Any) -> None:
    user_ids = await (
        ImConversationParticipant.all()
        .using_db(connection)
        .values_list("user_id", flat=True)
    )
    await invalidate_user_unread_caches(user_ids)


async def _merge_group(
    conn: Any, convs: list[ImConversation], *, is_system: bool
) -> None:
    convs.sort(key=lambda conv: (conv.created_at, str(conv.id)))
    target = convs[0]
    if not is_system and target.user1_id and target.user2_id:
        if str(target.user1_id) > str(target.user2_id):
            target.user1_id, target.user2_id = target.user2_id, target.user1_id
    old_ids = [conv.id for conv in convs[1:]]
    all_ids = [conv.id for conv in convs]

    messages = (
        await ImMessage.filter(conversation_id__in=all_ids)
        .using_db(conn)
        .order_by("created_at", "seq", "id")
        .all()
    )
    participants = (
        await ImConversationParticipant.filter(conversation_id__in=all_ids)
        .using_db(conn)
        .all()
    )

    pinned_by_user: dict[UUID, bool] = {}
    target_participants: dict[UUID, ImConversationParticipant] = {}
    for participant in participants:
        if participant.conversation_id == target.id:
            target_participants[participant.user_id] = participant
        pinned_by_user[participant.user_id] = bool(
            pinned_by_user.get(participant.user_id, False) or participant.is_pinned
        )

    seen_client_ids: set[str] = set()
    final_messages: list[ImMessage] = []
    duplicate_ids: list[UUID] = []
    for message in messages:
        if message.client_msg_id:
            if message.client_msg_id in seen_client_ids:
                duplicate_ids.append(message.id)
                continue
            seen_client_ids.add(message.client_msg_id)
        final_messages.append(message)
    if duplicate_ids:
        await ImMessage.filter(id__in=duplicate_ids).using_db(conn).delete()

    original_locations = [
        (message.conversation_id, message.seq or 0) for message in final_messages
    ]
    read_boundaries: dict[UUID, dict[UUID, int]] = defaultdict(dict)
    unread_by_user: dict[UUID, int] = defaultdict(int)
    for participant in participants:
        boundary = participant.last_read_seq or 0
        read_boundaries[participant.user_id][participant.conversation_id] = boundary
        unread_by_user[participant.user_id] += sum(
            1
            for message in final_messages
            if message.conversation_id == participant.conversation_id
            and message.seq > boundary
            and message.sender_id != participant.user_id
        )

    # Clear sequence collisions before moving every message onto the target.
    for index, message in enumerate(final_messages):
        await (
            ImMessage.filter(id=message.id)
            .using_db(conn)
            .update(conversation_id=target.id, seq=-(index + 1))
        )
    for index, message in enumerate(final_messages):
        await ImMessage.filter(id=message.id).using_db(conn).update(seq=index + 1)

    if is_system:
        user_ids = {target.user1_id} if target.user1_id else set()
    else:
        user_ids = {
            user_id
            for user_id in (target.user1_id, target.user2_id)
            if user_id is not None
        }
    user_ids.update(unread_by_user)

    total_messages = len(final_messages)
    for user_id in user_ids:
        boundaries = read_boundaries.get(user_id, {})
        last_read_seq = total_messages
        for new_seq, (message, location) in enumerate(
            zip(final_messages, original_locations), start=1
        ):
            original_conv_id, original_seq = location
            if message.sender_id == user_id:
                continue
            if original_seq > boundaries.get(original_conv_id, 0):
                last_read_seq = new_seq - 1
                break
        pinned = pinned_by_user.get(user_id, is_system)
        target_participant = target_participants.get(user_id)
        if target_participant is None:
            await ImConversationParticipant.create(
                conversation_id=target.id,
                user_id=user_id,
                last_read_seq=last_read_seq,
                is_pinned=pinned,
            )
        else:
            await (
                ImConversationParticipant.filter(id=target_participant.id)
                .using_db(conn)
                .update(last_read_seq=last_read_seq, is_pinned=pinned)
            )

    updates: dict[str, Any] = {"latest_seq": total_messages}
    if final_messages:
        from app.services.im_service import _strip_markdown_summary

        last_message = final_messages[-1]
        updates["last_message_content"] = _strip_markdown_summary(
            last_message.content, 200
        )
        updates["last_message_at"] = last_message.created_at
    await ImConversation.filter(id=target.id).using_db(conn).update(**updates)
    if not is_system and target.user1_id and target.user2_id:
        await (
            ImConversation.filter(id=target.id)
            .using_db(conn)
            .update(user1_id=target.user1_id, user2_id=target.user2_id)
        )

    await _merge_asset_scope_refs(conn, target_id=target.id, scope_ids=all_ids)
    await ImConversation.filter(id__in=old_ids).using_db(conn).delete()


async def _merge_duplicate_conversations(conn: Any) -> None:
    conversations = (
        await ImConversation.all().using_db(conn).order_by("created_at", "id")
    )
    groups: dict[tuple[Any, ...], list[ImConversation]] = defaultdict(list)
    for conv in conversations:
        if (
            conv.type == ImConversationType.DIRECT
            and conv.user1_id is not None
            and conv.user2_id is not None
            and str(conv.user1_id) > str(conv.user2_id)
        ):
            conv.user1_id, conv.user2_id = conv.user2_id, conv.user1_id
            await (
                ImConversation.filter(id=conv.id)
                .using_db(conn)
                .update(user1_id=conv.user1_id, user2_id=conv.user2_id)
            )
        key = _group_key(conv)
        if key is not None:
            groups[key].append(conv)

    merged_groups = 0
    for key, convs in groups.items():
        if len(convs) < 2:
            continue
        await _merge_group(conn, convs, is_system=key[0] == "system")
        merged_groups += 1
    if merged_groups:
        logger.info(
            "Merged %s team-scoped IM conversation group(s) into personal ones",
            merged_groups,
        )


async def _create_unique_indexes(conn: Any) -> None:
    await conn.execute_query(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {DIRECT_PAIR_INDEX} "
        "ON im_conversations (user1_id, user2_id) WHERE type = 'direct'"
    )
    await conn.execute_query(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {SYSTEM_USER_INDEX} "
        "ON im_conversations (user1_id) WHERE type = 'system'"
    )


async def _rebuild_sqlite_table(connection: Any) -> None:
    """Drop the retired column on SQLite, where table UNIQUE constraints block it."""
    await connection.execute_query("PRAGMA foreign_keys=OFF")
    try:
        async with in_transaction() as tx:
            await tx.execute_query("DROP TABLE IF EXISTS im_conversations__new")
            await tx.execute_query(
                """
                CREATE TABLE im_conversations__new (
                    id CHAR(36) NOT NULL PRIMARY KEY,
                    type VARCHAR(20) NOT NULL,
                    user1_id CHAR(36),
                    user2_id CHAR(36),
                    last_message_content TEXT,
                    last_message_at TIMESTAMP,
                    latest_seq BIGINT NOT NULL DEFAULT 0,
                    created_at TIMESTAMP NOT NULL,
                    updated_at TIMESTAMP NOT NULL,
                    FOREIGN KEY (user1_id) REFERENCES users (id) ON DELETE CASCADE,
                    FOREIGN KEY (user2_id) REFERENCES users (id) ON DELETE CASCADE
                )
                """
            )
            await tx.execute_query(
                """
                INSERT INTO im_conversations__new (
                    id, type, user1_id, user2_id, last_message_content,
                    last_message_at, latest_seq, created_at, updated_at
                )
                SELECT id, type, user1_id, user2_id, last_message_content,
                       last_message_at, latest_seq, created_at, updated_at
                FROM im_conversations
                """
            )
            await tx.execute_query("DROP TABLE im_conversations")
            await tx.execute_query(
                "ALTER TABLE im_conversations__new RENAME TO im_conversations"
            )
    finally:
        await connection.execute_query("PRAGMA foreign_keys=ON")


async def migrate_im_personal_conversations() -> None:
    """Idempotently merge team-scoped conversations and drop ``team_id``."""
    connection = Tortoise.get_connection("default")
    dialect = getattr(getattr(connection, "capabilities", None), "dialect", "")
    has_team_id = await _column_exists(connection, "im_conversations", "team_id")
    if has_team_id:
        # Drop cached unread maps before IDs merge so both the retained and
        # deleted conversation entries are rebuilt from merged DB rows.
        await _invalidate_unread_caches(connection)
        async with in_transaction() as tx:
            await _merge_duplicate_conversations(tx)
        # Keep team_id until Redis counters are reconciled; a failed Redis
        # update rolls back on retry instead of leaving stale seq counters.
        await _reconcile_sequence_counters()
        if dialect == "sqlite":
            await _rebuild_sqlite_table(connection)
            await _create_unique_indexes(connection)
        else:
            async with in_transaction() as tx:
                await tx.execute_query(
                    "ALTER TABLE im_conversations DROP COLUMN IF EXISTS team_id CASCADE"
                )
                await _create_unique_indexes(tx)
        logger.info("IM personal conversation migration complete")
        return

    await _create_unique_indexes(connection)


__all__ = ["migrate_im_personal_conversations"]
