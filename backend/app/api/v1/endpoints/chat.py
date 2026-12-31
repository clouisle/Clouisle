"""
Chat API endpoints for Agent conversations.
Provides streaming and non-streaming chat with AI agents.
"""

from __future__ import annotations
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import ast
import asyncio
import json
import logging
import time
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from app.models.api_key import APIKey

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from tortoise.expressions import F, Q
from tortoise.transactions import in_transaction

from app.api import deps
from app.api.chat_history_origin import (
    conversation_matches_origin,
    history_origin_filter,
    run_matches_origin,
)
from app.core.i18n import resolve_language, t
from app.models.asset import MessageAsset
from app.models.user import User, Team
from app.models.model import TeamModel
from app.models.user import TeamMember
from app.models.agent import (
    Agent,
    AgentKnowledgeBase,
    AgentVisibility,
    Conversation,
    Message,
    MessageRole,
    MessageRoundRole,
    MessageRoundStatus,
)

from app.schemas.agent import (
    ChatRequest,
    ChatResponse,
    FileUrl,
    ImageContent,
    MessageOut,
    public_tool_calls,
    MessageVersion,
    SwitchVersionRequest,
    RegenerateRequest,
    EditMessageRequest,
    AgentPublicOut,
    CreatorInfo,
    RunOut,
    RunStartOut,
    RunEventOut,
    RunInputCreate,
    RunAnswerCreate,
    WorkflowAssetRef,
)
from app.models.agent_run import AgentRun as _AgentRunModel
from app.models.agent_run import AgentRunStatus

from app.schemas.response import (
    Response,
    ResponseCode,
    BusinessError,
    success,
)
from app.llm.tools import tool_registry, NON_SELECTABLE_BUILTIN_TOOLS
from app.llm.types import ChatStreamChunk, Message as LLMChatMessage, ToolCall
from app.llm.token_counter import (
    count_message_tokens,
    count_tokens,
    count_tool_definition_tokens,
    serialize_tool_calls,
)
from app.core.timezone import now_utc
from app.services.chat_context import (
    build_model_messages,
)
from app.services.message_branching import (
    activate_conversation_branch,
    find_descendant_branch_from,
    get_last_active_canonical_message,
    get_prefix_path_before,
    get_version_count as get_branch_version_count,
    get_version_root_id,
)
from app.services.asset import asset_service
from app.utils.tool_output import unwrap_persisted_display

from app.api.v1.endpoints.chat_helpers.asset_tools import (
    asset_tool_display_names,
    build_asset_tools,
    asset_tool_names_for_agent,
    model_supports_multimodal_input,
)
from app.api.v1.endpoints.chat_helpers.model_utils import get_model_capabilities
from app.api.v1.endpoints.chat_rag import (
    perform_rag_retrieval,
    aggregate_rag_contexts,
)
from app.api.v1.endpoints.chat_sse import (
    build_tool_call_sse_event,
)


router = APIRouter()
logger = logging.getLogger(__name__)
GENERIC_STREAM_ERROR_KEY = "unknown_error"
AUTO_RAG_HISTORY_LIMIT = 6
AUDIT_MESSAGE_CONTENT_PREVIEW_LENGTH = 500


def _calculate_model_usage(
    *,
    messages: list[dict[str, Any]],
    content: str | None,
    reasoning_content: str | None,
    tool_calls: list[Any] | None,
    tools: list[Any] | None,
    usage: Any | None,
    model_id: str | None,
    provider: str | None,
) -> tuple[int, int, int, int, int]:
    """Prefer provider totals and estimate only when they are unavailable.

    Returns (prompt, completion, cache_read, cache_creation, total_input).
    """
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    cache_read_tokens = int(getattr(usage, "cache_read_tokens", 0) or 0)
    cache_creation_tokens = int(getattr(usage, "cache_creation_tokens", 0) or 0)
    total_input_tokens = int(getattr(usage, "total_input_tokens", 0) or prompt_tokens)
    if prompt_tokens or completion_tokens:
        return (
            prompt_tokens,
            completion_tokens,
            cache_read_tokens,
            cache_creation_tokens,
            total_input_tokens,
        )

    estimated_prompt_tokens = count_message_tokens(
        messages, model_id, provider, include_tool_calls=True
    ) + count_tool_definition_tokens(tools, model_id, provider)
    estimated_completion_tokens = count_tokens(
        content or "", model_id, provider
    ) + count_tokens(reasoning_content or "", model_id, provider)
    if tool_calls:
        estimated_completion_tokens += count_tokens(
            serialize_tool_calls(tool_calls), model_id, provider
        )

    return (
        estimated_prompt_tokens,
        estimated_completion_tokens,
        cache_read_tokens,
        cache_creation_tokens,
        estimated_prompt_tokens,
    )


async def _resolve_message_assets(
    *,
    attachments: list[Any],
    agent: Agent,
    user: User,
    conversation_id: UUID | None = None,
    api_key: Any = None,
) -> list[tuple[Any, str, int]]:
    """Authorize attachments and bind each Asset to this conversation."""
    from app.models.asset import AssetScopeType
    from app.services.asset import asset_service
    from app.services.asset_access import (
        authorize_asset_for_scope,
        resolve_authorized_asset_ref,
    )

    team_id = UUID(str(agent.team_id)) if agent.team_id else None
    scope_type = AssetScopeType.CONVERSATION
    resolved_assets: list[tuple[Any, str, int]] = []
    for position, attachment in enumerate(attachments):
        asset_id = (
            attachment
            if isinstance(attachment, UUID)
            else (
                attachment.get("asset_id")
                if isinstance(attachment, dict)
                else getattr(attachment, "asset_id", None)
            )
        )
        asset_ref = (
            attachment.get("asset_ref")
            if isinstance(attachment, dict)
            else getattr(attachment, "asset_ref", None)
        )
        if asset_id is None and not asset_ref:
            continue
        if conversation_id is None:
            raise BusinessError(
                code=ResponseCode.PERMISSION_DENIED,
                msg_key="access_denied",
                status_code=403,
            )

        if asset_ref:
            asset = await resolve_authorized_asset_ref(
                asset_ref,
                scope_type=scope_type,
                scope_id=conversation_id,
                user=user,
                api_key=api_key,
                expected_team_id=team_id,
                enforce_history_origin=True,
            )
            if asset_id is not None and asset.id != asset_id:
                raise BusinessError(
                    code=ResponseCode.PERMISSION_DENIED,
                    msg_key="access_denied",
                    status_code=403,
                )
        else:
            asset = await authorize_asset_for_scope(
                asset_id,
                scope_type=scope_type,
                scope_id=conversation_id,
                user=user,
                api_key=api_key,
                expected_team_id=team_id,
                enforce_history_origin=True,
            )
            binding = await asset_service.get_or_create_ref(
                scope_type=scope_type,
                scope_id=conversation_id,
                asset=asset,
            )
            if isinstance(attachment, dict):
                attachment["asset_ref"] = binding.ref
            elif not isinstance(attachment, UUID) and hasattr(attachment, "asset_ref"):
                attachment.asset_ref = binding.ref

        resolved_assets.append(
            (asset, "selected_reference" if asset_ref else "attachment", position)
        )
    return resolved_assets


async def _resolve_workflow_asset_refs(
    *,
    references: list[WorkflowAssetRef],
    agent: Agent,
    user: User,
    api_key: Any,
) -> list[Any]:
    """Authorize source-run refs before importing Assets into this chat."""
    from app.models.asset import AssetScopeType
    from app.services.asset_access import resolve_authorized_asset_ref

    team_id = UUID(str(agent.team_id)) if agent.team_id else None
    assets: list[Any] = []
    seen_refs: set[tuple[UUID, str]] = set()
    seen_assets: set[UUID] = set()

    for reference in references:
        key = (reference.workflow_run_id, reference.ref)
        if key in seen_refs:
            continue
        seen_refs.add(key)
        asset = await resolve_authorized_asset_ref(
            reference.ref,
            scope_type=AssetScopeType.WORKFLOW_RUN,
            scope_id=reference.workflow_run_id,
            user=user,
            api_key=api_key,
            expected_team_id=team_id,
            enforce_history_origin=True,
        )
        if asset.id not in seen_assets:
            assets.append(asset)
            seen_assets.add(asset.id)

    return assets


async def _bind_workflow_assets_to_conversation(
    *,
    assets: list[Any],
    conversation_id: UUID,
    existing_asset_ids: set[UUID],
    first_position: int,
    user: User,
    api_key: Any,
    expected_team_id: UUID | None,
) -> tuple[list[ImageContent], list[FileUrl], list[tuple[Any, str, int]]]:
    """Create conversation refs and chat payloads for authorized workflow Assets."""
    from app.models.asset import AssetScopeType
    from app.services.asset_access import authorize_asset_for_scope

    images: list[ImageContent] = []
    files: list[FileUrl] = []
    links: list[tuple[Any, str, int]] = []
    position = first_position
    seen = set(existing_asset_ids)

    for asset in assets:
        if asset.id in seen:
            continue
        seen.add(asset.id)
        asset = await authorize_asset_for_scope(
            asset.id,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation_id,
            user=user,
            api_key=api_key,
            expected_team_id=expected_team_id,
            enforce_history_origin=True,
        )
        binding = await asset_service.get_or_create_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation_id,
            asset=asset,
        )
        asset_url = f"/api/v1/upload/files/{quote(asset.storage_key, safe='/')}"
        if asset.content_type.lower().startswith("image/"):
            images.append(
                ImageContent(
                    asset_id=asset.id,
                    asset_ref=binding.ref,
                    url=asset_url,
                )
            )
        else:
            files.append(
                FileUrl(
                    asset_id=asset.id,
                    asset_ref=binding.ref,
                    filename=asset.display_filename,
                    url=asset_url,
                    size=asset.size,
                    mime_type=asset.content_type,
                )
            )
        links.append((asset, "selected_reference", position))
        position += 1

    return images, files, links


@asynccontextmanager
async def _message_asset_transaction(
    has_assets: bool,
) -> AsyncIterator[None]:
    """Keep a persisted message and its Asset links atomic."""
    if not has_assets or MessageAsset._meta.default_connection is None:
        yield
        return
    async with in_transaction():
        yield


async def _attach_message_assets(
    *,
    message_id: UUID,
    assets: list[tuple[Any, str, int]],
) -> None:
    """Persist already-authorized durable Asset links for a user message."""
    for asset, role, position in assets:
        await asset_service.attach_to_message(
            asset=asset,
            message_id=message_id,
            role=role,
            position=position,
        )


def _message_content_audit_preview(content: str) -> dict[str, Any]:
    return {
        "content_preview": content[:AUDIT_MESSAGE_CONTENT_PREVIEW_LENGTH],
        "content_length": len(content),
        "truncated": len(content) > AUDIT_MESSAGE_CONTENT_PREVIEW_LENGTH,
    }


def _is_model_stream_activity(chunk: ChatStreamChunk) -> bool:
    delta = chunk.delta
    return bool(
        delta.content
        or delta.reasoning_content
        or delta.tool_calls
        or delta.tool_call_starts
        or delta.stream_activity
        or chunk.finish_reason
    )


