import asyncio
import os
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import asyncpg
import pytest
from tortoise import Tortoise, connections

from app.core import bot_activity_migration, db_bootstrap, runtime_schema


@pytest.mark.asyncio
async def test_upgrade_preserves_idempotency_and_serializes_startup(monkeypatch):
    dsn = os.environ.get("TEST_BOT_MIGRATION_POSTGRES_DSN")
    if not dsn:
        pytest.skip(
            "Set TEST_BOT_MIGRATION_POSTGRES_DSN to run the PostgreSQL upgrade test"
        )

    database_name = f"bot_migration_{uuid4().hex}"
    admin = await asyncpg.connect(dsn)
    try:
        await admin.execute(f'CREATE DATABASE "{database_name}"')
        url = urlsplit(dsn)
        database_url = urlunsplit(url._replace(path=f"/{database_name}"))
        await Tortoise.init(db_url=database_url, modules={"models": ["app.models"]})
        try:
            conn = connections.get("default")
            await conn.execute_script("""
                CREATE TABLE bot_activities (
                    user_id UUID NOT NULL,
                    idempotency_key VARCHAR(128) UNIQUE
                );
                CREATE TABLE clouisle_schema_revision (id INTEGER PRIMARY KEY, revision INTEGER NOT NULL);
                INSERT INTO clouisle_schema_revision VALUES (1, 28);
            """)
            user_id, other_user_id = uuid4(), uuid4()
            insert = "INSERT INTO bot_activities VALUES ($1, $2)"
            await conn.execute_query(insert, [user_id, "existing"])
            bootstrap_calls = 0

            async def apply_migration():
                nonlocal bootstrap_calls
                bootstrap_calls += 1
                await bot_activity_migration.init_bot_activity_schema()

            monkeypatch.setattr(runtime_schema, "REQUIRED_TABLES", ("bot_activities",))
            monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", apply_migration)
            async with conn.acquire_connection() as session, session.transaction():
                await session.execute("LOCK TABLE bot_activities IN ACCESS SHARE MODE")
                with pytest.raises((asyncpg.LockNotAvailableError, TimeoutError)):
                    await runtime_schema.ensure_runtime_schema()
            assert await runtime_schema.current_schema_revision() == 28
            # The old global constraint must still guard writes after failure.
            async with conn.acquire_connection() as session:
                with pytest.raises(asyncpg.UniqueViolationError):
                    await session.execute(insert, other_user_id, "existing")

            await asyncio.gather(
                runtime_schema.ensure_runtime_schema(),
                runtime_schema.ensure_runtime_schema(),
            )
            assert (
                bootstrap_calls == 2
            )  # One failed startup and one successful migration.
            assert (
                await runtime_schema.current_schema_revision()
                == runtime_schema.SCHEMA_REVISION
            )
            await bot_activity_migration.init_bot_activity_schema()
            async with conn.acquire_connection() as session:
                await session.execute(insert, other_user_id, "existing")
                with pytest.raises(asyncpg.UniqueViolationError):
                    await session.execute(insert, user_id, "existing")
        finally:
            await Tortoise.close_connections()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database_name}" WITH (FORCE)')
        await admin.close()
