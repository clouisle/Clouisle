"""Unit tests for the idempotent project_assets source ownership migration."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.project_asset_source_migration import (
    migrate_project_asset_source_schema,
)


@pytest.mark.anyio
async def test_migration_postgres_runs_script():
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_script=AsyncMock(),
        execute_query_dict=AsyncMock(),
    )
    with patch(
        "app.core.project_asset_source_migration.connections",
        SimpleNamespace(get=lambda _name: conn),
    ):
        await migrate_project_asset_source_schema()

    conn.execute_script.assert_awaited_once()
    sql = conn.execute_script.await_args.args[0]
    assert "ADD COLUMN IF NOT EXISTS source VARCHAR(20)" in sql
    assert "ADD COLUMN IF NOT EXISTS source_document_id UUID" in sql
    conn.execute_query_dict.assert_not_called()


@pytest.mark.anyio
async def test_migration_sqlite_empty_table_skips():
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="sqlite"),
        execute_script=AsyncMock(),
        execute_query_dict=AsyncMock(return_value=[]),
    )
    with patch(
        "app.core.project_asset_source_migration.connections",
        SimpleNamespace(get=lambda _name: conn),
    ):
        await migrate_project_asset_source_schema()

    conn.execute_script.assert_not_called()


@pytest.mark.anyio
async def test_migration_sqlite_adds_missing_columns_and_is_idempotent():
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="sqlite"),
        execute_script=AsyncMock(),
        execute_query_dict=AsyncMock(return_value=[{"name": "id"}]),
    )
    with patch(
        "app.core.project_asset_source_migration.connections",
        SimpleNamespace(get=lambda _name: conn),
    ):
        await migrate_project_asset_source_schema()

    assert conn.execute_script.await_count == 3

    conn.execute_script.reset_mock()
    conn.execute_query_dict.return_value = [
        {"name": "id"},
        {"name": "source"},
        {"name": "source_document_id"},
    ]
    with patch(
        "app.core.project_asset_source_migration.connections",
        SimpleNamespace(get=lambda _name: conn),
    ):
        await migrate_project_asset_source_schema()

    assert conn.execute_script.await_count == 1
    assert "CREATE INDEX IF NOT EXISTS" in conn.execute_script.await_args.args[0]