def _build_tool_call_start_sse_events(
    tool_calls: list[ToolCall] | None,
    display_names: dict[str, str],
) -> list[str]:
    events: list[str] = []
    for tool_call in tool_calls or []:
        tool_name = tool_call.function.name
        if not tool_name:
            continue
        events.append(
            build_tool_call_sse_event(
                tool_call_id=tool_call.id,
                tool_name=tool_name,
                tool_display_name=display_names.get(tool_name, tool_name),
                arguments={},
            )
        )
    return events


def _extract_llm_error_message(error: Exception) -> str:
    message = getattr(error, "message", None) or str(error)
    marker = " - "
    if marker in message:
        payload_text = message.split(marker, 1)[1]
        try:
            payload = ast.literal_eval(payload_text)
        except (SyntaxError, ValueError):
            return message
        provider_message = payload.get("error", {}).get("message")
        if isinstance(provider_message, str) and provider_message:
            return provider_message
    return message


def _format_llm_error_message(error: Exception) -> str:
    message = _extract_llm_error_message(error)
    if not message:
        return t("model_call_failed")
    return t("model_service_request_failed", message=message)


async def check_agent_chat_access(agent_id: UUID, user: User) -> Agent:
    """Check if user can chat with the agent."""
    agent = (
        await Agent.filter(id=agent_id).prefetch_related("team", "created_by").first()
    )

    if not agent:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    from app.services.colsland_bot import is_colsland_bot_agent

    if is_colsland_bot_agent(agent):
        if agent.created_by_id != user.id:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        return agent

    if agent.visibility == AgentVisibility.PRIVATE:
        if (
            agent.created_by
            and agent.created_by.id != user.id
            and not user.is_superuser
        ):
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        if not agent.created_by and not user.is_superuser:
            if not agent.team_id:
                raise BusinessError(
                    code=ResponseCode.AGENT_ACCESS_DENIED,
                    msg_key="agent_access_denied",
                    status_code=403,
                )
            is_member = await TeamMember.filter(
                team_id=agent.team_id, user_id=user.id
            ).exists()
            if not is_member:
                raise BusinessError(
                    code=ResponseCode.AGENT_ACCESS_DENIED,
                    msg_key="agent_access_denied",
                    status_code=403,
                )
    elif not user.is_superuser:
        if not agent.team_id:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        is_member = await TeamMember.filter(
            team_id=agent.team_id, user_id=user.id
        ).exists()
        if not is_member:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )

    return agent


async def get_public_agent(agent_id: UUID, user: User | None = None) -> Agent:
    """
    Get agent for chat page.
    - Must be logged in to access any agent
    - Private agents: creator only
    - Team/public agents: team members only
    """
    # Must be logged in
    if not user:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="not_authenticated",
            status_code=401,
        )

    agent = (
        await Agent.filter(id=agent_id).prefetch_related("team", "created_by").first()
    )

    if not agent:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    from app.services.colsland_bot import is_colsland_bot_agent

    if is_colsland_bot_agent(agent):
        if agent.created_by_id != user.id:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        return agent

    if agent.visibility == AgentVisibility.PRIVATE:
        if (
            agent.created_by
            and agent.created_by.id != user.id
            and not user.is_superuser
        ):
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        if not agent.created_by and not user.is_superuser:
            if not agent.team_id:
                raise BusinessError(
                    code=ResponseCode.AGENT_ACCESS_DENIED,
                    msg_key="agent_access_denied",
                    status_code=403,
                )
            is_member = await TeamMember.filter(
                team_id=agent.team_id, user_id=user.id
            ).exists()
            if not is_member:
                raise BusinessError(
                    code=ResponseCode.AGENT_ACCESS_DENIED,
                    msg_key="agent_access_denied",
                    status_code=403,
                )
    elif not user.is_superuser:
        if not agent.team_id:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        is_member = await TeamMember.filter(
            team_id=agent.team_id, user_id=user.id
        ).exists()
        if not is_member:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )

    return agent


async def get_or_create_conversation(
    agent: Agent,
    user: User,
    conversation_id: UUID | None,
    variables: dict,
    api_key: Any = None,
) -> Conversation:
    """Get the caller's conversation for this chat surface, or create one.

    A conversation belongs to the surface that created it: the platform chat
    (``api_key=None``) or one API key. Continuing a conversation is scoped the
    same way, so a key cannot append to a JWT session and a JWT session cannot
    append to a key's.
    """
    if conversation_id:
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

    # Personal Colsland Bot behaves like a single continuous IM thread.
    from app.services.colsland_bot import is_colsland_bot_agent

    if api_key is None and is_colsland_bot_agent(agent):
        from app.models.colsland import ColslandBot

        async with in_transaction() as conn:
            # Lock the user's 1:1 ColslandBot row so concurrent first sends
            # cannot create duplicate Bot conversation threads.
            await (
                ColslandBot.filter(agent_id=agent.id, user_id=user.id)
                .using_db(conn)
                .select_for_update()
                .first()
            )
            existing_conversation = (
                await Conversation.filter(
                    agent_id=agent.id,
                    user=user,
                    api_key_id__isnull=True,
                    is_internal_worker=False,
                )
                .using_db(conn)
                .order_by("-updated_at")
                .first()
            )
            if existing_conversation is not None:
                return existing_conversation
            conversation = await Conversation.create(
                agent=agent,
                user=user,
                variables=variables,
                api_key_id=None,
                is_internal_worker=False,
                using_db=conn,
            )
    else:
        # Create new conversation
        conversation = await Conversation.create(
            agent=agent,
            user=user,
            variables=variables,
            api_key_id=getattr(api_key, "id", None),
        )

    # Update agent stats atomically to prevent race conditions
    await Agent.filter(id=agent.id).update(
        conversation_count=F("conversation_count") + 1
    )

    # Update team stats
    team_id = getattr(agent, "team_id", None)
    if team_id is None:
        team = getattr(agent, "team", None)
        team_id = getattr(team, "id", None)
    if team_id:
        await Team.filter(id=team_id).update(
            total_conversations=F("total_conversations") + 1
        )

    return conversation


async def get_next_user_branch_parent_id(conversation: Conversation) -> UUID | None:
    last_message = await get_last_active_canonical_message(conversation.id)
    return last_message.id if last_message else None


async def update_message_stats(agent: Agent, token_usage: dict | None = None):
    """
    Update cumulative statistics for agent and team when a message is created.

    Args:
        agent: The agent
        token_usage: Token usage dict with 'prompt' and 'completion' keys
    """
    # Calculate total tokens
    total_tokens = 0
    if token_usage:
        total_tokens = (token_usage.get("prompt", 0) or 0) + (
            token_usage.get("completion", 0) or 0
        )

    # Update agent stats atomically
    await Agent.filter(id=agent.id).update(
        message_count=F("message_count") + 1,
        total_tokens=F("total_tokens") + total_tokens,
    )

    # Update team stats atomically
    team_id = getattr(agent, "team_id", None)
    if team_id is None:
        team = getattr(agent, "team", None)
        team_id = getattr(team, "id", None)
    if team_id:
        await Team.filter(id=team_id).update(
            total_messages=F("total_messages") + 1,
            total_tokens=F("total_tokens") + total_tokens,
        )


async def build_round_steps_map(
    messages: list[Message],
) -> dict[UUID, list[dict[str, Any]]]:
    """Group non-canonical round messages under their round_id for response payloads."""
    round_ids = {
        message.round_id
        for message in messages
        if message.round_id and message.is_round_canonical
    }
    if not round_ids:
        return {}

    step_messages = (
        await Message.filter(
            conversation_id=messages[0].conversation_id,
            is_active=True,
            round_id__in=list(round_ids),
            is_round_canonical=False,
        )
        .order_by("created_at", "round_index")
        .all()
    )

    grouped: dict[UUID, list[dict[str, Any]]] = {}
    for step in step_messages:
        if step.round_id:
            grouped.setdefault(step.round_id, []).append(
                {
                    "id": step.id,
                    "role": step.role.value,
                    "content": (
                        unwrap_persisted_display(step.content)
                        if step.role == MessageRole.TOOL
                        else step.content
                    ),
                    "tool_calls": public_tool_calls(step.tool_calls),
                    "tool_call_id": step.tool_call_id,
                    "tool_name": step.tool_name,
                    "reasoning_content": step.reasoning_content,
                    "model_used": step.model_used,
                    "token_usage": step.token_usage,
                    "duration_ms": step.duration_ms,
                    "is_manually_stopped": step.is_manually_stopped,
                    "rag_context": step.rag_context,
                    "created_at": step.created_at,
                    "round_id": step.round_id,
                    "round_index": step.round_index,
                    "round_role": step.round_role.value if step.round_role else None,
                    "is_round_canonical": step.is_round_canonical,
                    "iteration_index": step.iteration_index,
                    "round_status": step.round_status.value
                    if step.round_status
                    else None,
                }
            )
    return grouped


