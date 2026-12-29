"""Extensible RBAC-gated platform tool registry for personal Colsland Bots."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.api.deps import user_has_global_permission
from app.core.i18n import t
from app.llm.tools.interaction import ToolInteractionRequest
from app.models.agent import Agent
from app.models.tool import Tool
from app.models.tool_approval import ExecutionEntrypoint, ToolExecutionStatus
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.tool_approval import (
    ApprovalDecision,
    PolicyLayer,
    PolicySource,
    ToolApprovalPolicy,
    ToolExecutionCancelReason,
)
from app.services import tool_approvals
from app.services.builtin_tools import get_builtin_definition
from app.services.error_messages import exception_to_user_message
from app.services.tool_context import (
    coerce_execution_entrypoint,
    coerce_execution_run_kind,
    current_tool_identity,
    execution_identity_scope,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BotPlatformToolContext:
    """Trusted execution context for a personal Colsland Bot platform tool."""

    agent: Agent
    user: User
    conversation_id: Any = None
    workflow_run_id: Any = None
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class BotPlatformApprovalPlan:
    """Pre-validated approval metadata and team anchor for a high-risk tool."""

    team_id: UUID | None = None
    preview: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class BotPlatformToolSpec:
    """Declarative specification for one Bot-callable platform tool."""

    name: str
    group: str
    display_name_key: str
    build_schema: Callable[[User], dict[str, Any]]
    execute: Callable[[dict[str, Any], BotPlatformToolContext], Awaitable[str]]
    required_permission: str | None = None
    clearable_after_idle: bool = False
    is_available: Callable[[User], Awaitable[bool]] | None = None
    requires_approval: bool = False
    prepare_approval: (
        Callable[
            [dict[str, Any], BotPlatformToolContext],
            Awaitable[BotPlatformApprovalPlan],
        ]
        | None
    ) = None


_REGISTRY: dict[str, BotPlatformToolSpec] = {}
_DOMAIN_PACKS_LOADED = False


def register_bot_platform_tool(spec: BotPlatformToolSpec) -> BotPlatformToolSpec:
    """Register (or replace) a platform tool specification."""
    _REGISTRY[spec.name] = spec
    return spec


def _ensure_platform_tools_registered() -> None:
    """Idempotently load all Bot platform tool domain packs."""
    global _DOMAIN_PACKS_LOADED
    if _DOMAIN_PACKS_LOADED:
        return
    _DOMAIN_PACKS_LOADED = True
    import app.services.colsland_bot_account_tools  # noqa: F401
    import app.services.colsland_bot_admin_crud_tools  # noqa: F401
    import app.services.colsland_bot_admin_tools  # noqa: F401
    import app.services.colsland_bot_app_authoring_tools  # noqa: F401
    import app.services.colsland_bot_asset_authoring_tools  # noqa: F401
    import app.services.colsland_bot_completion_tools  # noqa: F401
    import app.services.colsland_bot_extended_tools  # noqa: F401
    import app.services.colsland_bot_kb_manage_tools  # noqa: F401
    import app.services.colsland_bot_ops_tools  # noqa: F401
    import app.services.colsland_bot_orchestration_tools  # noqa: F401
    import app.services.colsland_bot_playbooks  # noqa: F401
    import app.services.colsland_bot_team_tools  # noqa: F401
    import app.services.colsland_bot_workspace_tools  # noqa: F401


def get_registered_platform_tools() -> dict[str, BotPlatformToolSpec]:
    _ensure_platform_tools_registered()
    return dict(_REGISTRY)


def is_colsland_bot_platform_tool(tool_name: str) -> bool:
    _ensure_platform_tools_registered()
    return tool_name in _REGISTRY


def get_colsland_bot_platform_tool_group(tool_name: str) -> str | None:
    _ensure_platform_tools_registered()
    spec = _REGISTRY.get(tool_name)
    return spec.group if spec is not None else None


def get_colsland_bot_clearable_platform_tools() -> frozenset[str]:
    _ensure_platform_tools_registered()
    return frozenset(
        name for name, spec in _REGISTRY.items() if spec.clearable_after_idle
    )


def get_colsland_bot_platform_display_names(
    user_locale: str | None = None,
) -> dict[str, str]:
    _ensure_platform_tools_registered()
    return {
        name: t(spec.display_name_key, lang=user_locale)
        for name, spec in _REGISTRY.items()
    }


async def _user_has_tool_access(user: User, spec: BotPlatformToolSpec) -> bool:
    if spec.required_permission and not getattr(user, "is_superuser", False):
        if not user_has_global_permission(user, spec.required_permission):
            return False
    if spec.is_available is not None:
        return bool(await spec.is_available(user))
    return True


async def build_colsland_bot_platform_tools(
    agent: Agent,
    user_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Build OpenAI tool schemas for all platform tools authorized for the user."""
    _ensure_platform_tools_registered()
    resolved_user_id = user_id or getattr(agent, "created_by_id", None)
    if not resolved_user_id:
        return []
    user = await User.get_or_none(id=resolved_user_id)
    if user is None:
        return []
    await user.fetch_related("roles__permissions")

    schemas: list[dict[str, Any]] = []
    for spec in _REGISTRY.values():
        if await _user_has_tool_access(user, spec):
            schemas.append(spec.build_schema(user))
    return schemas


