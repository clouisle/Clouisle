"""Targeted branch behavior for MCP transport, tool approvals and discovery.

Every test drives real module code. Where the branch under test is a defensive
guard against a concurrent writer or a missing optional SDK hook, the test
supplies a narrow fake for that one collaborator; no production branch is
mocked away.
"""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tortoise import Tortoise
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Subquery

from app.llm.tools import mcp_client as mcp
from app.models.agent_run import AgentRun
from app.models.tool import CustomToolType, Tool, ToolType
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.tool_approval import (
    ApprovalDecision,
    ApprovalGate,
    ApprovalGateKind,
    ApprovalVote,
    ExecutionEntrypoint,
    ExecutionRunKind,
    PolicyLayer,
    PolicySource,
    ToolApprovalPolicy,
    ToolExecutionStatus,
)
from app.services import tool_approvals as service
from app.services import tool_discovery as discovery

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _database():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        yield
    finally:
        await Tortoise.close_connections()


async def _user(label: str) -> User:
    return await User.create(
        id=uuid4(),
        username=f"{label}_{uuid4().hex[:8]}",
        email=f"{label}_{uuid4().hex[:8]}@tool-branch.test",
        hashed_password="x",
    )


async def _team(name: str, owner: User) -> Team:
    team = await Team.create(id=uuid4(), name=f"{name}_{uuid4().hex[:8]}")
    await TeamMember.create(id=uuid4(), team_id=team.id, user_id=owner.id, role="owner")
    return team


async def _tool(team: Team, policy: dict) -> Tool:
    return await Tool.create(
        id=uuid4(),
        team_id=team.id,
        name=f"tool_{uuid4().hex[:8]}",
        display_name="Branch tool",
        description="branch test",
        type=ToolType.CUSTOM,
        custom_type=CustomToolType.HTTP,
        approval_policy=policy,
    )


def _caller_policy() -> dict:
    return {"default_decision": "require_approval", "gates": [{"kind": "caller"}]}


def _allow_policy() -> dict:
    return {"default_decision": "allow"}


async def _execution(actor: User, team: Team, tool: Tool, **kwargs):
    params = {
        "tool": tool,
        "operation": "ticket.close",
        "parameters": {"ticket": "T-1"},
        "actor": actor,
        "team_id": team.id,
        "entrypoint": ExecutionEntrypoint.CHAT,
    }
    params.update(kwargs)
    return await service.create_execution(**params)


class _FirstChain:
    """Minimal queryset whose terminal ``first`` is scripted."""

    def __init__(self, value):
        self.value = value

    def using_db(self, conn):
        return self

    def select_for_update(self):
        return self

    def prefetch_related(self, *names):
        return self

    async def first(self):
        return self.value


class _AwaitableChain:
    """Fluent receiver used for listing queries that are awaited directly."""

    def __init__(self, items):
        self.items = items

    def filter(self, *args, **kwargs):
        return self

    def prefetch_related(self, *names):
        return self

    def order_by(self, *fields):
        return self

    def limit(self, value):
        return self

    def __await__(self):
        async def _result():
            return self.items

        return _result().__await__()


# ---------------------------------------------------------------------------
# MCP value objects: optional wire fields and byte budgets
# ---------------------------------------------------------------------------


def test_mcp_content_and_resource_wire_shapes_preserve_optional_fields():
    block = mcp.McpContentBlock(type="resource", resource={"blob": "abcd"})
    assert block.byte_size() == 3

    link = mcp.McpContentBlock(
        type="resource_link",
        uri="file:///x",
        title="Title",
        mime_type="text/plain",
        size=4,
        meta={"trace": "1"},
    )
    link_payload = link.to_dict()
    assert link_payload["title"] == "Title"
    assert link_payload["_meta"] == {"trace": "1"}

    tool = mcp.McpToolInfo(
        name="search",
        description=None,
        parameters={},
        title="Search",
        output_schema={"type": "object"},
        annotations={"readOnly": True},
        meta={"audit": 1},
    )
    tool_payload = tool.to_dict()
    assert tool_payload["title"] == "Search"
    assert tool_payload["outputSchema"] == {"type": "object"}
    assert tool_payload["annotations"] == {"readOnly": True}
    assert tool_payload["_meta"] == {"audit": 1}

    info = mcp.McpResourceInfo(
        uri="file:///r",
        name=None,
        title="Resource",
        description="desc",
        mime_type="text/plain",
        size=2,
        annotations={"audience": ["user"]},
        meta={"trace": 2},
    )
    info_payload = info.to_dict()
    assert "name" not in info_payload
    assert info_payload["title"] == "Resource"
    assert info_payload["annotations"] == {"audience": ["user"]}
    assert info_payload["_meta"] == {"trace": 2}

    template = mcp.McpResourceTemplateInfo(
        uri_template="file:///{path}",
        name=None,
        title="Template",
        description="desc",
        mime_type="text/plain",
        annotations={"audience": ["assistant"]},
        meta={"trace": 3},
    )
    template_payload = template.to_dict()
    assert "name" not in template_payload
    assert template_payload["annotations"] == {"audience": ["assistant"]}
    assert template_payload["_meta"] == {"trace": 3}

    bare = mcp.McpResourceInfo(uri="file:///bare").to_dict()
    assert bare == {"uri": "file:///bare"}


