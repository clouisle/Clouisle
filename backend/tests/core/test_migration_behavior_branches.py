"""Branch-focused behavior for the startup schema/credential migrations.

Each test drives a single previously untaken edge: missing/fresh-table skips,
PostgreSQL-only branches, credential remapping edge cases and the role-seeding
skip paths in ``init_db``. All scenarios are deterministic and use either a
fake connection or the in-memory SQLite schema; no external service is needed.
"""

from __future__ import annotations

import asyncio
import json
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from tortoise import Tortoise
from tortoise.context import TortoiseContext

import app.core.database_tool_migration as db_migration
import app.core.tool_secret_migration as secret_migration
from app.core import init_data
from app.core.database_tool_migration import (
    DatabaseToolMigrationError,
    merge_connection_config,
    migrate_custom_database_tools,
    rewrite_agent_tools_config,
    rewrite_workflow_definition,
)
from app.core.tool_secret_migration import LegacySecretMigrationError
from app.core.tool_secrets import decrypt_tool_secret
from app.models.agent import Agent
from app.models.tool import CustomToolType, Tool, ToolType
from app.models.tool_config import ToolConfig
from app.models.tool_connection import ToolConnection, ToolConnectionScope
from app.models.user import Team, User
from app.models.workflow import Workflow
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.tool_approval import ApprovalGate, ApprovalGateKind


@pytest.fixture
def run_orm():
    with asyncio.Runner() as runner:

        def run(scenario):
            async def wrapped():
                async with TortoiseContext() as context:
                    await context.init(
                        db_url="sqlite://:memory:", modules={"models": ["app.models"]}
                    )
                    await context.generate_schemas()
                    return await scenario()

            return runner.run(wrapped())

        yield run


async def _owner_and_team(name: str = "Migration branches") -> tuple[User, Team]:
    owner = await User.create(
        username=f"owner-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@test.invalid",
        hashed_password="x",
    )
    team = await Team.create(name=name, owner=owner)
    return owner, team


async def _legacy_database_tool(team: Team, name: str, config: dict, **kwargs) -> Tool:
    tool = await Tool.create(
        team=team,
        name=name,
        display_name=name,
        description="legacy database tool",
        type="custom",
        database_config=config,
        **kwargs,
    )
    await Tortoise.get_connection("default").execute_query(
        "UPDATE tools SET custom_type='database' WHERE id=?", [str(tool.id)]
    )
    return tool


# ---------------------------------------------------------------------------
# database_tool_migration: pure helpers
# ---------------------------------------------------------------------------


def test_declared_fields_ignores_duplicates_and_missing_names(monkeypatch):
    monkeypatch.setattr(
        db_migration,
        "BUILTIN_TOOLS_METADATA",
        {
            "engine": {
                "connection_fields": [
                    "host",
                    {"name": "host"},
                    {"label": "no-name"},
                    "port",
                ]
            }
        },
    )

    assert db_migration.declared_fields("engine") == ["host", "port"]


def test_merge_connection_config_rejects_missing_placeholder_value():
    with pytest.raises(DatabaseToolMigrationError, match="not stored"):
        merge_connection_config(
            {"host": "db.example.test", "password": "{{password}}"},
            {},
            "postgresql_query",
        )


def test_merge_connection_config_skips_unknown_and_maps_booleans():
    merged = merge_connection_config(
        {
            "db_type": "postgresql",
            "host": "db.example.test",
            "bogus_key": "never-consumed",
            "ssl": True,
            "password": "{{password}}",
        },
        {"password": "secret", "username": "app", "undeclared": "ignored"},
        "postgresql_query",
    )

    assert merged == {
        "host": "db.example.test",
        "ssl": "true",
        "password": "secret",
        "username": "app",
    }


def test_flatten_policy_returns_empty_for_non_mapping_value():
    assert db_migration.flatten_policy(object()) == {}


def test_merge_gates_escalates_duplicate_gate_to_stricter_self_approval():
    left = [
        ApprovalGate(
            kind=ApprovalGateKind.TEAM_ROLE,
            roles=("member",),
            allow_self_approval=True,
        )
    ]
    right = [
        ApprovalGate(
            kind=ApprovalGateKind.TEAM_ROLE,
            roles=("member",),
            allow_self_approval=False,
        )
    ]

    merged = db_migration._merge_gates(left, right)

    assert len(merged) == 1
    assert merged[0].allow_self_approval is False


