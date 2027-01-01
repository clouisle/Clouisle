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

        activity_cols = await connection.execute_query_dict(
            'PRAGMA table_info("bot_activities")'
        )
        if activity_cols:
            names = {row["name"] for row in activity_cols}
            if "parent_activity_id" not in names:
                await connection.execute_query(
                    'ALTER TABLE bot_activities ADD COLUMN "parent_activity_id" CHAR(36)'
                )
                logger.info("Added bot_activities.parent_activity_id")
            if "mediation_state" not in names:
                await connection.execute_query(
                    'ALTER TABLE bot_activities ADD COLUMN "mediation_state" '
                    "VARCHAR(32) NOT NULL DEFAULT 'none'"
                )
                logger.info("Added bot_activities.mediation_state")
            if "auto_answer_count" not in names:
                await connection.execute_query(
                    'ALTER TABLE bot_activities ADD COLUMN "auto_answer_count" '
                    "INTEGER NOT NULL DEFAULT 0"
                )
                logger.info("Added bot_activities.auto_answer_count")
            if "last_mediated_tool_call_id" not in names:
                await connection.execute_query(
                    "ALTER TABLE bot_activities ADD COLUMN "
                    '"last_mediated_tool_call_id" VARCHAR(128)'
                )
                logger.info("Added bot_activities.last_mediated_tool_call_id")
            if "mediation_lease_until" not in names:
                await connection.execute_query(
                    "ALTER TABLE bot_activities ADD COLUMN mediation_lease_until TIMESTAMP"
                )
            if "mediation_history" not in names:
                await connection.execute_query(
                    'ALTER TABLE bot_activities ADD COLUMN "mediation_history" '
                    "TEXT NOT NULL DEFAULT '[]'"
                )
                logger.info("Added bot_activities.mediation_history")
            await connection.execute_query(
                """
                CREATE TABLE IF NOT EXISTS bot_scheduled_events (
                    id CHAR(36) PRIMARY KEY,
                    user_id CHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    bot_conversation_id CHAR(36) NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    schedule_kind VARCHAR(16) NOT NULL DEFAULT 'once',
                    run_at TIMESTAMP,
                    cron_expr VARCHAR(120),
                    timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
                    event_type VARCHAR(64) NOT NULL DEFAULT 'proactive.reminder',
                    title VARCHAR(200) NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    status VARCHAR(16) NOT NULL DEFAULT 'active',
                    next_run_at TIMESTAMP,
                    last_run_at TIMESTAMP,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    max_runs INTEGER,
                    idempotency_key VARCHAR(128),
                    created_at TIMESTAMP NOT NULL,
                    updated_at TIMESTAMP NOT NULL,
                    UNIQUE (user_id, idempotency_key)
                )
                """
            )
            await _ensure_scheduled_deliveries(connection, sqlite=True)
            await _ensure_bot_triggers(connection, sqlite=True)
            await _ensure_trigger_deliveries(connection, sqlite=True)
            await _migrate_script_max_code_chars_setting(connection, sqlite=True)
        return

    # PostgreSQL: check each table individually so this helper is safe both
    # before and after Tortoise.generate_schemas() on fresh and existing DBs.
    _, existing = await connection.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name IN (
              'users', 'conversations', 'messages', 'bot_activities', 'bot_scheduled_events'
          )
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
        await execute_startup_migration_query(
            connection,
            """
            ALTER TABLE IF EXISTS bot_activities
                ADD COLUMN IF NOT EXISTS parent_activity_id UUID,
                ADD COLUMN IF NOT EXISTS mediation_state VARCHAR(32) NOT NULL DEFAULT 'none',
                ADD COLUMN IF NOT EXISTS auto_answer_count INTEGER NOT NULL DEFAULT 0,
                ADD COLUMN IF NOT EXISTS last_mediated_tool_call_id VARCHAR(128),
                ADD COLUMN IF NOT EXISTS mediation_history JSONB NOT NULL DEFAULT '[]'::jsonb,
                ADD COLUMN IF NOT EXISTS mediation_lease_until TIMESTAMPTZ
            """,
        )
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

    if {"users", "conversations"}.issubset(present_tables):
        await execute_startup_migration_query(
            connection,
            """
            CREATE TABLE IF NOT EXISTS bot_scheduled_events (
                id UUID PRIMARY KEY,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                bot_conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                schedule_kind VARCHAR(16) NOT NULL DEFAULT 'once',
                run_at TIMESTAMPTZ,
                cron_expr VARCHAR(120),
                timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
                event_type VARCHAR(64) NOT NULL DEFAULT 'proactive.reminder',
                title VARCHAR(200) NOT NULL,
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                status VARCHAR(16) NOT NULL DEFAULT 'active',
                next_run_at TIMESTAMPTZ,
                last_run_at TIMESTAMPTZ,
                run_count INTEGER NOT NULL DEFAULT 0,
                max_runs INTEGER,
                idempotency_key VARCHAR(128),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_bot_scheduled_events_user_idempotency
                    UNIQUE (user_id, idempotency_key)
            )
            """,
        )
        await _ensure_scheduled_deliveries(connection, sqlite=False)
        await _ensure_bot_triggers(connection, sqlite=False)
        await _ensure_trigger_deliveries(connection, sqlite=False)
        await _migrate_script_max_code_chars_setting(connection, sqlite=False)


