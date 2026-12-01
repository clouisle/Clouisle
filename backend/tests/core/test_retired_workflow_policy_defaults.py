from contextlib import asynccontextmanager
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from tortoise.context import TortoiseContext

from app.core import init_data
from app.models.user import Team
from app.models.workflow import Workflow


@pytest.fixture
def postgres(monkeypatch):
    connection = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(),
        execute_query_dict=AsyncMock(return_value=[]),
    )

    @asynccontextmanager
    async def transaction():
        yield connection

    monkeypatch.setattr(init_data, "in_transaction", transaction)
    return connection


@pytest.mark.asyncio
async def test_new_schema_can_create_workflows_without_retired_columns():
    async with TortoiseContext() as context:
        await context.init(
            db_url="sqlite://:memory:", modules={"models": ["app.models"]}
        )
        await init_data.init_retired_workflow_policy_defaults()
        await context.generate_schemas()
        team = await Team.create(name="New workflow team")
        workflow = await Workflow.create(team=team, name="Fresh workflow")
        assert await Workflow.exists(id=workflow.id)
        connection = context.connections.get("default")
        columns = await connection.execute_query_dict("PRAGMA table_info(workflows)")
        assert not {"access_policy", "access_policy_version"}.intersection(
            column["name"] for column in columns
        )


@pytest.mark.asyncio
async def test_postgres_sets_defaults_only_for_columns_returned_by_catalog(postgres):
    postgres.execute_query_dict.side_effect = [
        [
            {"column_name": "access_policy", "data_type": "jsonb"},
            {"column_name": "access_policy_version", "data_type": "integer"},
        ],
        [],
    ]
    await init_data.init_retired_workflow_policy_defaults()
    await init_data.init_retired_workflow_policy_defaults()

    for query in postgres.execute_query_dict.await_args_list:
        assert "column_default IS NULL" in query.args[0]
        assert "table_schema = 'public' AND table_name = 'workflows'" in query.args[0]
    statements = postgres.execute_query.await_args_list
    assert statements[:2] == statements[4:]
    assert "lock_timeout" in statements[0].args[0]
    assert "pg_advisory_xact_lock" in statements[1].args[0]
    assert statements[2:4] == [
        call(
            "ALTER TABLE public.workflows ALTER COLUMN access_policy SET DEFAULT '{}'::jsonb"
        ),
        call(
            "ALTER TABLE public.workflows ALTER COLUMN access_policy_version SET DEFAULT 1"
        ),
    ]


@pytest.mark.asyncio
async def test_postgres_leaves_absent_or_defaulted_legacy_columns_alone(postgres):
    await init_data.init_retired_workflow_policy_defaults()
    assert postgres.execute_query.await_count == 2  # Lock settings, no table writes.


@pytest.mark.asyncio
async def test_postgres_refuses_unexpected_legacy_column_type(postgres):
    postgres.execute_query_dict.return_value = [
        {"column_name": "access_policy", "data_type": "text"}
    ]
    with pytest.raises(RuntimeError, match=r"public\.workflows\.access_policy"):
        await init_data.init_retired_workflow_policy_defaults()
    assert postgres.execute_query.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("schema", ["new", "no_defaults", "one_default", "defaults"])
async def test_postgres_workflow_insert_and_rollback_compatibility(schema):
    url = os.getenv("WORKFLOW_POLICY_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "set WORKFLOW_POLICY_TEST_DATABASE_URL to a disposable PostgreSQL DB"
        )
    if not url.startswith(("postgres://", "postgresql://", "asyncpg://")):
        pytest.fail("WORKFLOW_POLICY_TEST_DATABASE_URL must use PostgreSQL")

    async with TortoiseContext() as context:
        await context.init(db_url=url, modules={"models": ["app.models"]})
        # Transaction-scoped fixtures only. Never touch a database with an
        # existing public table, even when the test URL is set by mistake.
        async with init_data.in_transaction() as connection:
            existing = await connection.execute_query_dict(
                "SELECT to_regclass('public.workflows') AS existing"
            )
            assert existing[0]["existing"] is None, "use a disposable database"
            columns = ""
            if schema != "new":
                columns = ", access_policy JSONB NOT NULL"
                if schema in {"one_default", "defaults"}:
                    columns += " DEFAULT '{}'::jsonb"
                columns += ", access_policy_version INTEGER NOT NULL"
                if schema == "defaults":
                    columns += " DEFAULT 1"
            await connection.execute_query(
                f"CREATE TABLE public.workflows (name TEXT PRIMARY KEY{columns})"
            )
            if columns:
                await connection.execute_query("""
                    INSERT INTO public.workflows VALUES
                    ('legacy', '{"operations":{"run":{"decision":"deny"}}}', 3)
                """)

            await init_data.init_retired_workflow_policy_defaults()
            await init_data.init_retired_workflow_policy_defaults()
            await connection.execute_query(
                "INSERT INTO public.workflows (name) VALUES ('new')"
            )
            if columns:
                rows = await connection.execute_query_dict("""
                    SELECT name, access_policy = '{}'::jsonb AS empty,
                           access_policy->'operations'->'run'->>'decision' AS decision,
                           access_policy_version
                    FROM public.workflows ORDER BY name
                """)
                assert rows == [
                    {
                        "name": "legacy",
                        "empty": False,
                        "decision": "deny",
                        "access_policy_version": 3,
                    },
                    {
                        "name": "new",
                        "empty": True,
                        "decision": None,
                        "access_policy_version": 1,
                    },
                ]
            else:
                assert await connection.execute_query_dict("""
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'workflows'
                """) == [{"column_name": "name"}]
            # Roll back the fixture DDL and data, including on success.
            await connection.rollback()
