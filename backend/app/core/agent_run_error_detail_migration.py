"""Add ``agent_runs.error_detail`` for operator troubleshooting on failed runs.

Existing installations already have ``agent_runs``; ``Tortoise.generate_schemas()``
never alters existing tables. The column is nullable so rolling upgrades remain
safe while older pods still write only ``error_code`` and ``error_message``.
"""

from __future__ import annotations

import logging

from tortoise import Tortoise

from app.core.init_data import execute_startup_migration_query

logger = logging.getLogger(__name__)


async def init_agent_run_error_detail() -> None:
    """Ensure ``agent_runs.error_detail`` exists on PostgreSQL and SQLite."""
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect == "sqlite":
        columns = await connection.execute_query_dict('PRAGMA table_info("agent_runs")')
        if not columns:
            return
        names = {row["name"] for row in columns}
        if "error_detail" not in names:
            await connection.execute_query(
                'ALTER TABLE agent_runs ADD COLUMN "error_detail" TEXT'
            )
            logger.info("Added agent_runs.error_detail")
        return

    _, tables = await connection.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'agent_runs'
        """
    )
    if not tables:
        return
    await execute_startup_migration_query(
        connection,
        """
        ALTER TABLE IF EXISTS agent_runs
            ADD COLUMN IF NOT EXISTS error_detail TEXT
        """,
    )


__all__ = ["init_agent_run_error_detail"]
