"""
Embed API endpoints for external website integration.
Provides agent/workflow chat via API Key authentication for iframe embedding.
"""

from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlparse
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Query,
    Request,
    Header,
    UploadFile,
    File as FastAPIFile,
)
from fastapi.responses import StreamingResponse

from app.api import deps
from app.api.chat_history_origin import history_origin_filter
from app.api.deps import _authenticate_api_key
from app.models.agent import Agent, AgentStatus, Conversation
from app.models.api_key import APIKey
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStatus
from app.schemas.agent import (
    ChatRequest,
    ConversationUpdate,
    EmbedAgentInfo,
    RunEventOut,
    RunInputCreate,
    RunAnswerCreate,
    RunOut,
    RunStartOut,
)
from app.schemas.response import BusinessError, Response, ResponseCode, success
from app.api.v1.endpoints.chat import build_message_round_payloads
from app.services.message_branching import get_visible_conversation_messages
from app.services.audit_log import AuditLogService

logger = logging.getLogger(__name__)

router = APIRouter()


# ============ Auth Dependency ============


async def get_embed_auth(
    token: Optional[str] = Query(None, description="API Key"),
    authorization: Optional[str] = Header(None),
) -> tuple[User, APIKey]:
    """
    Authenticate embed requests via API Key only.
    Accepts API Key from query param `token` or Authorization header.
    """
    api_key_str: str | None = None

    # Try query param first
    if token and token.startswith("clou_"):
        api_key_str = token
    # Then try Authorization header
    elif authorization:
        if authorization.startswith("Bearer "):
            bearer_token = authorization[7:]
            if bearer_token.startswith("clou_"):
                api_key_str = bearer_token

    if not api_key_str:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="embed_api_key_required",
            status_code=401,
        )

    return await _authenticate_api_key(api_key_str)


# ============ Helpers ============


def _check_embed_enabled(target: Agent | Workflow) -> None:
    """Verify agent/workflow has embedding enabled."""
    embed_config = target.embed_config or {}
    if not embed_config.get("enabled", False):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="embed_not_enabled",
            status_code=403,
        )


def _parse_origin_host(value: str) -> tuple[str, int | None]:
    parsed = urlparse(value if "://" in value else f"//{value}")
    try:
        port = parsed.port
    except ValueError:
        return "", None
    if port is None and parsed.scheme == "https":
        port = 443
    elif port is None and parsed.scheme == "http":
        port = 80
    return (parsed.hostname or "").lower(), port


def _domain_matches(
    allowed_host: str,
    allowed_port: int | None,
    check_host: str,
    check_port: int | None,
) -> bool:
    if allowed_port is not None and allowed_port != check_port:
        return False
    if allowed_host.startswith("*."):
        base = allowed_host[2:]
        return check_host == base or check_host.endswith(f".{base}")
    return check_host == allowed_host


def _check_embed_domain(request: Request, target: Agent | Workflow) -> None:
    """Verify request origin is in allowed domains list (if configured)."""
    embed_config = target.embed_config or {}
    allowed_domains = embed_config.get("allowed_domains", [])
    if not allowed_domains:
        return  # No restriction

    source = request.headers.get("origin") or request.headers.get("referer") or ""
    check_host, check_port = _parse_origin_host(source)
    if not check_host:
        return  # No origin info, allow (could be direct access for testing)

    for domain in allowed_domains:
        allowed_host, allowed_port = _parse_origin_host(str(domain).strip().lower())
        if allowed_host and _domain_matches(
            allowed_host, allowed_port, check_host, check_port
        ):
            return

    raise BusinessError(
        code=ResponseCode.PERMISSION_DENIED,
        msg_key="embed_domain_not_allowed",
        status_code=403,
    )


async def _get_embed_agent(agent_id: UUID, api_key: APIKey, request: Request) -> Agent:
    """Get agent with embed access checks."""
    # Check API key has access to this agent
    await deps.check_api_key_agent_access(api_key, agent_id)

    agent = (
        await Agent.filter(id=agent_id).prefetch_related("team", "created_by").first()
    )
    if not agent:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    # Must be published
    if agent.status != AgentStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    _check_embed_enabled(agent)
    _check_embed_domain(request, agent)

    return agent


