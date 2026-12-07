"""Asset tool handlers: scope resolution and error reporting.

These handlers are how an Agent reads files out of its own conversation or run
history. They must reject an unbound call and report access failures as tool
errors instead of raising into the model loop.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.api.v1.endpoints import chat_tools
from app.core.i18n import t
from app.schemas.response import BusinessError, ResponseCode


def _agent(team_id=None):
    return SimpleNamespace(id=uuid4(), team_id=team_id)


@pytest.mark.anyio
async def test_asset_tool_needs_a_scope_and_a_string_ref():
    agent = _agent()

    # No Agent at all: the tool cannot run outside a chat/run context.
    assert "error" in json.loads(
        await chat_tools._execute_asset_tool(
            "list_assets", {}, agent=None, user=None, conversation_id=None
        )
    )
    # A read without a ref is a validation error, not a crash.
    assert "error" in json.loads(
        await chat_tools._execute_asset_tool(
            "read_asset", {}, agent=agent, user=object(), conversation_id=uuid4()
        )
    )
    # Scope ids must parse; both workflow-run and conversation ids do.
    for scope in ({"workflow_run_id": "not-a-uuid"}, {"conversation_id": None}):
        result = json.loads(
            await chat_tools._execute_asset_tool(
                "read_asset",
                {"ref": "asset-1"},
                agent=agent,
                user=object(),
                conversation_id=scope.get("conversation_id"),
                workflow_run_id=scope.get("workflow_run_id"),
            )
        )
        assert "error" in result


@pytest.mark.anyio
@pytest.mark.parametrize(
    "raised, expected_key",
    [
        (ValueError("invalid_cursor"), "validation_error"),
        (
            BusinessError(
                code=ResponseCode.PERMISSION_DENIED,
                msg_key="access_denied",
                status_code=403,
            ),
            "access_denied",
        ),
    ],
)
async def test_list_assets_reports_scope_errors_as_tool_errors(raised, expected_key):
    """A denied or malformed listing is reported to the model, never raised."""
    user, team_id, conversation_id = object(), uuid4(), uuid4()
    listing = AsyncMock(side_effect=raised)

    with patch("app.services.asset_access.list_authorized_assets", listing):
        result = json.loads(
            await chat_tools._execute_asset_tool(
                "list_assets",
                {"query": "report"},
                agent=_agent(team_id=team_id),
                user=user,
                conversation_id=conversation_id,
            )
        )

    assert result["error"] == t(expected_key)
    assert listing.await_args.kwargs["expected_team_id"] == team_id
    assert listing.await_args.kwargs["scope_id"] == conversation_id


@pytest.mark.anyio
async def test_view_asset_inspects_sandbox_workspace_path_without_promotion():
    """view_asset(path=...) inspects a sandbox file directly with empty promotion metadata."""
    from app.api.v1.endpoints.chat_helpers.asset_tools import build_asset_tools

    view_schema = next(
        tool["function"]
        for tool in build_asset_tools()
        if tool["function"]["name"] == "view_asset"
    )
    assert "path" in view_schema["parameters"]["properties"]
    assert "required" not in view_schema["parameters"]

    agent = _agent(team_id=uuid4())
    user = SimpleNamespace(id=uuid4(), locale="en")
    conversation_id = uuid4()
    fake_asset = SimpleNamespace(
        id=uuid4(),
        display_filename="slide06.png",
        content_type="image/png",
        checksum="abc123",
        size=1024,
    )
    submit_mock = AsyncMock(
        return_value=SimpleNamespace(
            success=True,
            error=None,
            artifacts=[SimpleNamespace(asset_ref="9f01")],
        )
    )
    resolve_ref_mock = AsyncMock(return_value=fake_asset)
    resolve_model_mock = AsyncMock(return_value=SimpleNamespace(model=object()))
    resolve_view_mock = AsyncMock(
        return_value=(
            fake_asset,
            object(),
            json.dumps({"kind": "asset.view", "modality": "image", "ref": "9f01"}),
        )
    )

    with (
        patch(
            "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait", submit_mock
        ),
        patch(
            "app.services.asset_access.resolve_authorized_asset_ref", resolve_ref_mock
        ),
        patch(
            "app.api.v1.endpoints.chat_helpers.model_utils.resolve_agent_chat_model",
            resolve_model_mock,
        ),
        patch("app.services.asset_view.resolve_view_content", resolve_view_mock),
    ):
        result = await chat_tools._execute_asset_tool(
            "view_asset",
            {"path": "/workspace/slide06.png"},
            agent=agent,
            user=user,
            conversation_id=conversation_id,
            session_id="sess-1",
        )

    assert isinstance(result, chat_tools.AssetViewResult)
    assert result.display_result["ref"] == "9f01"
    assert result.display_result["filename"] == "slide06.png"
    job = submit_mock.await_args.args[0]
    assert job.metadata == {}
    assert job.limits.disk_mb == 1024
    assert [spec.path for spec in job.artifacts] == ["/workspace/slide06.png"]
    assert resolve_ref_mock.await_args.args[0] == "9f01"


def test_asset_tool_names_omit_view_asset_for_text_only_models():
    from app.api.v1.endpoints.chat_helpers.asset_tools import (
        asset_tool_names_for_agent,
        model_supports_multimodal_input,
    )

    text_only_model = SimpleNamespace(
        provider="openai",
        model_id="gpt-text-only",
        model_type="chat",
        capabilities={"input_modalities": ["text"]},
    )
    vision_model = SimpleNamespace(
        provider="openai",
        model_id="gpt-4o",
        model_type="chat",
        capabilities={"input_modalities": ["text", "image"]},
    )
    assert model_supports_multimodal_input(None) is True
    assert model_supports_multimodal_input(text_only_model) is False
    assert model_supports_multimodal_input(vision_model) is True

    agent = SimpleNamespace(enable_attachments=True, tools_config=[])
    assert "view_asset" in asset_tool_names_for_agent(
        agent, supports_multimodal=model_supports_multimodal_input(vision_model)
    )
    text_only_tools = asset_tool_names_for_agent(
        agent, supports_multimodal=model_supports_multimodal_input(text_only_model)
    )
    assert "view_asset" not in text_only_tools
    assert "read_asset" in text_only_tools
    assert "search_asset" in text_only_tools


@pytest.mark.anyio
async def test_view_asset_workspace_path_validation_and_error_branches():
    agent = _agent(team_id=uuid4())
    user = SimpleNamespace(id=uuid4(), locale="en")
    conversation_id = uuid4()

    # Passing both ref and path is rejected.
    both = json.loads(
        await chat_tools._execute_asset_tool(
            "view_asset",
            {"ref": "a1b2", "path": "/workspace/slide06.png"},
            agent=agent,
            user=user,
            conversation_id=conversation_id,
            session_id="sess-1",
        )
    )
    assert both["error"] == t("validation_error")

    # Missing sandbox session is reported cleanly.
    no_session = json.loads(
        await chat_tools._execute_asset_tool(
            "view_asset",
            {"path": "/workspace/slide06.png"},
            agent=agent,
            user=user,
            conversation_id=conversation_id,
            session_id=None,
        )
    )
    assert no_session["error"] == t("sandbox_session_required")

    # Path traversal outside /workspace is rejected.
    traversal = json.loads(
        await chat_tools._execute_asset_tool(
            "view_asset",
            {"path": "../etc/passwd"},
            agent=agent,
            user=user,
            conversation_id=conversation_id,
            session_id="sess-1",
        )
    )
    assert traversal["error"] == t("validation_error")

    # Failed sandbox job or missing asset_ref reports an error without crashing.
    with patch(
        "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait",
        AsyncMock(
            return_value=SimpleNamespace(
                success=False, error="Required artifact not found", artifacts=[]
            )
        ),
    ):
        failed = json.loads(
            await chat_tools._execute_asset_tool(
                "view_asset",
                {"path": "/workspace/missing.png"},
                agent=agent,
                user=user,
                conversation_id=conversation_id,
                session_id="sess-1",
            )
        )
    assert failed["error"] == "Required artifact not found"

    with patch(
        "app.services.sandbox.gateway.sandbox_gateway.submit_and_wait",
        AsyncMock(return_value=SimpleNamespace(success=True, error=None, artifacts=[])),
    ):
        no_ref = json.loads(
            await chat_tools._execute_asset_tool(
                "view_asset",
                {"path": "/workspace/empty.png"},
                agent=agent,
                user=user,
                conversation_id=conversation_id,
                session_id="sess-1",
            )
        )
    assert no_ref["error"] == t("file_not_found")
