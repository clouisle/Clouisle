from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.api.v1.endpoints import tools
from app.models.tool import CustomToolType as DBCustomToolType
from app.models.tool import ToolType as DBToolType
from app.models.tool import ToolVisibility as DBToolVisibility
from app.schemas.response import BusinessError
from app.schemas.tool import ToolCreateInput, ToolExecuteRequest, ToolUpdateInput


class Query:
    def __init__(self, *, first=None, items=(), exists=False, count=0):
        self.first_value = first
        self.items = list(items)
        self.exists_value = exists
        self.count_value = count
        self.filters = []

    def filter(self, **kwargs):
        self.filters.append(kwargs)
        return self

    def prefetch_related(self, *_args):
        return self

    def order_by(self, *_args):
        return self

    def all(self):
        return self

    async def first(self):
        return self.first_value

    async def exists(self):
        return self.exists_value

    async def count(self):
        return self.count_value

    def __await__(self):
        async def resolve():
            return self.items

        return resolve().__await__()


def user(**overrides):
    values = {
        "id": uuid4(),
        "username": "member",
        "locale": "en",
        "is_superuser": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def db_tool(**overrides):
    now = datetime.now(UTC)
    values = {
        "id": uuid4(),
        "team_id": uuid4(),
        "team": SimpleNamespace(name="Owners"),
        "name": "weather",
        "display_name": "Weather",
        "description": "Forecasts",
        "icon": None,
        "category": "other",
        "type": DBToolType.CUSTOM,
        "visibility": DBToolVisibility.TEAM,
        "custom_type": DBCustomToolType.HTTP,
        "parameters": [],
        "http_config": {"url": "https://example.test", "method": "GET"},
        "code_config": {},
        "mcp_config": {},
        "credentials": {},
        "is_enabled": True,
        "identity_policy": "none",
        "connection_fields": [],
        "approval_policy": {},
        "definition_version": 1,
        "created_by_id": uuid4(),
        "created_by": SimpleNamespace(username="creator"),
        "created_at": now,
        "updated_at": now,
        "save": AsyncMock(),
        "delete": AsyncMock(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def data(response):
    return response["data"]


@pytest.mark.asyncio
async def test_accessible_teams_and_write_access_enforce_membership(monkeypatch):
    current = user()
    alpha = SimpleNamespace(id=uuid4(), name="Alpha")
    zulu = SimpleNamespace(id=uuid4(), name="Zulu")
    memberships = [SimpleNamespace(team=zulu), SimpleNamespace(team=alpha)]
    monkeypatch.setattr(
        tools.TeamMember, "filter", lambda **_kwargs: Query(items=memberships)
    )

    assert await tools._get_accessible_teams(current) == [alpha, zulu]

    access = AsyncMock()
    monkeypatch.setattr(tools, "check_team_access", access)
    owned = db_tool(created_by_id=current.id)
    await tools.check_tool_write_access(owned, current)
    access.assert_awaited_once_with(owned.team_id, current)

    access.reset_mock()
    await tools.check_tool_write_access(db_tool(), current)
    assert access.await_args_list[-1].kwargs == {"require_admin": True}

    access.reset_mock()
    await tools.check_tool_write_access(db_tool(), user(is_superuser=True))
    access.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_tools_builds_owned_and_shared_results_and_filters(monkeypatch):
    current = user()
    team = SimpleNamespace(id=uuid4(), name="Owners")
    owned = db_tool(team_id=team.id, display_name="Zulu")
    shared = db_tool(display_name="Alpha", category="search")
    share = SimpleNamespace(tool=shared, permission="read_only")
    queries = iter([Query(items=[owned]), Query(items=[])])
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: next(queries))
    monkeypatch.setattr(
        tools.ToolShare,
        "filter",
        lambda **kwargs: (
            Query(items=[share]) if "shared_with_team_id" in kwargs else Query(count=2)
        ),
    )
    monkeypatch.setattr(tools, "get_builtin_tools", lambda _locale: [])
    monkeypatch.setattr(tools, "_get_accessible_teams", AsyncMock(return_value=[team]))

    result = data(
        await tools.list_tools(
            page=1,
            page_size=10,
            search="alpha",
            type=["custom"],
            category=["search"],
            status=["enabled"],
            team_id=None,
            creator=["creator"],
            current_user=current,
        )
    )

    assert result.total == 1
    assert result.items[0].is_owned is False
    assert result.items[0].owner_team_name == "Owners"
    assert result.items[0].shared_with_count == 2


@pytest.mark.asyncio
async def test_list_tools_rejects_inaccessible_team_before_build(monkeypatch):
    current = user()
    team = SimpleNamespace(id=uuid4(), name="Mine")
    build = AsyncMock()
    monkeypatch.setattr(tools, "_get_accessible_teams", AsyncMock(return_value=[team]))
    monkeypatch.setattr(tools, "_build_accessible_tools", build)

    with pytest.raises(BusinessError) as exc_info:
        await tools.list_tools(
            page=1,
            page_size=10,
            search=None,
            type=None,
            category=None,
            status=None,
            team_id=[uuid4()],
            creator=None,
            current_user=current,
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.msg_key == "not_team_member"
    build.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_tool_detail_handles_not_found_and_checks_access(monkeypatch):
    current = user()
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query())
    with pytest.raises(BusinessError) as exc_info:
        await tools.get_tool_by_id(uuid4(), current)
    assert exc_info.value.msg_key == "tool_not_found"

    existing = db_tool(created_by=None, visibility=DBToolVisibility.TEAM)
    access = AsyncMock()
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query(first=existing))
    monkeypatch.setattr(tools, "check_tool_access", access)
    result = data(await tools.get_tool_by_id(existing.id, current))
    assert result.name == existing.name
    assert result.created_by_name is None
    access.assert_awaited_once_with(existing, current)


@pytest.mark.asyncio
async def test_create_tool_validates_duplicate_and_persists_with_audit(monkeypatch):
    current = user()
    team_id = uuid4()
    request = MagicMock()
    tool_in = ToolCreateInput(
        name="runner",
        display_name="Runner",
        custom_type="code",
        code_config={"language": "python", "code": "return 1"},
    )
    permission = AsyncMock()
    monkeypatch.setattr(tools, "check_team_permission", permission)
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query())
    created = db_tool(
        team_id=team_id,
        name="runner",
        display_name="Runner",
        custom_type=DBCustomToolType.CODE,
        http_config={},
        code_config={"language": "python", "code": "return 1"},
        created_by_id=current.id,
        created_by=current,
    )
    create = AsyncMock(return_value=created)
    audit = AsyncMock()
    monkeypatch.setattr(tools.Tool, "create", create)
    monkeypatch.setattr(tools.AuditLogService, "log", audit)

    result = data(await tools.create_tool(team_id, tool_in, request, current))

    assert result.name == "runner"
    assert create.await_args.kwargs["created_by"] is current
    permission.assert_awaited_once_with(team_id, current, "tool:create")
    audit.assert_awaited_once()

    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query(first=created))
    with pytest.raises(BusinessError) as exc_info:
        await tools.create_tool(team_id, tool_in, request, current)
    assert exc_info.value.msg_key == "tool_name_exists"
    assert create.await_count == 1


