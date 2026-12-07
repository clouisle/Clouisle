"""Add ``messages.is_output_truncated`` so truncation state outlives agent deletion.

Existing installations already have ``messages``; ``Tortoise.generate_schemas()``
never alters existing tables. The column defaults to ``FALSE`` so rolling upgrades
remain safe while older pods do not specify it on insert or select.
"""

from __future__ import annotations

import logging

from tortoise import Tortoise

from app.core.init_data import execute_startup_migration_query

logger = logging.getLogger(__name__)


async def init_message_output_truncated() -> None:
    """Ensure ``messages.is_output_truncated`` exists on PostgreSQL and SQLite."""
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect == "sqlite":
        columns = await connection.execute_query_dict('PRAGMA table_info("messages")')
        if not columns:
            return
        names = {row["name"] for row in columns}
        if "is_output_truncated" not in names:
            await connection.execute_query(
                'ALTER TABLE messages ADD COLUMN "is_output_truncated" INTEGER NOT NULL DEFAULT 0'
            )
            logger.info("Added messages.is_output_truncated")
        if "round_status" in names:
            await connection.execute_query(
                """
                UPDATE messages
                SET round_status = 'completed',
                    is_output_truncated = 1
                WHERE round_status = 'output_truncated'
                """
            )
        return

    _, tables = await connection.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'messages'
        """
    )
    if not tables:
        return
    await execute_startup_migration_query(
        connection,
        """
        ALTER TABLE IF EXISTS messages
            ADD COLUMN IF NOT EXISTS is_output_truncated BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )
    await execute_startup_migration_query(
        connection,
        """
        UPDATE messages
        SET round_status = 'completed',
            is_output_truncated = TRUE
        WHERE round_status = 'output_truncated'
        """,
    )


__all__ = ["init_message_output_truncated"]