def test_rewrite_agent_tools_config_ignores_non_mapping_entries():
    connection = SimpleNamespace(id=uuid4(), scope=ToolConnectionScope.TEAM)

    entries, changed = rewrite_agent_tools_config(
        ["not-an-entry", {"type": "custom", "tool_id": "legacy"}],
        "legacy",
        "postgresql_query",
        connection,
    )

    assert changed is True
    assert entries[0] == "not-an-entry"
    assert entries[1]["type"] == "builtin"
    assert entries[1]["connection_id"] == str(connection.id)


def test_rewrite_workflow_definition_covers_unselected_and_mismatched_nodes():
    connection = SimpleNamespace(id=uuid4(), scope=ToolConnectionScope.TEAM)
    definition = {
        "nodes": [
            "not-a-node",
            {
                "data": {
                    "toolConfig": {
                        "toolType": "custom",
                        "toolId": "legacy",
                        "connectionId": "explicit",
                    }
                }
            },
            {"data": {"toolConfig": {"toolType": "custom", "tool_id": "legacy"}}},
            {"data": {"toolConfig": {"toolType": "custom", "toolId": "other"}}},
            {"data": {"toolConfig": "bad", "config": "also-bad"}},
            {"data": {"config": {"toolType": "custom", "toolId": "legacy"}}},
        ]
    }

    rewritten, changed = rewrite_workflow_definition(
        definition, "legacy", "postgresql_query", connection
    )

    assert changed is True
    assert rewritten["nodes"][0] == "not-a-node"
    explicit = rewritten["nodes"][1]["data"]["toolConfig"]
    assert explicit["connectionId"] == "explicit"
    assert "connectionMode" not in explicit
    implicit = rewritten["nodes"][2]["data"]["toolConfig"]
    assert implicit["connectionId"] == str(connection.id)
    assert implicit["connectionMode"] == "team"
    # A node for a different tool id is left alone.
    assert rewritten["nodes"][3]["data"]["toolConfig"]["toolType"] == "custom"
    assert rewritten["nodes"][3]["data"]["toolConfig"]["toolId"] == "other"
    # The node without a usable config dictionary is left alone.
    assert rewritten["nodes"][4]["data"]["config"] == "also-bad"
    # Legacy lower-case keys fall back to ``config``.
    fallback = rewritten["nodes"][5]["data"]["config"]
    assert fallback["toolType"] == "builtin"

    assert rewrite_workflow_definition(None, "legacy", "postgresql_query", None) == (
        {},
        False,
    )

    unbound, unbound_changed = rewrite_workflow_definition(
        {
            "nodes": [
                {"data": {"toolConfig": {"toolType": "custom", "toolId": "legacy"}}}
            ]
        },
        "legacy",
        "postgresql_query",
        None,
    )
    assert unbound_changed is True
    assert "connectionId" not in unbound["nodes"][0]["data"]["toolConfig"]


def test_row_id_reads_every_supported_row_shape():
    row_id = uuid4()

    assert db_migration._row_id({"id": str(row_id)}) == row_id
    assert db_migration._row_id([str(row_id)]) == row_id
    assert db_migration._row_id(SimpleNamespace(id=str(row_id))) == row_id

    class KeyedRow:
        def keys(self):
            return ["id"]

        def __getitem__(self, key):
            return str(row_id) if key == "id" else None

    assert db_migration._row_id(KeyedRow()) == row_id

    with pytest.raises(DatabaseToolMigrationError, match="cannot read the id"):
        db_migration._row_id(SimpleNamespace(id="not-a-uuid"))