@pytest.mark.asyncio
async def test_update_tool_persists_fields_and_stops_on_duplicate(monkeypatch):
    current = user()
    existing = db_tool(created_by_id=current.id)
    request = MagicMock()
    queries = iter([Query(first=existing), Query()])
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: next(queries))
    monkeypatch.setattr(tools, "check_tool_write_access", AsyncMock())
    monkeypatch.setattr(tools, "check_team_permission", AsyncMock())
    monkeypatch.setattr(tools.AuditLogService, "log", AsyncMock())
    update = ToolUpdateInput(
        name="renamed",
        display_name="Renamed",
        description="Changed",
        category="api",
        custom_type="code",
        parameters=[{"name": "value", "type": "string"}],
        code_config={"language": "python", "code": "return 2"},
        credentials={},
        is_enabled=False,
    )

    result = data(await tools.update_tool(existing.id, update, request, current))

    assert result.name == "renamed"
    assert existing.custom_type == DBCustomToolType.CODE
    assert existing.is_enabled is False
    assert existing.credentials == {}
    existing.save.assert_awaited_once()

    duplicate = db_tool()
    monkeypatch.setattr(
        tools.Tool,
        "filter",
        lambda **kwargs: Query(first=existing if "id" in kwargs else duplicate),
    )
    with pytest.raises(BusinessError) as exc_info:
        await tools.update_tool(
            existing.id, ToolUpdateInput(name="taken"), request, current
        )
    assert exc_info.value.msg_key == "tool_name_exists"
    assert existing.save.await_count == 1


@pytest.mark.asyncio
async def test_delete_and_toggle_cover_not_found_access_and_persistence(monkeypatch):
    current = user()
    request = MagicMock()
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query())
    with pytest.raises(BusinessError) as exc_info:
        await tools.delete_tool(uuid4(), request, current)
    assert exc_info.value.msg_key == "tool_not_found"

    existing = db_tool(is_enabled=True)
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query(first=existing))
    audit = AsyncMock()
    permission = AsyncMock()
    monkeypatch.setattr(tools, "check_team_permission", permission)
    monkeypatch.setattr(tools, "check_tool_write_access", AsyncMock())
    monkeypatch.setattr(tools.AuditLogService, "log", audit)

    await tools.delete_tool(existing.id, request, current)
    existing.delete.assert_awaited_once()
    permission.assert_awaited_once_with(
        existing.team_id, current, "tool:delete", require_team_admin=True
    )

    result = data(await tools.toggle_tool(existing.id, request, current))
    assert result.is_enabled is False
    existing.save.assert_awaited_once()
    assert audit.await_count == 2


