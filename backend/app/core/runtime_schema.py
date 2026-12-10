"""Automatically initialize or upgrade the database during process startup.

Schema revisions detect upgrades to existing tables without repeating the
initialization sequence on every API or Celery worker restart.
"""

from __future__ import annotations

import logging

from tortoise import connections

logger = logging.getLogger(__name__)

# Increment whenever adding a schema or data migration to run_bootstrap_steps.
# Revisions are monotonic across releases; never reuse or decrease a revision.
SCHEMA_REVISION = 15

# Representative tables from each schema era. Absence means the database was
# never bootstrapped or a release added a table that has not been created yet.
REQUIRED_TABLES = (
    "users",
    "agents",
    "agent_runs",
    "site_settings",
    "api_key_knowledge_bases",
    "project_document_agent_assets",
    "project_document_agent_artifacts",
    "project_document_agent_pending_videos",
    "todos",
    "todo_status_events",
)


class DatabaseNotBootstrapped(RuntimeError):
    """Raised when automatic bootstrap could not produce the required schema."""


async def missing_required_tables() -> list[str]:
    database = connections.get("default")
    missing: list[str] = []
    for table in REQUIRED_TABLES:
        try:
            await database.execute_query(f'SELECT 1 FROM "{table}" LIMIT 0')
        except Exception:
            missing.append(table)
    return missing


async def current_schema_revision() -> int | None:
    """Return the installed revision, or None for a pre-revision database."""
    database = connections.get("default")
    if database.capabilities.dialect == "sqlite":
        _, rows = await database.execute_query(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='clouisle_schema_revision'"
        )
    else:
        _, rows = await database.execute_query(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() "
            "AND table_name = 'clouisle_schema_revision'"
        )
    if not rows:
        return None
    _, rows = await database.execute_query(
        "SELECT revision FROM clouisle_schema_revision WHERE id = 1"
    )
    return int(rows[0]["revision"]) if rows else None


async def _record_schema_revision() -> None:
    database = connections.get("default")
    await database.execute_query(
        "CREATE TABLE IF NOT EXISTS clouisle_schema_revision "
        "(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)"
    )
    await database.execute_query(
        "INSERT INTO clouisle_schema_revision (id, revision) "
        f"VALUES (1, {SCHEMA_REVISION}) "
        "ON CONFLICT (id) DO UPDATE SET revision = "
        "CASE WHEN clouisle_schema_revision.revision < excluded.revision "
        "THEN excluded.revision ELSE clouisle_schema_revision.revision END"
    )


async def validate_runtime_schema() -> None:
    missing = await missing_required_tables()
    if missing:
        raise DatabaseNotBootstrapped(
            "Required tables are missing or unreadable: "
            + ", ".join(missing)
            + ". Automatic database bootstrap did not complete."
        )


async def ensure_runtime_schema() -> None:
    """Run each schema revision once, with a locked recheck for other workers."""
    revision = await current_schema_revision()
    if revision is not None and revision > SCHEMA_REVISION:
        await validate_runtime_schema()
        return
    if revision == SCHEMA_REVISION:
        if not await missing_required_tables():
            return

    from app.core.db_bootstrap import bootstrap_lock, run_bootstrap_steps

    async with bootstrap_lock():
        revision = await current_schema_revision()
        if revision is not None and revision > SCHEMA_REVISION:
            await validate_runtime_schema()
            return
        if revision == SCHEMA_REVISION:
            if not await missing_required_tables():
                return
        logger.info("Applying startup schema revision %s", SCHEMA_REVISION)
        await run_bootstrap_steps()
        await validate_runtime_schema()
        await _record_schema_revision()