async def _ensure_bot_triggers(connection, *, sqlite: bool) -> None:
    id_type = "CHAR(36)" if sqlite else "UUID"
    json_type = "TEXT" if sqlite else "JSONB"
    json_default = "'{}'" if sqlite else "'{}'::jsonb"
    datetime_type = "TIMESTAMP" if sqlite else "TIMESTAMPTZ"
    now_default = "" if sqlite else " DEFAULT NOW()"
    constraint = (
        "UNIQUE (user_id, idempotency_key)"
        if sqlite
        else "CONSTRAINT uq_bot_triggers_user_idempotency UNIQUE (user_id, idempotency_key)"
    )
    create_table = f"""
        CREATE TABLE IF NOT EXISTS bot_triggers (
            id {id_type} PRIMARY KEY,
            user_id {id_type} NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            bot_conversation_id {id_type} NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            title VARCHAR(200) NOT NULL,
            kind VARCHAR(16) NOT NULL DEFAULT 'rule',
            schedule_mode VARCHAR(16) NOT NULL DEFAULT 'interval',
            interval_seconds INTEGER,
            cron_expr VARCHAR(120),
            timezone VARCHAR(64) NOT NULL DEFAULT 'UTC',
            rule_config {json_type} NOT NULL DEFAULT {json_default},
            state {json_type} NOT NULL DEFAULT {json_default},
            delivery_mode VARCHAR(16) NOT NULL DEFAULT 'bot',
            status VARCHAR(16) NOT NULL DEFAULT 'active',
            next_run_at {datetime_type},
            last_run_at {datetime_type},
            last_triggered_at {datetime_type},
            last_status VARCHAR(32),
            last_error TEXT,
            run_count INTEGER NOT NULL DEFAULT 0,
            trigger_count INTEGER NOT NULL DEFAULT 0,
            max_triggers INTEGER,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            cooldown_seconds INTEGER NOT NULL DEFAULT 0,
            expires_at {datetime_type},
            idempotency_key VARCHAR(128),
            created_at {datetime_type} NOT NULL{now_default},
            updated_at {datetime_type} NOT NULL{now_default},
            {constraint}
        )
        """
    if sqlite:
        await connection.execute_query(create_table)
        await connection.execute_query(
            "CREATE INDEX IF NOT EXISTS idx_bot_triggers_status_next_run "
            "ON bot_triggers (status, next_run_at)"
        )
        await connection.execute_query(
            "CREATE INDEX IF NOT EXISTS idx_bot_triggers_user_conv_status "
            "ON bot_triggers (user_id, bot_conversation_id, status)"
        )
    else:
        await execute_startup_migration_query(connection, create_table)
        await execute_startup_migration_query(
            connection,
            "CREATE INDEX IF NOT EXISTS idx_bot_triggers_status_next_run "
            "ON bot_triggers (status, next_run_at)",
        )
        await execute_startup_migration_query(
            connection,
            "CREATE INDEX IF NOT EXISTS idx_bot_triggers_user_conv_status "
            "ON bot_triggers (user_id, bot_conversation_id, status)",
        )