async def _resolve_user_approval_team_id(
    user: User, *, exclude_team_id: UUID | None = None
) -> UUID | None:
    """Pick a stable team anchor for personal-Bot approval records.

    Prefer a team the actor belongs to; superusers may anchor to any surviving
    team because ``create_execution`` bypasses the membership requirement for
    them. ``exclude_team_id`` lets callers skip a team that is about to be
    deleted (its CASCADE would remove the in-flight execution).
    """
    member_query = TeamMember.filter(user_id=user.id, team__is_deleted=False)
    if exclude_team_id is not None:
        member_query = member_query.filter(team_id__not=exclude_team_id)
    member = await member_query.order_by("joined_at").first()
    if member is not None:
        return member.team_id
    if getattr(user, "is_superuser", False):
        team_query = Team.filter(is_deleted=False)
        if exclude_team_id is not None:
            team_query = team_query.filter(id__not=exclude_team_id)
        team = await team_query.order_by("-is_default", "created_at").first()
        if team is not None:
            return team.id
    return None


def _format_platform_tool_error(exc: Exception, tool_name: str) -> dict[str, Any]:
    if isinstance(exc, ValidationError):
        details: list[dict[str, str]] = []
        fields: list[str] = []
        for err in exc.errors():
            field_path = ".".join(str(part) for part in err.get("loc", ()))
            if field_path:
                fields.append(field_path)
            details.append(
                {
                    "field": field_path or "<root>",
                    "message": str(err.get("msg") or "invalid value"),
                    "type": str(err.get("type") or "value_error"),
                }
            )
        return {
            "error": t("validation_error"),
            "fields": fields,
            "details": details,
        }
    if isinstance(exc, BusinessError):
        payload: dict[str, Any] = {
            "error": t(exc.msg_key or "tool_execution_failed", **exc.kwargs)
        }
        if isinstance(exc.data, dict) and exc.data:
            for key, value in exc.data.items():
                if key not in payload:
                    payload[key] = value
        return payload
    logger.exception("Colsland Bot platform tool %s failed: %s", tool_name, exc)
    return {
        "error": exception_to_user_message(exc, fallback_key="tool_execution_failed")
    }