async def build_message_round_payloads(
    messages: list[Message],
    *,
    include_error_detail: bool = False,
) -> list[dict[str, Any]]:
    """Serialize canonical round messages with nested non-canonical step payloads."""
    steps_by_round = await build_round_steps_map(messages)
    final_rounds = {
        str(message.id): str(message.round_id)
        for message in messages
        if message.is_round_canonical
        and message.round_role == MessageRoundRole.ASSISTANT_FINAL
    }
    agent_run_ids = list(
        {
            run_id
            for message in messages
            if message.is_round_canonical
            and message.round_role == MessageRoundRole.ASSISTANT_FINAL
            and (run_id := getattr(message, "agent_run_id", None)) is not None
        }
    )
    events_by_message: dict[str, list[dict[str, Any]]] = {}
    run_id_by_message: dict[str, str] = {}
    latest_outcome_by_message: dict[str, tuple[str, Any, Any]] = {}
    failed_by_message: dict[str, tuple[str | None, str | None, str | None]] = {}
    if final_rounds:
        canonical_runs = await (
            _AgentRunModel.filter(canonical_message_id__in=list(final_rounds))
            .annotate(compression_events=F("worker_payload__compression_events"))
            .values(
                "id",
                "canonical_message_id",
                "active_round_id",
                "compression_events",
                "status",
                "error_code",
                "error_message",
                "error_detail",
                "finished_at",
            )
        )
        runs: list[dict[str, Any]] = list(canonical_runs)
        if agent_run_ids:
            seen_run_ids = {run.get("id") for run in runs if run.get("id") is not None}
            linked_runs = await (
                _AgentRunModel.filter(id__in=agent_run_ids)
                .annotate(compression_events=F("worker_payload__compression_events"))
                .values(
                    "id",
                    "canonical_message_id",
                    "active_round_id",
                    "compression_events",
                    "status",
                    "error_code",
                    "error_message",
                    "error_detail",
                    "finished_at",
                )
            )
            for run in linked_runs:
                run_id_val = run.get("id")
                if run_id_val is None or run_id_val not in seen_run_ids:
                    if run_id_val is not None:
                        seen_run_ids.add(run_id_val)
                    runs.append(run)

        latest_run: dict[str, tuple[str, str]] = {}
        latest_failed: dict[str, tuple[str, str | None, str | None, str | None]] = {}
        for run in runs:
            msg_key = str(run["canonical_message_id"])
            finished_at = str(run.get("finished_at") or "")
            if run.get("id"):
                prev_run = latest_run.get(msg_key)
                if prev_run is None or finished_at >= prev_run[0]:
                    latest_run[msg_key] = (finished_at, str(run["id"]))
            run_status = getattr(run.get("status"), "value", run.get("status"))
            run_error = run.get("error_message")
            run_error_code = run.get("error_code")
            run_error_detail = run.get("error_detail")
            prev_outcome = latest_outcome_by_message.get(msg_key)
            if prev_outcome is None or finished_at >= prev_outcome[0]:
                latest_outcome_by_message[msg_key] = (
                    finished_at,
                    run_status,
                    run_error_code,
                )
            if run_status in {
                AgentRunStatus.FAILED.value,
                AgentRunStatus.INTERRUPTED.value,
            } and (run_error or run_error_code or run_error_detail):
                previous = latest_failed.get(msg_key)
                if previous is None or finished_at >= previous[0]:
                    latest_failed[msg_key] = (
                        finished_at,
                        str(run_error) if run_error else None,
                        str(run_error_code) if run_error_code else None,
                        str(run_error_detail) if run_error_detail else None,
                    )
        run_id_by_message = {key: value[1] for key, value in latest_run.items()}
        for message in messages:
            if (
                message.is_round_canonical
                and message.round_role == MessageRoundRole.ASSISTANT_FINAL
                and getattr(message, "agent_run_id", None) is not None
            ):
                run_id_by_message.setdefault(str(message.id), str(message.agent_run_id))
        failed_by_message = {
            key: (value[1], value[2], value[3]) for key, value in latest_failed.items()
        }
        for run in runs:
            compression_events = run.get("compression_events") or []
            if isinstance(compression_events, str):
                try:
                    compression_events = json.loads(compression_events)
                except (TypeError, ValueError):
                    compression_events = []
            if not isinstance(compression_events, list):
                continue
            for event in compression_events:
                if not isinstance(event, dict):
                    continue
                event_msg_id = event.get("message_id")
                event_round_id = event.get("round_id")
                if (
                    isinstance(event_msg_id, str)
                    and event_msg_id in final_rounds
                    and event_round_id == final_rounds[event_msg_id]
                ):
                    events_by_message.setdefault(event_msg_id, []).append(event)
    payloads: list[dict[str, Any]] = []
    for message in messages:
        if message.round_id and not message.is_round_canonical:
            continue
        msg_data = MessageOut.model_validate(message).model_dump()
        msg_id = getattr(message, "id", None)
        if message.round_id and message.round_role == MessageRoundRole.ASSISTANT_FINAL:
            msg_data["steps"] = steps_by_round.get(message.round_id)
            if msg_id is not None and str(msg_id) in events_by_message:
                msg_data["compression_events"] = events_by_message[str(msg_id)]
        if msg_id is not None and str(msg_id) in run_id_by_message:
            msg_data["run_id"] = run_id_by_message[str(msg_id)]
        if getattr(message, "round_status", None) == MessageRoundStatus.COMPLETED:
            is_truncated = bool(getattr(message, "is_output_truncated", False))
            if (
                not is_truncated
                and msg_id is not None
                and str(msg_id) in latest_outcome_by_message
            ):
                _, latest_status, latest_error_code = latest_outcome_by_message[
                    str(msg_id)
                ]
                is_truncated = (
                    latest_status == AgentRunStatus.COMPLETED.value
                    and latest_error_code == "output_truncated"
                )
            if is_truncated:
                msg_data["round_status"] = "output_truncated"
        if (
            getattr(message, "round_status", None) == MessageRoundStatus.ERROR
            and msg_id is not None
            and str(msg_id) in failed_by_message
        ):
            run_error, run_error_code, run_error_detail = failed_by_message[str(msg_id)]
            if run_error:
                msg_data["error_message"] = run_error
            if run_error_code:
                msg_data["error_code"] = run_error_code
            if include_error_detail and run_error_detail:
                msg_data["error_detail"] = run_error_detail
        payloads.append(msg_data)
    return payloads


def append_round_history_entry(
    history: list[dict[str, Any]],
    *,
    role: str,
    content: str,
    round_id: UUID,
    round_index: int,
    round_role: str,
    is_round_canonical: bool,
    iteration_index: int | None = None,
    round_status: str | None = None,
    reasoning_content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    provider_parts: list[dict[str, Any]] | None = None,
    tool_call_id: str | None = None,
    tool_name: str | None = None,
) -> None:
    entry: dict[str, Any] = {
        "role": role,
        "content": content,
        "round_id": str(round_id),
        "round_index": round_index,
        "round_role": round_role,
        "is_round_canonical": is_round_canonical,
    }
    if iteration_index is not None:
        entry["iteration_index"] = iteration_index
    if round_status is not None:
        entry["round_status"] = round_status
    if reasoning_content is not None:
        entry["reasoning_content"] = reasoning_content
    if tool_calls is not None:
        entry["tool_calls"] = tool_calls
    if provider_parts is not None:
        entry["provider_parts"] = provider_parts
    if tool_call_id is not None:
        entry["tool_call_id"] = tool_call_id
    if tool_name is not None:
        entry["tool_name"] = tool_name
    history.append(entry)


async def build_messages(
    agent: Agent,
    conversation: Conversation,
    user_message: str,
    file_content: str | None = None,
    user_locale: str | None = None,
    history_override: list[Any] | None = None,
    current_images: list[Any] | None = None,
    model_config: Any = None,
    input_capabilities: Any = None,
    current_user_message_id: UUID | None = None,
) -> list[LLMChatMessage]:
    """Build message list for LLM call."""
    return await build_model_messages(
        agent=agent,
        conversation=conversation,
        user_message=user_message,
        file_content=file_content,
        user_locale=user_locale,
        history_override=history_override,
        current_images=current_images,
        model_config=model_config,
        input_capabilities=input_capabilities,
        current_user_message_id=current_user_message_id,
    )


async def get_model_identifier(agent: Agent) -> str | None:
    """Get the database UUID of the agent's bound model, if any."""
    if not getattr(agent, "model_id", None):
        return None

    team_model = (
        await TeamModel.filter(id=agent.model_id).prefetch_related("model").first()
    )
    if team_model and getattr(team_model, "model", None):
        return str(team_model.model.id)

    return None


async def get_agent_chat_model(agent: Agent) -> TeamModel | None:
    """Get the chat TeamModel for an agent.

    Kept as a backward-compatible seam for tests that inject a fake TeamModel.
    Production code resolves the full chat model (including the global default)
    via ``resolve_agent_chat_model``.
    """
    if not getattr(agent, "model_id", None):
        return None

    return await TeamModel.filter(id=agent.model_id).prefetch_related("model").first()


def get_round_terminal_status(
    *,
    completed: bool,
    manually_stopped: bool = False,
    max_iterations_reached: bool = False,
    errored: bool = False,
) -> MessageRoundStatus:
    if manually_stopped:
        return MessageRoundStatus.MANUALLY_STOPPED
    if max_iterations_reached:
        return MessageRoundStatus.MAX_ITERATIONS_REACHED
    if errored:
        return MessageRoundStatus.ERROR
    if completed:
        return MessageRoundStatus.COMPLETED
    return MessageRoundStatus.ERROR


def build_max_iterations_terminal_content(user_locale: str | None = None) -> str:
    from app.core.i18n import resolve_language_sync

    effective_locale = resolve_language_sync(user_locale)
    return t("chat_max_iterations_reached", lang=effective_locale)


async def round_has_persisted_trace(message: Message | None) -> bool:
    if message is None or message.round_id is None:
        return False
    return await Message.filter(
        conversation_id=message.conversation_id,
        round_id=message.round_id,
        is_round_canonical=False,
    ).exists()


def _first_token_ms(start_time: float, first_token_time: float | None) -> int | None:
    if first_token_time is None:
        return None
    return int((first_token_time - start_time) * 1000)


async def persist_partial_round_error(
    message: Message | None,
    *,
    content: str,
    reasoning: str,
    model_used: str | None,
    start_time: float,
    first_token_time: float | None = None,
    fallback_content: str | None = None,
) -> bool:
    if message is None:
        return False

    has_progress = bool(content or reasoning)
    if not has_progress:
        has_progress = await round_has_persisted_trace(message)
    if not has_progress and not fallback_content:
        return False

    final_content: str
    if content:
        final_content = content
    elif fallback_content:
        final_content = fallback_content
    else:
        final_content = ""
    message.content = final_content
    message.reasoning_content = reasoning if reasoning else None  # type: ignore[assignment]
    message.model_used = model_used  # type: ignore[assignment]
    message.model_used = model_used
    message.duration_ms = int((time.time() - start_time) * 1000)
    message.first_token_ms = _first_token_ms(start_time, first_token_time)
    message.is_manually_stopped = False
    message.round_status = MessageRoundStatus.ERROR
    message.created_at = now_utc()
    await message.save()
    return True


