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
SCHEMA_REVISION = 18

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


async def _repair_performance_indexes() -> None:
    """Rebuild performance-only indexes missing from a completed revision.

    A concurrent index build is deliberately nonfatal, so bootstrap can record
    the schema revision while the index is absent; without this check that
    revision would skip the index forever. The catalog check stays cheap and
    runs on every startup. The bootstrap advisory lock is only taken when an
    index is actually missing, and the missing set is rechecked under it
    because another worker may have built the index meanwhile. Repair failure
    stays nonfatal: the index only affects performance and the next startup
    retries.
    """
    from app.core.db_bootstrap import bootstrap_lock
    from app.core.init_data import (
        build_startup_performance_indexes,
        missing_startup_performance_indexes,
    )

    try:
        missing = await missing_startup_performance_indexes()
        if not missing:
            return
        async with bootstrap_lock():
            missing = await missing_startup_performance_indexes()
            if not missing:
                return
            logger.info("Repairing missing performance indexes: %s", ", ".join(missing))
            await build_startup_performance_indexes(missing)
    except Exception:
        logger.warning(
            "Could not repair startup performance indexes; the next startup retries",
            exc_info=True,
        )


async def ensure_runtime_schema() -> None:
    """Run each schema revision once, with a locked recheck for other workers.

    Performance-only indexes are also repaired when the revision is already
    current, because a failed concurrent build is recorded with the revision.
    A worker that discovers the current revision after waiting for the lock
    skips the repair: the worker that finished the bootstrap just attempted
    those indexes.
    """
    revision = await current_schema_revision()
    if revision is not None and revision > SCHEMA_REVISION:
        await validate_runtime_schema()
        await _repair_performance_indexes()
        return
    if revision == SCHEMA_REVISION:
        if not await missing_required_tables():
            await _repair_performance_indexes()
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
