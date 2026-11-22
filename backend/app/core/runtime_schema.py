"""Startup schema check with automatic bootstrap.

``python main.py server`` bootstraps before Gunicorn forks, but the API must
also work when it is started directly (uvicorn/gunicorn) or when a deployment
skipped its pre-start step. Startup therefore validates the schema and, only
when required tables are missing, runs the same idempotent bootstrap under the
cross-process advisory lock. Normal restarts skip all DDL.
"""

from __future__ import annotations

import logging

from tortoise import connections

logger = logging.getLogger(__name__)

# Representative tables from each schema era. Absence means the database was
# never bootstrapped or a release added a table that has not been created yet.
REQUIRED_TABLES = (
    "users",
    "agents",
    "agent_runs",
    "site_settings",
    "project_document_agent_assets",
    "project_document_agent_artifacts",
    "project_document_agent_pending_videos",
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


async def validate_runtime_schema() -> None:
    missing = await missing_required_tables()
    if missing:
        raise DatabaseNotBootstrapped(
            "Required tables are missing or unreadable: "
            + ", ".join(missing)
            + ". Automatic database bootstrap did not complete."
        )


async def ensure_runtime_schema() -> None:
    """Validate the schema, bootstrapping automatically when it is absent."""
    if not await missing_required_tables():
        return

    from app.core.db_bootstrap import bootstrap_lock, run_bootstrap_steps

    logger.warning(
        "Database schema is incomplete; running automatic bootstrap "
        "(idempotent, serialized across processes)"
    )
    async with bootstrap_lock():
        # Another process may have finished while this one waited for the lock.
        if not await missing_required_tables():
            return
        await run_bootstrap_steps()

    await validate_runtime_schema()