def test_mcp_resource_contents_use_blob_and_text_budgets():
    blob = mcp.McpResourceContents(
        uri="file:///blob",
        blob="abcd",
        mime_type="application/octet-stream",
        meta={"trace": "blob"},
    )
    assert blob.byte_size() == 3
    blob_payload = blob.to_dict()
    assert blob_payload["mimeType"] == "application/octet-stream"
    assert blob_payload["blob"] == "abcd"
    assert blob_payload["_meta"] == {"trace": "blob"}

    text = mcp.McpResourceContents(uri="file:///text", text="héllo")
    assert text.byte_size() == len("héllo".encode("utf-8"))
    text_payload = text.to_dict()
    assert text_payload["text"] == "héllo"
    assert "_meta" not in text_payload

    empty = mcp.McpResourceContents(uri="file:///empty")
    assert empty.byte_size() == 0


def test_mcp_prompt_completion_and_enumeration_payloads():
    argument = mcp.McpPromptArgument(name="topic", description="Topic", required=True)
    assert argument.to_dict() == {
        "name": "topic",
        "description": "Topic",
        "required": True,
    }

    prompt = mcp.McpPromptInfo(
        name="summarize",
        title="Summarize",
        description="Summarize a topic",
        arguments=[argument],
        meta={"trace": 4},
    )
    prompt_payload = prompt.to_dict()
    assert prompt_payload["title"] == "Summarize"
    assert prompt_payload["description"] == "Summarize a topic"
    assert prompt_payload["arguments"] == [argument.to_dict()]
    assert prompt_payload["_meta"] == {"trace": 4}

    result = mcp.McpPromptResult(
        messages=[],
        description="A prompt",
        meta={"trace": 5},
    )
    result_payload = result.to_dict()
    assert result_payload["description"] == "A prompt"
    assert result_payload["_meta"] == {"trace": 5}

    completion = mcp.McpCompletion(values=["one"], total=3)
    assert completion.to_dict() == {"values": ["one"], "total": 3}

    bare_argument = mcp.McpPromptArgument(name="bare")
    assert bare_argument.to_dict() == {"name": "bare"}

    untitled = mcp.McpPromptInfo(name="untitled", description="A description")
    assert "title" not in untitled.to_dict()

    undescribed = mcp.McpPromptInfo(name="undescribed", title="Titled")
    assert "description" not in undescribed.to_dict()
    assert undescribed.to_dict()["name"] == "undescribed"

    bare_result = mcp.McpPromptResult(messages=[]).to_dict()
    assert bare_result == {"messages": []}

    raw_item = object()
    enumerated = mcp.McpEnumeration(items=[raw_item])
    payload = enumerated.to_dict()
    assert payload["items"] == [raw_item]
    assert payload["total_items"] == 1
    assert enumerated.total_items == 1


# ---------------------------------------------------------------------------
# MCP callback, transport and module-level helpers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_callback_guard_ignores_notifications_without_a_handler():
    guard = mcp._CallbackGuard(mcp.McpCallbacks())
    await guard.notification({"method": "notifications/tools/list_changed"})
    assert guard._callbacks.notification is None


@asynccontextmanager
async def _fake_streams(label: str):
    yield (f"{label}-read", f"{label}-write")


@pytest.mark.asyncio
async def test_client_transport_dispatches_stdio_sse_and_http(monkeypatch):
    for kind, attribute in (
        ("stdio", "_connect_stdio"),
        ("sse", "_connect_sse"),
        ("http", "_connect_http"),
    ):
        client = mcp.McpClient({"transport": kind})
        monkeypatch.setattr(client, attribute, lambda label=kind: _fake_streams(label))
        async with client._transport() as streams:
            assert streams == (f"{kind}-read", f"{kind}-write")


@pytest.mark.asyncio
async def test_sse_transport_omits_session_observer_when_unset(monkeypatch):
    received: dict[str, object] = {}

    @asynccontextmanager
    async def fake_sse(url: str, **kwargs):
        received["url"] = url
        received["kwargs"] = kwargs
        yield ("read", "write")

    monkeypatch.setattr(mcp, "sse_client", fake_sse)
    client = mcp.McpClient({"transport": "sse", "url": "https://mcp.example/sse"})

    async with client._connect_sse() as streams:
        assert streams == ("read", "write")

    assert received["url"] == "https://mcp.example/sse"
    assert "on_session_created" not in received["kwargs"]

    client._remember_session_id("session-1")
    assert client.last_session_id == "session-1"


@pytest.mark.asyncio
async def test_http_transport_forwards_auth_to_the_sdk_client(monkeypatch):
    captured: dict[str, object] = {}
    auth = object()

    class _FakeHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    def fake_create(**kwargs):
        captured["client_kwargs"] = kwargs
        return _FakeHttpClient()

    @asynccontextmanager
    async def fake_stream(url: str, http_client=None):
        captured["url"] = url
        captured["http_client"] = http_client
        yield ("read", "write")

    monkeypatch.setattr(mcp, "create_mcp_http_client", fake_create)
    monkeypatch.setattr(mcp, "streamablehttp_client", fake_stream)
    client = mcp.McpClient(
        {"transport": "http", "url": "https://mcp.example/http"},
        auth=auth,
    )

    async with client._connect_http() as streams:
        assert streams == ("read", "write")

    assert captured["client_kwargs"] == {"headers": {}, "auth": auth} or (
        captured["client_kwargs"].get("auth") is auth
    )
    assert captured["http_client"] is not None


@pytest.mark.asyncio
async def test_http_transport_without_auth_uses_configured_headers(monkeypatch):
    captured: dict[str, object] = {}

    class _FakeHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    def fake_create(**kwargs):
        captured["client_kwargs"] = kwargs
        return _FakeHttpClient()

    @asynccontextmanager
    async def fake_stream(url: str, http_client=None):
        yield ("read", "write")

    monkeypatch.setattr(mcp, "create_mcp_http_client", fake_create)
    monkeypatch.setattr(mcp, "streamablehttp_client", fake_stream)
    client = mcp.McpClient(
        {
            "transport": "http",
            "url": "https://mcp.example/http",
            "headers": {"X-Token": "configured"},
        },
    )

    async with client._connect_http() as streams:
        assert streams == ("read", "write")

    assert captured["client_kwargs"] == {"headers": {"X-Token": "configured"}}


