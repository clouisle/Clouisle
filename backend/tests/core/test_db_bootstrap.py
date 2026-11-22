"""Bootstrap lock and startup schema self-healing behavior."""

import asyncio

import pytest
from tortoise import Tortoise

from app.core import db_bootstrap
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
            "project_document_agent_assets",
            "project_document_agent_artifacts",
            "project_document_agent_pending_videos",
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
async def test_startup_skips_bootstrap_when_schema_is_complete(monkeypatch):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    calls = 0

    async def bootstrap_once() -> None:
        nonlocal calls
        calls += 1

    monkeypatch.setattr(db_bootstrap, "run_bootstrap_steps", bootstrap_once)
    try:
        await ensure_runtime_schema()
    finally:
        await Tortoise.close_connections()

    assert calls == 0