async def get_agent_tools(
    agent: Agent,
    user_id: UUID | str | None = None,
    *,
    is_internal_worker: bool = False,
) -> list[dict]:
    """
    Get tools configured for the agent.

    Returns OpenAI-compatible tool definitions.
    Automatically includes knowledge_search tool if agent has knowledge bases and rag_mode is 'agentic'.
    Automatically includes memory tools if agent has enable_memory=True.
    """
    from app.models.tool import Tool
    from app.models.agent import RAGMode
    from app.llm.tools.memory_tools import get_memory_tools

    tools_config = list(
        agent.tools_config or []
    )  # Make a copy to avoid modifying original
    openai_tools: list[dict] = []
    seen_tool_names: set[str] = set()

    def append_openai_tool(tool_def: dict) -> None:
        function_name = (
            tool_def.get("function", {}).get("name")
            if isinstance(tool_def, dict)
            else None
        )
        if not function_name or function_name in seen_tool_names:
            return
        openai_tools.append(tool_def)
        seen_tool_names.add(function_name)

    # Expose the interactive question tool only when enabled for this agent.
    if getattr(agent, "enable_user_input_request", False):
        for builtin_tool in tool_registry.to_openai_tools(["ask_user"]):
            append_openai_tool(builtin_tool)

    # Add memory tools if enabled
    if agent.enable_memory:
        memory_tools = get_memory_tools()
        memory_config = agent.memory_config or {}
        auto_extract = memory_config.get("auto_extract", True)

        for tool in memory_tools:
            # Memory reads remain available in agentic mode; auto_extract only gates writes.
            if not auto_extract and tool["name"] not in {
                "search_memory",
                "get_memory_subgraph",
            }:
                continue

            # Convert Claude format (input_schema) to OpenAI format (parameters)
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool["description"],
                        "parameters": tool["input_schema"],
                    },
                }
            )
            logger.debug(f"Added memory tool: {tool['name']}")

        logger.info(
            f"Memory tools enabled: auto_extract={auto_extract}, tools_count={len([t for t in openai_tools if 'memory' in t['function']['name']])}"
        )

    # Add knowledge_search tool only for agentic RAG mode (or personal Colsland Bots)
    from app.services.colsland_bot import is_colsland_bot_agent

    if is_colsland_bot_agent(agent):
        if not is_internal_worker:
            from app.services.colsland_bot_coordinator_tools import (
                get_coordinator_tools_openai,
            )
            from app.services.colsland_bot_kb import build_colsland_bot_kb_tools
            from app.services.colsland_bot_tools import (
                build_colsland_bot_l1_builtin_tools,
            )

            for coord_tool in get_coordinator_tools_openai():
                append_openai_tool(coord_tool)
            for fast_builtin in build_colsland_bot_l1_builtin_tools():
                append_openai_tool(fast_builtin)
            for bot_kb_tool in await build_colsland_bot_kb_tools(
                agent, user_id=user_id
            ):
                append_openai_tool(bot_kb_tool)
            # L1 Coordinator stays strictly free of heavy/stateful tools: return
            # immediately so asset, media, sandbox, or platform tools never leak in.
            return openai_tools
        else:
            from app.services.colsland_bot_kb import build_colsland_bot_kb_tools
            from app.services.colsland_bot_platform_tools import (
                build_colsland_bot_platform_tools,
            )
            from app.services.colsland_bot_tools import (
                build_colsland_bot_builtin_tools,
                build_colsland_bot_discoverable_tools,
            )

            for bot_kb_tool in await build_colsland_bot_kb_tools(
                agent, user_id=user_id
            ):
                append_openai_tool(bot_kb_tool)
            for bot_builtin in await build_colsland_bot_builtin_tools():
                append_openai_tool(bot_builtin)
            for bot_discoverable in await build_colsland_bot_discoverable_tools(
                agent, user_id=user_id
            ):
                append_openai_tool(bot_discoverable)
            for bot_platform_tool in await build_colsland_bot_platform_tools(
                agent, user_id=user_id
            ):
                append_openai_tool(bot_platform_tool)
    elif agent.rag_mode == RAGMode.AGENTIC:
        kb_associations = await AgentKnowledgeBase.filter(
            agent_id=agent.id
        ).prefetch_related("knowledge_base")
        if kb_associations:
            kb_info = []
            for akb in kb_associations:
                kb = akb.knowledge_base
                kb_desc = f"「{kb.name}」"
                if kb.description:
                    kb_desc += f": {kb.description}"
                kb_info.append(kb_desc)
            kb_list = "\n".join(f"- {info}" for info in kb_info)

            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": "knowledge_search",
                        "description": f"""Search internal knowledge bases for information. Available knowledge bases:
{kb_list}

CRITICAL RULES:
1. When you encounter ANY information you don't know or are uncertain about, ALWAYS search the knowledge base FIRST before responding.
2. NEVER say "I don't know" or "I don't have that information" without searching first.
3. NEVER ask the user for more details if you can try searching with the available keywords.
4. For vague or incomplete questions, extract whatever keywords you can and search anyway.
5. If the first search doesn't find results, try different keywords or broader terms.

Examples of when to search:
- User mentions a name, place, product, or event you don't recognize → SEARCH IT
- User asks about company/organization info → SEARCH IT
- User references something from a previous conversation you don't have context for → SEARCH IT
- User asks "what about X" or "tell me about X" → SEARCH IT""",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "Search keywords extracted from the user's message. Use nouns, names, and key phrases. For vague questions, use the most specific terms available.",
                                }
                            },
                            "required": ["query"],
                        },
                    },
                }
            )

    supports_multimodal = True
    if getattr(agent, "enable_attachments", False):
        try:
            from app.api.v1.endpoints.chat_helpers.model_utils import (
                resolve_agent_chat_model,
            )

            chat_model = await resolve_agent_chat_model(agent)
            supports_multimodal = model_supports_multimodal_input(
                getattr(chat_model, "model", None)
            )
        except Exception:
            supports_multimodal = True

    enabled_asset_tools = asset_tool_names_for_agent(
        agent, supports_multimodal=supports_multimodal
    )
    for asset_tool in build_asset_tools():
        if asset_tool["function"]["name"] in enabled_asset_tools:
            append_openai_tool(asset_tool)

    if agent.enable_image_generation:
        for builtin_tool in tool_registry.to_openai_tools(["generate_image"]):
            append_openai_tool(builtin_tool)

    if agent.enable_video_generation:
        for builtin_tool in tool_registry.to_openai_tools(["generate_video"]):
            append_openai_tool(builtin_tool)

    for config in tools_config:
        tool_type = config.get("type")

        if tool_type == "builtin":
            tool_name = config.get("name")
            # Feature-switch tools are never user-selectable.
            if tool_name and tool_name not in NON_SELECTABLE_BUILTIN_TOOLS:
                builtin_tools = tool_registry.to_openai_tools([tool_name])
                sandbox_tools = tool_registry.to_openai_sandbox_tools([tool_name])
                for builtin_tool in [*builtin_tools, *sandbox_tools]:
                    append_openai_tool(builtin_tool)
        elif tool_type == "custom":
            tool_id = config.get("tool_id")
            if tool_id:
                # Get custom tool from database
                custom_tool = await Tool.filter(id=tool_id, is_enabled=True).first()
                if custom_tool:
                    # Convert parameters to JSON Schema format
                    properties = {}
                    required = []
                    for param in custom_tool.parameters:
                        param_name = param.get("name")
                        properties[param_name] = {
                            "type": param.get("type", "string"),
                            "description": param.get("description", ""),
                        }
                        if param.get("required"):
                            required.append(param_name)

                    openai_tools.append(
                        {
                            "type": "function",
                            "function": {
                                "name": f"custom_{custom_tool.name}",
                                "description": custom_tool.description,
                                "parameters": {
                                    "type": "object",
                                    "properties": properties,
                                    "required": required,
                                },
                            },
                        }
                    )

        elif tool_type == "skill":
            from app.services.skill import SkillService

            skill_id = config.get("skill_id")
            if skill_id and agent.team_id:
                try:
                    skill = await SkillService.get_skill_for_team(
                        skill_id,
                        agent.team_id,
                        enabled_only=True,
                    )
                    append_openai_tool(
                        SkillService.to_tool_info(skill).to_openai_schema()
                    )
                    from app.api.v1.endpoints.chat_helpers.tool_utils import (
                        SKILL_SANDBOX_TOOLS,
                    )

                    for sandbox_tool in tool_registry.to_openai_sandbox_tools(
                        SKILL_SANDBOX_TOOLS
                    ):
                        append_openai_tool(sandbox_tool)
                except Exception as e:
                    logger.warning("Failed to get skill tool %s: %s", skill_id, e)

        elif tool_type == "mcp":
            # MCP tool - get tools from MCP server
            # Frontend uses server_id for MCP tools
            tool_id = config.get("server_id") or config.get("tool_id")
            if tool_id:
                from app.services.agent_tool_execution import list_agent_mcp_tools

                mcp_tool = await Tool.filter(id=tool_id, is_enabled=True).first()
                if mcp_tool and mcp_tool.mcp_config:
                    try:
                        # Get tools from MCP server
                        mcp_tools = await list_agent_mcp_tools(
                            agent, mcp_tool, config, user_id
                        )
                        for mt in mcp_tools:
                            # Convert MCP tool to OpenAI format
                            # Use mcp_<server_name>_<tool_name> for readability
                            openai_tools.append(
                                {
                                    "type": "function",
                                    "function": {
                                        "name": f"mcp_{mcp_tool.name}_{mt.name}",
                                        "description": mt.description
                                        or f"MCP tool: {mt.name}",
                                        "parameters": mt.parameters
                                        if mt.parameters
                                        else {
                                            "type": "object",
                                            "properties": {},
                                            "required": [],
                                        },
                                    },
                                }
                            )
                    except BusinessError:
                        raise
                    except Exception as e:
                        logger.warning(
                            f"Failed to get MCP tools from {mcp_tool.name}: {e}"
                        )

    # Context compaction replaces completed tool results with references.
    # Expose the recovery tool whenever the model has any other tool, so a
    # tool-less agent still gets exactly an empty tool list.
    if openai_tools:
        from app.services.tool_result_readback import (
            build_read_tool_result_schema,
        )

        append_openai_tool(build_read_tool_result_schema())

    return openai_tools