@pytest.mark.asyncio
async def test_builtin_execution_routes_through_unified_boundary(monkeypatch):
    current = user()
    team_id = uuid4()
    execute = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(tools.tool_registry, "get_tool", lambda _name: object())
    monkeypatch.setattr(tools, "check_team_access", AsyncMock())
    monkeypatch.setattr(
        tools, "ToolExecutor", lambda: SimpleNamespace(execute_builtin_tool=execute)
    )

    result = data(
        await tools.test_tool(
            ToolExecuteRequest(name="search", arguments={"q": "x"}), team_id, current
        )
    )
    assert result.success is True
    assert result.result == {"ok": True}
    call_kwargs = execute.await_args.kwargs
    assert call_kwargs["tool_name"] == "search"
    assert call_kwargs["arguments"] == {"q": "x"}
    assert call_kwargs["team_id"] == team_id
    assert call_kwargs["context"].entrypoint is tools.ExecutionEntrypoint.TOOL_TEST
    assert call_kwargs["context"].team_id == team_id
    assert call_kwargs["context"].interactive is True

    with pytest.raises(BusinessError) as exc_info:
        await tools.test_tool(ToolExecuteRequest(name="search"), None, current)
    assert exc_info.value.msg_key == "team_id_required"

    execute.return_value = {"success": False, "error": "safe error"}
    failed = data(
        await tools.test_tool(ToolExecuteRequest(name="search"), team_id, current)
    )
    assert failed.success is False
    assert failed.error == "safe error"


@pytest.mark.asyncio
async def test_custom_execution_checks_team_and_routes_http(monkeypatch):
    current = user()
    team_id = uuid4()
    monkeypatch.setattr(tools.tool_registry, "get_tool", lambda _name: None)
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query())

    with pytest.raises(BusinessError) as exc_info:
        await tools.test_tool(ToolExecuteRequest(name="missing"), team_id, current)
    assert exc_info.value.msg_key == "tool_not_found"

    existing = db_tool(team_id=team_id, visibility=DBToolVisibility.TEAM)
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query(first=existing))
    execute = AsyncMock(return_value={"success": False, "error": "upstream"})
    monkeypatch.setattr(tools, "ToolExecutor", lambda: SimpleNamespace(execute=execute))
    result = data(
        await tools.test_tool(
            ToolExecuteRequest(name=existing.name, arguments={"city": "Paris"}),
            team_id,
            current,
        )
    )
    assert result.success is False
    assert result.error == "upstream"
    tool_arg, args_arg = execute.await_args.args
    assert tool_arg is existing
    assert args_arg == {"city": "Paris"}
    assert execute.await_args.kwargs["operation"] == existing.name
    assert (
        execute.await_args.kwargs["context"].entrypoint
        is tools.ExecutionEntrypoint.TOOL_TEST
    )


@pytest.mark.asyncio
async def test_get_tool_detail_and_name_resolve_builtin_metadata(monkeypatch):
    current = user(locale="zh")
    team_id = uuid4()
    edit_builtin = db_tool(
        team_id=team_id,
        name="edit",
        display_name="edit",
        description="Edit file",
        category="other",
        icon=None,
        type=tools.DBToolType.BUILTIN,
        custom_type=None,
        credentials={},
        visibility=DBToolVisibility.TEAM,
    )
    pg_builtin = db_tool(
        team_id=team_id,
        name="postgresql_query",
        display_name="postgresql_query",
        description="Query PostgreSQL",
        category="other",
        icon=None,
        type=tools.DBToolType.BUILTIN,
        custom_type=None,
        credentials={},
        visibility=DBToolVisibility.TEAM,
    )
    monkeypatch.setattr(tools, "check_tool_access", AsyncMock())
    monkeypatch.setattr(tools.tool_registry, "get_tool", lambda _name: None)
    monkeypatch.setattr(
        tools.tool_registry, "get_sandbox_tool_infos", lambda _names: []
    )

    monkeypatch.setattr(
        tools.Tool, "filter", lambda **_kwargs: Query(first=edit_builtin)
    )
    detail = data(await tools.get_tool_by_id(edit_builtin.id, current))
    assert detail.display_name == "编辑文件"
    assert detail.category == "sandbox"
    assert detail.requires_config is False

    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query(first=pg_builtin))
    by_name = data(await tools.get_tool_by_name("postgresql_query", team_id, current))
    assert by_name.display_name == "PostgreSQL 查询"
    assert by_name.category == "data"
    assert by_name.icon == "postgresql"
    assert by_name.requires_config is True

    pg_builtin.icon = "custom-pg"
    monkeypatch.setattr(tools.Tool, "filter", lambda **_kwargs: Query(first=pg_builtin))
    by_name_custom_icon = data(
        await tools.get_tool_by_name("postgresql_query", team_id, current)
    )
    assert by_name_custom_icon.icon == "custom-pg"
