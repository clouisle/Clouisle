"""Bootstrap lock and startup schema self-healing behavior."""

import asyncio
import contextlib
from unittest.mock import AsyncMock

import pytest
from tortoise import Tortoise

from app.core import db_bootstrap, init_data
from app.core import runtime_schema
from app.core.runtime_schema import (
    DatabaseNotBootstrapped,
    ensure_runtime_schema,
    missing_required_tables,
    validate_runtime_schema,
)


@pytest.mark.anyio
async def test_sqlite_bootstrap_lock_serializes_concurrent_runs():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        order: list[str] = []

        async def run(name: str) -> None:
            async with db_bootstrap.bootstrap_lock():
                order.append(f"{name}:start")
                await asyncio.sleep(0.02)
                order.append(f"{name}:end")

        await asyncio.gather(run("first"), run("second"))
    finally:
        await Tortoise.close_connections()

    assert order == ["first:start", "first:end", "second:start", "second:end"]


@pytest.mark.anyio
async def test_runtime_schema_reports_the_missing_tables():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        missing = await missing_required_tables()
        with pytest.raises(DatabaseNotBootstrapped) as error:
            await validate_runtime_schema()
    finally:
        await Tortoise.close_connections()

    assert missing == list(
        (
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
            "colsland_bots",
            "bot_activities",
            "bot_scheduled_events",
            "bot_scheduled_deliveries",
            "bot_triggers",
            "bot_trigger_deliveries",
        )
    )
    assert "users" in str(error.value)
    assert "Automatic database bootstrap did not complete." in str(error.value)


