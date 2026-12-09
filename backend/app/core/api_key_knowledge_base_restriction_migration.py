"""Add the API-key knowledge-base restriction flag.

Existing keys were never restricted, so the column defaults to false. When a
key has configured bindings the flag is true; deleting the last bound
knowledge base leaves the flag set, which denies retrieval instead of
silently widening the key to every base its owner can access.
"""

from __future__ import annotations

from tortoise import Tortoise

from app.core.init_data import execute_startup_migration_query


async def migrate_api_key_knowledge_base_restriction() -> None:
    """Add ``api_keys.knowledge_base_restricted`` once."""
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect == "sqlite":
        return
    await execute_startup_migration_query(
        connection,
        """
        ALTER TABLE IF EXISTS api_keys
            ADD COLUMN IF NOT EXISTS knowledge_base_restricted BOOLEAN
            NOT NULL DEFAULT FALSE
        """,
    )


__all__ = ["migrate_api_key_knowledge_base_restriction"]