def test_load_legacy_tools_skips_vanished_and_empty_candidates(monkeypatch):
    vanished, recovered, orphan = uuid4(), uuid4(), uuid4()
    candidates = [
        SimpleNamespace(id=recovered, database_config={"db_type": "postgres"}),
        SimpleNamespace(id=orphan, database_config={}),
    ]

    class FakeQuery:
        def using_db(self, _tx):
            return self

        def __await__(self):
            async def resolve():
                return candidates

            return resolve().__await__()

    class FakeTransaction:
        async def execute_query(self, query):
            if "SELECT id FROM tools" in query:
                return 0, [(str(vanished),), (str(recovered),)]
            return 0, []

    monkeypatch.setattr(
        db_migration, "Tool", SimpleNamespace(filter=lambda **_kwargs: FakeQuery())
    )

    loaded = asyncio.run(db_migration._load_legacy_tools(FakeTransaction()))

    assert [tool.id for tool in loaded] == [recovered]


def test_migrate_one_rejects_a_team_less_legacy_row():
    legacy = SimpleNamespace(
        id=uuid4(),
        name="orphan-db",
        team_id=None,
        database_config={"db_type": "postgres"},
    )

    with pytest.raises(DatabaseToolMigrationError, match="no owning team"):
        asyncio.run(db_migration._migrate_one(None, legacy, bindings={}, counters={}))


def test_rewrite_references_returns_early_without_bindings():
    assert asyncio.run(db_migration._rewrite_references(None, {}, {})) is None


def test_acquire_migration_lock_uses_advisory_lock_on_postgres(monkeypatch):
    connection = SimpleNamespace(capabilities=SimpleNamespace(dialect="postgres"))
    monkeypatch.setattr(Tortoise, "get_connection", lambda _name: connection)
    tx = SimpleNamespace(execute_query=AsyncMock())

    asyncio.run(db_migration._acquire_migration_lock(tx))

    tx.execute_query.assert_awaited_once_with(
        "SELECT pg_advisory_xact_lock($1)", [db_migration._MIGRATION_LOCK_KEY]
    )


# ---------------------------------------------------------------------------
# database_tool_migration: ORM-backed paths
# ---------------------------------------------------------------------------


def test_require_target_definition_wraps_business_error(run_orm, monkeypatch):
    from app.services import builtin_tools

    async def fail_materialization(*_args, **_kwargs):
        raise BusinessError(code=ResponseCode.NOT_FOUND, msg_key="builtin_missing")

    monkeypatch.setattr(builtin_tools, "get_builtin_definition", fail_materialization)

    async def scenario():
        _owner, team = await _owner_and_team()
        with pytest.raises(DatabaseToolMigrationError, match="cannot materialize"):
            await db_migration._require_target_definition(team.id, "postgresql_query")

    run_orm(scenario)


def test_private_legacy_tool_without_creator_becomes_team_connection(run_orm):
    async def scenario():
        _owner, team = await _owner_and_team()
        legacy = await Tool.create(
            team=team,
            name="private-db",
            display_name="Private DB",
            description="",
            type=ToolType.CUSTOM,
            visibility="private",
            database_config={"db_type": "postgres", "host": "db.example.test"},
        )

        connection = await db_migration._create_connection(
            legacy=legacy,
            canonical_key="postgresql_query",
            config={"host": "db.example.test"},
        )

        assert connection.scope == ToolConnectionScope.TEAM
        assert connection.owner_user_id is None
        assert connection.created_by_id is None

        team_scoped = await db_migration._create_connection(
            legacy=SimpleNamespace(
                id=uuid4(),
                name="team-db",
                team_id=team.id,
                created_by_id=None,
                visibility="team",
            ),
            canonical_key="postgresql_query",
            config={"host": "db.example.test"},
        )
        assert team_scoped.scope == ToolConnectionScope.TEAM

    run_orm(scenario)


def test_canonical_migration_without_registry_metadata_keeps_existing_fields(
    run_orm, monkeypatch
):
    import app.llm.tools as llm_tools

    monkeypatch.setattr(llm_tools.tool_registry, "get_tool", lambda _name: None)

    async def scenario():
        _owner, team = await _owner_and_team()
        legacy = await _legacy_database_tool(
            team,
            "postgresql_query",
            {"db_type": "postgres", "host": "db.example.test"},
        )

        result = await migrate_custom_database_tools()

        converted = await Tool.get(id=legacy.id)
        assert result["tools"] == 1
        assert converted.type == ToolType.BUILTIN
        assert converted.description == "legacy database tool"

    run_orm(scenario)


