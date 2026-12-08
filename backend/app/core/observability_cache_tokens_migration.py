"""Add prompt/completion/cache token columns to ``observability_runs``.

Existing installations already have ``observability_runs``;
``Tortoise.generate_schemas()`` never alters existing tables. The columns have
safe integer defaults so rolling upgrades remain compatible while older pods
continue writing only ``total_tokens``.
"""

from __future__ import annotations

import logging

from tortoise import Tortoise

from app.core.init_data import execute_startup_migration_query

logger = logging.getLogger(__name__)

_COLUMNS = (
    "prompt_tokens",
    "completion_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)


async def init_observability_cache_tokens() -> None:
    """Ensure cache and token breakdown columns exist on PostgreSQL and SQLite."""
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect == "sqlite":
        columns = await connection.execute_query_dict(
            'PRAGMA table_info("observability_runs")'
        )
        if not columns:
            return
        names = {row["name"] for row in columns}
        for column in _COLUMNS:
            if column not in names:
                await connection.execute_query(
                    f'ALTER TABLE observability_runs ADD COLUMN "{column}" BIGINT NOT NULL DEFAULT 0'
                )
                logger.info("Added observability_runs.%s", column)
        return

    _, tables = await connection.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'observability_runs'
        """
    )
    if not tables:
        return
    await execute_startup_migration_query(
        connection,
        """
        ALTER TABLE IF EXISTS observability_runs
            ADD COLUMN IF NOT EXISTS prompt_tokens BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS completion_tokens BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS cache_read_tokens BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS cache_creation_tokens BIGINT NOT NULL DEFAULT 0
        """,
    )


__all__ = ["init_observability_cache_tokens"]
