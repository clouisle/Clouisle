"""Bootstrap lock and runtime schema validation behavior."""

import asyncio

import pytest
from tortoise import Tortoise

from app.core import db_bootstrap
from app.core.runtime_schema import (
    DatabaseNotBootstrapped,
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
async def test_runtime_schema_rejects_an_unbootstrapped_database():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        with pytest.raises(DatabaseNotBootstrapped) as error:
            await validate_runtime_schema()
    finally:
        await Tortoise.close_connections()

    assert "python main.py bootstrap-db" in str(error.value)


@pytest.mark.anyio
async def test_runtime_schema_accepts_a_generated_schema():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        await validate_runtime_schema()
    finally:
        await Tortoise.close_connections()