def test_ambiguous_agent_reference_scans_non_matching_entries(run_orm, caplog):
    async def scenario():
        _owner, team = await _owner_and_team()
        legacy = await _legacy_database_tool(
            team, "orders", {"db_type": "postgres", "host": "db.example.test"}
        )
        for name in ("primary", "replica"):
            await ToolConnection.create(team=team, tool=legacy, scope="team", name=name)
        await Agent.create(
            team=team,
            name="Ambiguous",
            tools_config=[
                {"type": "custom", "tool_id": str(legacy.id)},
                {"type": "builtin", "name": "get_current_time"},
            ],
        )

        result = await migrate_custom_database_tools()

        assert result["agents"] == 1
        assert "unbound" in caplog.text

    run_orm(scenario)


# ---------------------------------------------------------------------------
# tool_secret_migration: helpers and issue paths
# ---------------------------------------------------------------------------


def test_sanitize_field_rejects_component_without_alphanumerics():
    with pytest.raises(LegacySecretMigrationError, match="cannot derive"):
        secret_migration._sanitize_field("!!!")


def test_merge_connection_fields_keeps_existing_declarations():
    tool = SimpleNamespace(
        connection_fields=[{"name": "api_key", "label": "API key", "required": True}]
    )

    secret_migration._merge_connection_fields(tool, {"api_key", "api_secret"})

    assert [field["name"] for field in tool.connection_fields] == [
        "api_key",
        "api_secret",
    ]


def test_migrate_tool_config_scans_empty_values_before_global_guard():
    config = SimpleNamespace(
        id=uuid4(),
        tool_name="get_current_time",
        team_id=None,
        credentials={"EMPTY": "", "SERPER_API_KEY": "secret"},
    )

    with pytest.raises(LegacySecretMigrationError, match="has no team"):
        asyncio.run(secret_migration._migrate_tool_config(config))


def test_migrate_tool_without_team_refuses_to_drop_credentials():
    tool = SimpleNamespace(
        id=uuid4(),
        name="teamless",
        team_id=None,
        credentials={"api_key": "secret"},
        http_config={},
        mcp_config={},
        database_config={},
    )

    with pytest.raises(LegacySecretMigrationError, match="no team to own them"):
        asyncio.run(secret_migration._migrate_tool(tool))


def test_migrate_tool_config_to_team_wraps_unexpected_business_error(monkeypatch):
    from app.services import builtin_tools

    async def fail_materialization(*_args, **_kwargs):
        raise BusinessError(code=ResponseCode.UNKNOWN_ERROR, msg_key="exploded")

    monkeypatch.setattr(builtin_tools, "get_builtin_definition", fail_materialization)
    config = SimpleNamespace(
        id=uuid4(),
        tool_name="get_current_time",
        team_id=uuid4(),
        credentials={"SERPER_API_KEY": "secret"},
    )

    with pytest.raises(LegacySecretMigrationError, match="cannot materialize"):
        asyncio.run(
            secret_migration._migrate_tool_config_to_team(config, config.team_id)
        )


def test_upsert_site_connection_is_idempotent_when_secrets_match(run_orm):
    async def scenario():
        first = await secret_migration._upsert_connection(
            tool_id=None,
            team_id=None,
            builtin_tool_key="site_search",
            name="Site search",
            scope=ToolConnectionScope.SITE,
            secrets={"SITE_KEY": "value"},
        )
        version = first.secret_version

        again = await secret_migration._upsert_connection(
            tool_id=None,
            team_id=None,
            builtin_tool_key="site_search",
            name="Site search",
            scope=ToolConnectionScope.SITE,
            secrets={"SITE_KEY": "value"},
        )

        assert again.id == first.id
        assert again.secret_version == version
        assert json.loads(decrypt_tool_secret(again.encrypted_config)) == {
            "SITE_KEY": "value"
        }

    run_orm(scenario)


def test_migrate_tool_preserves_an_explicit_identity_policy(run_orm):
    async def scenario():
        _owner, team = await _owner_and_team()
        tool = await Tool.create(
            team=team,
            name="http-service",
            display_name="HTTP service",
            description="",
            type=ToolType.CUSTOM,
            custom_type=CustomToolType.HTTP,
            credentials={"api_key": "secret"},
            identity_policy="team_only",
        )

        connection_id = await secret_migration._migrate_tool(tool)

        saved = await Tool.get(id=tool.id)
        assert connection_id is not None
        assert saved.identity_policy == "team_only"
        assert saved.credentials == {}
        connection = await ToolConnection.get(id=connection_id)
        assert json.loads(decrypt_tool_secret(connection.encrypted_config)) == {
            "api_key": "secret"
        }

    run_orm(scenario)


