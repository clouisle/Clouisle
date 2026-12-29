import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from app.core import init_data, model_endpoint_policy
from app.models.model import Model
from app.models.site_setting import SiteSetting


class FakePooledConnection:
    """Tortoise-like client that can hand out one fake raw connection."""

    def __init__(self, *, fetch, execute=()) -> None:
        self.capabilities = SimpleNamespace(dialect="postgres")
        self.session = SimpleNamespace(
            fetch=AsyncMock(side_effect=fetch),
            execute=AsyncMock(side_effect=execute),
        )
        self.acquisitions = 0
        self.execute_query = AsyncMock(
            side_effect=AssertionError("startup statements must share one session")
        )

    @asynccontextmanager
    async def acquire_connection(self):
        self.acquisitions += 1
        yield self.session


LEGACY_MODEL_ENDPOINT_ALLOWLIST = [
    "https://api.openai.com",
    "https://api.anthropic.com",
    "https://generativelanguage.googleapis.com",
    "https://api.deepseek.com",
    "https://api.moonshot.cn",
    "https://open.bigmodel.cn",
    "https://dashscope.aliyuncs.com",
    "https://api.baichuan-ai.com",
    "https://api.minimax.chat",
    "https://ark.cn-beijing.volces.com",
    "https://openspeech.bytedance.com",
    "https://api.siliconflow.cn",
    "https://api.x.ai",
    "https://api.mistral.ai",
    "http://localhost:11434",
    "https://api.dev.runwayml.com",
    "https://api.pika.art",
    "https://api.lumalabs.ai",
    "https://api.klingai.com",
    "https://api.stability.ai",
    "https://api.typesafe.ai",
]


def test_permission_definitions_include_super_admin_wildcard() -> None:
    definitions = init_data.SystemPermissions.get_all_definitions()
    assert sum(permission["code"] == "*" for permission in definitions) == 1


@pytest.mark.asyncio
async def test_model_endpoint_allowlist_seeds_existing_origins_once(
    monkeypatch,
) -> None:
    first = AsyncMock(return_value=None)
    monkeypatch.setattr(
        SiteSetting,
        "filter",
        lambda **_kwargs: SimpleNamespace(first=first),
    )
    set_value = AsyncMock()
    monkeypatch.setattr(SiteSetting, "set_value", set_value)
    monkeypatch.setattr(
        Model,
        "all",
        AsyncMock(
            return_value=[
                SimpleNamespace(
                    id="custom",
                    get_effective_base_url=lambda: "https://gateway.example.test/v1",
                ),
                SimpleNamespace(
                    id="invalid",
                    get_effective_base_url=lambda: "not-a-url",
                ),
            ]
        ),
    )

    await init_data.init_model_endpoint_allowlist()

    allowlist = set_value.await_args.kwargs["value"]
    assert allowlist == [
        *model_endpoint_policy.DEFAULT_MODEL_ENDPOINT_ALLOWLIST,
        "https://gateway.example.test",
    ]
    assert (
        set_value.await_args.kwargs["description"]
        == "model_endpoint_allowlist_description"
    )


@pytest.mark.asyncio
async def test_model_endpoint_allowlist_caps_sorted_existing_origins(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        SiteSetting,
        "filter",
        lambda **_kwargs: SimpleNamespace(first=AsyncMock(return_value=None)),
    )
    set_value = AsyncMock()
    monkeypatch.setattr(SiteSetting, "set_value", set_value)

    def model(index: int) -> SimpleNamespace:
        origin = f"https://gateway-{index:03d}.example.test/v1"
        return SimpleNamespace(
            id=f"model-{index}",
            get_effective_base_url=lambda: origin,
        )

    monkeypatch.setattr(
        Model,
        "all",
        AsyncMock(return_value=[model(index) for index in reversed(range(250))]),
    )

    await init_data.init_model_endpoint_allowlist()

    allowlist = set_value.await_args.kwargs["value"]
    defaults = model_endpoint_policy.DEFAULT_MODEL_ENDPOINT_ALLOWLIST
    limit = model_endpoint_policy.MODEL_ENDPOINT_ALLOWLIST_MAX_ENTRIES
    expected_model_origins = sorted(
        f"https://gateway-{index:03d}.example.test" for index in range(250)
    )
    assert len(allowlist) == limit
    assert allowlist[: len(defaults)] == defaults
    assert allowlist[len(defaults) :] == expected_model_origins[: limit - len(defaults)]


@pytest.mark.asyncio
async def test_model_endpoint_allowlist_preserves_existing_setting(monkeypatch) -> None:
    monkeypatch.setattr(
        SiteSetting,
        "filter",
        lambda **_kwargs: SimpleNamespace(
            first=AsyncMock(
                return_value=SimpleNamespace(
                    value_type="json", value='["https://custom.example.test"]'
                )
            )
        ),
    )
    model_all = AsyncMock()
    monkeypatch.setattr(Model, "all", model_all)

    await init_data.init_model_endpoint_allowlist()

    model_all.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_endpoint_allowlist_upgrades_previous_defaults(monkeypatch) -> None:
    current = model_endpoint_policy.DEFAULT_MODEL_ENDPOINT_ALLOWLIST
    previous = json.dumps(LEGACY_MODEL_ENDPOINT_ALLOWLIST)
    existing = SimpleNamespace(id="allowlist", value=previous, value_type="json")
    update = AsyncMock()
    query = MagicMock(
        return_value=SimpleNamespace(
            first=AsyncMock(return_value=existing), update=update
        )
    )
    monkeypatch.setattr(SiteSetting, "filter", query)

    await init_data.init_model_endpoint_allowlist()

    query.assert_called_with(id=existing.id, value=previous)
    update.assert_awaited_once_with(value=json.dumps(current))


@pytest.mark.asyncio
async def test_model_endpoint_allowlist_upgrades_previous_defaults_with_custom_origins(
    monkeypatch,
) -> None:
    current = model_endpoint_policy.DEFAULT_MODEL_ENDPOINT_ALLOWLIST
    custom_origins = [
        "https://gateway.example.test",
        "https://admin.example.test",
    ]
    previous = json.dumps([*LEGACY_MODEL_ENDPOINT_ALLOWLIST, *custom_origins])
    existing = SimpleNamespace(id="allowlist", value=previous, value_type="json")
    update = AsyncMock()
    query = MagicMock(
        return_value=SimpleNamespace(
            first=AsyncMock(return_value=existing), update=update
        )
    )
    monkeypatch.setattr(SiteSetting, "filter", query)

    await init_data.init_model_endpoint_allowlist()

    query.assert_called_with(id=existing.id, value=previous)
    update.assert_awaited_once_with(value=json.dumps([*current, *custom_origins]))


@pytest.mark.asyncio
async def test_startup_migration_pins_session_for_setting_and_reset() -> None:
    conn = FakePooledConnection(fetch=[[], [{"ok": 1}], []])

    result = await init_data.execute_startup_migration_query(
        conn, "ALTER TABLE example"
    )

    assert result == (1, [{"ok": 1}])
    assert conn.acquisitions == 1
    conn.execute_query.assert_not_awaited()
    assert conn.session.fetch.await_args_list == [
        call("SET lock_timeout = '2s'"),
        call("ALTER TABLE example"),
        call("RESET lock_timeout"),
    ]


@pytest.mark.asyncio
async def test_startup_migration_resets_lock_timeout_after_failure() -> None:
    error = RuntimeError("migration failed")
    conn = FakePooledConnection(fetch=[[], error, []])

    with pytest.raises(RuntimeError, match="migration failed"):
        await init_data.execute_startup_migration_query(conn, "BROKEN SQL")

    assert conn.session.fetch.await_args_list[-1] == call("RESET lock_timeout")


@pytest.mark.asyncio
async def test_startup_migration_keeps_ddl_error_when_reset_fails() -> None:
    conn = FakePooledConnection(
        fetch=[[], RuntimeError("migration failed"), RuntimeError("reset failed")]
    )

    with pytest.raises(RuntimeError, match="migration failed"):
        await init_data.execute_startup_migration_query(conn, "BROKEN SQL")

    assert conn.session.fetch.await_count == 3


