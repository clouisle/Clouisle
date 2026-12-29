"""Idempotent schema migration for Colsland Bot two-plane activities.

Adds nullable/defaulted columns to ``conversations`` and ``messages`` so
rolling deployments remain backward compatible, ensures indexes on
``bot_activities``, and drops the retired PostgreSQL notify trigger/function.
"""

from __future__ import annotations

import logging
from typing import Any

from tortoise import Tortoise

from app.core.init_data import (
    ensure_concurrent_index,
    execute_startup_migration_query,
)

logger = logging.getLogger(__name__)

_USER_IDEMPOTENCY_UNIQUE_INDEX_SQL = """
SELECT 1
FROM pg_index i
JOIN pg_class rel ON rel.oid = i.indrelid
JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
WHERE nsp.nspname = current_schema()
  AND rel.relname = 'bot_activities'
  AND i.indisunique
  AND i.indisvalid
  AND i.indisready
  AND i.indnatts = 2
  AND i.indnkeyatts = 2
  AND (
      i.indpred IS NULL
      OR pg_get_expr(i.indpred, i.indrelid) = '(idempotency_key IS NOT NULL)'
  )
  AND (
      SELECT count(*)
      FROM pg_attribute att
      WHERE att.attrelid = rel.oid
        AND att.attnum = ANY(i.indkey)
        AND att.attname IN ('user_id', 'idempotency_key')
  ) = 2
LIMIT 1
"""


async def _has_user_idempotency_unique_index(connection: Any) -> bool:
    """Return True when a unique (user_id, idempotency_key) index already exists."""
    _, rows = await connection.execute_query(_USER_IDEMPOTENCY_UNIQUE_INDEX_SQL)
    return bool(rows)


async def _ensure_optional_index(
    connection: object,
    index_name: str,
    create_statement: str,
) -> None:
    """Create a performance index concurrently without aborting startup."""
    try:
        await ensure_concurrent_index(connection, index_name, create_statement)
    except Exception:
        logger.warning(
            "Could not ensure optional index %s during startup; continuing",
            index_name,
            exc_info=True,
        )


async def init_bot_activity_schema() -> None:
    """Ensure columns and indexes exist, and retire the unused notify trigger."""
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect == "sqlite":
        conv_cols = await connection.execute_query_dict(
            'PRAGMA table_info("conversations")'
        )
        if conv_cols:
            names = {row["name"] for row in conv_cols}
            if "is_internal_worker" not in names:
                await connection.execute_query(
                    'ALTER TABLE conversations ADD COLUMN "is_internal_worker" '
                    "INTEGER NOT NULL DEFAULT 0"
                )
                logger.info("Added conversations.is_internal_worker")

        msg_cols = await connection.execute_query_dict('PRAGMA table_info("messages")')
        if msg_cols:
            names = {row["name"] for row in msg_cols}
            if "origin" not in names:
                await connection.execute_query(
                    'ALTER TABLE messages ADD COLUMN "origin" VARCHAR(32)'
                )
                logger.info("Added messages.origin")
            if "linked_activity_id" not in names:
                await connection.execute_query(
                    'ALTER TABLE messages ADD COLUMN "linked_activity_id" CHAR(36)'
                )
                logger.info("Added messages.linked_activity_id")
            if "linked_activity_refs" not in names:
                await connection.execute_query(
                    'ALTER TABLE messages ADD COLUMN "linked_activity_refs" TEXT'
                )
                logger.info("Added messages.linked_activity_refs")
        return

    # PostgreSQL: check each table individually so this helper is safe both
    # before and after Tortoise.generate_schemas() on fresh and existing DBs.
    _, existing = await connection.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name IN ('conversations', 'messages', 'bot_activities')
        """
    )
    present_tables = {row["table_name"] for row in existing}

    if "conversations" in present_tables:
        await execute_startup_migration_query(
            connection,
            """
            ALTER TABLE IF EXISTS conversations
                ADD COLUMN IF NOT EXISTS is_internal_worker BOOLEAN NOT NULL DEFAULT FALSE
            """,
        )
        await _ensure_optional_index(
            connection,
            "idx_conversations_internal_worker",
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_conversations_internal_worker
                ON conversations (is_internal_worker)
                WHERE is_internal_worker = TRUE
            """,
        )

    if "messages" in present_tables:
        await execute_startup_migration_query(
            connection,
            """
            ALTER TABLE IF EXISTS messages
                ADD COLUMN IF NOT EXISTS origin VARCHAR(32)
            """,
        )
        await execute_startup_migration_query(
            connection,
            """
            ALTER TABLE IF EXISTS messages
                ADD COLUMN IF NOT EXISTS linked_activity_id UUID
            """,
        )
        await execute_startup_migration_query(
            connection,
            """
            ALTER TABLE IF EXISTS messages
                ADD COLUMN IF NOT EXISTS linked_activity_refs JSONB
            """,
        )

    if "bot_activities" in present_tables:
        # Keep the old constraint until the new one is valid. A concurrent
        # index build can wait on snapshots held by other startup sessions
        # blocked on the bootstrap advisory lock.
        if not await _has_user_idempotency_unique_index(connection):
            await execute_startup_migration_query(
                connection,
                """
                ALTER TABLE bot_activities
                ADD CONSTRAINT uq_bot_activities_user_idempotency
                UNIQUE (user_id, idempotency_key)
                """,
            )
            if not await _has_user_idempotency_unique_index(connection):
                raise RuntimeError(
                    "Bot activity idempotency index is missing or invalid"
                )
        await execute_startup_migration_query(
            connection,
            """
            DO $$
            DECLARE
                cname text;
            BEGIN
                FOR cname IN
                    SELECT con.conname
                    FROM pg_constraint con
                    JOIN pg_class rel ON rel.oid = con.conrelid
                    JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                    WHERE nsp.nspname = current_schema()
                      AND rel.relname = 'bot_activities'
                      AND con.contype = 'u'
                      AND array_length(con.conkey, 1) = 1
                      AND (
                          SELECT att.attname
                          FROM pg_attribute att
                          WHERE att.attrelid = rel.oid
                            AND att.attnum = con.conkey[1]
                      ) = 'idempotency_key'
                LOOP
                    EXECUTE format(
                        'ALTER TABLE bot_activities DROP CONSTRAINT IF EXISTS %I',
                        cname
                    );
                END LOOP;
            END $$;
            """,
        )
        await connection.execute_script(
            """
            DROP TRIGGER IF EXISTS clouisle_bot_activity_feed ON bot_activities;
            DROP FUNCTION IF EXISTS clouisle_bot_activity_notify();
            """
        )


__all__ = ["init_bot_activity_schema"]