def _capabilities(**overrides):
    values = {
        "protocol_version": "2025-11-25",
        "server_name": "branch-server",
        "server_version": "1.0",
        "tools": True,
        "resources": True,
        "prompts": True,
        "completions": True,
    }
    values.update(overrides)
    return mcp.McpServerCapabilities(**values)


def _install_open(monkeypatch, client, session):
    @asynccontextmanager
    async def fake_open(deadline):
        yield session, _capabilities(), None

    monkeypatch.setattr(client, "_open", fake_open)


@pytest.mark.asyncio
async def test_content_requests_omit_allow_input_required_when_sdk_lacks_it(
    monkeypatch,
):
    captured: dict[str, dict] = {}

    class _Session:
        async def read_resource(self, uri, **kwargs):
            captured["read"] = kwargs
            return SimpleNamespace(
                contents=[SimpleNamespace(uri=uri, text="ok", blob=None)]
            )

        async def get_prompt(self, name, arguments, **kwargs):
            captured["prompt"] = kwargs
            return SimpleNamespace(messages=[], description=None)

        async def call_tool(self, name, arguments, **kwargs):
            captured["tool"] = kwargs
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="ok")],
                isError=False,
                structuredContent=None,
            )

    monkeypatch.setattr(mcp, "_READ_RESOURCE_ALLOWS_INPUT_REQUIRED", False)
    monkeypatch.setattr(mcp, "_GET_PROMPT_ALLOWS_INPUT_REQUIRED", False)
    monkeypatch.setattr(mcp, "_CALL_TOOL_ALLOWS_INPUT_REQUIRED", False)

    client = mcp.McpClient({"transport": "stdio"})
    _install_open(monkeypatch, client, _Session())

    assert await client.read_resource("file:///ok")
    prompt = await client.get_prompt("summarize")
    assert prompt.messages == []
    result = await client.execute_tool("search", {})
    assert result.success is True

    assert captured["read"] == {}
    assert captured["prompt"] == {}
    assert captured["tool"] == {}


class _FakeMcpClient:
    async def execute_tool(self, name, arguments, timeout, **_kwargs):
        return f"executed:{name}"

    async def list_tools(self):
        return ["listed"]

    async def enumerate_tools(self, *, timeout=None, limits=None, start_cursor=None):
        return mcp.McpEnumeration(items=[f"page:{timeout}:{start_cursor}"])

    async def get_capabilities(self, *, timeout=None):
        return f"caps:{timeout}"

    async def enumerate_resources(
        self, *, timeout=None, limits=None, start_cursor=None
    ):
        return mcp.McpEnumeration(items=["resource"])

    async def enumerate_resource_templates(
        self, *, timeout=None, limits=None, start_cursor=None
    ):
        return mcp.McpEnumeration(items=["template"])

    async def enumerate_prompts(self, *, timeout=None, limits=None, start_cursor=None):
        return mcp.McpEnumeration(items=["prompt"])

    async def read_resource(self, uri, *, timeout=None, limits=None, **_kwargs):
        return [mcp.McpResourceContents(uri=uri, text="read")]

    async def get_prompt(
        self, name, arguments=None, *, timeout=None, limits=None, **_kwargs
    ):
        return mcp.McpPromptResult(messages=[], description=name)

    async def complete(
        self,
        reference,
        argument_name,
        argument_value,
        *,
        context_arguments=None,
        timeout=None,
    ):
        return mcp.McpCompletion(values=[argument_value], total=1)


@pytest.mark.asyncio
async def test_module_level_helpers_delegate_to_the_constructed_client(monkeypatch):
    fake = _FakeMcpClient()
    monkeypatch.setattr(mcp, "_client", lambda *args, **kwargs: fake)

    assert await mcp.execute_mcp_tool({}, "search", {}) == "executed:search"
    assert await mcp.list_mcp_tools({}) == ["listed"]
    assert await mcp.list_mcp_tools({}, timeout=1.0) == ["page:1.0:None"]
    assert await mcp.probe_mcp_capabilities({}, timeout=2.0) == "caps:2.0"
    assert (await mcp.enumerate_mcp_tools({}, timeout=1.0)).items
    assert (await mcp.enumerate_mcp_resources({})).items == ["resource"]
    assert (await mcp.enumerate_mcp_resource_templates({})).items == ["template"]
    assert (await mcp.enumerate_mcp_prompts({})).items == ["prompt"]
    assert (await mcp.read_mcp_resource({}, "file:///r"))[0].text == "read"
    assert (await mcp.get_mcp_prompt({}, "summarize")).description == "summarize"
    completion = await mcp.complete_mcp_argument(
        {},
        mcp.McpCompletionReference(kind="prompt", name="summarize"),
        "topic",
        "redis",
    )
    assert completion.values == ["redis"]


def test_module_level_client_factory_keeps_runtime_options():
    headers = {"Authorization": "Bearer runtime"}
    auth = object()

    default = mcp._client({"transport": "stdio"})
    assert default.headers == {}

    configured = mcp._client(
        {"transport": "stdio"},
        headers=headers,
        auth=auth,
        callbacks=mcp.McpCallbacks(),
        timeouts=mcp.McpTimeouts(),
        enumeration_limits=mcp.McpEnumerationLimits(),
        content_limits=mcp.McpContentLimits(),
    )
    assert configured.headers == headers
    assert configured.auth is auth


# ---------------------------------------------------------------------------
# Tool approval policy composition
# ---------------------------------------------------------------------------


