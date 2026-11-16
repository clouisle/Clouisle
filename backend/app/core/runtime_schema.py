"""Cheap startup validation that the database has been bootstrapped.

The API no longer creates tables or runs migrations; that is a single
deployment step (``python main.py bootstrap-db``). This module only proves the
expected schema is present so a misconfigured deployment fails fast with an
actionable message instead of serving errors.
"""

from __future__ import annotations

from tortoise import connections

# Representative tables from each schema era. Absence means the deployment
# skipped its bootstrap step.
REQUIRED_TABLES = ("users", "agents", "agent_runs", "site_settings")


class DatabaseNotBootstrapped(RuntimeError):
    """Raised when the API starts against a database without the schema."""


async def validate_runtime_schema() -> None:
    database = connections.get("default")
    for table in REQUIRED_TABLES:
        try:
            await database.execute_query(f'SELECT 1 FROM "{table}" LIMIT 0')
        except Exception as exc:
            raise DatabaseNotBootstrapped(
                f'Required table "{table}" is missing or unreadable. '
                "Run `python main.py bootstrap-db` against this database before "
                "starting the API."
            ) from exc
