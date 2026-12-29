"""Idempotent schema migration for Colsland Bot two-plane activities.

Adds nullable/defaulted columns to ``conversations`` and ``messages`` so
rolling deployments remain backward compatible, and ensures indexes and
PostgreSQL LISTEN/NOTIFY triggers exist on ``bot_activities``.
"""

from __future__ import annotations

import logging

from tortoise import Tortoise

from app.core.init_data import (
    ensure_concurrent_index,
    execute_startup_migration_query,
)

logger = logging.getLogger(__name__)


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
    """Ensure columns, indexes, and PG notify trigger exist for Bot activities."""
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
        # Migrate legacy global UNIQUE(idempotency_key) to per-user scope
        # UNIQUE(user_id, idempotency_key) without blocking concurrent pods.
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
        await _ensure_optional_index(
            connection,
            "uq_bot_activities_user_idempotency_key",
            """
            CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS
                uq_bot_activities_user_idempotency_key
                ON bot_activities (user_id, idempotency_key)
                WHERE idempotency_key IS NOT NULL
            """,
        )
        await connection.execute_script(
            """
            CREATE OR REPLACE FUNCTION clouisle_bot_activity_notify()
            RETURNS trigger AS $$
            DECLARE
                row_data jsonb;
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    row_data := to_jsonb(OLD);
                ELSE
                    row_data := to_jsonb(NEW);
                END IF;
                PERFORM pg_notify(
                    'clouisle_bot_activities',
                    (row_data->>'user_id') || ':' ||
                    (row_data->>'bot_conversation_id') || ':' ||
                    (row_data->>'id') || ':' ||
                    lower(TG_OP)
                );
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;

            DROP TRIGGER IF EXISTS clouisle_bot_activity_feed ON bot_activities;
            CREATE TRIGGER clouisle_bot_activity_feed
              AFTER INSERT OR UPDATE OR DELETE ON bot_activities
              FOR EACH ROW EXECUTE FUNCTION clouisle_bot_activity_notify();
            """
        )


__all__ = ["init_bot_activity_schema"]