class _RaisingPolicy(ToolApprovalPolicy):
    def for_operation(self, operation: str) -> ToolApprovalPolicy:
        raise ValueError("approval_policy_nesting_too_deep")


class _UnaudiencedPolicy(ToolApprovalPolicy):
    def for_operation(self, operation: str):
        return SimpleNamespace(
            default_decision=ApprovalDecision.REQUIRE_APPROVAL,
            gates=(),
        )


def test_evaluate_policy_records_invalid_layer_and_missing_audience():
    bad_layer = PolicyLayer(
        source=PolicySource.TOOL,
        policy=_RaisingPolicy(default_decision=ApprovalDecision.ALLOW),
    )
    good_layer = PolicyLayer(
        source=PolicySource.TEAM,
        policy=ToolApprovalPolicy(
            default_decision=ApprovalDecision.REQUIRE_APPROVAL,
            gates=(ApprovalGate(kind=ApprovalGateKind.CALLER),),
        ),
    )

    evaluation = service.evaluate_policy(
        [bad_layer, good_layer], "ticket.close", entrypoint_interactive=True
    )
    assert evaluation.decision == ApprovalDecision.DENY
    assert evaluation.configuration_error == "approval_policy_invalid"

    unaudienced = _UnaudiencedPolicy(default_decision=ApprovalDecision.ALLOW)
    missing = service.evaluate_policy(
        [PolicyLayer(source=PolicySource.TEAM, policy=unaudienced)],
        "ticket.close",
        entrypoint_interactive=True,
    )
    assert missing.decision == ApprovalDecision.REQUIRE_APPROVAL
    assert missing.gates == ()
    assert missing.configuration_error == "approval_audience_missing"


# ---------------------------------------------------------------------------
# API-key scoping and ownership
# ---------------------------------------------------------------------------


def test_execution_api_key_id_ignores_a_non_api_key_runtime(monkeypatch):
    identity = SimpleNamespace(
        entrypoint=ExecutionEntrypoint.CHAT.value,
        api_key_id=uuid4(),
    )
    monkeypatch.setattr(
        "app.services.tool_context.current_tool_identity",
        lambda: identity,
    )
    assert service._execution_api_key_id(ExecutionEntrypoint.API_KEY, None) is None


@pytest.mark.asyncio
async def test_api_key_bound_run_ids_skips_an_empty_agent_scope(monkeypatch):
    api_key = SimpleNamespace(id=uuid4(), is_active=True, user_id=uuid4())

    async def live(_key):
        return True

    async def no_agents(_key):
        return []

    monkeypatch.setattr(service, "_api_key_is_live", live)
    monkeypatch.setattr(service, "_api_key_agent_ids", no_agents)

    async with _database():
        bound = await service._api_key_bound_run_ids(api_key)

    assert isinstance(bound, Subquery)


@pytest.mark.asyncio
async def test_execution_owned_by_api_key_rejects_actor_and_missing_run(monkeypatch):
    owner = uuid4()
    key_id = uuid4()
    api_key = SimpleNamespace(id=key_id, is_active=True, user_id=owner)

    async def live(_key):
        return True

    monkeypatch.setattr(service, "_api_key_is_live", live)

    wrong_actor = SimpleNamespace(
        api_key_id=key_id,
        entrypoint=ExecutionEntrypoint.API_KEY.value,
        entrypoint_id=None,
        actor_user_id=uuid4(),
        run_kind=ExecutionRunKind.AGENT.value,
        run_id=uuid4(),
    )
    assert await service.execution_owned_by_api_key(wrong_actor, api_key) is False

    missing_run = SimpleNamespace(
        api_key_id=key_id,
        entrypoint=ExecutionEntrypoint.API_KEY.value,
        entrypoint_id=None,
        actor_user_id=owner,
        run_kind=ExecutionRunKind.AGENT.value,
        run_id=uuid4(),
    )
    async with _database():
        assert await service.execution_owned_by_api_key(missing_run, api_key) is False


@pytest.mark.asyncio
async def test_execution_owned_by_api_key_reads_legacy_payload_binding(monkeypatch):
    owner = uuid4()
    key_id = uuid4()
    agent_id = uuid4()
    api_key = SimpleNamespace(id=key_id, is_active=True, user_id=owner)
    execution = SimpleNamespace(
        api_key_id=key_id,
        entrypoint=ExecutionEntrypoint.API_KEY.value,
        entrypoint_id=None,
        actor_user_id=owner,
        run_kind=ExecutionRunKind.AGENT.value,
        run_id=uuid4(),
    )
    run = SimpleNamespace(
        api_key_id=None,
        worker_payload={
            "tool_entrypoint": "api_key",
            "tool_entrypoint_id": str(key_id),
        },
        user_id=owner,
        agent_id=agent_id,
    )

    async def live(_key):
        return True

    async def no_agents(_key):
        return []

    monkeypatch.setattr(service, "_api_key_is_live", live)
    monkeypatch.setattr(service, "_api_key_agent_ids", no_agents)
    monkeypatch.setattr(
        AgentRun,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(run)),
    )

    assert await service.execution_owned_by_api_key(execution, api_key) is True


@pytest.mark.asyncio
async def test_api_key_query_scopes_return_none_without_a_key_id():
    key = SimpleNamespace(id=None)
    assert await service._api_key_execution_scope(key) is None
    assert await service._api_key_request_scope(key) is None