@pytest.mark.asyncio
async def test_kb_visibility_migration_preserves_legacy_team_access(
    monkeypatch,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (1, [{"table_name": "knowledge_bases"}]),
                (0, []),
                None,
                None,
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_kb_visibility_fields()

    queries = [call.args[0] for call in conn.execute_query.await_args_list]
    assert "DEFAULT 'team'" in queries[2]
    assert "SET DEFAULT 'private'" in queries[3]


@pytest.mark.asyncio
async def test_pause_request_migration_uses_mapped_node_execution_table(monkeypatch):
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(return_value=(1, ["workflow_runs"])),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_workflow_pause_requests_table()

    queries = [call.args[0] for call in conn.execute_query.await_args_list]
    assert any("workflow_node_executions" in query for query in queries)
    assert any("uq_workflow_pause_requests_run_node" in query for query in queries)


@pytest.mark.asyncio
async def test_postgres_lexical_search_initializes_and_validates(monkeypatch) -> None:
    conn = SimpleNamespace(
        execute_query_dict=AsyncMock(
            side_effect=[
                [{"libraries": "pg_search,pg_stat_statements"}],
                [{"extversion": "0.24.3"}],
            ]
        ),
        execute_query=AsyncMock(),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_postgres_lexical_search()

    queries = [item.args[0] for item in conn.execute_query.await_args_list]
    migration_queries = [
        query
        for query in queries
        if "document_chunks" in query and "updated_at" in query
    ]
    assert len(migration_queries) == 3
    assert "ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ" in migration_queries[0]
    assert "SET updated_at = created_at" in migration_queries[1]
    assert "ALTER COLUMN updated_at SET NOT NULL" in migration_queries[2]
    assert all(query.count(";") <= 1 for query in migration_queries)
    assert any(
        "CREATE TABLE IF NOT EXISTS knowledge_lexical_chunks" in q for q in queries
    )
    assert any("USING bm25" in q and "pdb.jieba" in q for q in queries)


@pytest.mark.asyncio
async def test_postgres_lexical_search_rejects_missing_preload(monkeypatch) -> None:
    conn = SimpleNamespace(
        execute_query_dict=AsyncMock(return_value=[{"libraries": "pg_stat_statements"}])
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="pg_search"):
        await init_data.init_postgres_lexical_search()


@pytest.mark.asyncio
async def test_sync_role_permissions_adds_and_removes_only_differences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wanted = SimpleNamespace(id="wanted", code="wanted")
    existing = SimpleNamespace(id="existing", code="existing")
    obsolete = SimpleNamespace(id="obsolete", code="obsolete")
    found = {permission.code: permission for permission in (wanted, existing)}

    async def first_for_code(*, code: str) -> object:
        return found.get(code)

    permission_filter = lambda **kwargs: SimpleNamespace(  # noqa: E731
        first=lambda: first_for_code(**kwargs)
    )
    monkeypatch.setattr(init_data.Permission, "filter", permission_filter)

    role_permissions = SimpleNamespace(
        filter=lambda **kwargs: SimpleNamespace(
            exists=AsyncMock(return_value=kwargs["id"] == existing.id)
        ),
        add=AsyncMock(),
        all=AsyncMock(return_value=[existing, obsolete]),
        remove=AsyncMock(),
    )
    role = SimpleNamespace(permissions=role_permissions)

    await init_data.sync_role_permissions(role, ["wanted", "existing"], "Test")

    role_permissions.add.assert_awaited_once_with(wanted)
    role_permissions.remove.assert_awaited_once_with(obsolete)


@pytest.mark.asyncio
async def test_sync_role_permissions_ignores_missing_and_keeps_idempotent_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = SimpleNamespace(id="existing", code="existing")

    async def first_for_code(*, code: str) -> object:
        return existing if code == existing.code else None

    monkeypatch.setattr(
        init_data.Permission,
        "filter",
        lambda **kwargs: SimpleNamespace(first=lambda: first_for_code(**kwargs)),
    )
    role_permissions = SimpleNamespace(
        filter=lambda **_kwargs: SimpleNamespace(exists=AsyncMock(return_value=True)),
        add=AsyncMock(),
        all=AsyncMock(return_value=[existing]),
        remove=AsyncMock(),
    )

    await init_data.sync_role_permissions(
        SimpleNamespace(permissions=role_permissions),
        ["existing", "missing"],
        "Test",
    )

    role_permissions.add.assert_not_awaited()
    role_permissions.remove.assert_not_awaited()


@pytest.mark.asyncio
async def test_workflow_tables_skip_creation_when_workflows_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(1, ["workflows"])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_workflow_tables()

    conn.execute_query.assert_awaited_once()
    assert "information_schema.tables" in conn.execute_query.await_args.args[0]


@pytest.mark.asyncio
async def test_workflow_tables_create_all_tables_and_indexes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, []),  # workflows absent
                (2, [{"table_name": "users"}, {"table_name": "teams"}]),
                *[(0, [])] * 4,  # three CREATEs and the index script
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_workflow_tables()

    queries = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert len(queries) == 6
    assert "CREATE TABLE IF NOT EXISTS workflows" in queries[2]
    assert "CREATE TABLE IF NOT EXISTS workflow_runs" in queries[3]
    assert "CREATE TABLE IF NOT EXISTS node_executions" in queries[4]
    assert "CREATE INDEX IF NOT EXISTS idx_workflows_team_id" in queries[5]
    assert "CREATE INDEX IF NOT EXISTS idx_node_executions_status" in queries[5]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dialect", "table_rows", "expected_queries"),
    [
        ("postgres", [], 1),
        ("postgres", [{"table_name": "observability_runs"}], 1),
        ("sqlite", [{"table_name": "observability_runs"}], 0),
    ],
)
async def test_observability_run_fields_migration_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
    dialect: str,
    table_rows: list[dict[str, str]],
    expected_queries: int,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=AsyncMock(return_value=(0, table_rows)),
    )
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_observability_run_fields()

    assert conn.execute_query.await_count == expected_queries
    expected_migrations = int(dialect == "postgres" and bool(table_rows))
    assert migration.await_count == expected_migrations
    if expected_migrations:
        query = migration.await_args.args[1]
        assert "ADD COLUMN IF NOT EXISTS dependency_metrics JSONB" in query
        assert "ADD COLUMN IF NOT EXISTS model_name VARCHAR(200)" in query
        assert "ADD COLUMN IF NOT EXISTS message_started_at TIMESTAMPTZ" in query
        assert "ADD COLUMN IF NOT EXISTS dependency_metrics_truncated BOOLEAN" in query


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dialect", "table_rows", "index_rows", "expected_queries", "expected_migrations"),
    [
        ("postgres", [], [], 1, 0),
        ("postgres", [{"table_name": "observability_runs"}], [], 2, 1),
        (
            "postgres",
            [{"table_name": "observability_runs"}],
            [{"indexname": "idx_observability_runs_error_category_submitted"}],
            2,
            0,
        ),
        ("sqlite", [{"table_name": "observability_runs"}], [], 0, 0),
    ],
)
async def test_observability_run_error_index_migration_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
    dialect: str,
    table_rows: list[dict[str, str]],
    index_rows: list[dict[str, str]],
    expected_queries: int,
    expected_migrations: int,
) -> None:
    query_results = [(0, table_rows)]
    if dialect == "postgres" and table_rows:
        query_results.append((0, index_rows))
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=AsyncMock(side_effect=query_results),
    )
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_observability_run_error_index()

    assert conn.execute_query.await_count == expected_queries
    assert migration.await_count == expected_migrations
    if expected_migrations:
        query = migration.await_args.args[1]
        assert (
            "CREATE INDEX IF NOT EXISTS idx_observability_runs_error_category_submitted"
            in query
        )
        assert "ON observability_runs (error_category, submitted_at, id)" in query


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dialect", "index_rows", "expected_queries", "expects_create"),
    [
        ("sqlite", [], 0, False),
        ("postgres", [{"indisvalid": True}], 1, False),
        ("postgres", [], 4, True),
        ("postgres", [{"indisvalid": False}], 5, True),
    ],
)
async def test_agent_run_conversation_index_is_concurrent_and_idempotent(
    monkeypatch: pytest.MonkeyPatch,
    dialect: str,
    index_rows: list[dict[str, bool]],
    expected_queries: int,
    expects_create: bool,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=AsyncMock(return_value=(0, index_rows)),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_agent_run_conversation_index()

    assert conn.execute_query.await_count == expected_queries
    queries = [call.args[0] for call in conn.execute_query.await_args_list]
    create_queries = [
        query for query in queries if "CREATE INDEX CONCURRENTLY" in query
    ]
    assert bool(create_queries) is expects_create
    if expects_create:
        assert "ON agent_runs (conversation_id, submitted_at)" in create_queries[0]
        assert "SET lock_timeout = '120000ms'" in queries
        assert queries[-1] == "RESET lock_timeout"
    assert sum("DROP INDEX CONCURRENTLY" in query for query in queries) == (
        1 if index_rows and not index_rows[0]["indisvalid"] else 0
    )


@pytest.mark.asyncio
async def test_concurrent_index_drop_and_build_share_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = FakePooledConnection(fetch=[[{"indisvalid": False}], [], [], [], []])
    waits: list[float | None] = []
    real_wait_for = init_data.asyncio.wait_for

    async def tracked_wait_for(awaitable, timeout=None):
        waits.append(timeout)
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(init_data.asyncio, "wait_for", tracked_wait_for)

    await init_data.ensure_concurrent_index(
        conn,
        "idx_example",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_example ON example (id)",
        timeout_seconds=7,
    )

    # SET, the drop of the invalid leftover, the rebuild and the reset all run
    # under the same bound.
    assert waits == [7, 7, 7, 7]
    queries = [call.args[0] for call in conn.session.fetch.await_args_list]
    assert "SET lock_timeout = '7000ms'" in queries
    assert any("DROP INDEX CONCURRENTLY" in query for query in queries)
    assert queries[-1] == "RESET lock_timeout"


@pytest.mark.asyncio
async def test_concurrent_index_pins_settings_and_ddl_to_one_session() -> None:
    conn = FakePooledConnection(fetch=[[{"indisvalid": False}], [], [], [], []])

    await init_data.ensure_concurrent_index(
        conn,
        "idx_example",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_example ON example (id)",
        timeout_seconds=7,
    )

    assert conn.acquisitions == 1
    conn.execute_query.assert_not_awaited()
    queries = [call.args[0] for call in conn.session.fetch.await_args_list]
    assert "SELECT i.indisvalid" in queries[0]
    assert queries[1] == "SET lock_timeout = '7000ms'"
    assert "DROP INDEX CONCURRENTLY IF EXISTS idx_example" in queries[2]
    assert "CREATE INDEX CONCURRENTLY" in queries[3]
    assert queries[4] == "RESET lock_timeout"


@pytest.mark.asyncio
async def test_concurrent_index_keeps_ddl_error_when_reset_fails() -> None:
    queries: list[str] = []

    def fetch(query):
        queries.append(query)
        if "CREATE INDEX" in query:
            raise RuntimeError("index build failed")
        if query == "RESET lock_timeout":
            raise RuntimeError("reset failed")
        return []

    conn = FakePooledConnection(fetch=fetch)

    with pytest.raises(RuntimeError, match="index build failed"):
        await init_data.ensure_concurrent_index(
            conn,
            "idx_example",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_example ON example (id)",
            timeout_seconds=2,
        )

    # The reset was attempted and its failure did not replace the build error.
    assert queries[-1] == "RESET lock_timeout"
    assert conn.acquisitions == 1


@pytest.mark.asyncio
async def test_concurrent_index_resets_lock_timeout_after_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = TimeoutError("index build deadline")
    conn = FakePooledConnection(fetch=lambda _query: [])
    waits: list[float | None] = []
    real_wait_for = init_data.asyncio.wait_for

    async def failing_wait_for(awaitable, timeout=None):
        waits.append(timeout)
        if len(waits) == 2:  # The SET succeeds; the rebuild hits the deadline.
            awaitable.close()
            raise error
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(init_data.asyncio, "wait_for", failing_wait_for)

    with pytest.raises(TimeoutError, match="index build deadline"):
        await init_data.ensure_concurrent_index(
            conn,
            "idx_example",
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_example ON example (id)",
            timeout_seconds=2,
        )

    assert waits == [2, 2, 2]
    assert conn.session.fetch.await_args_list[-1] == call("RESET lock_timeout")


@pytest.mark.asyncio
async def test_agent_run_conversation_index_failure_keeps_startup_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(
            side_effect=[
                (0, []),
                (0, []),  # SET lock_timeout
                RuntimeError("index build interrupted"),
                (0, []),  # RESET lock_timeout
            ]
        ),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_agent_run_conversation_index()

    assert conn.execute_query.await_count == 4
    assert conn.execute_query.await_args_list[-1] == call("RESET lock_timeout")


@pytest.mark.asyncio
async def test_message_agent_run_index_is_concurrent_on_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(
            side_effect=[
                (0, [{"table_name": "messages"}]),
                (0, []),
                (0, []),
                (0, []),
                (0, []),
            ]
        ),
    )
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_message_agent_run_field()

    migration.assert_awaited_once()
    assert (
        "ADD COLUMN IF NOT EXISTS agent_run_id UUID NULL"
        in (migration.await_args.args[1])
    )
    create_queries = [
        call.args[0]
        for call in conn.execute_query.await_args_list
        if "CREATE INDEX" in call.args[0]
    ]
    assert len(create_queries) == 1
    assert (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_messages_agent_run_id"
        in (create_queries[0])
    )