def test_migrate_tool_config_reuses_existing_identity_policy(run_orm, monkeypatch):
    from app.services import builtin_tools

    async def scenario():
        _owner, team = await _owner_and_team()
        definition = await Tool.create(
            team=team,
            name="get_current_time",
            display_name="Current time",
            description="",
            type=ToolType.BUILTIN,
            identity_policy="team_only",
            is_enabled=True,
        )
        config = await ToolConfig.create(
            id=uuid4(),
            tool_name="get_current_time",
            team_id=team.id,
            credentials={"SERPER_API_KEY": "secret"},
        )

        async def get_definition(*_args, **_kwargs):
            return definition

        monkeypatch.setattr(builtin_tools, "get_builtin_definition", get_definition)

        result = await secret_migration._migrate_tool_config_to_team(config, team.id)

        assert result is not None
        connection_id, definition_id = result
        assert definition_id == str(definition.id)
        assert await ToolConnection.get(id=connection_id)
        assert not await ToolConfig.filter(id=config.id).exists()
        saved = await Tool.get(id=definition.id)
        assert saved.identity_policy == "team_only"

    run_orm(scenario)


def test_bind_saved_entrypoints_skips_other_teams_and_malformed_entries(run_orm):
    async def scenario():
        _owner, bound_team = await _owner_and_team("Bound team")
        _owner2, other_team = await _owner_and_team("Other team")

        await Agent.create(
            team=other_team,
            name="Other agent",
            tools_config=[{"type": "builtin", "name": "get_current_time"}],
        )
        await Workflow.create(
            team=other_team,
            name="Other workflow",
            definition={"nodes": []},
        )
        await Agent.create(
            team=bound_team,
            name="Bound agent",
            tools_config=[
                "not-an-entry",
                {"type": "unknown"},
                {"type": "builtin", "name": "get_current_time"},
                {"type": "builtin", "name": "no-such-tool"},
                {
                    "type": "mcp",
                    "tool_id": "tool-1",
                    "connection_id": "already-bound",
                },
            ],
        )
        await Workflow.create(
            team=bound_team,
            name="Bound workflow",
            definition={
                "nodes": [
                    "not-a-node",
                    {"data": {"toolConfig": "bad", "config": "also-bad"}},
                    {
                        "data": {
                            "toolConfig": {
                                "toolType": "builtin",
                                "toolName": "get_current_time",
                            }
                        }
                    },
                    {
                        "data": {
                            "toolConfig": {
                                "toolType": "custom",
                                "toolId": "tool-1",
                                "connectionId": "already-bound",
                            }
                        }
                    },
                    {"data": {"config": {"toolType": "builtin", "toolName": "none"}}},
                ]
            },
        )

        bindings = {
            bound_team.id: {
                ("builtin", "get_current_time"): "connection-builtin",
                ("tool", "tool-1"): "connection-tool",
            }
        }

        (
            agent_updates,
            workflow_updates,
        ) = await secret_migration._bind_saved_entrypoints(bindings)

        assert (agent_updates, workflow_updates) == (1, 1)
        bound = await Agent.get(team_id=bound_team.id)
        builtin_entry = next(
            entry
            for entry in bound.tools_config
            if isinstance(entry, dict) and entry.get("type") == "builtin"
        )
        assert builtin_entry["connection_id"] == "connection-builtin"
        assert builtin_entry["connection_mode"] == "team"

        saved = await Workflow.get(team_id=bound_team.id)
        bound_node = saved.definition["nodes"][2]["data"]["toolConfig"]
        assert bound_node["connectionId"] == "connection-builtin"
        assert bound_node["connectionMode"] == "team"
        existing = saved.definition["nodes"][3]["data"]["toolConfig"]
        assert existing["connectionId"] == "already-bound"

    run_orm(scenario)