@pytest.mark.asyncio
async def test_approval_request_viewer_rejects_a_detached_request(monkeypatch):
    request = SimpleNamespace(execution=None)
    monkeypatch.setattr(
        service.ToolApprovalRequest,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(request)),
    )

    with pytest.raises(BusinessError) as missing:
        await service.get_approval_request_for_viewer(
            uuid4(), SimpleNamespace(id=uuid4())
        )

    assert missing.value.code == ResponseCode.TOOL_APPROVAL_REQUEST_NOT_FOUND


@pytest.mark.asyncio
async def test_pending_inbox_skips_detached_and_unauthorized_rows(monkeypatch):
    viewer = SimpleNamespace(id=uuid4(), is_active=True)
    detached = SimpleNamespace(execution=None, gate_kind=ApprovalGateKind.CALLER)
    other = SimpleNamespace(
        execution=SimpleNamespace(
            actor_user_id=uuid4(), team_id=uuid4(), run_kind=None
        ),
        gate_kind=ApprovalGateKind.CALLER,
    )
    mine = SimpleNamespace(
        execution=SimpleNamespace(
            actor_user_id=viewer.id, team_id=uuid4(), run_kind=None
        ),
        gate_kind=ApprovalGateKind.CALLER,
    )
    monkeypatch.setattr(
        service.ToolApprovalRequest,
        "filter",
        classmethod(
            lambda cls, *args, **kwargs: _AwaitableChain([detached, other, mine])
        ),
    )

    async with _database():
        approved, total = await service.list_pending_approvals_for_user(viewer)

    assert approved == [mine]
    assert total == 1


@pytest.mark.asyncio
async def test_assert_can_decide_rejects_an_unowned_api_key(monkeypatch):
    async def not_owned(execution, api_key):
        return False

    monkeypatch.setattr(service, "execution_owned_by_api_key", not_owned)

    with pytest.raises(BusinessError) as denied:
        await service._assert_can_decide(
            SimpleNamespace(),
            SimpleNamespace(),
            SimpleNamespace(id=uuid4()),
            api_key=object(),
        )

    assert denied.value.code == ResponseCode.TOOL_APPROVAL_NOT_AUTHORIZED


# ---------------------------------------------------------------------------
# Resume scheduling and audit best-effort paths
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_schedule_run_resume_ignores_a_missing_execution():
    async with _database():
        await service._schedule_run_resume(uuid4())


@pytest.mark.asyncio
async def test_schedule_run_resume_isolates_workflow_import_failure(monkeypatch):
    execution = SimpleNamespace(id=uuid4())

    async def noop(_execution):
        return None

    monkeypatch.setattr(
        "app.services.agent_run_store.schedule_agent_run_approval_resume",
        noop,
    )
    monkeypatch.setattr(
        service.ToolExecution,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(execution)),
    )
    monkeypatch.setitem(sys.modules, "app.services.workflow.tool_approval_resume", None)

    await service._schedule_run_resume(execution.id)
    assert execution.id is not None


@pytest.mark.asyncio
async def test_schedule_run_resume_isolates_workflow_dispatch_failure(monkeypatch):
    import app.services.workflow.tool_approval_resume as workflow_resume

    execution = SimpleNamespace(id=uuid4())

    async def noop(_execution):
        return None

    async def broken(_execution):
        raise RuntimeError("scheduler unavailable")

    monkeypatch.setattr(
        "app.services.agent_run_store.schedule_agent_run_approval_resume",
        noop,
    )
    monkeypatch.setattr(
        workflow_resume,
        "schedule_workflow_run_approval_resume",
        broken,
    )
    monkeypatch.setattr(
        service.ToolExecution,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(execution)),
    )

    await service._schedule_run_resume(execution.id)
    assert execution.id is not None


@pytest.mark.asyncio
async def test_policy_audit_failure_does_not_fail_the_update(monkeypatch):
    async def broken(**kwargs):
        raise RuntimeError("audit store down")

    monkeypatch.setattr("app.services.audit_log.AuditLogService.log", broken)
    tool = SimpleNamespace(
        id=uuid4(),
        name="tool",
        team_id=uuid4(),
        definition_version=1,
    )

    assert (
        await service.audit_tool_approval_policy_update(
            tool=tool,
            before=_allow_policy(),
            after=_caller_policy(),
            actor=SimpleNamespace(id=uuid4()),
        )
        is True
    )


# ---------------------------------------------------------------------------
# Decision replay and concurrent-insert recovery
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_decision_replay_with_api_key_requires_the_bound_execution(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    existing = SimpleNamespace(
        execution_id=uuid4(),
        decided_by_id=approver.id,
        request_id=uuid4(),
        request_hash="hash",
    )
    monkeypatch.setattr(
        service.ToolApprovalDecision,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(existing)),
    )
    monkeypatch.setattr(
        service.ToolExecution,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(None)),
    )

    with pytest.raises(BusinessError) as denied:
        await service._decide_approval_record(
            existing.request_id,
            approver,
            decision=ApprovalVote.APPROVE,
            idempotency_key="idem-replay",
            api_key=object(),
            state={},
        )

    assert denied.value.code == ResponseCode.TOOL_APPROVAL_NOT_AUTHORIZED


@pytest.mark.asyncio
async def test_decision_rejects_a_missing_execution_inside_the_transaction(monkeypatch):
    async with _database():
        actor = await _user("missing-execution")
        team = await _team("missing-execution", actor)
        tool = await _tool(team, _caller_policy())
        execution = await _execution(actor, team, tool)
        request = await service.ToolApprovalRequest.filter(
            execution_id=execution.id
        ).first()

        monkeypatch.setattr(
            service.ToolExecution,
            "filter",
            classmethod(lambda cls, *args, **kwargs: _FirstChain(None)),
        )

        with pytest.raises(BusinessError) as missing:
            await service.decide_approval(
                request.id,
                actor,
                decision=ApprovalVote.APPROVE,
                idempotency_key="idem-missing-exec",
            )

    assert missing.value.code == ResponseCode.TOOL_EXECUTION_NOT_FOUND