@pytest.mark.asyncio
async def test_message_agent_run_index_failure_keeps_startup_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(
            side_effect=[
                (0, [{"table_name": "messages"}]),
                (0, []),  # catalog check
                (0, []),  # SET lock_timeout
                RuntimeError("index build interrupted"),
                (0, []),  # RESET lock_timeout
            ]
        ),
    )
    migration = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", migration)

    await init_data.init_message_agent_run_field()

    assert conn.execute_query.await_count == 5
    assert conn.execute_query.await_args_list[-1] == call("RESET lock_timeout")


@pytest.mark.asyncio
async def test_missing_startup_performance_indexes_filters_valid_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {
            "index_name": init_data.AGENT_RUN_CONVERSATION_INDEX,
            "indisvalid": True,
            "table_exists": True,
        },
        {
            "index_name": init_data.MESSAGE_AGENT_RUN_INDEX,
            "indisvalid": False,
            "table_exists": True,
        },
    ]
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(return_value=(0, rows)),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    missing = await init_data.missing_startup_performance_indexes()

    assert missing == [init_data.MESSAGE_AGENT_RUN_INDEX]
    query = conn.execute_query.await_args.args[0]
    assert "FROM (VALUES" in query
    assert "pg_index" in query


@pytest.mark.asyncio
async def test_missing_startup_performance_indexes_skips_absent_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(
            return_value=(
                0,
                [
                    {
                        "index_name": init_data.AGENT_RUN_CONVERSATION_INDEX,
                        "indisvalid": None,
                        "table_exists": False,
                    }
                ],
            )
        ),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    assert await init_data.missing_startup_performance_indexes() == []


@pytest.mark.asyncio
async def test_missing_startup_performance_indexes_is_cheap_on_sqlite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="sqlite"),
        execute_query=AsyncMock(),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    assert await init_data.missing_startup_performance_indexes() == []
    conn.execute_query.assert_not_awaited()


@pytest.mark.asyncio
async def test_build_startup_performance_indexes_keeps_going_after_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(capabilities=SimpleNamespace(dialect="postgres"))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    ensure = AsyncMock(side_effect=[RuntimeError("lock timeout"), None])
    monkeypatch.setattr(init_data, "ensure_concurrent_index", ensure)

    await init_data.build_startup_performance_indexes(
        [
            init_data.AGENT_RUN_CONVERSATION_INDEX,
            init_data.MESSAGE_AGENT_RUN_INDEX,
        ]
    )

    assert [index_call.args[1] for index_call in ensure.await_args_list] == [
        init_data.AGENT_RUN_CONVERSATION_INDEX,
        init_data.MESSAGE_AGENT_RUN_INDEX,
    ]