@pytest.mark.parametrize("connection_id", ["connection-id", None])
def test_migrate_legacy_tool_secrets_handles_team_less_tools(
    monkeypatch, connection_id
):
    tool = SimpleNamespace(id=uuid4(), team_id=None)

    async def all_tools():
        return [tool]

    async def migrate_tool(_tool):
        return connection_id

    async def no_configs():
        return []

    monkeypatch.setattr(secret_migration.Tool, "all", all_tools)
    monkeypatch.setattr(secret_migration.ToolConfig, "all", no_configs)
    monkeypatch.setattr(secret_migration, "_migrate_tool", migrate_tool)
    monkeypatch.setattr(
        secret_migration,
        "_bind_saved_entrypoints",
        AsyncMock(return_value=(0, 0)),
    )

    mapping = asyncio.run(secret_migration.migrate_legacy_tool_secrets())

    if connection_id:
        assert mapping == {f"tool:{tool.id}": connection_id}
    else:
        assert mapping == {}


def test_module_entrypoint_raises_system_exit(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["tool_secret_migration", "--unknown"])

    with pytest.raises(SystemExit):
        runpy.run_module("app.core.tool_secret_migration", run_name="__main__")


# ---------------------------------------------------------------------------
# init_data: fresh-database skips, PostgreSQL-only paths and table creation
# ---------------------------------------------------------------------------


def _fake_conn(dialect: str = "postgres", tables: set[str] | None = None):
    available = tables or set()

    async def execute_query(query, *_args):
        if "information_schema.tables" in query:
            requested = [
                name
                for name in __import__("re").findall(r"'([a-z_]+)'", query)
                if name in available
            ]
            return 0, [{"table_name": name} for name in requested]
        return 0, []

    return SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=execute_query,
    )


@pytest.mark.asyncio
async def test_workflow_tables_defer_when_core_tables_are_absent(monkeypatch):
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, []),
                (0, [{"table_name": "users"}]),
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_workflow_tables()

    assert conn.execute_query.await_count == 2


@pytest.mark.asyncio
async def test_context_summary_columns_skip_missing_conversations_table(monkeypatch):
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_conversation_context_summary_columns()

    conn.execute_query.assert_awaited_once()


@pytest.mark.asyncio
async def test_asset_tables_defer_when_core_tables_are_absent(monkeypatch):
    conn = SimpleNamespace(
        execute_query=AsyncMock(return_value=(0, [{"table_name": "users"}]))
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_assets_tables()

    conn.execute_query.assert_awaited_once()


@pytest.mark.asyncio
async def test_asset_tables_create_representation_index_when_missing(monkeypatch):
    async def execute_query(query, *_args):
        if "information_schema.tables" in query:
            return 0, [
                {"table_name": "users"},
                {"table_name": "teams"},
                {"table_name": "messages"},
            ]
        return 0, []

    conn = SimpleNamespace(execute_query=execute_query)

    async def migration(_conn, query):
        if "SELECT column_name" in query and "representation_key" in query:
            return 0, [{"column_name": "representation_key"}]
        if "SELECT indexname" in query:
            return 0, []
        if "character_maximum_length" in query:
            return 0, [{"character_maximum_length": 64}]
        return 0, []

    migration_mock = AsyncMock(side_effect=migration)
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration_mock)

    await init_data.init_assets_tables()

    queries = [call.args[1] for call in migration_mock.await_args_list]
    assert any("uq_assets_representation_key" in query for query in queries)


@pytest.mark.asyncio
async def test_colsland_additive_columns_are_applied(monkeypatch):
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_colsland_project_icon_width()
    await init_data.init_colsland_trash_fields()
    await init_data.init_colsland_document_folder_field()

    assert migration.await_count == 7
    queries = [call.args[1] for call in migration.await_args_list]
    assert any("projects" in query and "VARCHAR(500)" in query for query in queries)
    assert any("deleted_at" in query for query in queries)
    assert any("folder_id" in query for query in queries)


@pytest.mark.asyncio
async def test_colsland_history_fields_apply_and_run_mention_migrations(monkeypatch):
    required = {
        "project_document_y_updates",
        "project_document_operation_groups",
        "project_document_checkpoints",
        "project_document_update_archives",
        "project_document_mention_events",
        "project_document_agent_tasks",
    }
    conn = _fake_conn(tables=required)
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_colsland_history_fields()

    queries = [call.args[1] for call in migration.await_args_list]
    assert any("idx_project_y_updates_document_hash" in query for query in queries)
    assert any(
        "additive" not in query and "mention_events" in query for query in queries
    )
    assert any("parent_task_id" in query for query in queries)