@pytest.mark.asyncio
async def test_decision_rejects_a_missing_request_inside_the_transaction(monkeypatch):
    async with _database():
        actor = await _user("missing-request")
        team = await _team("missing-request", actor)
        tool = await _tool(team, _caller_policy())
        execution = await _execution(actor, team, tool)
        request = await service.ToolApprovalRequest.filter(
            execution_id=execution.id
        ).first()
        stub = SimpleNamespace(execution_id=execution.id)

        class _RequestChain:
            def __init__(self):
                self.locked = False

            def using_db(self, conn):
                self.locked = True
                return self

            def select_for_update(self):
                return self

            async def first(self):
                return None if self.locked else stub

        monkeypatch.setattr(
            service.ToolApprovalRequest,
            "filter",
            classmethod(lambda cls, *args, **kwargs: _RequestChain()),
        )

        with pytest.raises(BusinessError) as missing:
            await service.decide_approval(
                request.id,
                actor,
                decision=ApprovalVote.APPROVE,
                idempotency_key="idem-missing-request",
            )

    assert missing.value.code == ResponseCode.TOOL_APPROVAL_REQUEST_NOT_FOUND


@asynccontextmanager
async def _conflicting_transaction():
    raise IntegrityError("duplicate idempotency key")
    yield None


def _install_integrity_failure(monkeypatch, *, replay, existing_for_request, approver):
    monkeypatch.setattr(service, "in_transaction", _conflicting_transaction)
    monkeypatch.setattr(
        service.ToolApprovalRequest,
        "filter",
        classmethod(
            lambda cls, *args, **kwargs: _FirstChain(
                SimpleNamespace(execution_id=uuid4())
            )
        ),
    )

    def decision_filter(cls, *args, **kwargs):
        if "idempotency_key" in kwargs:
            # The pre-transaction probe must miss; only the recovery query sees
            # the row written by the concurrent winner.
            state["idempotency_calls"] += 1
            value = replay if state["idempotency_calls"] > 1 else None
            return _FirstChain(value)
        if "request_id" in kwargs:
            return _FirstChain(existing_for_request)
        return _FirstChain(None)

    state = {"idempotency_calls": 0}
    monkeypatch.setattr(
        service.ToolApprovalDecision, "filter", classmethod(decision_filter)
    )