@pytest.mark.anyio
async def test_runtime_schema_accepts_a_generated_schema():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        await validate_runtime_schema()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_bot_trigger_migration_keeps_single_model_index_set():
    from app.core.bot_activity_migration import init_bot_activity_schema

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        conn = Tortoise.get_connection("default")
        # Simulate an upgrade where activity tables exist but trigger tables do not.
        await conn.execute_query("DROP TABLE bot_trigger_deliveries")
        await conn.execute_query("DROP TABLE bot_triggers")
        await init_bot_activity_schema()
        await Tortoise.generate_schemas()
        await init_bot_activity_schema()

        async def _index_columns(table: str) -> list[tuple[str, ...]]:
            _, indexes = await conn.execute_query(f"PRAGMA index_list({table})")
            tuples: list[tuple[str, ...]] = []
            for idx_row in indexes:
                _, cols = await conn.execute_query(f"PRAGMA index_info('{idx_row[1]}')")
                tuples.append(tuple(col[2] for col in sorted(cols, key=lambda c: c[0])))
            return tuples

        trigger_cols = await _index_columns("bot_triggers")
        assert trigger_cols.count(("status", "next_run_at")) == 1
        assert trigger_cols.count(("user_id", "bot_conversation_id", "status")) == 1
        delivery_cols = await _index_columns("bot_trigger_deliveries")
        assert delivery_cols.count(("retry_at", "id")) == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_startup_bootstraps_a_missing_schema_automatically(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    calls = 0

    async def bootstrap_once() -> None:
        nonlocal calls
        calls += 1
        await Tortoise.generate_schemas()

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", bootstrap_once)
    try:
        await ensure_runtime_schema()
        # A complete schema is validated without running migrations again.
        await ensure_runtime_schema()
    finally:
        await Tortoise.close_connections()

    assert calls == 1


@pytest.mark.anyio
async def test_existing_schema_without_revision_is_migrated_once(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    calls = 0

    async def migrate() -> None:
        nonlocal calls
        calls += 1
        await Tortoise.get_connection("default").execute_query(
            "ALTER TABLE users ADD COLUMN migration_probe INTEGER DEFAULT 7"
        )

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", migrate)
    try:
        await ensure_runtime_schema()
        await ensure_runtime_schema()
        _, rows = await Tortoise.get_connection("default").execute_query(
            "PRAGMA table_info(users)"
        )
        assert "migration_probe" in {row["name"] for row in rows}
        assert (
            await runtime_schema.current_schema_revision()
            == runtime_schema.SCHEMA_REVISION
        )
        assert calls == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_new_revision_runs_for_existing_tables_and_never_downgrades(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    calls = 0

    async def migrate() -> None:
        nonlocal calls
        calls += 1

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", migrate)
    monkeypatch.setattr(runtime_schema, "SCHEMA_REVISION", 1)
    try:
        await ensure_runtime_schema()
        monkeypatch.setattr(runtime_schema, "SCHEMA_REVISION", 2)
        await ensure_runtime_schema()
        assert await runtime_schema.current_schema_revision() == 2
        monkeypatch.setattr(runtime_schema, "SCHEMA_REVISION", 1)
        await ensure_runtime_schema()
        assert await runtime_schema.current_schema_revision() == 2
        assert calls == 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_legacy_revision_adds_message_provider_parts_column(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    conn = Tortoise.get_connection("default")
    await conn.execute_query("ALTER TABLE messages DROP COLUMN provider_parts")
    prior_revision = runtime_schema.SCHEMA_REVISION - 1
    await conn.execute_query(
        "CREATE TABLE IF NOT EXISTS clouisle_schema_revision "
        "(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)"
    )
    await conn.execute_query(
        "INSERT INTO clouisle_schema_revision (id, revision) "
        f"VALUES (1, {prior_revision})"
    )
    calls = 0

    async def migrate() -> None:
        nonlocal calls
        calls += 1
        await init_data.init_message_provider_parts_field()

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", migrate)
    try:
        await ensure_runtime_schema()
        _, columns = await conn.execute_query("PRAGMA table_info(messages)")
        assert "provider_parts" in {
            column.get("name") if isinstance(column, dict) else column[1]
            for column in columns
        }
        assert calls == 1
        assert (
            await runtime_schema.current_schema_revision()
            == runtime_schema.SCHEMA_REVISION
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_failed_migration_does_not_record_revision_and_retries(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    calls = 0

    async def migrate() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("migration failed")

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", migrate)
    try:
        with pytest.raises(RuntimeError, match="migration failed"):
            await ensure_runtime_schema()
        assert await runtime_schema.current_schema_revision() is None
        await ensure_runtime_schema()
        assert (
            await runtime_schema.current_schema_revision()
            == runtime_schema.SCHEMA_REVISION
        )
        assert calls == 2
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_higher_revision_with_missing_table_bootstraps_without_downgrading(
    monkeypatch,
):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    conn = Tortoise.get_connection("default")
    await conn.execute_query("DROP TABLE colsland_bots")
    higher_revision = runtime_schema.SCHEMA_REVISION + 1
    await conn.execute_query(
        "CREATE TABLE IF NOT EXISTS clouisle_schema_revision "
        "(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)"
    )
    await conn.execute_query(
        "INSERT INTO clouisle_schema_revision (id, revision) "
        f"VALUES (1, {higher_revision})"
    )
    calls = 0

    async def migrate() -> None:
        nonlocal calls
        calls += 1
        await Tortoise.generate_schemas()

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", migrate)
    try:
        await ensure_runtime_schema()
        assert calls == 1
        assert await runtime_schema.missing_required_tables() == []
        assert await runtime_schema.current_schema_revision() == higher_revision
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_failed_legacy_retry_keeps_prior_revision(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    monkeypatch.setattr(runtime_schema, "SCHEMA_REVISION", 1)
    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", lambda: asyncio.sleep(0))
    try:
        await ensure_runtime_schema()
        monkeypatch.setattr(runtime_schema, "SCHEMA_REVISION", 2)

        async def failed_migration() -> None:
            raise RuntimeError("legacy migration failed")

        monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", failed_migration)
        with pytest.raises(RuntimeError, match="legacy migration failed"):
            await ensure_runtime_schema()
        assert await runtime_schema.current_schema_revision() == 1
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_concurrent_startup_runs_one_revision(monkeypatch):
    monkeypatch.setattr(db_bootstrap, "_SQLITE_LOCK", asyncio.Lock())
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    calls = 0

    async def migrate() -> None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", migrate)
    try:
        await asyncio.gather(ensure_runtime_schema(), ensure_runtime_schema())
        assert calls == 1
    finally:
        await Tortoise.close_connections()


async def _current_revision(monkeypatch, missing_indexes) -> None:
    """Make startup believe a complete schema is installed."""
    monkeypatch.setattr(
        runtime_schema,
        "current_schema_revision",
        AsyncMock(return_value=runtime_schema.SCHEMA_REVISION),
    )
    monkeypatch.setattr(
        runtime_schema, "missing_required_tables", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        init_data, "missing_startup_performance_indexes", missing_indexes
    )


def _recording_lock(monkeypatch) -> list[str]:
    entries: list[str] = []

    @contextlib.asynccontextmanager
    async def fake_lock():
        entries.append("entered")
        yield

    monkeypatch.setattr(db_bootstrap, "bootstrap_lock", fake_lock)
    return entries


@pytest.mark.anyio
async def test_current_revision_repairs_a_missing_performance_index(monkeypatch):
    await _current_revision(
        monkeypatch,
        AsyncMock(return_value=[init_data.AGENT_RUN_CONVERSATION_INDEX]),
    )
    build = AsyncMock()
    monkeypatch.setattr(init_data, "build_startup_performance_indexes", build)
    lock_entries = _recording_lock(monkeypatch)

    await ensure_runtime_schema()

    assert lock_entries == ["entered"]
    build.assert_awaited_once_with([init_data.AGENT_RUN_CONVERSATION_INDEX])


@pytest.mark.anyio
async def test_valid_performance_index_does_not_take_the_bootstrap_lock(monkeypatch):
    await _current_revision(monkeypatch, AsyncMock(return_value=[]))
    build = AsyncMock()
    monkeypatch.setattr(init_data, "build_startup_performance_indexes", build)
    lock_entries = _recording_lock(monkeypatch)

    await ensure_runtime_schema()

    assert lock_entries == []
    build.assert_not_awaited()


@pytest.mark.anyio
async def test_repair_rechecks_indexes_under_the_bootstrap_lock(monkeypatch):
    await _current_revision(
        monkeypatch,
        AsyncMock(
            side_effect=[
                [init_data.AGENT_RUN_CONVERSATION_INDEX],
                [],
            ]
        ),
    )
    build = AsyncMock()
    monkeypatch.setattr(init_data, "build_startup_performance_indexes", build)
    lock_entries = _recording_lock(monkeypatch)

    await ensure_runtime_schema()

    assert lock_entries == ["entered"]
    build.assert_not_awaited()


@pytest.mark.anyio
async def test_performance_index_repair_failure_stays_nonfatal(monkeypatch):
    await _current_revision(
        monkeypatch,
        AsyncMock(return_value=[init_data.AGENT_RUN_CONVERSATION_INDEX]),
    )
    monkeypatch.setattr(
        init_data,
        "build_startup_performance_indexes",
        AsyncMock(side_effect=RuntimeError("index repair failed")),
    )
    _recording_lock(monkeypatch)

    # Index repair is performance only; it must never block startup.
    await ensure_runtime_schema()


def test_colsland_bot_memory_backfill_runs_after_agent_memory_fields():
    import inspect

    source = inspect.getsource(db_bootstrap.run_bootstrap_steps)
    memory_idx = source.index('"Agent memory fields migration"')
    backfill_idx = source.index('"Colsland bot memory and attachments backfill"')
    assert memory_idx < backfill_idx