@pytest.mark.asyncio
async def test_workflow_tables_stop_after_database_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = RuntimeError("cannot create workflow runs")
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, []),  # workflows absent
                (2, [{"table_name": "users"}, {"table_name": "teams"}]),
                (0, []),  # CREATE workflows
                error,  # CREATE workflow_runs
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot create workflow runs") as exc_info:
        await init_data.init_workflow_tables()

    assert exc_info.value is error
    assert conn.execute_query.await_count == 4
    assert (
        "CREATE TABLE IF NOT EXISTS workflow_runs"
        in (conn.execute_query.await_args_list[-1].args[0])
    )


@pytest.mark.asyncio
async def test_init_db_propagates_required_migration_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed migration aborts init_db so the revision is not recorded."""
    failure = RuntimeError("locale migration failed")
    monkeypatch.setattr(
        init_data, "init_user_locale_field", AsyncMock(side_effect=failure)
    )
    downstream = AsyncMock()
    monkeypatch.setattr(init_data, "init_agent_attachment_fields", downstream)

    with pytest.raises(RuntimeError, match="locale migration failed") as exc_info:
        await init_data.init_db()

    assert exc_info.value is failure
    downstream.assert_not_awaited()


@pytest.mark.asyncio
async def test_init_db_fails_when_provider_display_name_migration_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "init_user_locale_field",
        "init_agent_attachment_fields",
        "init_agent_tools_credentials",
        "init_agent_powered_by_text",
        "init_message_history_index",
        "init_permission_is_system_field",
        "drop_model_provider_uniqueness",
        "init_kb_rerank_fields",
        "init_kb_visibility_fields",
        "init_clouisle_import_sessions_table",
        "drop_obsolete_retrieval_evaluation_tables",
        "migrate_model_input_modalities",
    ):
        monkeypatch.setattr(init_data, name, AsyncMock())

    migration_error = RuntimeError("provider display migration failed")
    monkeypatch.setattr(
        init_data,
        "init_model_provider_display_name",
        AsyncMock(side_effect=migration_error),
    )

    with pytest.raises(
        RuntimeError, match="provider display migration failed"
    ) as exc_info:
        await init_data.init_db()

    assert exc_info.value is migration_error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("migration", "existing_queries", "expected_count", "expected_fragment"),
    [
        (init_data.init_user_locale_field, [(0, [])], 1, None),
        (init_data.init_user_locale_field, [(1, ["users"]), (1, ["locale"])], 2, None),
        (
            init_data.init_user_locale_field,
            [(1, ["users"]), (0, [])],
            3,
            "ADD COLUMN locale",
        ),
        (init_data.init_permission_is_system_field, [(0, [])], 1, None),
        (
            init_data.init_permission_is_system_field,
            [(1, ["permissions"]), (1, ["is_system"])],
            2,
            None,
        ),
        (
            init_data.init_permission_is_system_field,
            [(1, ["permissions"]), (0, [])],
            3,
            "ADD COLUMN is_system",
        ),
        (init_data.init_kb_rerank_fields, [(0, [])], 1, None),
        (
            init_data.init_kb_rerank_fields,
            [(1, ["knowledge_bases"]), (1, ["rerank_model_id"])],
            2,
            None,
        ),
        (
            init_data.init_kb_rerank_fields,
            [(1, ["knowledge_bases"]), (0, [])],
            3,
            "ADD COLUMN IF NOT EXISTS rerank_model_id",
        ),
        (init_data.init_model_provider_display_name, [(0, [])], 1, None),
        (
            init_data.init_model_provider_display_name,
            [(1, ["models"])],
            2,
            "ADD COLUMN IF NOT EXISTS provider_display_name",
        ),
        (init_data.migrate_model_input_modalities, [(0, [])], 1, None),
        (
            init_data.migrate_model_input_modalities,
            [(1, ["models"]), (0, [])],
            3,
            "capabilities::jsonb - 'vision'",
        ),
    ],
)
async def test_simple_startup_migrations_cover_absent_existing_and_create_paths(
    monkeypatch: pytest.MonkeyPatch,
    migration,
    existing_queries: list[tuple[int, list[str]]],
    expected_count: int,
    expected_fragment: str | None,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(side_effect=[*existing_queries, (0, [])])
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await migration()

    assert conn.execute_query.await_count == expected_count
    if expected_fragment:
        assert expected_fragment in conn.execute_query.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "migration",
    [init_data.init_user_locale_field, init_data.init_permission_is_system_field],
)
async def test_simple_startup_migrations_propagate_schema_change_failure(
    monkeypatch: pytest.MonkeyPatch, migration
) -> None:
    failure = RuntimeError("schema change failed")
    conn = SimpleNamespace(
        execute_query=AsyncMock(side_effect=[(1, ["table"]), (0, []), failure])
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="schema change failed"):
        await migration()


@pytest.mark.asyncio
async def test_model_input_modalities_migration_propagates_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = RuntimeError("cannot rewrite model capabilities")
    conn = SimpleNamespace(
        execute_query=AsyncMock(side_effect=[(1, ["models"]), failure])
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot rewrite model capabilities"):
        await init_data.migrate_model_input_modalities()


@pytest.mark.asyncio
async def test_model_provider_uniqueness_migration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    await init_data.drop_model_provider_uniqueness()
    conn.execute_query.assert_awaited_once()

    conn.execute_query.reset_mock()
    conn.execute_query.side_effect = [(1, ["models"]), (0, [])]
    await init_data.drop_model_provider_uniqueness()

    assert conn.execute_query.await_count == 2
    queries = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert "pg_constraint" in queries[1]
    assert "UNIQUE (provider, model_id)" in queries[1]
    assert "UNIQUE (provider, model_id, model_type)" in queries[1]


@pytest.mark.asyncio
async def test_team_admin_migration_grants_visible_roles_and_cleans_legacy_assignments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace()
    execute = AsyncMock(return_value=(0, []))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute)

    owner = SimpleNamespace(id="user-owner", roles=SimpleNamespace(add=AsyncMock()))
    administrator = SimpleNamespace(
        id="user-admin", roles=SimpleNamespace(add=AsyncMock())
    )
    memberships = [
        SimpleNamespace(role="owner", user=owner),
        SimpleNamespace(role="admin", user=administrator),
        SimpleNamespace(role="admin", user=administrator),
    ]

    class MembershipQuery:
        async def prefetch_related(self, *_relations):
            return memberships

    member_filter = MagicMock(return_value=MembershipQuery())
    monkeypatch.setattr(init_data.TeamMember, "filter", member_filter)
    member_role = SimpleNamespace(id="role-member")
    team_admin_role = SimpleNamespace(id="role-team-admin")

    await init_data.migrate_team_admin_roles(member_role, team_admin_role)

    member_filter.assert_called_once_with(role__in=["owner", "admin"])
    owner.roles.add.assert_awaited_once_with(team_admin_role)
    administrator.roles.add.assert_awaited_once_with(team_admin_role)
    execute.assert_awaited_once()
    assert "DELETE FROM scoped_role_assignments" in execute.await_args.args[1]
    assert "source IN ('system', 'migration')" in execute.await_args.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("columns", "expected_fragments"),
    [
        (
            {"enable_vision", "enable_file_upload", "file_upload_config"},
            (
                "ADD COLUMN enable_attachments",
                "ADD COLUMN attachment_config",
                "COALESCE(enable_vision, FALSE) OR COALESCE(enable_file_upload, FALSE)",
                "file_upload_config",
                "DROP COLUMN enable_vision, DROP COLUMN enable_file_upload, DROP COLUMN file_upload_config",
            ),
        ),
        (
            {"enable_attachments", "attachment_config"},
            ("attachment_config - 'parser'",),
        ),
    ],
)
async def test_agent_attachment_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
    columns: set[str],
    expected_fragments: tuple[str, ...],
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (1, [{"table_name": "agents"}]),
                (len(columns), [{"column_name": column} for column in columns]),
            ]
        )
    )
    execute = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute)

    await init_data.init_agent_attachment_fields()

    statements = [awaited.args[1] for awaited in execute.await_args_list]
    for fragment in expected_fragments:
        assert any(fragment in statement for statement in statements)


@pytest.mark.asyncio
async def test_agent_attachment_migration_skips_missing_agents_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    execute = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute)

    await init_data.init_agent_attachment_fields()

    execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tables", "columns", "null_rows", "migration_count"),
    [
        ([], [], [], 0),
        (["agents"], ["tools_credentials"], [], 1),
        (["agents"], ["tools_credentials"], [{"null_count": 0}], 1),
        (["agents"], [], [{"null_count": 2}], 3),
    ],
)
async def test_agent_tools_credentials_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
    tables: list[str],
    columns: list[str],
    null_rows: list[dict[str, int]],
    migration_count: int,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[(len(tables), tables), (len(columns), columns)]
        )
    )
    migration_results = [] if columns else [(0, [])]
    migration_results.extend([(1, null_rows), (0, [])])
    execute = AsyncMock(side_effect=migration_results)
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute)

    await init_data.init_agent_tools_credentials()

    assert execute.await_count == migration_count
    if migration_count == 3:
        statements = [awaited.args[1] for awaited in execute.await_args_list]
        assert "ADD COLUMN tools_credentials" in statements[0]
        assert "SELECT COUNT(*) AS null_count" in statements[1]
        assert "UPDATE agents" in statements[2]


@pytest.mark.asyncio
async def test_agent_tools_credentials_propagates_add_and_backfill_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(side_effect=[(1, ["agents"]), (0, [])])
    )
    execute = AsyncMock(side_effect=RuntimeError("cannot alter"))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute)

    with pytest.raises(RuntimeError, match="cannot alter"):
        await init_data.init_agent_tools_credentials()

    conn.execute_query.side_effect = [(1, ["agents"]), (1, ["tools_credentials"])]
    execute.reset_mock()
    execute.side_effect = RuntimeError("cannot count")
    with pytest.raises(RuntimeError, match="cannot count"):
        await init_data.init_agent_tools_credentials()
    execute.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tables", "count_rows", "expected_calls"),
    [
        ([], [], 0),
        (["agents"], [], 1),
        (["agents"], [{"public_count": 0}], 1),
        (["agents"], [{"public_count": 2}], 2),
    ],
)
async def test_agent_visibility_normalization_paths(
    monkeypatch: pytest.MonkeyPatch,
    tables: list[str],
    count_rows: list[dict[str, int]],
    expected_calls: int,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(len(tables), tables)))
    execute = AsyncMock(side_effect=[(1, count_rows), (0, [])])
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute)

    await init_data.init_agent_visibility_values()

    assert execute.await_count == expected_calls
    if expected_calls == 2:
        assert "SET visibility = 'team'" in execute.await_args_list[1].args[1]


@pytest.mark.asyncio
async def test_agent_visibility_normalization_propagates_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(1, ["agents"])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(
        init_data,
        "execute_startup_migration_query",
        AsyncMock(side_effect=RuntimeError("cannot normalize")),
    )

    with pytest.raises(RuntimeError, match="cannot normalize"):
        await init_data.init_agent_visibility_values()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("existing", "expected_calls"),
    [
        (["clouisle_import_sessions"], 3),
        ([], 6),
    ],
)
async def test_clouisle_import_sessions_ensures_existing_or_creates_table(
    monkeypatch: pytest.MonkeyPatch,
    existing: list[str],
    expected_calls: int,
) -> None:
    if existing:
        conn = SimpleNamespace(execute_query=AsyncMock(return_value=(1, existing)))
    else:
        conn = SimpleNamespace(
            execute_query=AsyncMock(
                side_effect=[
                    (0, []),  # sessions table absent
                    (2, [{"table_name": "users"}, {"table_name": "teams"}]),
                    None,  # CREATE TABLE
                    None,  # team index
                    None,  # source index
                    None,  # expires index
                ]
            )
        )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_clouisle_import_sessions_table()

    assert conn.execute_query.await_count == expected_calls
    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    if existing:
        assert "ADD COLUMN IF NOT EXISTS source" in statements[1]
        assert "idx_clouisle_import_sessions_source_status" in statements[2]
    else:
        assert "CREATE TABLE IF NOT EXISTS clouisle_import_sessions" in statements[2]
        assert "idx_clouisle_import_sessions_team_status" in statements[3]
        assert "idx_clouisle_import_sessions_source_status" in statements[4]
        assert "idx_clouisle_import_sessions_expires_at" in statements[5]


@pytest.mark.asyncio
async def test_clouisle_import_sessions_defers_until_core_tables_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(side_effect=[(0, []), (0, [])]))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_clouisle_import_sessions_table()

    assert conn.execute_query.await_count == 2
    assert not any(
        "CREATE TABLE" in awaited.args[0]
        for awaited in conn.execute_query.await_args_list
    )


@pytest.mark.asyncio
async def test_clouisle_import_sessions_stops_after_schema_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = RuntimeError("cannot create import table")
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, []),
                (2, [{"table_name": "users"}, {"table_name": "teams"}]),
                failure,
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot create import table"):
        await init_data.init_clouisle_import_sessions_table()

    assert conn.execute_query.await_count == 3


@pytest.mark.asyncio
async def test_skills_table_creates_schema_and_indexes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (2, [{"table_name": "users"}, {"table_name": "teams"}]),
                None,
                None,
                None,
                None,
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_skills_table()

    assert conn.execute_query.await_count == 5
    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert "CREATE TABLE IF NOT EXISTS skills" in statements[1]
    assert "ALTER TABLE skills" in statements[2]
    assert "CREATE TABLE IF NOT EXISTS skill_import_sessions" in statements[3]
    assert "idx_skill_import_sessions_expires_at" in statements[4]


@pytest.mark.asyncio
async def test_skills_table_defers_until_core_tables_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_skills_table()

    assert conn.execute_query.await_count == 1
    assert not any(
        "CREATE TABLE" in awaited.args[0]
        for awaited in conn.execute_query.await_args_list
    )


@pytest.mark.asyncio
async def test_skills_table_propagates_schema_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = RuntimeError("cannot alter skills")
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (2, [{"table_name": "users"}, {"table_name": "teams"}]),
                failure,
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot alter skills"):
        await init_data.init_skills_table()

    assert conn.execute_query.await_count == 2


@pytest.mark.asyncio
async def test_tool_shares_always_ensures_schema_and_indexes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_tool_shares_table()

    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert len(statements) == 2
    assert "CREATE TABLE IF NOT EXISTS tool_shares" in statements[0]
    assert "idx_tool_shares_shared_by" in statements[1]


@pytest.mark.asyncio
async def test_tool_shares_stops_after_table_creation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = RuntimeError("cannot create tool shares")
    conn = SimpleNamespace(execute_query=AsyncMock(side_effect=[(0, []), failure]))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot create tool shares"):
        await init_data.init_tool_shares_table()

    assert conn.execute_query.await_count == 2


@pytest.mark.asyncio
async def test_cascade_policy_migration_adds_missing_columns_and_resets_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    all_tables = [
        {"table_name": name}
        for name in (
            "users",
            "agents",
            "workflows",
            "tools",
            "tool_shares",
            "workflow_runs",
            "conversations",
            "teams",
        )
    ]
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (len(all_tables), all_tables),
                (0, []),  # SET lock_timeout
                *[(0, [])] * 6,  # one atomic DO block per FK pair
                *[(0, []), (0, [])] * 6,  # column probes and ALTERs
                (0, []),  # RESET lock_timeout
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.fix_cascade_delete_policies()

    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert len(statements) == 21
    assert statements[1] == "SET lock_timeout = '2s'"
    assert "ON DELETE SET NULL" in statements[2]
    assert "ADD COLUMN is_deleted" in statements[9]
    assert "ADD COLUMN total_conversations" in statements[19]
    assert statements[-1] == "RESET lock_timeout"


@pytest.mark.asyncio
async def test_cascade_policy_migration_skips_existing_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    all_tables = [
        {"table_name": name}
        for name in (
            "users",
            "agents",
            "workflows",
            "tools",
            "tool_shares",
            "workflow_runs",
            "conversations",
            "teams",
        )
    ]
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (len(all_tables), all_tables),
                (0, []),  # SET lock_timeout
                *[(0, [])] * 6,  # atomic DO blocks
                *[(1, ["existing"])] * 6,
                (0, []),  # RESET lock_timeout
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.fix_cascade_delete_policies()

    assert conn.execute_query.await_count == 15
    assert conn.execute_query.await_args.args[0] == "RESET lock_timeout"


@pytest.mark.asyncio
async def test_cascade_policy_migration_propagates_failure_and_resets_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_tables = [
        {"table_name": "users"},
        {"table_name": "agents"},
    ]
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (len(core_tables), core_tables),
                None,  # SET lock_timeout
                RuntimeError("cannot alter"),  # atomic DO block
                None,  # RESET lock_timeout
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot alter"):
        await init_data.fix_cascade_delete_policies()

    assert conn.execute_query.await_count == 4
    assert conn.execute_query.await_args.args[0] == "RESET lock_timeout"


@pytest.mark.asyncio
async def test_cascade_policy_migration_skips_fresh_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.fix_cascade_delete_policies()

    assert conn.execute_query.await_count == 1
    assert "information_schema.tables" in conn.execute_query.await_args.args[0]


@pytest.mark.asyncio
async def test_cascade_policy_migration_skips_absent_optional_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core_tables = [
        {"table_name": "users"},
        {"table_name": "agents"},
    ]
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (len(core_tables), core_tables),
                (0, []),  # SET lock_timeout
                (0, []),  # atomic agents DO block
                (0, []),  # agents total_tokens probe
                (0, []),  # agents total_tokens ALTER
                (0, []),  # RESET lock_timeout
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.fix_cascade_delete_policies()

    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert not any("ALTER TABLE workflows" in statement for statement in statements)
    assert not any("ALTER TABLE tools" in statement for statement in statements)
    assert any("ALTER TABLE agents" in statement for statement in statements)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("migration", "table", "column", "fragment", "uses_helper"),
    [
        (
            init_data.init_workflow_visibility_field,
            "workflows",
            "visibility",
            "ADD COLUMN visibility",
            False,
        ),
        (
            init_data.init_agent_streaming_config,
            "agents",
            "streaming_config",
            "ADD COLUMN streaming_config",
            True,
        ),
        (
            init_data.init_agent_context_compression_config,
            "agents",
            "context_compression_config",
            "ADD COLUMN context_compression_config",
            True,
        ),
        (
            init_data.init_message_manual_stop_field,
            "messages",
            "is_manually_stopped",
            "ADD COLUMN is_manually_stopped",
            False,
        ),
    ],
)
async def test_column_migrations_cover_absent_existing_and_create_paths(
    monkeypatch: pytest.MonkeyPatch,
    migration,
    table: str,
    column: str,
    fragment: str,
    uses_helper: bool,
) -> None:
    for tables, columns, expected_direct_calls in [
        ([], [], 1),
        ([table], [column], 2),
        ([table], [], 2 if uses_helper else 3),
    ]:
        conn = SimpleNamespace(
            execute_query=AsyncMock(
                side_effect=[(len(tables), tables), (len(columns), columns), (0, [])]
            )
        )
        helper = AsyncMock(return_value=(0, []))
        monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
        monkeypatch.setattr(init_data, "execute_startup_migration_query", helper)

        await migration()

        assert conn.execute_query.await_count == expected_direct_calls
        if tables and not columns:
            if uses_helper:
                assert fragment in helper.await_args.args[1]
            else:
                assert fragment in conn.execute_query.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "migration",
    [
        init_data.init_workflow_visibility_field,
        init_data.init_agent_streaming_config,
        init_data.init_agent_context_compression_config,
        init_data.init_message_manual_stop_field,
    ],
)
async def test_column_migrations_propagate_schema_failure(
    monkeypatch: pytest.MonkeyPatch,
    migration,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[(1, ["table"]), (0, []), RuntimeError("cannot add column")]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    monkeypatch.setattr(
        init_data,
        "execute_startup_migration_query",
        AsyncMock(side_effect=RuntimeError("cannot add column")),
    )

    with pytest.raises(RuntimeError, match="cannot add column"):
        await migration()


@pytest.mark.asyncio
async def test_message_first_token_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = AsyncMock(return_value=(0, []))
    monkeypatch.setattr(init_data, "execute_startup_migration_query", helper)

    for dialect, tables, columns, expected_calls in [
        ("sqlite", [], [], 0),
        ("postgres", [], [], 0),
        ("postgres", ["messages"], ["first_token_ms"], 0),
        ("postgres", ["messages"], [], 1),
    ]:
        conn = SimpleNamespace(
            capabilities=SimpleNamespace(dialect=dialect),
            execute_query=AsyncMock(
                side_effect=[(len(tables), tables), (len(columns), columns)]
            ),
        )
        monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
        helper.reset_mock()

        await init_data.init_message_first_token_field()

        assert helper.await_count == expected_calls


@pytest.mark.asyncio
async def test_message_round_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    await init_data.init_message_round_fields()
    conn.execute_query.assert_awaited_once()

    conn.execute_query.reset_mock()
    conn.execute_query.return_value = (1, ["messages"])
    await init_data.init_message_round_fields()
    assert conn.execute_query.await_count == 7
    assert (
        "ADD COLUMN IF NOT EXISTS round_id"
        in conn.execute_query.await_args_list[1].args[0]
    )
    assert (
        "ADD COLUMN IF NOT EXISTS round_status" in conn.execute_query.await_args.args[0]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dialect", "tables", "columns", "expected_calls"),
    [
        ("sqlite", [], [], 1),
        ("postgres", [], [], 1),
        ("sqlite", ["messages"], [{"name": "branch_parent_id"}], 6),
        ("sqlite", ["messages"], [(0, "other")], 7),
        ("postgres", ["messages"], [], 6),
    ],
)
async def test_message_branch_parent_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
    dialect: str,
    tables: list[str],
    columns: list[object],
    expected_calls: int,
) -> None:
    query_results = [(len(tables), tables)]
    if dialect == "sqlite" and tables:
        query_results.append((len(columns), columns))
    query_results.extend([(0, [])] * 5)
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect=dialect),
        execute_query=AsyncMock(side_effect=query_results),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_message_branch_parent_field()

    assert conn.execute_query.await_count == expected_calls
    if expected_calls > 1:
        statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
        assert any(
            "idx_messages_conversation_branch_parent" in sql for sql in statements
        )
        assert any("WITH active_canonical" in sql for sql in statements)
        assert any("WITH round_canonical" in sql for sql in statements)


@pytest.mark.asyncio
async def test_message_branch_parent_migration_propagates_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_query=AsyncMock(
            side_effect=[(1, ["messages"]), RuntimeError("cannot add branch parent")]
        ),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot add branch parent"):
        await init_data.init_message_branch_parent_field()


@pytest.mark.asyncio
async def test_agent_user_input_request_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = AsyncMock(return_value=(0, []))
    monkeypatch.setattr(init_data, "execute_startup_migration_query", helper)

    for tables, columns, expected_calls in [
        ([], [], 0),
        (["agents"], ["enable_user_input_request"], 0),
        (["agents"], [], 1),
    ]:
        conn = SimpleNamespace(
            execute_query=AsyncMock(
                side_effect=[(len(tables), tables), (len(columns), columns)]
            )
        )
        monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
        helper.reset_mock()

        await init_data.init_agent_user_input_request()

        assert helper.await_count == expected_calls

    conn = SimpleNamespace(
        execute_query=AsyncMock(side_effect=[(1, ["agents"]), (0, [])])
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    helper.side_effect = RuntimeError("cannot add user input flag")
    with pytest.raises(RuntimeError, match="cannot add user input flag"):
        await init_data.init_agent_user_input_request()


@pytest.mark.asyncio
async def test_storage_settings_migrate_only_legacy_category(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.site_setting import SiteSetting

    legacy = SimpleNamespace(category="audit", save=AsyncMock())
    current = SimpleNamespace(category="storage", save=AsyncMock())
    settings = {
        "audit_log_retention_days": legacy,
        "audit_log_archive_path": current,
    }

    def filter_setting(*, key: str) -> SimpleNamespace:
        return SimpleNamespace(first=AsyncMock(return_value=settings[key]))

    monkeypatch.setattr(SiteSetting, "filter", filter_setting)

    await init_data.migrate_storage_settings_category()

    assert legacy.category == "storage"
    legacy.save.assert_awaited_once_with()
    current.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_memory_tables_existing_schema_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for column_info, expected_calls in [
        ([], 11),
        ([{"data_type": "character varying"}], 11),
        ([{"data_type": "uuid"}], 12),
    ]:
        side_effects: list[object] = [
            (1, ["memory_entities"]),
            (len(column_info), column_info),
        ]
        if column_info and column_info[0]["data_type"] == "uuid":
            side_effects.append(None)  # ALTER COLUMN TYPE
        side_effects.append(None)  # ADD COLUMN embedding_dimension
        side_effects.append((1, [{"table_name": "users"}]))
        side_effects.extend([(0, [])] * 7)
        conn = SimpleNamespace(execute_query=AsyncMock(side_effect=side_effects))
        monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

        await init_data.init_memory_tables()

        statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
        assert conn.execute_query.await_count == expected_calls
        if expected_calls == 12:
            assert "ALTER COLUMN embedding_model_id TYPE VARCHAR" in statements[2]
        # The full group is ensured even when memory_entities already exists, so
        # a partially completed previous run retries relations and indexes.
        assert any(
            "CREATE TABLE IF NOT EXISTS memory_relations" in s for s in statements
        )
        assert any("idx_memory_entities_user_name" in s for s in statements)
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[(1, ["memory_entities"]), RuntimeError("cannot inspect")]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    with pytest.raises(RuntimeError, match="cannot inspect"):
        await init_data.init_memory_tables()


@pytest.mark.asyncio
async def test_memory_tables_create_entities_relations_and_indexes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, []),  # memory_entities absent
                (1, [{"table_name": "users"}]),  # core tables generated
                *[(0, [])] * 7,  # CREATE/INDEX statements
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_memory_tables()

    assert conn.execute_query.await_count == 9
    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert "CREATE TABLE IF NOT EXISTS memory_entities" in statements[2]
    assert "idx_memory_entities_user_name" in statements[4]
    assert "CREATE TABLE IF NOT EXISTS memory_relations" in statements[5]
    assert "idx_memory_relations_user_type" in statements[8]


@pytest.mark.asyncio
async def test_memory_tables_skip_creation_before_users_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(side_effect=[(0, []), (0, [])]))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    await init_data.init_memory_tables()

    assert conn.execute_query.await_count == 2
    assert not any(
        "CREATE TABLE" in awaited.args[0]
        for awaited in conn.execute_query.await_args_list
    )


@pytest.mark.asyncio
async def test_agent_memory_and_media_field_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = AsyncMock(return_value=(0, []))
    monkeypatch.setattr(init_data, "execute_startup_migration_query", helper)

    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    await init_data.init_agent_hide_tool_calls_field()
    helper.assert_not_awaited()

    conn.execute_query.return_value = (1, ["agents"])
    await init_data.init_agent_hide_tool_calls_field()
    assert "hide_tool_calls" in helper.await_args.args[1]

    helper.reset_mock()
    conn.execute_query.return_value = (1, ["enable_memory"])
    await init_data.init_agent_memory_fields()
    helper.assert_not_awaited()

    conn.execute_query.return_value = (0, [])
    await init_data.init_agent_memory_fields()
    assert helper.await_count == 2
    assert "enable_memory" in helper.await_args_list[0].args[1]
    assert "memory_config" in helper.await_args_list[1].args[1]

    helper.reset_mock()
    conn.execute_query.return_value = (0, [])
    await init_data.init_agent_media_generation_fields()
    helper.assert_not_awaited()

    conn.execute_query.return_value = (1, ["agents"])
    await init_data.init_agent_media_generation_fields()
    assert helper.await_count == 4
    statements = [awaited.args[1] for awaited in helper.await_args_list]
    assert "enable_image_generation" in statements[0]
    assert "image_generation_config" in statements[1]
    assert "enable_video_generation" in statements[2]
    assert "video_generation_config" in statements[3]

    helper.reset_mock()
    conn.execute_query.return_value = (0, [])
    await init_data.init_agent_hide_artifact_list_field()
    helper.assert_not_awaited()

    conn.execute_query.return_value = (1, ["agents"])
    await init_data.init_agent_hide_artifact_list_field()
    helper.assert_awaited_once()
    assert "hide_artifact_list" in helper.await_args.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("migration", "table", "column", "fragment"),
    [
        (
            init_data.init_user_approval_status_field,
            "users",
            "approval_status",
            "ADD COLUMN approval_status",
        ),
        (
            init_data.init_totp_fields,
            "users",
            "totp_secret",
            "ADD COLUMN totp_secret",
        ),
        (
            init_data.init_agent_kb_search_mode,
            "agent_knowledge_bases",
            "search_mode",
            "ADD COLUMN IF NOT EXISTS search_mode",
        ),
    ],
)
async def test_additional_column_migrations_cover_absent_existing_and_create(
    monkeypatch: pytest.MonkeyPatch,
    migration,
    table: str,
    column: str,
    fragment: str,
) -> None:
    for tables, columns in [([], []), ([table], [column]), ([table], [])]:
        conn = SimpleNamespace(
            execute_query=AsyncMock(
                side_effect=[
                    (len(tables), tables),
                    (len(columns), columns),
                    (0, []),
                    (0, []),
                ]
            )
        )
        monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

        await migration()

        if tables and not columns:
            assert any(
                fragment in awaited.args[0]
                for awaited in conn.execute_query.await_args_list
            )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "migration",
    [init_data.init_user_approval_status_field, init_data.init_totp_fields],
)
async def test_additional_column_migrations_propagate_failure(
    monkeypatch: pytest.MonkeyPatch,
    migration,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[(1, ["table"]), (0, []), RuntimeError("cannot add field")]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="cannot add field"):
        await migration()


@pytest.mark.asyncio
async def test_password_expiration_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    await init_data.init_password_expiration()
    conn.execute_query.assert_awaited_once()

    conn.execute_query.reset_mock()
    conn.execute_query.side_effect = [
        (1, ["users"]),
        (0, []),
        (0, []),
        (0, []),
        (0, []),
        (0, []),
        (0, []),
    ]
    await init_data.init_password_expiration()
    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert len(statements) == 7
    assert "ADD COLUMN password_changed_at" in statements[2]
    assert "SET password_changed_at = created_at" in statements[3]
    assert "CREATE TABLE IF NOT EXISTS password_history" in statements[5]
    assert "idx_password_history_user_id" in statements[6]

    conn.execute_query.reset_mock()
    conn.execute_query.side_effect = [
        (1, ["users"]),
        (1, ["password_changed_at"]),
        None,  # backfill UPDATE retried
        (1, ["password_history"]),
        None,  # index ensured
    ]
    await init_data.init_password_expiration()
    assert conn.execute_query.await_count == 5
    existing_statements = [
        awaited.args[0] for awaited in conn.execute_query.await_args_list
    ]
    assert "SET password_changed_at = created_at" in existing_statements[2]
    assert "idx_password_history_user_id" in existing_statements[4]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_index", [2, 4])
async def test_password_expiration_migration_propagates_failures(
    monkeypatch: pytest.MonkeyPatch,
    failure_index: int,
) -> None:
    results: list[object] = [
        (1, ["users"]),
        (0, []),
        (0, []),
        (0, []),
        (0, []),
    ]
    results[failure_index] = RuntimeError("password migration failed")
    conn = SimpleNamespace(execute_query=AsyncMock(side_effect=results))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="password migration failed"):
        await init_data.init_password_expiration()


@pytest.mark.asyncio
async def test_chunk_status_migration_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    await init_data.init_chunk_status()
    conn.execute_query.assert_awaited_once()

    conn.execute_query.reset_mock()
    conn.execute_query.side_effect = [
        (1, ["document_chunks"]),
        (0, []),
        (0, []),
        (0, []),
        (0, []),
        (0, []),
    ]
    await init_data.init_chunk_status()
    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert len(statements) == 6
    assert "ADD COLUMN IF NOT EXISTS status" in statements[2]
    assert "ALTER COLUMN status SET DEFAULT 'pending'" in statements[3]
    assert "ADD COLUMN IF NOT EXISTS error_message" in statements[5]

    conn.execute_query.reset_mock()
    conn.execute_query.side_effect = [
        (1, ["document_chunks"]),
        (1, ["status"]),
        None,  # unconditional SET DEFAULT retry
        (1, ["error_message"]),
    ]
    await init_data.init_chunk_status()
    assert conn.execute_query.await_count == 4


@pytest.mark.asyncio
async def test_embed_config_migration_handles_missing_existing_and_create(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = SimpleNamespace(
        execute_query=AsyncMock(
            side_effect=[
                (0, []),
                (1, ["workflows"]),
                (1, ["embed_config"]),
            ]
        )
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    await init_data.init_embed_config()
    assert conn.execute_query.await_count == 3

    conn.execute_query.reset_mock()
    conn.execute_query.side_effect = [
        (1, ["agents"]),
        (0, []),
        (0, []),
        (1, ["workflows"]),
        (0, []),
        (0, []),
    ]
    await init_data.init_embed_config()
    statements = [awaited.args[0] for awaited in conn.execute_query.await_args_list]
    assert any("ALTER TABLE agents" in statement for statement in statements)
    assert any("ALTER TABLE workflows" in statement for statement in statements)


@pytest.mark.asyncio
async def test_postgres_lexical_search_rejects_old_version(monkeypatch) -> None:
    conn = SimpleNamespace(
        execute_query_dict=AsyncMock(
            side_effect=[
                [{"libraries": "pg_search,pg_stat_statements"}],
                [{"extversion": "0.22.0"}],
            ]
        ),
        execute_query=AsyncMock(),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)

    with pytest.raises(RuntimeError, match="pg_search 0.24.3 is required"):
        await init_data.init_postgres_lexical_search()


@pytest.mark.asyncio
async def test_migrate_registration_settings_category_already_correct(
    monkeypatch,
) -> None:
    conn = SimpleNamespace(
        execute_query_dict=AsyncMock(return_value=[]),
        execute_query=AsyncMock(),
    )
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _name: conn)
    setting = SimpleNamespace(category="security", save=AsyncMock())
    query = SimpleNamespace(first=AsyncMock(return_value=setting))
    monkeypatch.setattr(
        init_data.SiteSetting, "filter", lambda **kwargs: query
    ) if hasattr(init_data, "SiteSetting") else None

    from app.models.site_setting import SiteSetting

    query = SimpleNamespace(first=AsyncMock(return_value=setting))
    monkeypatch.setattr(SiteSetting, "filter", lambda **kwargs: query)

    await init_data.migrate_registration_settings_category()

    setting.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_migrate_auto_notification_types_merges_persisted_config(monkeypatch):
    from app.core import init_data

    persisted = {
        "channels": ["email"],
        "enabled_types": ["team.member_added", "workflow.run_failed"],
    }
    set_value = AsyncMock()
    monkeypatch.setattr(
        "app.models.site_setting.SiteSetting.get_value",
        AsyncMock(return_value=persisted),
    )
    monkeypatch.setattr("app.models.site_setting.SiteSetting.set_value", set_value)

    await init_data.migrate_auto_notification_types()

    set_value.assert_awaited_once()
    merged = set_value.await_args.kwargs["value"]
    assert "workflow.pause_pending" in merged["enabled_types"]
    assert "team.member_added" in merged["enabled_types"]


@pytest.mark.asyncio
async def test_migrate_auto_notification_types_skips_when_already_enabled(monkeypatch):
    from app.core import init_data

    persisted = {
        "channels": [],
        # Already holds every new type, so there is nothing to merge.
        "enabled_types": list(init_data.NEW_AUTO_NOTIFICATION_TYPES),
    }
    set_value = AsyncMock()
    monkeypatch.setattr(
        "app.models.site_setting.SiteSetting.get_value",
        AsyncMock(return_value=persisted),
    )
    monkeypatch.setattr("app.models.site_setting.SiteSetting.set_value", set_value)

    await init_data.migrate_auto_notification_types()

    set_value.assert_not_awaited()


@pytest.mark.asyncio
async def test_migrate_auto_notification_types_skips_absent_config(monkeypatch):
    from app.core import init_data

    set_value = AsyncMock()
    monkeypatch.setattr(
        "app.models.site_setting.SiteSetting.get_value",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr("app.models.site_setting.SiteSetting.set_value", set_value)

    await init_data.migrate_auto_notification_types()

    set_value.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_ddl_uses_script_for_non_sqlite_connection() -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="postgres"),
        execute_script=AsyncMock(),
        execute_query=AsyncMock(),
    )

    await init_data._execute_ddl(conn, "CREATE TABLE example")

    conn.execute_script.assert_awaited_once_with("CREATE TABLE example")
    conn.execute_query.assert_not_awaited()


@pytest.mark.asyncio
async def test_execute_ddl_falls_back_to_query_for_sqlite_connection() -> None:
    conn = SimpleNamespace(
        capabilities=SimpleNamespace(dialect="sqlite"),
        execute_script=AsyncMock(),
        execute_query=AsyncMock(),
    )

    await init_data._execute_ddl(conn, "CREATE TABLE example")

    conn.execute_script.assert_not_awaited()
    conn.execute_query.assert_awaited_once_with("CREATE TABLE example")


@pytest.mark.asyncio
async def test_init_conversation_memory_watermark_column(monkeypatch):
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(1, ["conversations"])))
    execute_mock = AsyncMock()
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _: conn)
    monkeypatch.setattr(init_data, "execute_startup_migration_query", execute_mock)

    await init_data.init_conversation_memory_watermark_column()

    execute_mock.assert_awaited_once()
    assert "memory_extracted_watermark_id" in execute_mock.await_args.args[1]


@pytest.mark.asyncio
async def test_tool_database_config_skips_missing_table(monkeypatch):
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _: conn)

    await init_data.init_tool_database_config()

    # Only the table-existence check should have been called
    assert conn.execute_query.await_count == 1


@pytest.mark.asyncio
async def test_tool_type_field_skips_missing_table(monkeypatch):
    conn = SimpleNamespace(execute_query=AsyncMock(return_value=(0, [])))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _: conn)

    await init_data.init_tool_type_field()

    assert conn.execute_query.await_count == 1


@pytest.mark.asyncio
async def test_tool_type_field_widens_narrow_type(monkeypatch):
    responses = [
        (1, ["tools"]),  # table exists
        (
            1,
            [{"character_maximum_length": 6}],
        ),  # column info query shows narrow VARCHAR(6)
        None,  # SET lock_timeout
        (0, []),  # ALTER COLUMN TYPE
        None,  # RESET lock_timeout
    ]
    conn = SimpleNamespace(execute_query=AsyncMock(side_effect=responses))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _: conn)

    await init_data.init_tool_type_field()

    sqls = [c.args[0] for c in conn.execute_query.await_args_list]
    assert any("ALTER COLUMN type TYPE VARCHAR(20)" in s for s in sqls)


@pytest.mark.asyncio
async def test_tool_type_field_skips_widen_when_already_wide(monkeypatch):
    responses = [
        (1, ["tools"]),  # table exists
        (1, [{"character_maximum_length": 20}]),  # column already wide
    ]
    conn = SimpleNamespace(execute_query=AsyncMock(side_effect=responses))
    monkeypatch.setattr(init_data.Tortoise, "get_connection", lambda _: conn)

    await init_data.init_tool_type_field()

    sqls = [c.args[0] for c in conn.execute_query.await_args_list]
    assert not any("ALTER COLUMN type" in s for s in sqls)