async def _execute_with_approval(
    spec: BotPlatformToolSpec,
    arguments: dict[str, Any],
    context: BotPlatformToolContext,
) -> Any:
    """Gate a high-risk platform tool through Clouisle's native approval flow."""
    runtime = current_tool_identity()
    existing_execution = None
    if runtime is not None and runtime.run_id is not None and runtime.tool_call_id:
        existing_execution = await tool_approvals.find_execution_by_tool_call(
            run_kind=coerce_execution_run_kind(getattr(runtime, "run_kind", "agent")),
            run_id=runtime.run_id,
            tool_call_id=runtime.tool_call_id,
        )

    if existing_execution is not None:
        if (
            existing_execution.actor_user_id != context.user.id
            or existing_execution.operation != spec.name
        ):
            raise BusinessError(
                code=403, msg_key="tool_execution_access_denied", status_code=403
            )
        team_id = existing_execution.team_id
        preview_parameters: dict[str, Any] | None = None
    else:
        plan: BotPlatformApprovalPlan | None = None
        if spec.prepare_approval is not None:
            plan = await spec.prepare_approval(arguments, context)
        resolved_team_id = (
            plan.team_id if plan is not None else None
        ) or await _resolve_user_approval_team_id(context.user)
        if resolved_team_id is None:
            # ToolExecution.team is a non-null CASCADE FK and
            # create_execution requires team membership for non-superusers.
            # With no team available there is no schema-safe global anchor;
            # supporting global/platform approvals (for example
            # admin_create_team on an empty instance) needs a schema revision.
            return json.dumps(
                {
                    "error": t("tool_approval_unavailable"),
                    "tool_name": spec.name,
                    "success": False,
                },
                ensure_ascii=False,
            )
        team_id = resolved_team_id
        preview_parameters = (
            plan.preview
            if plan is not None and plan.preview is not None
            else dict(arguments)
        )

    schema = spec.build_schema(context.user)
    fn = schema.get("function", {}) if isinstance(schema, dict) else {}
    descriptor = {
        "name": spec.name,
        "description": str(fn.get("description") or spec.name),
        "parameters": [],
        "definition_version": 1,
    }
    definition = await get_builtin_definition(team_id, spec.name, descriptor=descriptor)

    entrypoint = (
        coerce_execution_entrypoint(
            runtime.entrypoint, default=ExecutionEntrypoint.CHAT.value
        )
        if runtime is not None
        else ExecutionEntrypoint.AGENT_RUN
    )
    entrypoint_id = (
        runtime.entrypoint_id
        if runtime is not None and runtime.entrypoint_id
        else (
            str(context.workflow_run_id)
            if context.workflow_run_id is not None
            else str(context.conversation_id)
            if context.conversation_id is not None
            else str(context.agent.id)
        )
    )
    run_kind = (
        coerce_execution_run_kind(getattr(runtime, "run_kind", "agent"))
        if runtime and runtime.run_id
        else None
    )
    run_id = runtime.run_id if runtime else None
    tool_call_id = runtime.tool_call_id if runtime else None
    interactive = runtime.interactive if runtime else False
    effective_policy = ToolApprovalPolicy(default_decision=ApprovalDecision.ALLOW)

    if existing_execution is None:
        execution = await tool_approvals.create_execution(
            tool=definition,
            operation=spec.name,
            parameters=arguments,
            preview_parameters=preview_parameters,
            actor=context.user,
            team_id=team_id,
            entrypoint=entrypoint,
            entrypoint_id=entrypoint_id,
            run_kind=run_kind,
            run_id=run_id,
            tool_call_id=tool_call_id,
            connection_binding=None,
            connection_account_label=None,
            policy=effective_policy,
            entrypoint_interactive=interactive,
            require_caller_confirmation=True,
            sensitive_fields=[],
        )
    else:
        if existing_execution.tool_id != definition.id:
            raise BusinessError(
                code=403, msg_key="tool_execution_access_denied", status_code=403
            )
        execution = existing_execution

    if execution.status == ToolExecutionStatus.AWAITING_APPROVAL:
        if runtime is not None and runtime.tool_call_prefix:
            try:
                await tool_approvals.cancel_execution(
                    execution.id,
                    reason=ToolExecutionCancelReason.CANCELLED,
                )
            except Exception:
                logger.warning(
                    "Failed to cancel un-resumable platform tool approval %s",
                    execution.id,
                    exc_info=True,
                )
            return json.dumps(
                {
                    "error": t("tool_approval_unavailable"),
                    "tool_name": spec.name,
                    "success": False,
                },
                ensure_ascii=False,
            )
        return ToolInteractionRequest(
            tool_name=spec.name,
            arguments={
                "interaction_kind": "tool_approval",
                "execution_id": str(execution.id),
            },
        )
    if execution.status != ToolExecutionStatus.READY:
        raise BusinessError(
            code=409, msg_key="tool_execution_not_ready", status_code=409
        )

    async def authorize(_execution: Any) -> None:
        fresh_tool = await Tool.get_or_none(id=definition.id)
        actor = await User.get_or_none(id=context.user.id, is_active=True)
        if fresh_tool is None or actor is None or not fresh_tool.is_enabled:
            raise BusinessError(code=403, msg_key="tool_access_denied", status_code=403)
        await actor.fetch_related("roles__permissions")
        if not await _user_has_tool_access(actor, spec):
            raise BusinessError(
                code=403,
                msg_key="operation_not_permitted",
                status_code=403,
                permission=spec.required_permission or "",
            )
        if fresh_tool.definition_version != definition.definition_version:
            raise BusinessError(
                code=409, msg_key="tool_approval_binding_changed", status_code=409
            )

    evaluation = tool_approvals.evaluate_policy(
        [PolicyLayer(source=PolicySource.TOOL, label="tool", policy=effective_policy)],
        spec.name,
        entrypoint_interactive=interactive,
        require_caller_confirmation=True,
    )
    token = uuid4().hex
    await tool_approvals.claim_execution(
        execution.id,
        claim_token=token,
        binding=None,
        tool_definition_version=definition.definition_version,
        authorizer=authorize,
        policy_hash=evaluation.policy_hash,
    )
    parameters = await tool_approvals.load_execution_parameters(
        execution.id, claim_token=token
    )
    with execution_identity_scope(execution.id):
        try:
            result = await spec.execute(parameters, context)
        except Exception as exc:
            error_payload = {
                **_format_platform_tool_error(exc, spec.name),
                "success": False,
            }
            await tool_approvals.mark_execution_failed(
                execution.id,
                claim_token=token,
                error_code="tool_execution_failed",
            )
            return json.dumps(error_payload, ensure_ascii=False)
        except BaseException:
            await tool_approvals.mark_execution_outcome_unknown(
                execution.id, claim_token=token
            )
            raise
    try:
        await tool_approvals.mark_execution_succeeded(execution.id, claim_token=token)
    except BusinessError as exc:
        # A tool may delete the team that anchors its own execution (for
        # example a legacy admin_delete_team approval anchored to the target).
        # The team deletion CASCADE removes the execution row after the side
        # effect succeeded; do not report the successful call as a failure.
        if exc.code != ResponseCode.TOOL_EXECUTION_NOT_FOUND:
            raise
    return result