async def get_tool_display_names(
    agent: Agent,
    user_locale: str | None = None,
    *,
    enumerate_mcp_tools: bool = True,
) -> dict[str, str]:
    """
    Get a mapping from tool internal names to display names.

    Args:
        agent: The agent
        user_locale: User's locale from database for i18n display names
        enumerate_mcp_tools: When True (default) MCP servers are contacted to
            learn their tool names. Callers that must not block — such as the
            statistics endpoints — pass False, because
            ``McpClient.list_tools`` has no timeout and an unreachable server
            would stall the request. In that mode each MCP entry is a
            ``mcp_<server>_`` prefix mapping to ``"<server display name>/"``,
            which callers resolve by prefix.

    Returns a dict like:
    {
        "knowledge_search": "Knowledge Search",
        "get_current_time": "Get Current Time",
        "custom_my_tool": "My Tool",
        "mcp_server_tool": "MCP Tool",
    }
    """
    from app.models.tool import Tool
    from app.models.agent import RAGMode
    from app.schemas.tool import BUILTIN_TOOLS_METADATA
    from app.core.i18n import t

    display_names: dict[str, str] = {}
    if getattr(agent, "enable_user_input_request", False):
        display_names["ask_user"] = "Ask user"

    tools_config = list(agent.tools_config or [])

    supports_multimodal = True
    if getattr(agent, "enable_attachments", False):
        try:
            from app.api.v1.endpoints.chat_helpers.model_utils import (
                resolve_agent_chat_model,
            )

            chat_model = await resolve_agent_chat_model(agent)
            supports_multimodal = model_supports_multimodal_input(
                getattr(chat_model, "model", None)
            )
        except Exception:
            supports_multimodal = True

    enabled_asset_tools = asset_tool_names_for_agent(
        agent, supports_multimodal=supports_multimodal
    )
    display_names.update(
        {
            name: label
            for name, label in asset_tool_display_names(user_locale).items()
            if name in enabled_asset_tools
        }
    )

    # Add knowledge_search display name for agentic RAG mode (or personal Colsland Bots)
    from app.services.colsland_bot import is_colsland_bot_agent

    if is_colsland_bot_agent(agent):
        from app.services.colsland_bot_coordinator_tools import (
            get_coordinator_tool_display_names,
        )
        from app.services.colsland_bot_platform_tools import (
            get_colsland_bot_platform_display_names,
        )
        from app.services.colsland_bot_tools import (
            get_colsland_bot_builtin_display_names,
        )

        display_names["list_knowledge_bases"] = t(
            "tool_list_knowledge_bases", lang=user_locale
        )
        display_names["knowledge_search"] = t("tool_knowledge_search", lang=user_locale)
        display_names.update(get_coordinator_tool_display_names(user_locale))
        display_names.update(get_colsland_bot_builtin_display_names(user_locale))
        display_names.update(get_colsland_bot_platform_display_names(user_locale))
    elif agent.rag_mode == RAGMode.AGENTIC:
        kb_associations = await AgentKnowledgeBase.filter(agent_id=agent.id).count()
        if kb_associations > 0:
            display_names["knowledge_search"] = t(
                "tool_knowledge_search", lang=user_locale
            )

    # Add memory tool display names if memory is enabled
    if agent.enable_memory:
        display_names["create_memory_entity"] = t(
            "tool_create_memory_entity", lang=user_locale
        )
        display_names["create_memory_relation"] = t(
            "tool_create_memory_relation", lang=user_locale
        )
        display_names["update_memory_entity"] = t(
            "tool_update_memory_entity", lang=user_locale
        )
        display_names["search_memory"] = t("tool_search_memory", lang=user_locale)
        display_names["get_memory_subgraph"] = t(
            "tool_get_memory_subgraph", lang=user_locale
        )

    if agent.enable_image_generation:
        metadata = BUILTIN_TOOLS_METADATA.get("generate_image", {})
        display_name_key = metadata.get("display_name_key")
        display_names["generate_image"] = (
            t(display_name_key, lang=user_locale)
            if display_name_key
            else "generate_image"
        )

    if agent.enable_video_generation:
        metadata = BUILTIN_TOOLS_METADATA.get("generate_video", {})
        display_name_key = metadata.get("display_name_key")
        display_names["generate_video"] = (
            t(display_name_key, lang=user_locale)
            if display_name_key
            else "generate_video"
        )

    for config in tools_config:
        tool_type = config.get("type")

        if tool_type == "builtin":
            tool_name = config.get("name")
            if tool_name:
                metadata = BUILTIN_TOOLS_METADATA.get(tool_name, {})
                display_name_key = metadata.get("display_name_key")
                if display_name_key:
                    display_names[tool_name] = t(display_name_key, lang=user_locale)
                else:
                    display_names[tool_name] = metadata.get("display_name", tool_name)

        elif tool_type == "custom":
            tool_id = config.get("tool_id")
            if tool_id:
                custom_tool = await Tool.filter(id=tool_id, is_enabled=True).first()
                if custom_tool:
                    # Custom tools use custom_<name> format
                    display_names[f"custom_{custom_tool.name}"] = (
                        custom_tool.display_name
                    )

        elif tool_type == "skill":
            from app.services.skill import SkillService

            skill_id = config.get("skill_id")
            if skill_id and agent.team_id:
                try:
                    skill = await SkillService.get_skill_for_team(
                        skill_id,
                        agent.team_id,
                        enabled_only=True,
                    )
                    display_names[SkillService.build_tool_name(skill)] = (
                        skill.display_name
                    )
                except Exception:
                    pass

        elif tool_type == "mcp":
            tool_id = config.get("server_id") or config.get("tool_id")
            if tool_id:
                mcp_tool = await Tool.filter(id=tool_id, is_enabled=True).first()
                if mcp_tool and mcp_tool.mcp_config:
                    if not enumerate_mcp_tools:
                        # Prefix entry: the caller appends the tool suffix it
                        # observed, so no server round trip is needed.
                        display_names[f"mcp_{mcp_tool.name}_"] = (
                            f"{mcp_tool.display_name}/"
                        )
                        continue

                    from app.llm.tools.mcp_client import list_mcp_tools

                    try:
                        mcp_tools = await list_mcp_tools(mcp_tool.mcp_config)
                        for mt in mcp_tools:
                            # MCP tools use mcp_<server_name>_<tool_name> format
                            tool_key = f"mcp_{mcp_tool.name}_{mt.name}"
                            # Use MCP tool's description as display name, or server/tool name
                            display_names[tool_key] = (
                                f"{mcp_tool.display_name}/{mt.name}"
                            )
                    except Exception:
                        pass

    return display_names


# ============ Public Endpoints (Optional Auth) ============


@router.get("/{agent_id}/public", response_model=Response[AgentPublicOut])
async def get_public_agent_info(
    agent_id: UUID,
    current_user: User | None = Depends(deps.get_current_user_optional),
) -> Any:
    """
    Get agent info for chat page.
    - With authentication: returns agent if user has access (team member, etc.)
    - Without authentication: only returns published public agents
    """
    agent = await get_public_agent(agent_id, current_user)

    # Build public response with minimal info
    creator_info = None
    if agent.created_by:
        creator_info = CreatorInfo(
            id=agent.created_by.id,
            username=agent.created_by.username,
            avatar_url=agent.created_by.avatar_url,
        )

    from app.llm.errors import ModelDisabledError, ModelNotFoundError
    from app.services.colsland_bot import is_colsland_bot_agent

    is_bot = is_colsland_bot_agent(agent)
    if is_bot:
        try:
            capabilities = await get_model_capabilities(agent)
        except (BusinessError, ModelNotFoundError, ModelDisabledError):
            capabilities = {"input_modalities": ["text"]}
    else:
        capabilities = await get_model_capabilities(agent)

    return success(
        data=AgentPublicOut(
            id=agent.id,
            name=agent.name,
            description=None if is_bot else agent.description,
            icon=agent.icon,
            avatar_url=agent.avatar_url,
            opening_message=None if is_bot else agent.opening_message,
            suggested_questions=agent.suggested_questions or [],
            powered_by_text=agent.powered_by_text,
            input_modalities=sorted(capabilities.get("input_modalities", ["text"])),
            variables=agent.variables or [],
            enable_attachments=agent.enable_attachments,
            attachment_config=agent.attachment_config,
            hide_tool_calls=agent.hide_tool_calls,
            hide_message_actions=agent.hide_message_actions,
            hide_reasoning=agent.hide_reasoning,
            enable_citations=getattr(agent, "enable_citations", False),
            hide_artifact_list=getattr(agent, "hide_artifact_list", False),
            created_by=creator_info,
        )
    )


# ============ Chat Endpoints ============


AGENT_RUN_NON_STREAM_TIMEOUT_SECONDS = 3600


async def _wait_for_agent_run(run_id: UUID) -> _AgentRunModel:
    """Wait for a queued non-stream run without owning its execution."""
    from app.models.agent_run import AgentRunStatus

    loop = asyncio.get_running_loop()
    deadline = loop.time() + AGENT_RUN_NON_STREAM_TIMEOUT_SECONDS
    terminal_statuses = {
        AgentRunStatus.COMPLETED,
        AgentRunStatus.STOPPED,
        AgentRunStatus.FAILED,
        AgentRunStatus.INTERRUPTED,
    }
    while True:
        run = await _AgentRunModel.get_or_none(id=run_id)
        if run is None:
            raise BusinessError(
                code=ResponseCode.NOT_FOUND,
                msg_key="run_not_found",
                status_code=404,
            )
        if run.status in terminal_statuses:
            return run
        if loop.time() >= deadline:
            raise BusinessError(
                code=ResponseCode.UNKNOWN_ERROR,
                msg_key="llm_processing_failed",
                status_code=504,
            )
        await asyncio.sleep(0.25)


def _run_usage(message: Message) -> dict[str, int]:
    raw_usage = message.token_usage or {}

    def value(*keys: str) -> int:
        for key in keys:
            raw_value = raw_usage.get(key)
            if raw_value is not None:
                return int(raw_value or 0)
        return 0

    prompt_tokens = value("prompt", "prompt_tokens")
    completion_tokens = value("completion", "completion_tokens")
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "cache_read_tokens": value("cache_read", "cache_read_tokens"),
        "cache_creation_tokens": value("cache_creation", "cache_creation_tokens"),
        "total_input_tokens": value("total_input", "total_input_tokens"),
    }


async def _build_non_stream_run_response(run: _AgentRunModel) -> dict:
    """Convert the worker's canonical message into the legacy chat response."""
    from app.models.agent_run import AgentRunStatus

    if run.status == AgentRunStatus.FAILED:
        if run.error_code in {
            "model_quota_exceeded",
            "QuotaExceededError",
            "InsufficientQuotaError",
        }:
            raise BusinessError(
                code=ResponseCode.MODEL_QUOTA_EXCEEDED,
                msg_key="model_quota_exceeded",
                status_code=429,
            )
        error_message = getattr(run, "error_message", None)
        from app.services.error_messages import resolve_user_visible_error

        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg=(
                resolve_user_visible_error(
                    error_message, fallback_key="llm_processing_failed"
                )
                if error_message
                else None
            ),
            msg_key="llm_processing_failed",
            status_code=500,
        )
    if run.status == AgentRunStatus.INTERRUPTED:
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="llm_processing_failed",
            status_code=500,
        )
    if not run.canonical_message_id:
        raise BusinessError(
            code=ResponseCode.UNKNOWN_ERROR,
            msg_key="llm_processing_failed",
            status_code=500,
        )
    assistant_message = await Message.get_or_none(id=run.canonical_message_id)
    if assistant_message is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="message_not_found",
            status_code=404,
        )
    usage = _run_usage(assistant_message)
    message_out = MessageOut.model_validate(assistant_message)
    if message_out.round_status == MessageRoundStatus.COMPLETED.value and (
        bool(getattr(assistant_message, "is_output_truncated", False))
        or (
            getattr(run, "status", None) == AgentRunStatus.COMPLETED
            and getattr(run, "error_code", None) == "output_truncated"
        )
    ):
        message_out = message_out.model_copy(
            update={"round_status": "output_truncated"}
        )
    return success(
        data=ChatResponse(
            conversation_id=run.conversation_id,
            message=message_out,
            usage=usage,
        ),
        msg_key="chat_success",
    )


# ============ Chat Endpoints ============
@router.post("/{agent_id}/upload/file")
async def upload_agent_file(
    agent_id: UUID,
    request: Request,
    file: UploadFile = File(...),
    auth_result: tuple[User, "APIKey | None"] = Depends(
        deps.get_current_user_or_api_key
    ),
) -> Any:
    """Upload a protected chat attachment on behalf of an Agent caller."""
    from app.api.v1.endpoints.upload import _store_uploaded_file

    user, api_key = auth_result
    await deps.check_api_key_agent_access(api_key, agent_id)
    agent = await check_agent_chat_access(agent_id, user)
    if not agent.enable_attachments:
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="agent_attachments_disabled",
            status_code=403,
        )
    return await _store_uploaded_file(
        request, file, "agent-attachments", user, api_key=api_key, agent_id=agent_id
    )


@router.post("/{agent_id}/chat", response_model=Response[ChatResponse])
async def chat(
    agent_id: UUID,
    chat_in: ChatRequest,
    auth_result: tuple[User, "APIKey | None"] = Depends(
        deps.get_current_user_or_api_key
    ),
) -> Any:
    """Queue a durable non-stream run and return its canonical result."""
    from app.models.agent_run import AgentRunMode
    from app.services.agent_submission import submit_chat_run

    started = await submit_chat_run(
        agent_id,
        chat_in,
        auth_result,
        mode=AgentRunMode.NON_STREAM,
    )
    run = await _wait_for_agent_run(started.run_id)
    return await _build_non_stream_run_response(run)