async def _get_embed_conversation(
    agent: Agent, conversation_id: UUID, user: User, api_key: APIKey
) -> Conversation:
    """The one conversation of ``agent`` that this exact credential created.

    Same filter as the key-scoped chat surfaces: the row must belong to the key
    owner *and* carry the key itself. Another key of the same owner, or the
    owner's browser session, therefore never resolves another credential's
    conversation, and a miss is reported as a plain 404 so the existence of
    someone else's conversation is not disclosed.
    """
    conversation = await Conversation.filter(
        id=conversation_id,
        agent_id=agent.id,
        user=user,
        **history_origin_filter(api_key),
    ).first()

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    return conversation


# ============ Agent Embed Endpoints ============


@router.get("/agents/{agent_id}/info")
async def get_embed_agent_info(
    agent_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Get agent info for embed page."""
    user, api_key = auth_result
    agent = await _get_embed_agent(agent_id, api_key, request)

    return success(
        data=EmbedAgentInfo(
            id=agent.id,
            name=agent.name,
            description=agent.description,
            icon=agent.icon,
            avatar_url=agent.avatar_url,
            opening_message=agent.opening_message,
            suggested_questions=agent.suggested_questions or [],
            variables=agent.variables or [],
            enable_attachments=agent.enable_attachments,
            attachment_config=agent.attachment_config or None,
            hide_tool_calls=agent.hide_tool_calls,
            hide_message_actions=agent.hide_message_actions,
            hide_reasoning=agent.hide_reasoning,
            enable_citations=getattr(agent, "enable_citations", False),
            hide_artifact_list=getattr(agent, "hide_artifact_list", False),
            embed_config=agent.embed_config or {},
        ),
    )


@router.post("/agents/{agent_id}/chat/stream")
async def embed_chat_stream(
    agent_id: UUID,
    chat_in: ChatRequest,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
) -> StreamingResponse:
    """
    Chat with an agent via embed (streaming SSE).
    Reuses the same streaming logic as the main chat endpoint.
    """
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    # Delegate to the original chat_stream endpoint (it handles conversation creation)
    from app.api.v1.endpoints.chat import _chat_stream_impl
    from app.models.tool_approval import ExecutionEntrypoint

    return await _chat_stream_impl(
        agent_id,
        chat_in,
        (user, api_key),
        tool_entrypoint=ExecutionEntrypoint.EMBED,
        tool_entrypoint_id=str(agent_id),
    )


@router.post(
    "/agents/{agent_id}/chat/runs",
    response_model=Response[RunStartOut],
    status_code=202,
)
async def embed_start_chat_run(
    agent_id: UUID,
    chat_in: ChatRequest,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Queue a durable agent run for an API-key-authenticated embed client."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import _start_chat_run
    from app.models.tool_approval import ExecutionEntrypoint

    started = await _start_chat_run(
        agent_id,
        chat_in,
        (user, api_key),
        tool_entrypoint=ExecutionEntrypoint.EMBED,
        tool_entrypoint_id=str(agent_id),
    )
    run = RunStartOut.model_validate(started["data"])
    return success(
        data=run.model_copy(
            update={
                "stream_url": f"/embed/agents/{agent_id}/chat/runs/{run.run_id}/stream",
            }
        )
    )


@router.get("/agents/{agent_id}/chat/runs/{run_id}/stream")
async def embed_stream_chat_run(
    agent_id: UUID,
    run_id: UUID,
    request: Request,
    after_sequence: int = 0,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
) -> StreamingResponse:
    """Replay and follow a durable agent run for an embed client."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import stream_chat_run

    return await stream_chat_run(
        agent_id=agent_id,
        run_id=run_id,
        after_sequence=max(after_sequence, 0),
        auth_result=(user, api_key),
    )


@router.get(
    "/agents/{agent_id}/chat/runs/{run_id}",
    response_model=Response[RunOut],
)
async def embed_get_run_status(
    agent_id: UUID,
    run_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Get an owned durable agent run through the embed API."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import get_run_status

    return await get_run_status(agent_id, run_id, (user, api_key))


@router.get(
    "/agents/{agent_id}/chat/runs/{run_id}/events",
    response_model=Response[list[RunEventOut]],
)
async def embed_get_run_events(
    agent_id: UUID,
    run_id: UUID,
    request: Request,
    after_sequence: int = 0,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Replay buffered durable agent events through the embed API."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import get_run_events

    return await get_run_events(
        agent_id,
        run_id,
        max(after_sequence, 0),
        (user, api_key),
    )


@router.post(
    "/agents/{agent_id}/chat/runs/{run_id}/inputs",
    response_model=Response[RunOut],
)
async def embed_post_run_input(
    agent_id: UUID,
    run_id: UUID,
    body: RunInputCreate,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Queue steering or follow-up input for an embed agent run."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import post_run_input

    return await post_run_input(agent_id, run_id, body, (user, api_key))


@router.post(
    "/agents/{agent_id}/chat/runs/{run_id}/answers",
    response_model=Response[RunOut],
)
async def embed_post_run_answer(
    agent_id: UUID,
    run_id: UUID,
    body: RunAnswerCreate,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Submit one structured answer set for an embed Agent run."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import post_run_answer

    return await post_run_answer(agent_id, run_id, body, (user, api_key))


@router.post(
    "/agents/{agent_id}/chat/runs/{run_id}/stop",
    response_model=Response[RunOut],
)
async def embed_stop_run(
    agent_id: UUID,
    run_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Cooperatively stop an owned embed agent run."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    from app.api.v1.endpoints.chat import stop_run

    return await stop_run(agent_id, run_id, (user, api_key))


@router.get("/agents/{agent_id}/conversations/{conversation_id}/messages")
async def get_embed_conversation_messages(
    agent_id: UUID,
    conversation_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Get conversation messages for embed page."""
    user, api_key = auth_result
    agent = await _get_embed_agent(agent_id, api_key, request)
    conversation = await _get_embed_conversation(agent, conversation_id, user, api_key)

    messages = await get_visible_conversation_messages(conversation.id)

    return success(
        data=await build_message_round_payloads(messages),
    )


@router.patch("/agents/{agent_id}/conversations/{conversation_id}")
async def rename_embed_conversation(
    agent_id: UUID,
    conversation_id: UUID,
    body: ConversationUpdate,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Rename a conversation this embed credential created."""
    user, api_key = auth_result
    agent = await _get_embed_agent(agent_id, api_key, request)
    conversation = await _get_embed_conversation(agent, conversation_id, user, api_key)

    if body.title is not None:
        conversation.title = body.title
        await conversation.save()

    return success(
        data={"id": str(conversation.id), "title": conversation.title},
        msg_key="conversation_updated",
    )


@router.delete(
    "/agents/{agent_id}/conversations/{conversation_id}",
    response_model=Response[dict],
)
async def delete_embed_conversation(
    agent_id: UUID,
    conversation_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Delete a conversation this embed credential created."""
    user, api_key = auth_result
    agent = await _get_embed_agent(agent_id, api_key, request)
    conversation = await _get_embed_conversation(agent, conversation_id, user, api_key)

    from app.api.v1.endpoints.agents import _delete_owned_conversation

    await _delete_owned_conversation(conversation)

    return success(data={"id": str(conversation_id)}, msg_key="conversation_deleted")


@router.post("/agents/{agent_id}/upload/file")
async def embed_upload_file(
    agent_id: UUID,
    request: Request,
    file: UploadFile = FastAPIFile(...),
    category: str = Query("documents"),
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Upload a file for embed chat (document attachments)."""
    user, api_key = auth_result
    await _get_embed_agent(agent_id, api_key, request)

    # Delegate to the upload endpoint logic
    from app.api.v1.endpoints.upload import upload_file as _upload_file

    return await _upload_file(
        request=request, file=file, category=category, current_user=user
    )


# ============ Workflow Embed Helpers ============


async def _get_embed_workflow(
    workflow_id: UUID,
    api_key: APIKey,
    request: Request,
    *,
    user: User | None = None,
    operation: str = "view",
) -> Workflow:
    """Get workflow with embed access checks, then its own access policy."""
    await deps.check_api_key_workflow_access(api_key, workflow_id)

    workflow = (
        await Workflow.filter(id=workflow_id)
        .prefetch_related("team", "created_by")
        .first()
    )
    if not workflow:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    if workflow.status != WorkflowStatus.PUBLISHED:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="workflow_not_found",
            status_code=404,
        )

    _check_embed_enabled(workflow)
    _check_embed_domain(request, workflow)

    from app.services.workflow_access import ensure_workflow_operation

    await ensure_workflow_operation(
        workflow,
        operation,
        user=user or getattr(api_key, "user", None),
        api_key=api_key,
    )

    return workflow


MAX_EMBED_INPUT_PARAMETERS = 50


def _embedded_workflow_input_parameters(workflow: Workflow) -> list[dict]:
    """Start-node input parameters the embed run form has to collect.

    The embed page never receives the workflow definition (node configs can
    hold internal endpoints and credentials), but it cannot start a run without
    the required inputs. This projects only the public parameter metadata of the
    start node, in definition order, bounded so a malformed definition cannot
    produce an unbounded response.
    """
    definition = workflow.definition if isinstance(workflow.definition, dict) else {}
    nodes = definition.get("nodes")
    if not isinstance(nodes, list):
        return []

    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node.get("data")
        if not isinstance(data, dict):
            continue
        if data.get("type") not in {"user_input", "trigger"}:
            continue
        config = data.get("config")
        parameters = (
            config.get("parameters")
            if isinstance(config, dict) and isinstance(config.get("parameters"), list)
            else data.get("parameters")
        )
        if not isinstance(parameters, list):
            return []
        return [
            _embed_input_parameter(item)
            for item in parameters[:MAX_EMBED_INPUT_PARAMETERS]
            if isinstance(item, dict) and item.get("name")
        ]

    return []


def _embed_input_parameter(parameter: dict) -> dict:
    """Project one start-node parameter onto its public fields."""
    projected = {
        "name": str(parameter.get("name")),
        "type": str(parameter.get("type") or "text"),
        "required": bool(parameter.get("required", True)),
    }
    for key in ("label", "description"):
        value = parameter.get(key)
        if isinstance(value, str) and value:
            projected[key] = value
    if "default" in parameter:
        projected["default"] = parameter.get("default")
    options = parameter.get("options")
    if isinstance(options, list):
        projected["options"] = [str(option) for option in options]
    return projected


# ============ Workflow Embed Endpoints ============


@router.post("/workflows/{workflow_id}/upload/file")
async def embed_upload_workflow_file(
    workflow_id: UUID,
    request: Request,
    file: UploadFile = FastAPIFile(...),
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Upload a file for one embedded workflow and API key."""
    from app.api.v1.endpoints.upload import _store_uploaded_file

    user, api_key = auth_result
    await _get_embed_workflow(workflow_id, api_key, request, user=user, operation="run")
    return await _store_uploaded_file(
        request,
        file,
        "workflow-attachments",
        user,
        api_key=api_key,
        workflow_id=workflow_id,
    )


async def _resolve_embed_workflow_files(
    workflow: Workflow, api_key: APIKey, inputs: dict
):
    from app.models.asset import Asset, AssetStatus
    from app.services.asset_url_import import internal_storage_key

    assets = []

    for parameter in _embedded_workflow_input_parameters(workflow):
        if parameter["type"] not in {"file", "files", "image", "images"}:
            continue
        value = inputs.get(parameter["name"])
        if value is None:
            continue
        if isinstance(value, list) != (parameter["type"] in {"files", "images"}):
            raise BusinessError(msg_key="validation_error")
        for url in value if isinstance(value, list) else [value]:
            if not isinstance(url, str):
                raise BusinessError(msg_key="validation_error")
            key = await internal_storage_key(url)
            if not key or not key.startswith("workflow-attachments/"):
                continue
            asset = await Asset.filter(
                storage_key=key, status=AssetStatus.AVAILABLE
            ).first()
            if (
                asset is None
                or asset.provenance.get("upload_api_key_id") != str(api_key.id)
                or asset.provenance.get("upload_workflow_id") != str(workflow.id)
            ):
                raise BusinessError(msg_key="access_denied", status_code=403)
            assets.append(asset)
    return assets


@router.get("/workflows/{workflow_id}/info")
async def get_embed_workflow_info(
    workflow_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """Get workflow info for embed page."""
    user, api_key = auth_result
    workflow = await _get_embed_workflow(
        workflow_id, api_key, request, user=user, operation="view"
    )

    return success(
        data={
            "id": str(workflow.id),
            "name": workflow.name,
            "description": workflow.description,
            "icon": workflow.icon,
            "variables": workflow.variables or [],
            # The embed page has no definition editor, so it needs the start
            # node's input parameters to render the run form. Only the public
            # parameter metadata is projected; node configs stay server-side.
            "input_parameters": _embedded_workflow_input_parameters(workflow),
            "embed_config": workflow.embed_config or {},
        },
    )


@router.post("/workflows/{workflow_id}/run")
async def embed_run_workflow(
    workflow_id: UUID,
    request: Request,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
):
    """
    Run a workflow via embed.
    Returns run_id and stream_url for SSE streaming.
    """
    from app.models.workflow import RunStatus, WorkflowRun
    from app.tasks.workflow import run_workflow_task

    user, api_key = auth_result
    workflow = await _get_embed_workflow(
        workflow_id, api_key, request, user=user, operation="run"
    )

    body = await request.json()
    inputs = body.get("inputs", {})
    if not isinstance(inputs, dict):
        raise BusinessError(msg_key="validation_error")
    assets = await _resolve_embed_workflow_files(workflow, api_key, inputs)

    # The embed surface is its own entrypoint: grants bind to the embedded
    # resource, not to the API key owner or the workflow's configured trigger.
    from app.services.workflow.execution_origin import (
        ORIGIN_SNAPSHOT_KEY,
        embed_origin,
        origin_snapshot,
    )

    run = await WorkflowRun.create(
        workflow_id=workflow_id,
        trigger_type=workflow.trigger_type,
        triggered_by_id=user.id,
        # The exact credential travels with the run so the run's own history and
        # its SSE stream stay bound to this key, never merely to its owner.
        api_key_id=api_key.id,
        is_debug=False,
        status=RunStatus.PENDING,
        inputs=inputs,
        context_snapshot={
            ORIGIN_SNAPSHOT_KEY: origin_snapshot(embed_origin(workflow_id))
        },
    )
    if assets:
        from app.models.asset import AssetScopeType
        from app.services.asset import asset_service

        for asset in assets:
            await asset_service.get_or_create_ref(
                scope_type=AssetScopeType.WORKFLOW_RUN, scope_id=run.id, asset=asset
            )

    from app.services.observability_v2 import record_workflow_submission

    await record_workflow_submission(run, workflow)

    run_workflow_task.delay(
        run_id=str(run.id),
        workflow_id=str(workflow_id),
        inputs=inputs,
        user_id=str(user.id),
        team_id=str(workflow.team_id) if workflow.team_id else None,
    )

    await AuditLogService.log(
        user=user,
        action="run_workflow_embed",
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=workflow.name,
        operation="execute",
        status="success",
        request=request,
        api_key=api_key,
        metadata={
            "run_id": str(run.id),
            "source": "embed",
        },
    )

    return success(
        data={
            "run_id": str(run.id),
            "stream_url": f"/api/v1/workflows/runs/{run.id}/stream",
        },
    )


@router.get("/workflows/runs/{run_id}/stream")
async def embed_stream_workflow_run(
    run_id: UUID,
    from_sequence: int = 0,
    auth_result: tuple[User, APIKey] = Depends(get_embed_auth),
) -> StreamingResponse:
    """Stream workflow execution events via SSE for embed context.

    Bound to the exact embed credential that created the run: another key of
    the same owner cannot follow it. The embed publication and origin gate is
    enforced on the creation route.
    """
    from app.api.workflow_run_access import (
        api_key_may_read_run,
        run_not_found_error,
    )
    from app.models.workflow import WorkflowRun
    from app.services.workflow.stream import stream_to_sse

    user, api_key = auth_result

    run = await WorkflowRun.filter(id=run_id).first()
    if (
        not run
        or run.triggered_by_id != user.id
        or run.workflow_id is None
        or not api_key_may_read_run(run, api_key)
    ):
        raise run_not_found_error()
    await deps.check_api_key_workflow_access(api_key, run.workflow_id)

    async def event_generator():
        async for event in stream_to_sse(str(run_id), from_sequence):
            yield event

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