@pytest.mark.asyncio
async def test_integrity_replay_rejects_another_approver(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    replay = SimpleNamespace(execution_id=uuid4(), decided_by_id=uuid4())
    _install_integrity_failure(
        monkeypatch,
        replay=replay,
        existing_for_request=None,
        approver=approver,
    )

    with pytest.raises(BusinessError) as denied:
        await service._decide_approval_record(
            uuid4(),
            approver,
            decision=ApprovalVote.APPROVE,
            idempotency_key="idem-integrity-other",
            state={},
        )

    assert denied.value.code == ResponseCode.TOOL_APPROVAL_NOT_AUTHORIZED


@pytest.mark.asyncio
async def test_integrity_replay_requires_the_bound_execution(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    replay = SimpleNamespace(execution_id=uuid4(), decided_by_id=approver.id)
    _install_integrity_failure(
        monkeypatch,
        replay=replay,
        existing_for_request=None,
        approver=approver,
    )
    monkeypatch.setattr(
        service.ToolExecution,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(None)),
    )

    with pytest.raises(BusinessError) as denied:
        await service._decide_approval_record(
            uuid4(),
            approver,
            decision=ApprovalVote.APPROVE,
            idempotency_key="idem-integrity-key",
            api_key=object(),
            state={},
        )

    assert denied.value.code == ResponseCode.TOOL_APPROVAL_NOT_AUTHORIZED


@pytest.mark.asyncio
async def test_integrity_replay_returns_a_matching_decision(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    request_id = uuid4()
    request_hash = service._decision_request_hash(
        request_id, ApprovalVote.APPROVE, None
    )
    replay = SimpleNamespace(
        execution_id=uuid4(),
        decided_by_id=approver.id,
        request_id=request_id,
        request_hash=request_hash,
    )
    _install_integrity_failure(
        monkeypatch,
        replay=replay,
        existing_for_request=None,
        approver=approver,
    )

    result = await service._decide_approval_record(
        request_id,
        approver,
        decision=ApprovalVote.APPROVE,
        idempotency_key="idem-integrity-match",
        state={},
    )

    assert result is replay


@pytest.mark.asyncio
async def test_integrity_replay_validates_an_api_key_owned_execution(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    request_id = uuid4()
    request_hash = service._decision_request_hash(
        request_id, ApprovalVote.APPROVE, None
    )
    replay_execution = SimpleNamespace(id=uuid4())
    replay = SimpleNamespace(
        execution_id=replay_execution.id,
        decided_by_id=approver.id,
        request_id=request_id,
        request_hash=request_hash,
    )
    _install_integrity_failure(
        monkeypatch,
        replay=replay,
        existing_for_request=None,
        approver=approver,
    )

    async def owned(execution, api_key):
        return True

    monkeypatch.setattr(service, "execution_owned_by_api_key", owned)
    monkeypatch.setattr(
        service.ToolExecution,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _FirstChain(replay_execution)),
    )

    result = await service._decide_approval_record(
        request_id,
        approver,
        decision=ApprovalVote.APPROVE,
        idempotency_key="idem-integrity-key-ok",
        api_key=object(),
        state={},
    )

    assert result is replay


@pytest.mark.asyncio
async def test_integrity_conflict_reports_already_decided(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    _install_integrity_failure(
        monkeypatch,
        replay=None,
        existing_for_request=SimpleNamespace(id=uuid4()),
        approver=approver,
    )

    with pytest.raises(BusinessError) as resolved:
        await service._decide_approval_record(
            uuid4(),
            approver,
            decision=ApprovalVote.APPROVE,
            idempotency_key="idem-integrity-resolved",
            state={},
        )

    assert resolved.value.code == ResponseCode.TOOL_APPROVAL_ALREADY_DECIDED


@pytest.mark.asyncio
async def test_integrity_conflict_without_a_decision_reports_conflict(monkeypatch):
    approver = SimpleNamespace(id=uuid4())
    _install_integrity_failure(
        monkeypatch,
        replay=None,
        existing_for_request=None,
        approver=approver,
    )

    with pytest.raises(BusinessError) as conflict:
        await service._decide_approval_record(
            uuid4(),
            approver,
            decision=ApprovalVote.APPROVE,
            idempotency_key="idem-integrity-conflict",
            state={},
        )

    assert conflict.value.code == ResponseCode.TOOL_APPROVAL_CONFLICT


# ---------------------------------------------------------------------------
# Expiry, cancellation, claim races and stale claims
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_expire_due_skips_rows_that_do_not_expire_or_raise(monkeypatch):
    async with _database():
        actor = await _user("expire-due")
        team = await _team("expire-due", actor)
        tool = await _tool(team, _caller_policy())
        now = datetime.now(timezone.utc)
        execution = await _execution(actor, team, tool, now=now)
        await service.ToolExecution.filter(id=execution.id).update(
            expires_at=now - timedelta(seconds=5)
        )

        async def already_expired(_execution_id, *, now=None):
            return False

        monkeypatch.setattr(service, "expire_execution", already_expired)
        assert await service.expire_due_executions(now=now) == 0

        async def raises(_execution_id, *, now=None):
            raise BusinessError(
                code=ResponseCode.TOOL_EXECUTION_INVALID_STATE,
                msg="gone",
            )

        monkeypatch.setattr(service, "expire_execution", raises)
        assert await service.expire_due_executions(now=now) == 0


@pytest.mark.asyncio
async def test_cancelling_an_already_cancelled_execution_is_idempotent():
    async with _database():
        actor = await _user("cancel-twice")
        team = await _team("cancel-twice", actor)
        tool = await _tool(team, _caller_policy())
        execution = await _execution(actor, team, tool)

        first = await service.cancel_execution(execution.id)
        second = await service.cancel_execution(execution.id)

    assert first.status == ToolExecutionStatus.CANCELLED
    assert second.status == ToolExecutionStatus.CANCELLED


@pytest.mark.asyncio
async def test_cancel_pending_for_run_skips_rows_that_became_terminal(monkeypatch):
    class _Chain:
        def order_by(self, *fields):
            return self

        def limit(self, value):
            return self

        async def values_list(self, *fields, **kwargs):
            return [uuid4()]

    async def already_gone(*args, **kwargs):
        raise BusinessError(
            code=ResponseCode.TOOL_EXECUTION_INVALID_STATE,
            msg="terminal",
        )

    monkeypatch.setattr(
        service.ToolExecution,
        "filter",
        classmethod(lambda cls, *args, **kwargs: _Chain()),
    )
    monkeypatch.setattr(service, "cancel_execution", already_gone)

    cancelled = await service.cancel_pending_for_run(
        run_kind=ExecutionRunKind.AGENT,
        run_id=uuid4(),
    )
    assert cancelled == 0


@pytest.mark.asyncio
async def test_claim_update_race_reports_a_conflict(monkeypatch):
    async with _database():
        actor = await _user("claim-race")
        team = await _team("claim-race", actor)
        tool = await _tool(team, _allow_policy())
        execution = await _execution(actor, team, tool)

        @asynccontextmanager
        async def fake_transaction():
            yield None

        class _ExecutionChain:
            def using_db(self, conn):
                return self

            def select_for_update(self):
                return self

            async def first(self):
                return execution

            async def update(self, **kwargs):
                return 0

        class _GateChain:
            def using_db(self, conn):
                return self

            def exclude(self, *args, **kwargs):
                return self

            async def exists(self):
                return False

        monkeypatch.setattr(service, "in_transaction", fake_transaction)
        monkeypatch.setattr(
            service.ToolExecution,
            "filter",
            classmethod(lambda cls, *args, **kwargs: _ExecutionChain()),
        )
        monkeypatch.setattr(
            service.ToolApprovalRequest,
            "filter",
            classmethod(lambda cls, *args, **kwargs: _GateChain()),
        )

        with pytest.raises(BusinessError) as conflict:
            await service.claim_execution(
                execution.id,
                claim_token="race-token",
                tool_definition_version=execution.tool_definition_version,
            )

    assert conflict.value.code == ResponseCode.TOOL_EXECUTION_CLAIM_CONFLICT


@pytest.mark.asyncio
async def test_stale_claim_sweep_skips_a_vanished_execution(monkeypatch):
    @asynccontextmanager
    async def fake_transaction():
        yield None

    stale_id = uuid4()

    class _StaleChain:
        def __init__(self, *, ids=None, value=None):
            self.ids = ids
            self.value = value

        def using_db(self, conn):
            return self

        def select_for_update(self):
            return self

        def order_by(self, *fields):
            return self

        def limit(self, value):
            return self

        async def values_list(self, *fields, **kwargs):
            return self.ids

        async def first(self):
            return self.value

    def execution_filter(cls, *args, **kwargs):
        if "status" in kwargs:
            return _StaleChain(ids=[stale_id])
        return _StaleChain(value=None)

    monkeypatch.setattr(service, "in_transaction", fake_transaction)
    monkeypatch.setattr(service.ToolExecution, "filter", classmethod(execution_filter))

    marked = await service.mark_stale_executing_outcome_unknown(
        stale_after_seconds=60,
        now=datetime.now(timezone.utc),
    )
    assert marked == 0


# ---------------------------------------------------------------------------
# Tool discovery branch matrix
# ---------------------------------------------------------------------------


def _entry(name: str, *, group: str = "Builtin", order: int = 0):
    return discovery.ToolCatalogEntry(
        name=name,
        description=name,
        search_description=f"{name} description",
        group=group,
        required_parameters=[],
        raw={"type": "function", "function": {"name": name}},
        order=order,
    )


class _Dumpable:
    def __init__(self, payload):
        self.payload = payload

    def model_dump(self):
        return self.payload


def test_schema_and_token_estimation_cover_unusable_inputs():
    assert discovery._schema_dict(_Dumpable({"function": {"name": "x"}})) == {
        "function": {"name": "x"}
    }
    assert discovery._schema_dict(_Dumpable(["not", "a", "mapping"])) == {}
    assert discovery.estimate_tool_schema_tokens(None) == 0
    assert discovery._parameter_names({"properties": ["not", "a", "mapping"]}) == []


def test_touch_reduce_retry_and_turn_visibility_branches():
    catalog = {
        "core_tool": _entry("core_tool"),
        "loaded_tool": _entry("loaded_tool"),
    }
    state = discovery.ToolDiscoveryState(
        catalog=catalog,
        core_names=("ghost_core", "core_tool"),
        meta_tools=[],
        loaded=["loaded_tool", "core_tool", "ghost_loaded"],
    )

    state.touch("absent")
    assert state.loaded == ["loaded_tool", "core_tool", "ghost_loaded"]

    visible = state.tools_for_turn()
    assert visible == [catalog["core_tool"].raw, catalog["loaded_tool"].raw]
    assert state.turn_visible_names == {
        discovery.DISCOVER_TOOLS_TOOL,
        discovery.LOAD_TOOLS_TOOL,
        discovery.UNLOAD_TOOLS_TOOL,
        "core_tool",
        "loaded_tool",
    }


@pytest.mark.asyncio
async def test_reduce_for_retry_handles_empty_and_failing_persistence():
    empty = discovery.ToolDiscoveryState(
        catalog={},
        core_names=(),
        meta_tools=[],
    )
    assert await empty.reduce_for_retry() == []

    async def broken(_names):
        raise RuntimeError("persist failed")

    state = discovery.ToolDiscoveryState(
        catalog={"loaded_tool": _entry("loaded_tool")},
        core_names=(),
        meta_tools=[],
        loaded=["loaded_tool"],
        on_loaded_change=broken,
    )
    assert await state.reduce_for_retry() == ["loaded_tool"]
    assert state.loaded == []

    without_callback = discovery.ToolDiscoveryState(
        catalog={"loaded_tool": _entry("loaded_tool")},
        core_names=(),
        meta_tools=[],
        loaded=["loaded_tool"],
    )
    assert await without_callback.reduce_for_retry() == ["loaded_tool"]


def test_normalize_names_rejects_unusable_shapes():
    state = discovery.ToolDiscoveryState(
        catalog={},
        core_names=(),
        meta_tools=[],
    )
    assert state._normalize_names({"names": 42}) == []
    assert state._normalize_names({"names": ["a", " a ", "b", "a"]}) == ["a", "b"]


def test_score_entry_matches_exact_names_and_word_prefixes():
    entry = _entry("calendar")
    entry.search_description = "calendar description"

    exact = discovery._score_entry(entry, "x calendar", ["calendar"], [])
    assert exact >= 100

    prefix = discovery._score_entry(entry, "x", ["cal"], [])
    assert prefix >= 6

    no_primary = discovery._score_entry(entry, "x", ["cal"], [])
    assert no_primary == prefix


@pytest.mark.asyncio
async def test_custom_tool_denials_short_circuit_and_hide_unauthorized_schemas(
    monkeypatch,
):
    assert await discovery._custom_tool_denials(None, uuid4()) == set()

    fake_tool = SimpleNamespace(id=uuid4(), name="ticket")

    async def missing_tool(cls, **kwargs):
        return None

    async def some_user(cls, **kwargs):
        return SimpleNamespace(id=uuid4())

    monkeypatch.setattr("app.models.tool.Tool.get_or_none", classmethod(missing_tool))
    monkeypatch.setattr("app.models.user.User.get_or_none", classmethod(some_user))
    agent = SimpleNamespace(
        team_id=uuid4(),
        tools_config=[{"type": "custom", "tool_id": str(fake_tool.id)}],
    )

    assert await discovery._custom_tool_denials(agent, uuid4()) == set()

    async def found_tool(cls, **kwargs):
        return fake_tool

    async def broken_authorizer(tool, context):
        raise RuntimeError("authorization backend down")

    monkeypatch.setattr("app.models.tool.Tool.get_or_none", classmethod(found_tool))
    monkeypatch.setattr(
        "app.services.tool_execution.authorize_tool_context", broken_authorizer
    )

    assert await discovery._custom_tool_denials(agent, uuid4()) == {"custom_ticket"}


@pytest.mark.asyncio
async def test_build_tool_discovery_drops_non_string_loaded_names():
    tools = [
        {
            "type": "function",
            "function": {"name": "discoverable_tool", "parameters": {}},
        }
    ]
    state = await discovery.build_tool_discovery(
        tools,
        loaded_names=[123, "discoverable_tool"],
        min_discoverable=0,
    )

    assert state is not None
    assert state.loaded == ["discoverable_tool"]