async def _chat_stream_impl(
    agent_id: UUID,
    chat_in: ChatRequest,
    auth_result: Any,
    *,
    tool_entrypoint: Any = None,
    tool_entrypoint_id: str | None = None,
) -> StreamingResponse:
    if tool_entrypoint is None and tool_entrypoint_id is None:
        started = await start_chat_run(agent_id, chat_in, auth_result)
    else:
        started = await _start_chat_run(
            agent_id,
            chat_in,
            auth_result,
            tool_entrypoint=tool_entrypoint,
            tool_entrypoint_id=tool_entrypoint_id,
        )
    start_data = RunStartOut.model_validate(started["data"])
    from app.services.agent_run_stream import sse_events

    return StreamingResponse(
        sse_events(start_data.run_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{agent_id}/chat/stream")
async def chat_stream(
    agent_id: UUID,
    chat_in: ChatRequest,
    request: Request,
    auth_result: tuple[User, "APIKey | None"] = Depends(
        deps.get_current_user_or_api_key
    ),
) -> StreamingResponse:
    """Queue a durable run and subscribe to its replayable SSE events."""
    del request
    return await _chat_stream_impl(agent_id, chat_in, auth_result)


# ============ Message Version Endpoints ============


async def get_message_versions(message: Message) -> list[MessageVersion]:
    """Get all versions of a message (including itself if it's the root)."""
    # Determine the root message ID
    root_id = message.parent_id or message.id

    # Get all messages in this version group
    versions = await Message.filter(id=root_id).all()

    # Tool steps can share the root parent_id but are not message versions.
    child_versions = (
        await Message.filter(parent_id=root_id)
        .filter(Q(round_id__isnull=True) | Q(is_round_canonical=True))
        .all()
    )

    all_versions = versions + child_versions
    all_versions.sort(key=lambda m: m.version_number)

    return [
        MessageVersion(
            id=v.id,
            version_number=v.version_number,
            is_active=v.is_active,
            content=v.content,
            created_at=v.created_at,
        )
        for v in all_versions
    ]


async def get_version_count(message: Message) -> int:
    """Get total version count for a message group."""
    root_id = message.parent_id or message.id
    count = (
        await Message.filter(parent_id=root_id)
        .filter(Q(round_id__isnull=True) | Q(is_round_canonical=True))
        .count()
    )
    return count + 1  # +1 for the root message itself


async def _resolve_effective_round_status(message: Message) -> str | None:
    round_status = getattr(message, "round_status", None)
    if round_status != MessageRoundStatus.COMPLETED:
        return round_status.value if round_status else None
    if bool(getattr(message, "is_output_truncated", False)):
        return "output_truncated"
    msg_id = getattr(message, "id", None)
    if (
        msg_id is None
        or not getattr(message, "is_round_canonical", False)
        or getattr(message, "round_role", None) != MessageRoundRole.ASSISTANT_FINAL
    ):
        return MessageRoundStatus.COMPLETED.value
    latest_runs = (
        await _AgentRunModel.filter(canonical_message_id=msg_id)
        .order_by("-finished_at", "-created_at")
        .values("status", "error_code")
    )
    if latest_runs:
        run_status = getattr(
            latest_runs[0].get("status"), "value", latest_runs[0].get("status")
        )
        if (
            run_status == AgentRunStatus.COMPLETED.value
            and latest_runs[0].get("error_code") == "output_truncated"
        ):
            return "output_truncated"
    return MessageRoundStatus.COMPLETED.value


async def build_message_out_with_versions(
    message: Message, include_versions: bool = False
) -> MessageOut:
    """Build MessageOut with version info."""
    version_count = await get_version_count(message)
    versions = None
    if include_versions:
        versions = await get_message_versions(message)
    round_status = await _resolve_effective_round_status(message)

    return MessageOut(
        id=message.id,
        conversation_id=message.conversation_id,
        role=message.role.value,
        content=message.content,
        tool_calls=message.tool_calls,
        tool_call_id=message.tool_call_id,
        tool_name=message.tool_name,
        reasoning_content=message.reasoning_content,
        model_used=message.model_used,
        token_usage=message.token_usage,
        duration_ms=message.duration_ms,
        first_token_ms=message.first_token_ms,
        is_manually_stopped=message.is_manually_stopped,
        rag_context=message.rag_context,
        created_at=message.created_at,
        round_id=message.round_id,
        round_index=message.round_index,
        round_role=message.round_role.value if message.round_role else None,
        is_round_canonical=message.is_round_canonical,
        iteration_index=message.iteration_index,
        round_status=round_status,
        parent_id=message.parent_id,
        is_active=message.is_active,
        version_number=message.version_number,
        version_count=version_count,
        versions=versions,
    )


@router.get(
    "/{agent_id}/messages/{message_id}/versions",
    response_model=Response[list[MessageVersion]],
)
async def get_message_version_list(
    agent_id: UUID,
    message_id: UUID,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Get all versions of a message."""
    message = (
        await Message.filter(id=message_id).prefetch_related("conversation").first()
    )
    if not message:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="message_not_found",
            status_code=404,
        )

    # Check access - the caller must own a platform-chat conversation here; an
    # API key's history is not reachable through the JWT chat surface.
    conversation = await Conversation.filter(
        id=message.conversation_id,
        user=current_user,
        **history_origin_filter(),
    ).first()
    if not conversation:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="access_denied",
            status_code=403,
        )

    versions = await get_message_versions(message)
    return success(data=versions)


@router.post(
    "/{agent_id}/messages/{message_id}/switch-version",
    response_model=Response[MessageOut],
)
async def switch_message_version(
    agent_id: UUID,
    message_id: UUID,
    request: SwitchVersionRequest,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Switch to a different version of a message.

    This deactivates all other versions and activates the specified one.
    Also deactivates all messages that came AFTER this message in the conversation
    (since they were based on the old version).
    """
    # Get the current message
    message = await Message.filter(id=message_id).first()
    if not message:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="message_not_found",
            status_code=404,
        )

    # Check access
    conversation = await Conversation.filter(
        id=message.conversation_id,
        user=current_user,
        **history_origin_filter(),
    ).first()
    if not conversation:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="access_denied",
            status_code=403,
        )

    # Get the target version
    target_version = await Message.filter(id=request.version_id).first()
    if not target_version:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="version_not_found",
            status_code=404,
        )

    # Verify target version belongs to the same version group
    root_id = get_version_root_id(message)
    target_root_id = get_version_root_id(target_version)
    if root_id != target_root_id:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="version_not_in_group",
            status_code=400,
        )

    # The prefix must come from the version-group ROOT (the message this
    # version replaces), not from the target version itself: a target's branch
    # chain can be polluted with the sibling version's subtree (the old reply
    # and the replaced user message), which would otherwise be reactivated
    # alongside the switched version.
    root_message = (
        target_version
        if target_version.id == root_id
        else await Message.filter(id=root_id).first()
    )
    prefix = await get_prefix_path_before(root_message)
    descendant_branch = await find_descendant_branch_from(target_version)
    await activate_conversation_branch(
        message.conversation_id,
        [*prefix, *descendant_branch],
    )

    return success(
        data=await build_message_out_with_versions(
            target_version, include_versions=True
        )
    )


@router.post("/{agent_id}/messages/{message_id}/edit/stream")
async def edit_user_message_stream(
    agent_id: UUID,
    message_id: UUID,
    edit_request: EditMessageRequest,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> StreamingResponse:
    """Create an edited user version and queue its durable reply run."""
    del request
    message = await Message.filter(id=message_id).first()
    if not message:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="message_not_found",
            status_code=404,
        )
    if message.role != MessageRole.USER:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="can_only_edit_user_message",
            status_code=400,
        )
    edited_content = edit_request.content.strip()
    if not edited_content:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="message_content_required",
            status_code=400,
        )

    conversation = await Conversation.filter(
        id=message.conversation_id,
        agent_id=agent_id,
        user=current_user,
        **history_origin_filter(),
    ).first()
    if not conversation:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="access_denied",
            status_code=403,
        )
    agent = await Agent.filter(id=agent_id).prefetch_related("team").first()
    if not agent:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    from app.models.agent import RAGMode
    from app.models.agent_run import AgentRunMode

    original_prefix = await get_prefix_path_before(message, trimmed=False)
    root_id = get_version_root_id(message)
    branch_parent_id = message.branch_parent_id
    if branch_parent_id is None:
        branch_parent_id = original_prefix[-1].id if original_prefix else None
    rag_contexts: list[dict[str, Any]] | None = None
    if agent.rag_mode == RAGMode.AUTO and await AgentKnowledgeBase.exists(
        agent_id=agent.id
    ):
        rag_contexts = aggregate_rag_contexts(
            await perform_rag_retrieval(
                agent,
                current_user,
                edited_content,
                original_prefix[-AUTO_RAG_HISTORY_LIMIT:],
            )
        )

    current_version_count = await (
        Message.filter(Q(id=root_id) | Q(parent_id=root_id))
        .filter(Q(round_id__isnull=True) | Q(is_round_canonical=True))
        .count()
    )
    new_version_number = current_version_count + 1
    round_id = uuid4()
    async with in_transaction() as conn:
        await (
            Conversation.filter(id=conversation.id)
            .using_db(conn)
            .select_for_update()
            .first()
        )
        edited_user_msg = await Message.create(
            conversation=conversation,
            role=MessageRole.USER,
            content=edited_content,
            parent_id=root_id,
            is_active=True,
            version_number=new_version_number,
            branch_parent_id=branch_parent_id,
            images=message.images,
            file_urls=message.file_urls,
            rag_context=rag_contexts,
            round_id=round_id,
            round_index=0,
            round_role=MessageRoundRole.USER_INPUT,
            is_round_canonical=True,
            using_db=conn,
        )
        await activate_conversation_branch(
            conversation.id,
            [*original_prefix, edited_user_msg],
            using_db=conn,
        )

    if MessageAsset._meta.default_connection is not None:
        await asset_service.copy_message_attachments(
            source_message_id=message.id,
            target_message_id=edited_user_msg.id,
        )
    assistant_msg = await Message.create(
        conversation=conversation,
        role=MessageRole.ASSISTANT,
        content="",
        branch_parent_id=edited_user_msg.id,
        round_id=round_id,
        round_index=0,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        is_round_canonical=True,
    )
    started = await _enqueue_existing_message_run(
        agent=agent,
        conversation=conversation,
        current_user=current_user,
        mode=AgentRunMode.EDIT,
        user_message=edited_user_msg,
        message=edited_content,
        round_id=round_id,
        source_message_id=message.id,
        canonical_message_id=assistant_msg.id,
        branch_parent_id=edited_user_msg.id,
        images=message.images,
        file_urls=message.file_urls,
        rag_contexts=rag_contexts,
        exclude_message_ids=[assistant_msg.id],
        created_message_count=2,
        first_round_index=2,
        message_start={
            "edited_message_id": str(edited_user_msg.id),
            "edited_version_number": new_version_number,
            "edited_version_count": new_version_number,
            "edited_parent_id": str(root_id),
        },
    )
    return _stream_queued_run(started)