async def _ensure_trigger_deliveries(connection, *, sqlite: bool) -> None:
    id_type = "CHAR(36)" if sqlite else "UUID"
    json_type = "TEXT" if sqlite else "JSONB"
    datetime_type = "TIMESTAMP" if sqlite else "TIMESTAMPTZ"
    create_table = f"""
        CREATE TABLE IF NOT EXISTS bot_trigger_deliveries (
            id {id_type} PRIMARY KEY,
            trigger_id {id_type} NOT NULL REFERENCES bot_triggers(id) ON DELETE CASCADE,
            event {json_type} NOT NULL,
            retry_at {datetime_type} NOT NULL
        )
        """
    idx_sql = (
        "CREATE INDEX IF NOT EXISTS idx_bot_trigger_deliveries_retry_at "
        "ON bot_trigger_deliveries (retry_at, id)"
    )
    if sqlite:
        await connection.execute_query(create_table)
        await connection.execute_query(idx_sql)
    else:
        await execute_startup_migration_query(connection, create_table)
        await execute_startup_migration_query(connection, idx_sql)


async def _ensure_scheduled_deliveries(connection, *, sqlite: bool) -> None:
    id_type = "CHAR(36)" if sqlite else "UUID"
    json_type = "TEXT" if sqlite else "JSONB"
    datetime_type = "TIMESTAMP" if sqlite else "TIMESTAMPTZ"
    create_table = f"""
        CREATE TABLE IF NOT EXISTS bot_scheduled_deliveries (
            id {id_type} PRIMARY KEY,
            schedule_id {id_type} NOT NULL REFERENCES bot_scheduled_events(id) ON DELETE CASCADE,
            event {json_type} NOT NULL,
            retry_at {datetime_type} NOT NULL
        )
        """
    if sqlite:
        await connection.execute_query(create_table)
    else:
        await execute_startup_migration_query(connection, create_table)


async def _migrate_script_max_code_chars_setting(connection, *, sqlite: bool) -> None:
    """Replace legacy ``bot_trigger_script_max_code_bytes`` with character limit."""
    from uuid import uuid4

    if sqlite:
        tables = await connection.execute_query_dict(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='site_settings'"
        )
    else:
        _, tables = await connection.execute_query(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = 'site_settings'"
        )
    if not tables:
        return

    old_rows = await connection.execute_query_dict(
        "SELECT value FROM site_settings WHERE key = 'bot_trigger_script_max_code_bytes'"
    )
    if not old_rows:
        return
    new_rows = await connection.execute_query_dict(
        "SELECT id FROM site_settings WHERE key = 'bot_trigger_script_max_code_chars'"
    )
    if not new_rows:
        raw_val = old_rows[0].get("value")
        try:
            parsed = int(str(raw_val))
        except (TypeError, ValueError):
            parsed = 10000
        # Map the previous untouched default (16384 bytes) to the new 10000-char default.
        migrated = 10000 if parsed == 16384 else max(200, min(parsed, 65536))
        desc = "Maximum character length for a watch trigger script (200-65536)"
        if sqlite:
            await connection.execute_query(
                "INSERT INTO site_settings "
                "(id, key, value, value_type, category, description, is_public, updated_at) "
                "VALUES (?, 'bot_trigger_script_max_code_chars', ?, 'int', 'bot', ?, 0, CURRENT_TIMESTAMP)",
                [str(uuid4()), str(migrated), desc],
            )
        else:
            await connection.execute_query(
                "INSERT INTO site_settings "
                "(id, key, value, value_type, category, description, is_public, updated_at) "
                "VALUES ($1, 'bot_trigger_script_max_code_chars', $2, 'int', 'bot', $3, false, NOW()) "
                "ON CONFLICT (key) DO NOTHING",
                [str(uuid4()), str(migrated), desc],
            )
    if sqlite:
        await connection.execute_query(
            "DELETE FROM site_settings WHERE key = 'bot_trigger_script_max_code_bytes'"
        )
    else:
        await execute_startup_migration_query(
            connection,
            "DELETE FROM site_settings WHERE key = 'bot_trigger_script_max_code_bytes'",
        )


__all__ = ["init_bot_activity_schema"]