@pytest.mark.asyncio
async def test_colsland_history_fields_skip_non_postgres(monkeypatch):
    conn = _fake_conn(dialect="sqlite", tables={"project_document_y_updates"})
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_colsland_history_fields()


@pytest.mark.asyncio
async def test_colsland_history_fields_require_generated_tables(monkeypatch):
    conn = _fake_conn(tables={"project_document_y_updates"})
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="requires generated tables"):
        await init_data.init_colsland_history_fields()


@pytest.mark.asyncio
async def test_mention_event_migration_skips_non_postgres(monkeypatch):
    conn = _fake_conn(dialect="sqlite")
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_colsland_mention_event_fields()


@pytest.mark.asyncio
async def test_mention_event_migration_requires_generated_table(monkeypatch):
    conn = _fake_conn()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="mention_events table"):
        await init_data.init_colsland_mention_event_fields()


@pytest.mark.asyncio
async def test_agent_task_migration_skips_non_postgres(monkeypatch):
    conn = _fake_conn(dialect="sqlite")
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_colsland_agent_task_fields()


@pytest.mark.asyncio
async def test_agent_task_migration_requires_generated_table(monkeypatch):
    conn = _fake_conn()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="agent_tasks table"):
        await init_data.init_colsland_agent_task_fields()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dialect", "expected_calls"),
    [("sqlite", 0), ("postgres", 2)],
)
async def test_observability_tool_payload_table_respects_dialect(
    monkeypatch, dialect, expected_calls
):
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=AsyncMock(return_value=(0, [])),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_observability_tool_payload_table()

    assert conn.execute_query.await_count == expected_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dialect", "expected_calls"),
    [("sqlite", 0), ("postgres", 3)],
)
async def test_observability_trajectory_table_respects_dialect(
    monkeypatch, dialect, expected_calls
):
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=AsyncMock(return_value=(0, [])),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_observability_trajectory_table()

    assert conn.execute_query.await_count == expected_calls


@pytest.mark.asyncio
async def test_memory_tables_reject_entities_without_users(monkeypatch):
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, [{"table_name": "memory_entities"}]),
                (0, []),
                None,
                (0, []),
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="without the users table"):
        await init_data.init_memory_tables()


@pytest.mark.asyncio
async def test_tool_database_config_adds_column_when_tools_exist(monkeypatch):
    conn = SimpleNamespace(
        execute_query=AsyncMock(return_value=(0, [{"table_name": "tools"}]))
    )
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_tool_database_config()

    migration.assert_awaited_once()
    assert "database_config" in migration.await_args.args[1]


@pytest.mark.asyncio
async def test_retrieval_cleanup_skips_non_postgres(monkeypatch):
    conn = _fake_conn(dialect="sqlite")
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.drop_obsolete_retrieval_evaluation_tables()


@pytest.mark.asyncio
async def test_allowlist_seeding_skips_duplicate_model_origin(monkeypatch):
    from app.core import model_endpoint_policy
    from app.models.model import Model
    from app.models.site_setting import SiteSetting

    monkeypatch.setattr(
        SiteSetting,
        "filter",
        lambda **_kwargs: SimpleNamespace(first=AsyncMock(return_value=None)),
    )
    set_value = AsyncMock()
    monkeypatch.setattr(SiteSetting, "set_value", set_value)

    def model(base_url: str) -> SimpleNamespace:
        return SimpleNamespace(
            id=uuid4(),
            get_effective_base_url=lambda: base_url,
        )

    monkeypatch.setattr(
        Model,
        "all",
        AsyncMock(
            return_value=[
                model("https://api.openai.com/v1"),
                model("https://gateway.example.test/v1"),
            ]
        ),
    )

    await init_data.init_model_endpoint_allowlist()

    allowlist = set_value.await_args.kwargs["value"]
    # Compare whole entries: a substring test on a URL would also accept
    # ``https://gateway.example.test.evil`` and trips CodeQL's URL check.
    assert any(entry == "https://gateway.example.test" for entry in allowlist)
    assert len(allowlist) >= len(model_endpoint_policy.DEFAULT_MODEL_ENDPOINT_ALLOWLIST)