def _stream_queued_run(started: dict) -> StreamingResponse:
    """Subscribe to a queued run using the legacy streaming response shape."""
    start_data = RunStartOut.model_validate(started["data"])
    from app.services.agent_run_stream import sse_events

    return StreamingResponse(
        sse_events(start_data.run_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ============ AgentRun Endpoints ============


async def _enqueue_existing_message_run(
    *,
    agent: Agent,
    conversation: Conversation,
    current_user: User,
    mode: Any,
    user_message: Message,
    message: str,
    round_id: UUID,
    source_message_id: UUID,
    canonical_message_id: UUID,
    branch_parent_id: UUID | None,
    images: list[dict[str, Any]] | None = None,
    file_urls: list[dict[str, Any]] | None = None,
    legacy_files: list[dict[str, Any]] | None = None,
    variables: dict[str, Any] | None = None,
    include_current_user_message: bool = True,
    history_before_message_created_at: Any = None,
    exclude_message_ids: list[UUID] | None = None,
    created_message_count: int = 2,
    first_round_index: int = 1,
    rag_contexts: list[dict[str, Any]] | None = None,
    in_place_retry: bool = False,
    message_start: dict[str, Any] | None = None,
) -> dict:
    """Queue a run whose user and assistant rows already exist."""
    from app.services.agent_run_store import create_run, transition_run_if_status
    from app.services.agent_run_worker import build_payload

    run = await create_run(
        agent_id=agent.id,
        conversation_id=conversation.id,
        user_id=current_user.id,
        mode=mode,
        resource_name=agent.name,
        team_id=str(agent.team_id) if agent.team_id else None,
        source_message_id=source_message_id,
    )
    run.active_round_id = round_id
    run.canonical_message_id = canonical_message_id
    await run.save(update_fields=["active_round_id", "canonical_message_id"])
    message_ids_to_link = [canonical_message_id]
    if getattr(mode, "value", str(mode)) == "edit":
        message_ids_to_link.append(user_message.id)
    await Message.filter(id__in=message_ids_to_link).update(agent_run_id=run.id)
    payload = build_payload(
        agent_id=agent.id,
        conversation_id=conversation.id,
        user_id=current_user.id,
        mode=mode,
        user_message_id=user_message.id,
        round_id=round_id,
        run_id=run.id,
        message=message,
        images=images,
        file_urls=file_urls,
        legacy_files=legacy_files,
        variables=variables,
        source_message_id=source_message_id,
        edited_user_message_id=user_message.id if mode.value == "edit" else None,
        canonical_message_id=canonical_message_id,
        in_place_retry=in_place_retry,
        branch_parent_id=branch_parent_id,
        locale=await resolve_language(getattr(current_user, "locale", None)),
        include_current_user_message=include_current_user_message,
        history_before_message_created_at=history_before_message_created_at,
        exclude_message_ids=exclude_message_ids,
        created_message_count=created_message_count,
        first_round_index=first_round_index,
        message_start=message_start,
        rag_contexts=rag_contexts,
        tool_entrypoint="chat",
    )
    from app.services.colsland_bot import is_colsland_bot_agent

    payload["is_internal_worker"] = bool(
        getattr(conversation, "is_internal_worker", False)
    )
    if is_colsland_bot_agent(agent) and not payload["is_internal_worker"]:
        payload["celery_queue"] = "bot_coordinator"
    run.worker_payload = payload
    await run.save(update_fields=["worker_payload"])
    try:
        from app.services.agent_submission import dispatch_run

        await dispatch_run(payload, run)
    except Exception as exc:
        from app.models.agent_run import AgentRunStatus
        from app.services.agent_run_errors import (
            build_error_detail,
            friendly_enqueue_error,
        )
        from app.services.agent_run_store import transition_run_if_status

        await transition_run_if_status(
            run,
            AgentRunStatus.QUEUED,
            AgentRunStatus.FAILED,
            error_code="enqueue_failed",
            error_message=friendly_enqueue_error(locale=payload.get("locale")),
            error_detail=build_error_detail(exc),
        )
        raise
    return success(
        data=RunStartOut(
            run_id=run.id,
            conversation_id=conversation.id,
            user_message_id=user_message.id,
            status=run.status.value,
            stream_url=f"/agents/{agent.id}/chat/runs/{run.id}/stream",
        )
    )


async def _start_chat_run(
    agent_id: UUID,
    chat_in: ChatRequest,
    auth_result: Any,
    *,
    tool_entrypoint: Any = None,
    tool_entrypoint_id: str | None = None,
) -> Any:
    from app.models.agent_run import AgentRunMode
    from app.services.agent_submission import start_out, submit_chat_run

    submission = await submit_chat_run(
        agent_id,
        chat_in,
        auth_result,
        mode=AgentRunMode.SEND,
        tool_entrypoint=tool_entrypoint,
        tool_entrypoint_id=tool_entrypoint_id,
    )
    return start_out(submission)


@router.post(
    "/{agent_id}/chat/runs",
    response_model=Response[RunStartOut],
    status_code=202,
)
async def start_chat_run(
    agent_id: UUID,
    chat_in: ChatRequest,
    auth_result: tuple[User, "APIKey | None"] = Depends(
        deps.get_current_user_or_api_key
    ),
) -> Any:
    """Persist a chat request and enqueue its durable AgentRun worker."""
    return await _start_chat_run(agent_id, chat_in, auth_result)


@router.get(
    "/{agent_id}/chat/runs/{run_id}/stream",
)
async def stream_chat_run(
    agent_id: UUID,
    run_id: UUID,
    after_sequence: int = 0,
    known_sequence: int = 0,
    stream_epoch: str | None = None,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
) -> StreamingResponse:
    """Replay and follow one durable run until its terminal event."""
    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    from app.services.agent_run_stream import sse_events

    stream_options: dict[str, Any] = {"from_sequence": max(after_sequence, 0)}
    if known_sequence > 0:
        stream_options["known_sequence"] = known_sequence
    if stream_epoch:
        stream_options["stream_epoch"] = stream_epoch
    return StreamingResponse(
        sse_events(run_id, **stream_options),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/{agent_id}/chat/runs/{run_id}",
    response_model=Response[RunOut],
)
async def get_run_status(
    agent_id: UUID,
    run_id: UUID,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
) -> Any:
    """Get durable run status; owner-scoped."""
    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    run = await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    return success(data=await _build_run_out(run))


@router.get(
    "/{agent_id}/chat/runs/{run_id}/snapshot",
    response_model=Response[dict[str, Any]],
)
async def get_run_snapshot(
    agent_id: UUID,
    run_id: UUID,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
) -> Any:
    """Return a durable visible projection with its event cursor."""
    from app.services.agent_run_snapshot import (
        durable_snapshot_floor,
        filter_projection_visibility,
        live_run_snapshot,
    )
    from app.services.agent_run_stream import _resolve_excluded_sse_event_types

    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    run = await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    projection = await live_run_snapshot(run_id)
    if projection is None:
        projection, through_sequence = await durable_snapshot_floor(run_id)
        projection["through_sequence"] = through_sequence
    projection_through = int(projection.get("through_sequence") or 0)
    projection["through_sequence"] = projection_through
    hidden_event_types = await _resolve_excluded_sse_event_types(run_id)
    projection = filter_projection_visibility(projection, hidden_event_types)
    return success(
        data={
            **projection,
            "run_id": str(run.id),
            "stream_epoch": str(run.stream_epoch),
            "latest_sequence": run.stream_sequence,
        }
    )


@router.get(
    "/{agent_id}/chat/runs/{run_id}/events",
    response_model=Response[list[RunEventOut]],
)
async def get_run_events(
    agent_id: UUID,
    run_id: UUID,
    after_sequence: int = 0,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> Any:
    """Replay buffered run events after ``after_sequence`` (authorized scope)."""
    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    from app.services.agent_run_stream import (
        AgentRunStream,
        _resolve_excluded_sse_event_types,
    )

    hidden_event_types = await _resolve_excluded_sse_event_types(run_id)
    stream = AgentRunStream(run_id)
    if hidden_event_types:
        events = await stream.get_events(
            after_sequence,
            limit,
            excluded_event_types=hidden_event_types,
        )
    else:
        events = await stream.get_events(after_sequence, limit)
    return success(data=[RunEventOut(**event) for event in events])


@router.post(
    "/{agent_id}/chat/runs/{run_id}/inputs",
    response_model=Response[RunOut],
)
async def post_run_input(
    agent_id: UUID,
    run_id: UUID,
    body: RunInputCreate,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
) -> Any:
    """Queue steering / follow-up / stop for a running agent."""
    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    run = await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    from app.models.agent_run import AgentRunInputKind

    kind = {
        "steer": AgentRunInputKind.STEER,
        "follow_up": AgentRunInputKind.FOLLOW_UP,
        "stop": AgentRunInputKind.STOP,
    }.get(body.delivery, AgentRunInputKind.STEER)
    from app.services.agent_run_store import enqueue_input

    await enqueue_input(
        run_id=run_id,
        kind=kind,
        content=body.content,
        attachment_meta={"attachments": body.attachments},
        request_id=body.request_id,
    )
    return success(data=_run_to_out(run))


@router.post(
    "/{agent_id}/chat/runs/{run_id}/answers",
    response_model=Response[RunOut],
)
async def post_run_answer(
    agent_id: UUID,
    run_id: UUID,
    body: RunAnswerCreate,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
) -> Any:
    """Validate and submit one answer set for a waiting ask_user call."""
    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    run = await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    from app.models.agent_run import AgentRunStatus
    from app.services.agent_run_store import submit_user_answers

    try:
        resumed = await submit_user_answers(
            run_id,
            tool_call_id=body.tool_call_id,
            answers=body.answers,
            skipped=body.skipped,
        )
    except ValueError as exc:
        raw = str(exc).strip()
        if raw == "pending questions are invalid":
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="pending_questions_invalid",
                status_code=400,
            ) from exc
        if raw == "answers must be an object":
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="answers_must_be_object",
                status_code=400,
            ) from exc
        if raw == "skipped must be a boolean":
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="skipped_must_be_boolean",
                status_code=400,
            ) from exc
        if raw == "skipped answers must be empty":
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="skipped_answers_must_be_empty",
                status_code=400,
            ) from exc
        if raw == "answers contain an unknown question id":
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="answers_unknown_question_id",
                status_code=400,
            ) from exc
        if raw.startswith("answer required for "):
            qid = raw.removeprefix("answer required for ").strip()
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="answer_required_for_question",
                question_id=qid,
                status_code=400,
            ) from exc
        if raw.startswith("answer must be a non-empty string for "):
            qid = raw.removeprefix("answer must be a non-empty string for ").strip()
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="answer_must_be_string",
                question_id=qid,
                status_code=400,
            ) from exc
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="validation_error",
            status_code=400,
        ) from exc

    if resumed is None:
        if run.status != AgentRunStatus.WAITING:
            raise BusinessError(
                code=ResponseCode.BAD_REQUEST,
                msg_key="run_not_waiting_for_answers",
                status_code=409,
            )
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="pending_interaction_mismatch",
            status_code=409,
        )

    try:
        from app.services.agent_submission import dispatch_run

        payload = resumed.worker_payload
        if not isinstance(payload, dict):
            raise RuntimeError("run resume payload is missing")
        await dispatch_run(payload, resumed)
    except Exception as exc:
        from app.services.agent_run_errors import (
            build_error_detail,
            friendly_enqueue_error,
        )
        from app.services.agent_run_store import transition_run_if_status

        resume_locale = payload.get("locale") if isinstance(payload, dict) else None
        transitioned = await transition_run_if_status(
            resumed,
            AgentRunStatus.QUEUED,
            AgentRunStatus.FAILED,
            error_code="enqueue_failed",
            error_message=friendly_enqueue_error(locale=resume_locale),
            error_detail=build_error_detail(exc),
        )
        if transitioned is not None:
            from app.services.agent_run_stream import AgentRunStream

            stream = AgentRunStream(run_id)
            await stream.publish(
                "error", {"code": "enqueue_failed", "msg": "Unable to resume run"}
            )
            await stream.publish("run_end", {"status": "failed"})
        raise

    return success(data=_run_to_out(resumed))