async def execute_colsland_bot_platform_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    agent: Agent,
    user: User,
    conversation_id: Any = None,
    workflow_run_id: Any = None,
    session_id: str | None = None,
) -> Any:
    """Authorize and execute a registered Colsland Bot platform tool."""
    _ensure_platform_tools_registered()
    spec = _REGISTRY.get(tool_name)
    if spec is None:
        return json.dumps(
            {"error": t("tool_not_found", tool_name=tool_name)},
            ensure_ascii=False,
        )

    user_id = getattr(user, "id", None)
    if user_id is None or getattr(agent, "created_by_id", None) != user_id:
        return json.dumps(
            {"error": t("agent_access_denied")},
            ensure_ascii=False,
        )

    await user.fetch_related("roles__permissions")
    if not await _user_has_tool_access(user, spec):
        return json.dumps(
            {
                "error": t(
                    "operation_not_permitted",
                    permission=spec.required_permission or "",
                )
            },
            ensure_ascii=False,
        )

    context = BotPlatformToolContext(
        agent=agent,
        user=user,
        conversation_id=conversation_id,
        workflow_run_id=workflow_run_id,
        session_id=session_id,
    )
    try:
        if spec.requires_approval:
            return await _execute_with_approval(spec, arguments or {}, context)
        return await spec.execute(arguments or {}, context)
    except Exception as exc:
        return json.dumps(
            _format_platform_tool_error(exc, tool_name),
            ensure_ascii=False,
        )