# ---------------------------------------------------------------------------
# init_db: roles that already exist and the Team Admin migration failure
# ---------------------------------------------------------------------------

_INIT_DB_SKIPPED = (
    "init_user_locale_field",
    "init_agent_attachment_fields",
    "init_agent_tools_credentials",
    "init_agent_powered_by_text",
    "migrate_model_input_modalities",
    "init_message_history_index",
    "init_permission_is_system_field",
    "drop_model_provider_uniqueness",
    "init_model_provider_display_name",
    "init_kb_rerank_fields",
    "init_kb_visibility_fields",
    "init_clouisle_import_sessions_table",
    "drop_obsolete_retrieval_evaluation_tables",
    "migrate_registration_settings_category",
    "migrate_storage_settings_category",
    "init_workflow_tables",
    "init_notification_tables",
    "init_tool_shares_table",
    "init_knowledge_base_shares_table",
    "init_skills_table",
    "fix_cascade_delete_policies",
    "init_memory_tables",
    "init_agent_hide_tool_calls_field",
    "init_agent_hide_message_actions_reasoning_fields",
    "init_agent_enable_citations_field",
    "init_agent_hide_artifact_list_field",
    "init_agent_memory_fields",
    "init_agent_media_generation_fields",
)


def _patch_init_db(monkeypatch, *, default_role_id: str, team_admin_migration):
    from app.core import integration_migration
    from app.models.site_setting import SiteSetting

    for name in _INIT_DB_SKIPPED:
        monkeypatch.setattr(init_data, name, AsyncMock())

    monkeypatch.setattr(init_data.SystemPermissions, "get_all_definitions", lambda: [])

    async def get_or_create_role(*, name, defaults):
        role = SimpleNamespace(
            id=name,
            permissions=SimpleNamespace(
                add=AsyncMock(), all=AsyncMock(return_value=[])
            ),
        )
        return role, False

    monkeypatch.setattr(init_data.Role, "get_or_create", get_or_create_role)
    monkeypatch.setattr(
        init_data.Permission,
        "get_or_create",
        AsyncMock(return_value=(SimpleNamespace(code="*"), False)),
    )
    monkeypatch.setattr(
        init_data.Permission,
        "get",
        AsyncMock(return_value=SimpleNamespace(code="*")),
    )
    monkeypatch.setattr(
        integration_migration, "migrate_integration_permissions", AsyncMock()
    )
    monkeypatch.setattr(init_data, "sync_role_permissions", AsyncMock())
    monkeypatch.setattr(init_data, "migrate_team_admin_roles", team_admin_migration)
    monkeypatch.setattr(init_data, "init_model_endpoint_allowlist", AsyncMock())
    monkeypatch.setattr(init_data, "init_default_settings", AsyncMock())
    monkeypatch.setattr(init_data, "migrate_auto_notification_types", AsyncMock())
    monkeypatch.setattr(
        SiteSetting, "get_value", AsyncMock(return_value=default_role_id)
    )
    set_value = AsyncMock()
    monkeypatch.setattr(SiteSetting, "set_value", set_value)

    return set_value


@pytest.mark.asyncio
async def test_init_db_skips_created_logs_and_default_role_write(monkeypatch):
    set_value = _patch_init_db(
        monkeypatch,
        default_role_id="already-configured-role",
        team_admin_migration=AsyncMock(),
    )

    await init_data.init_db()

    set_value.assert_not_awaited()
    assert init_data.sync_role_permissions.await_count == 4
    init_data.migrate_team_admin_roles.assert_awaited_once()


@pytest.mark.asyncio
async def test_init_db_propagates_team_admin_role_migration_failure(monkeypatch):
    async def fail_migration(*_args, **_kwargs):
        raise RuntimeError("team admin migration failed")

    _patch_init_db(
        monkeypatch,
        default_role_id="already-configured-role",
        team_admin_migration=fail_migration,
    )

    with pytest.raises(RuntimeError, match="team admin migration failed"):
        await init_data.init_db()