@router.post(
    "/{agent_id}/chat/runs/{run_id}/stop",
    response_model=Response[RunOut],
)
async def stop_run(
    agent_id: UUID,
    run_id: UUID,
    auth_result: Any = Depends(deps.get_current_user_or_api_key),
) -> Any:
    """Cooperatively stop a run, including a non-terminal waiting run."""
    current_user, api_key = _split_run_auth(auth_result)
    await deps.check_api_key_agent_access(api_key, agent_id)
    run = await _load_owned_run(agent_id, run_id, current_user, api_key=api_key)
    from app.models.agent_run import (
        AgentRunInputKind,
        AgentRunStatus,
    )
    from app.services.agent_run_store import enqueue_input, transition_run_if_status

    if run.status == AgentRunStatus.WAITING:
        from app.services.agent_run_store import stop_waiting_run

        stopped = await stop_waiting_run(run_id)

        if stopped is not None:
            from app.services.agent_run_stream import AgentRunStream

            stream = AgentRunStream(run_id)
            await stream.publish("run_end", {"status": "stopped"})
            return success(data=_run_to_out(stopped))
        run = await _AgentRunModel.get_or_none(id=run_id) or run
    if run.status == AgentRunStatus.QUEUED:
        from app.services.agent_run_store import stop_queued_run

        stopped = await stop_queued_run(run_id)
        if stopped is not None:
            if getattr(stopped, "celery_task_id", None):
                try:
                    from app.core.celery import celery_app

                    celery_app.control.revoke(stopped.celery_task_id, terminate=True)
                except Exception:
                    pass
            from app.services.agent_run_stream import AgentRunStream

            stream = AgentRunStream(run_id)
            await stream.publish("run_end", {"status": "stopped"})
            return success(data=_run_to_out(stopped))
        run = await _AgentRunModel.get_or_none(id=run_id) or run

    if run.status not in (
        AgentRunStatus.RUNNING,
        AgentRunStatus.STOPPING,
        AgentRunStatus.QUEUED,
    ):
        # terminal: idempotent no-op
        return success(data=_run_to_out(run))
    if run.status == AgentRunStatus.RUNNING:
        transitioned = await transition_run_if_status(
            run, AgentRunStatus.RUNNING, AgentRunStatus.STOPPING
        )
        if transitioned is None:
            run = await _AgentRunModel.get_or_none(id=run_id) or run
            if run.status == AgentRunStatus.RUNNING:
                transitioned = await transition_run_if_status(
                    run, AgentRunStatus.RUNNING, AgentRunStatus.STOPPING
                )
                if transitioned is None:
                    run = await _AgentRunModel.get_or_none(id=run_id) or run
            if run.status not in (
                AgentRunStatus.RUNNING,
                AgentRunStatus.STOPPING,
            ):
                return success(data=_run_to_out(run))
        if transitioned is not None:
            run = transitioned
    if run.status == AgentRunStatus.STOPPING:
        await enqueue_input(run_id=run_id, kind=AgentRunInputKind.STOP)
    return success(data=_run_to_out(run))


def _split_run_auth(auth_result: Any) -> tuple[User, "APIKey | None"]:
    """Accept dependency tuples and direct-user calls used by unit tests."""
    if isinstance(auth_result, tuple) and len(auth_result) == 2:
        return auth_result
    return auth_result, None


async def _load_owned_run(
    agent_id: UUID,
    run_id: UUID,
    current_user: User,
    *,
    api_key: Any = None,
) -> _AgentRunModel:
    """Owner/agent scoped run lookup used by all run endpoints.

    Run access follows the conversation's history origin, so status, events,
    stream replay, inputs, answers and stop cannot be used to reach the other
    surface's content: a platform-chat run is invisible to every API key and a
    key's run is invisible to the platform chat and to the user's other keys.
    """
    from app.models.agent_run import AgentRun
    from app.models.agent import Conversation as _Conv

    run = await AgentRun.get_or_none(id=run_id, agent_id=agent_id)
    if not run or (api_key is not None and run.user_id != current_user.id):
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="run_not_found",
            status_code=404,
        )
    if api_key is None and getattr(current_user, "is_superuser", False):
        conversation = await _Conv.get_or_none(id=run.conversation_id)
    else:
        conversation = await _Conv.get_or_none(
            id=run.conversation_id, user=current_user
        )
    if not conversation and api_key is None:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="access_denied",
            status_code=403,
        )
    if (
        not conversation
        or not conversation_matches_origin(conversation, api_key)
        or not run_matches_origin(run, api_key)
    ):
        # Do not disclose whether another surface's run exists.
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="run_not_found",
            status_code=404,
        )
    return run


def _run_to_out(run: _AgentRunModel) -> RunOut:
    from app.services.error_messages import sanitize_error_detail

    return RunOut(
        id=run.id,
        agent_id=run.agent_id,
        conversation_id=run.conversation_id,
        pending_tool_call_id=getattr(run, "pending_tool_call_id", None),
        pending_tool_name=getattr(run, "pending_tool_name", None),
        pending_tool_input=getattr(run, "pending_tool_input", None),
        mode=run.mode.value if hasattr(run.mode, "value") else str(run.mode),
        status=run.status.value if hasattr(run.status, "value") else str(run.status),
        source_message_id=run.source_message_id,
        canonical_message_id=run.canonical_message_id,
        active_round_id=run.active_round_id,
        error_code=run.error_code,
        error_message=sanitize_error_detail(run.error_message),
        started_at=run.started_at.isoformat() if run.started_at else None,
        finished_at=run.finished_at.isoformat() if run.finished_at else None,
    )


async def _build_run_out(run: _AgentRunModel) -> Any:
    out = _run_to_out(run)
    canonical_id = getattr(out, "canonical_message_id", None)
    if isinstance(out, RunOut) and canonical_id is not None:
        canonical = await Message.get_or_none(id=canonical_id)
        if canonical is not None:
            out.canonical_version_number = getattr(canonical, "version_number", None)
            out.canonical_version_count = await get_version_count(canonical)
    return out


@router.post("/{agent_id}/messages/{message_id}/regenerate")
async def regenerate_message(
    agent_id: UUID,
    message_id: UUID,
    regen_request: RegenerateRequest,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Queue a new assistant version (or retry an errored one) durably."""
    del request
    message = await Message.filter(id=message_id).first()
    if not message:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="message_not_found",
            status_code=404,
        )
    if message.role != MessageRole.ASSISTANT:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="can_only_regenerate_assistant",
            status_code=400,
        )
    conversation = await Conversation.filter(
        id=message.conversation_id,
        agent_id=agent_id,
        user=current_user,
        **history_origin_filter(),
    ).first()
    if not conversation:
        raise BusinessError(
            code=ResponseCode.FORBIDDEN,
            msg_key="access_denied",
            status_code=403,
        )
    agent = await Agent.filter(id=agent_id).prefetch_related("team").first()
    if not agent:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    prefix_for_message = await get_prefix_path_before(message, trimmed=False)
    user_message = next(
        (
            item
            for item in reversed(prefix_for_message)
            if item.role == MessageRole.USER
        ),
        None,
    )
    if not user_message:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="no_user_message_found",
            status_code=400,
        )

    from app.models.agent import RAGMode
    from app.models.agent_run import AgentRunMode

    in_place_retry = message.round_status == MessageRoundStatus.ERROR
    root_id = get_version_root_id(message)
    branch_parent_id = message.branch_parent_id
    if branch_parent_id is None:
        branch_parent_id = prefix_for_message[-1].id if prefix_for_message else None
    current_version_count = await get_branch_version_count(message)
    new_version_number = current_version_count + 1
    round_id = uuid4()

    if in_place_retry:
        message.content = ""
        message.reasoning_content = None
        message.tool_calls = None
        message.token_usage = None
        message.duration_ms = None
        message.first_token_ms = None
        message.round_status = None
        message.is_output_truncated = False
        message.round_id = round_id
        message.round_index = 0
        message.created_at = now_utc()
        await message.save()
        assistant_msg = message
        version_number = message.version_number
        version_count = current_version_count
    else:
        assistant_msg = await Message.create(
            conversation=conversation,
            role=MessageRole.ASSISTANT,
            content="",
            parent_id=root_id,
            is_active=True,
            version_number=new_version_number,
            branch_parent_id=branch_parent_id,
            round_id=round_id,
            round_index=0,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            is_round_canonical=True,
        )
        version_number = new_version_number
        version_count = new_version_number

    rag_contexts: list[dict[str, Any]] | None = None
    if agent.rag_mode == RAGMode.AUTO and await AgentKnowledgeBase.exists(
        agent_id=agent.id
    ):
        rag_contexts = aggregate_rag_contexts(
            await perform_rag_retrieval(
                agent,
                current_user,
                user_message.content,
                prefix_for_message[-AUTO_RAG_HISTORY_LIMIT:],
            )
        )
    started = await _enqueue_existing_message_run(
        agent=agent,
        conversation=conversation,
        current_user=current_user,
        mode=AgentRunMode.REGENERATE,
        user_message=user_message,
        message=user_message.content,
        round_id=round_id,
        source_message_id=message.id,
        canonical_message_id=assistant_msg.id,
        branch_parent_id=branch_parent_id,
        images=user_message.images,
        file_urls=user_message.file_urls,
        variables=regen_request.variables,
        include_current_user_message=False,
        history_before_message_created_at=user_message.created_at,
        exclude_message_ids=[assistant_msg.id],
        created_message_count=0 if in_place_retry else 1,
        first_round_index=2,
        in_place_retry=in_place_retry,
        rag_contexts=rag_contexts,
        message_start={
            "version_number": version_number,
            "version_count": version_count,
            **({"parent_id": str(root_id)} if not in_place_retry else {}),
        },
    )
    return _stream_queued_run(started)
