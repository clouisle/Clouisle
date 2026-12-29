"""Stage 5 Agent and Workflow authoring tools for Colsland Bot."""

from __future__ import annotations

import copy
import json
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from tortoise.transactions import in_transaction

from app.api.team_access import check_team_permission
from app.api.v1.endpoints import agents as agents_api
from app.api.v1.endpoints import workflows as workflows_api
from app.api.workflow_access import check_workflow_access
from app.core.i18n import t
from app.models.agent import (
    Agent,
    AgentKnowledgeBase,
    AgentStatus,
    AgentVisibility,
    RAGMode,
)
from app.models.knowledge_base import KnowledgeBase, KnowledgeBaseShare
from app.models.model import TeamModel
from app.models.workflow import (
    TriggerType,
    Workflow,
    WorkflowStatus,
    WorkflowVersion,
    WorkflowVisibility,
)
from app.schemas.agent import ToolConfig as AgentToolConfig
from app.schemas.response import BusinessError, ResponseCode
from app.services.audit_log import AuditLogService
from app.services.colsland_bot import is_colsland_bot_agent
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)
from app.services.skill import SkillService
from app.services.tool_connections import ToolConnectionService
from app.services.workflow.definition_rules import validate_container_nodes
from app.services.workflow.pause_approvers import validate_pause_approvers
from app.services.workflow.plan import ExecutionPlan

GROUP_APP_AUTHORING = "AppAuthoring"
_VALID_RAG_MODES = frozenset(m.value for m in RAGMode)
_VALID_AGENT_VISIBILITIES = frozenset(v.value for v in AgentVisibility)
_VALID_WORKFLOW_VISIBILITIES = frozenset(v.value for v in WorkflowVisibility)
_VALID_TRIGGER_TYPES = frozenset(t.value for t in TriggerType)


def _enum_str(value: Any) -> str:
    return str(getattr(value, "value", value))


def _iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _parse_uuid(raw: Any, *, field_name: str) -> UUID:
    if not isinstance(raw, str) or not raw.strip():
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "must be a valid UUID string"},
        )
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name, "detail": "invalid UUID format"},
        ) from exc


def _parse_optional_uuid(raw: Any, *, field_name: str) -> UUID | None:
    if raw is None or raw == "":
        return None
    return _parse_uuid(raw, field_name=field_name)


def _clean_optional_str(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    return stripped or None


async def _load_non_bot_agent(
    agent_id: UUID,
    ctx: BotPlatformToolContext,
    *,
    require_write: bool = False,
) -> Agent:
    agent = await agents_api.check_agent_access(
        agent_id, ctx.user, require_write=require_write
    )
    if is_colsland_bot_agent(agent):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="permission_denied",
            status_code=403,
            data={
                "detail": "personal Colsland Bot cannot be modified through authoring tools"
            },
        )
    return agent


def _serialize_agent_detail(agent: Agent) -> dict[str, Any]:
    return {
        "id": str(agent.id),
        "agent_id": str(agent.id),
        "team_id": str(agent.team_id) if agent.team_id else None,
        "name": agent.name,
        "description": agent.description,
        "icon": agent.icon,
        "model_id": str(agent.model_id) if agent.model_id else None,
        "system_prompt": agent.system_prompt,
        "max_iterations": agent.max_iterations,
        "status": _enum_str(agent.status),
        "visibility": _enum_str(agent.visibility),
        "rag_mode": _enum_str(agent.rag_mode),
        "enable_memory": bool(agent.enable_memory),
        "enable_attachments": bool(agent.enable_attachments),
        "enable_user_input_request": bool(agent.enable_user_input_request),
        "tools_config": list(agent.tools_config or []),
        "tools_credentials_configured": bool(agent.tools_credentials),
        "created_at": _iso_or_none(agent.created_at),
        "updated_at": _iso_or_none(agent.updated_at),
    }


def _serialize_workflow_meta(workflow: Workflow) -> dict[str, Any]:
    definition = workflow.definition if isinstance(workflow.definition, dict) else {}
    nodes = definition.get("nodes") if isinstance(definition.get("nodes"), list) else []
    edges = definition.get("edges") if isinstance(definition.get("edges"), list) else []
    return {
        "id": str(workflow.id),
        "workflow_id": str(workflow.id),
        "team_id": str(workflow.team_id),
        "name": workflow.name,
        "description": workflow.description,
        "icon": workflow.icon,
        "status": _enum_str(workflow.status),
        "visibility": _enum_str(workflow.visibility),
        "version": workflow.version,
        "trigger_type": _enum_str(workflow.trigger_type),
        "variables": list(workflow.variables or []),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "created_at": _iso_or_none(workflow.created_at),
        "updated_at": _iso_or_none(workflow.updated_at),
    }


async def _validate_workflow_definition(
    workflow: Workflow, definition: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    nodes = definition.get("nodes") if isinstance(definition.get("nodes"), list) else []
    if not nodes:
        return ["Workflow has no nodes defined."]
    try:
        plan = ExecutionPlan.from_workflow(definition)
        errors.extend(plan.validate())
    except Exception as exc:
        errors.append(str(exc))
    try:
        errors.extend(await validate_container_nodes(workflow.team_id, definition))
    except Exception as exc:
        errors.append(str(exc))
    try:
        errors.extend(await validate_pause_approvers(workflow.team_id, definition))
    except Exception as exc:
        errors.append(str(exc))
    return errors


# ---------------------------------------------------------------------------
# Agent Authoring (1-7)
# ---------------------------------------------------------------------------


def _get_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_get_agent",
            "description": "Inspect full configuration of a non-Bot agent (credentials are never exposed).",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                },
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_agent(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    agent = await _load_non_bot_agent(agent_id, ctx)
    return json.dumps(_serialize_agent_detail(agent), ensure_ascii=False)


def _create_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_agent",
            "description": "Create a new team Agent in draft status (call platform_publish_agent to publish).",
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "icon": {"type": "string"},
                    "model_id": {
                        "type": "string",
                        "description": "Optional TeamModel UUID.",
                    },
                    "system_prompt": {"type": "string"},
                    "max_iterations": {"type": "integer"},
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_AGENT_VISIBILITIES),
                    },
                    "rag_mode": {"type": "string", "enum": sorted(_VALID_RAG_MODES)},
                    "enable_memory": {"type": "boolean"},
                    "enable_attachments": {"type": "boolean"},
                    "enable_user_input_request": {"type": "boolean"},
                    "tools_config": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["team_id", "name"],
                "additionalProperties": False,
            },
        },
    }


async def _validate_agent_team_model(team_id: UUID, model_id: UUID | None) -> None:
    if model_id is None:
        return
    team_model = await TeamModel.filter(
        id=model_id,
        team_id=team_id,
        is_enabled=True,
    ).first()
    if not team_model:
        raise BusinessError(
            code=ResponseCode.MODEL_NOT_AUTHORIZED,
            msg_key="model_not_authorized",
        )


async def _validate_agent_knowledge_bases(team_id: UUID, kb_ids: list[UUID]) -> None:
    for kb_id in kb_ids:
        kb = await KnowledgeBase.filter(id=kb_id).first()
        is_accessible = False
        if kb:
            kb_team_id = getattr(kb, "team_id", None) or (
                kb.team.id
                if hasattr(kb, "team") and kb.team and hasattr(kb.team, "id")
                else None
            )
            if kb_team_id is None or kb_team_id == team_id:
                is_accessible = True
            else:
                try:
                    is_accessible = bool(
                        await KnowledgeBaseShare.filter(
                            knowledge_base_id=kb.id,
                            shared_with_team_id=team_id,
                        ).exists()
                    )
                except Exception:
                    is_accessible = False
        if not kb or not is_accessible:
            raise BusinessError(
                code=ResponseCode.KB_NOT_FOUND,
                msg_key="kb_not_found",
                status_code=404,
            )


def _parse_agent_tools_config(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "tools_config", "detail": "must be an array"},
        )
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        try:
            normalized.append(
                AgentToolConfig.model_validate(item).model_dump(mode="json")
            )
        except ValidationError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "field": "tools_config",
                    "index": index,
                    "detail": str(exc),
                },
            ) from exc
    return normalized


async def _validate_agent_tools_config(
    ctx: BotPlatformToolContext,
    team_id: UUID,
    tools_config: list[dict[str, Any]],
    *,
    agent: Agent | None = None,
) -> None:
    await SkillService.validate_agent_skill_configs(agent, tools_config, team_id)
    await ToolConnectionService.assert_tools_config_bindings_allowed(
        actor=ctx.user,
        team_id=team_id,
        tools_config=tools_config,
    )


async def _exec_create_agent(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_permission(team_id, ctx.user, "agent:create")
    name = _clean_optional_str(args.get("name"))
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    if await Agent.filter(team_id=team.id, name=name).first():
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="agent_name_exists",
        )
    visibility = str(args.get("visibility") or AgentVisibility.TEAM.value)
    if visibility not in _VALID_AGENT_VISIBILITIES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "visibility", "allowed": sorted(_VALID_AGENT_VISIBILITIES)},
        )
    rag_mode = str(args.get("rag_mode") or RAGMode.AGENTIC.value)
    if rag_mode not in _VALID_RAG_MODES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "rag_mode", "allowed": sorted(_VALID_RAG_MODES)},
        )
    model_id = _parse_optional_uuid(args.get("model_id"), field_name="model_id")
    await _validate_agent_team_model(team.id, model_id)
    tools_config = _parse_agent_tools_config(args.get("tools_config"))
    await _validate_agent_tools_config(ctx, team.id, tools_config)
    max_iter = args.get("max_iterations", 5)
    if isinstance(max_iter, bool) or not isinstance(max_iter, int):
        max_iter = 5
    max_iter = max(1, min(max_iter, 200))

    agent = await Agent.create(
        team=team,
        name=name,
        description=args.get("description"),
        icon=args.get("icon"),
        model_id=model_id,
        system_prompt=args.get("system_prompt"),
        max_iterations=max_iter,
        status=AgentStatus.DRAFT,
        visibility=AgentVisibility(visibility),
        rag_mode=RAGMode(rag_mode),
        enable_memory=bool(args.get("enable_memory", False)),
        enable_attachments=bool(args.get("enable_attachments", False)),
        enable_user_input_request=bool(args.get("enable_user_input_request", False)),
        tools_config=tools_config,
        created_by=ctx.user,
        is_colsland_bot=False,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="create_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(agent, "agent")
        ),
        metadata={"team_id": str(team.id), "source": "colsland_bot"},
    )
    data = _serialize_agent_detail(agent)
    data["success"] = True
    data["next_action_hint"] = (
        "Created in draft status; call platform_publish_agent (requires approval) to publish."
    )
    return json.dumps(data, ensure_ascii=False)


def _update_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_agent",
            "description": "Update configuration of a non-Bot agent (never exposes or modifies personal Colsland Bot).",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": ["string", "null"]},
                    "icon": {"type": ["string", "null"]},
                    "model_id": {
                        "type": ["string", "null"],
                        "description": "Optional TeamModel UUID to bind (null clears).",
                    },
                    "knowledge_base_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Replacement list of KnowledgeBase UUIDs bound to this agent.",
                    },
                    "system_prompt": {"type": ["string", "null"]},
                    "max_iterations": {"type": "integer"},
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_AGENT_VISIBILITIES),
                    },
                    "rag_mode": {"type": "string", "enum": sorted(_VALID_RAG_MODES)},
                    "enable_memory": {"type": "boolean"},
                    "enable_attachments": {"type": "boolean"},
                    "enable_user_input_request": {"type": "boolean"},
                    "tools_config": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_agent(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    agent = await _load_non_bot_agent(agent_id, ctx, require_write=True)
    if agent.team_id is None:
        raise BusinessError(
            code=ResponseCode.AGENT_ACCESS_DENIED,
            msg_key="agent_access_denied",
            status_code=403,
        )
    await check_team_permission(agent.team_id, ctx.user, "agent:update")
    audit_before = AuditLogService.snapshot(agent, "agent")
    changed: list[str] = []

    new_name: str | None = None
    if "name" in args and args["name"] is not None:
        new_name = _clean_optional_str(args["name"])
        if not new_name:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "name"},
            )
        if (
            new_name != agent.name
            and await Agent.filter(team_id=agent.team_id, name=new_name)
            .exclude(id=agent.id)
            .first()
        ):
            raise BusinessError(
                code=ResponseCode.DUPLICATE_NAME,
                msg_key="agent_name_exists",
            )

    has_model_id = "model_id" in args
    new_model_id: UUID | None = None
    if has_model_id:
        new_model_id = _parse_optional_uuid(args["model_id"], field_name="model_id")
        await _validate_agent_team_model(agent.team_id, new_model_id)

    has_kb_ids = "knowledge_base_ids" in args and isinstance(
        args["knowledge_base_ids"], list
    )
    new_kb_ids: list[UUID] = []
    if has_kb_ids:
        new_kb_ids = list(
            dict.fromkeys(
                _parse_uuid(k, field_name="knowledge_base_ids")
                for k in args["knowledge_base_ids"]
            )
        )
        await _validate_agent_knowledge_bases(agent.team_id, new_kb_ids)

    new_visibility: AgentVisibility | None = None
    if "visibility" in args and args["visibility"] is not None:
        vis = str(args["visibility"])
        if vis not in _VALID_AGENT_VISIBILITIES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "field": "visibility",
                    "allowed": sorted(_VALID_AGENT_VISIBILITIES),
                },
            )
        new_visibility = AgentVisibility(vis)

    new_rag_mode: RAGMode | None = None
    if "rag_mode" in args and args["rag_mode"] is not None:
        rm = str(args["rag_mode"])
        if rm not in _VALID_RAG_MODES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "rag_mode", "allowed": sorted(_VALID_RAG_MODES)},
            )
        new_rag_mode = RAGMode(rm)

    has_tools_config = "tools_config" in args and args["tools_config"] is not None
    new_tools_config: list[dict[str, Any]] = []
    if has_tools_config:
        new_tools_config = _parse_agent_tools_config(args["tools_config"])
        await _validate_agent_tools_config(
            ctx, agent.team_id, new_tools_config, agent=agent
        )

    if new_name is not None:
        agent.name = new_name
        changed.append("name")
    for field in ("description", "icon", "system_prompt"):
        if field in args:
            setattr(agent, field, args[field])
            changed.append(field)
    if has_model_id:
        agent.model_id = new_model_id
        changed.append("model_id")
    if has_kb_ids:
        changed.append("knowledge_base_ids")
    if (
        "max_iterations" in args
        and isinstance(args["max_iterations"], int)
        and not isinstance(args["max_iterations"], bool)
    ):
        agent.max_iterations = max(1, min(args["max_iterations"], 200))
        changed.append("max_iterations")
    if new_visibility is not None:
        agent.visibility = new_visibility
        changed.append("visibility")
    if new_rag_mode is not None:
        agent.rag_mode = new_rag_mode
        changed.append("rag_mode")
    for bfield in ("enable_memory", "enable_attachments", "enable_user_input_request"):
        if bfield in args and isinstance(args[bfield], bool):
            setattr(agent, bfield, args[bfield])
            changed.append(bfield)
    if has_tools_config:
        agent.tools_config = new_tools_config
        changed.append("tools_config")

    if changed:
        async with in_transaction():
            await agent.save()
            if has_kb_ids:
                await AgentKnowledgeBase.filter(agent_id=agent.id).delete()
                if new_kb_ids:
                    await AgentKnowledgeBase.bulk_create(
                        [
                            AgentKnowledgeBase(agent_id=agent.id, knowledge_base_id=kid)
                            for kid in new_kb_ids
                        ]
                    )
        await AuditLogService.log(
            user=ctx.user,
            action="update_agent",
            resource_type="agent",
            resource_id=agent.id,
            resource_name=agent.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(agent, "agent")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )

    data = _serialize_agent_detail(agent)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False)


def _duplicate_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_duplicate_agent",
            "description": "Clone an existing non-Bot agent into a new draft copy.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "name": {
                        "type": "string",
                        "description": "Optional name for the copy.",
                    },
                },
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_duplicate_agent(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    source_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    source = await _load_non_bot_agent(source_id, ctx)
    if source.team_id is None:
        raise BusinessError(
            code=ResponseCode.AGENT_ACCESS_DENIED,
            msg_key="agent_access_denied",
            status_code=403,
        )
    await check_team_permission(source.team_id, ctx.user, "agent:create")
    new_name = _clean_optional_str(args.get("name")) or f"{source.name} (Copy)"
    if await Agent.filter(team_id=source.team_id, name=new_name).first():
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="agent_name_exists",
        )
    await _validate_agent_team_model(source.team_id, source.model_id)
    tools_config = _parse_agent_tools_config(source.tools_config)
    await _validate_agent_tools_config(ctx, source.team_id, tools_config)
    kb_associations = await AgentKnowledgeBase.filter(agent_id=source.id)
    async with in_transaction():
        clone = await Agent.create(
            team_id=source.team_id,
            name=new_name,
            description=source.description,
            icon=source.icon,
            model_id=source.model_id,
            system_prompt=source.system_prompt,
            max_iterations=source.max_iterations,
            status=AgentStatus.DRAFT,
            visibility=source.visibility,
            rag_mode=source.rag_mode,
            enable_memory=source.enable_memory,
            enable_attachments=source.enable_attachments,
            enable_user_input_request=source.enable_user_input_request,
            tools_config=tools_config,
            created_by=ctx.user,
            is_colsland_bot=False,
        )
        if kb_associations:
            await AgentKnowledgeBase.bulk_create(
                [
                    AgentKnowledgeBase(
                        agent_id=clone.id,
                        knowledge_base_id=akb.knowledge_base_id,
                        retrieval_top_k=akb.retrieval_top_k,
                        score_threshold=akb.score_threshold,
                        search_mode=akb.search_mode,
                    )
                    for akb in kb_associations
                ]
            )
    await AuditLogService.log(
        user=ctx.user,
        action="create_agent",
        resource_type="agent",
        resource_id=clone.id,
        resource_name=clone.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(clone, "agent")
        ),
        metadata={"duplicated_from": str(source.id), "source": "colsland_bot"},
    )
    data = _serialize_agent_detail(clone)
    data["success"] = True
    data["duplicated_from"] = str(source.id)
    return json.dumps(data, ensure_ascii=False)


def _publish_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_publish_agent",
            "description": "Publish a draft agent. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"agent_id": {"type": "string"}},
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


def _unpublish_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_unpublish_agent",
            "description": "Unpublish an agent back to draft status. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"agent_id": {"type": "string"}},
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_agent_status_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    agent = await _load_non_bot_agent(agent_id, ctx, require_write=True)
    return BotPlatformApprovalPlan(
        team_id=agent.team_id,
        preview={
            "agent_id": str(agent.id),
            "name": agent.name,
            "current_status": _enum_str(agent.status),
        },
    )


async def _exec_publish_agent(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    agent = await _load_non_bot_agent(agent_id, ctx, require_write=True)
    old_status = _enum_str(agent.status)
    agent.status = AgentStatus.PUBLISHED
    await agent.save(update_fields=["status"])
    await AuditLogService.log(
        user=ctx.user,
        action="publish_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {"status": old_status}, {"status": AgentStatus.PUBLISHED.value}
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "agent_id": str(agent.id),
            "name": agent.name,
            "status": AgentStatus.PUBLISHED.value,
        },
        ensure_ascii=False,
    )


async def _exec_unpublish_agent(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    agent = await _load_non_bot_agent(agent_id, ctx, require_write=True)
    old_status = _enum_str(agent.status)
    agent.status = AgentStatus.DRAFT
    await agent.save(update_fields=["status"])
    await AuditLogService.log(
        user=ctx.user,
        action="unpublish_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {"status": old_status}, {"status": AgentStatus.DRAFT.value}
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "agent_id": str(agent.id),
            "name": agent.name,
            "status": AgentStatus.DRAFT.value,
        },
        ensure_ascii=False,
    )


def _delete_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_agent",
            "description": "Permanently delete a non-Bot agent. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"agent_id": {"type": "string"}},
                "required": ["agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_delete_agent(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    agent = await _load_non_bot_agent(agent_id, ctx, require_write=True)
    audit_before = AuditLogService.snapshot(agent, "agent")
    payload = {"success": True, "agent_id": str(agent.id), "name": agent.name}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    await agent.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Workflow Authoring (8-13)
# ---------------------------------------------------------------------------


def _inspect_workflow_nodes_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_inspect_workflow_nodes",
            "description": "Summarize a workflow's nodes/edges and run static graph/container/approver validation.",
            "parameters": {
                "type": "object",
                "properties": {"workflow_id": {"type": "string"}},
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_inspect_workflow_nodes(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    workflow = await check_workflow_access(workflow_id, ctx.user)
    definition = workflow.definition if isinstance(workflow.definition, dict) else {}
    nodes = definition.get("nodes") if isinstance(definition.get("nodes"), list) else []
    edges = definition.get("edges") if isinstance(definition.get("edges"), list) else []
    errors = await _validate_workflow_definition(workflow, definition)

    node_summaries = [
        {
            "id": str(node.get("id")),
            "type": node.get("type"),
            "label": (node.get("data") or {}).get("label")
            if isinstance(node.get("data"), dict)
            else None,
        }
        for node in nodes
        if isinstance(node, dict)
    ]
    edge_summaries = [
        {
            "id": str(edge.get("id")),
            "source": edge.get("source"),
            "target": edge.get("target"),
        }
        for edge in edges
        if isinstance(edge, dict)
    ]
    return json.dumps(
        {
            **_serialize_workflow_meta(workflow),
            "nodes": node_summaries,
            "edges": edge_summaries,
            "valid": len(errors) == 0,
            "validation_errors": errors,
        },
        ensure_ascii=False,
    )


def _create_workflow_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_create_workflow",
            "description": (
                "Create a blank draft workflow or clone an existing workflow via source_workflow_id."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_WORKFLOW_VISIBILITIES),
                        "description": "Visibility within the team (default private: creator-only until changed to team).",
                    },
                    "source_workflow_id": {
                        "type": "string",
                        "description": "Optional workflow UUID to clone.",
                    },
                },
                "required": ["team_id", "name"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_workflow(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_uuid(args.get("team_id"), field_name="team_id")
    team = await check_team_permission(team_id, ctx.user, "workflow:create")
    name = _clean_optional_str(args.get("name"))
    if not name:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    if await Workflow.filter(team_id=team.id, name=name).first():
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="workflow_name_exists",
        )
    visibility = str(args.get("visibility") or WorkflowVisibility.PRIVATE.value)
    if visibility not in _VALID_WORKFLOW_VISIBILITIES:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "visibility",
                "allowed": sorted(_VALID_WORKFLOW_VISIBILITIES),
            },
        )
    source_id = _parse_optional_uuid(
        args.get("source_workflow_id"), field_name="source_workflow_id"
    )
    if source_id is not None:
        source = await check_workflow_access(source_id, ctx.user)
        definition = copy.deepcopy(source.definition or {"nodes": [], "edges": []})
        await workflows_api.reject_container_approval_nodes(team.id, definition)
        await ToolConnectionService.assert_definition_bindings_allowed(
            actor=ctx.user,
            team_id=team.id,
            definition=definition,
        )
        variables = copy.deepcopy(source.variables or [])
        trigger_type = source.trigger_type
        trigger_config = copy.deepcopy(source.trigger_config or {})
    else:
        definition = {"nodes": [], "edges": []}
        variables = []
        trigger_type = TriggerType.MANUAL
        trigger_config = {}

    workflow = await Workflow.create(
        team=team,
        name=name,
        description=args.get("description"),
        visibility=WorkflowVisibility(visibility),
        status=WorkflowStatus.DRAFT,
        definition=definition,
        variables=variables,
        trigger_type=trigger_type,
        trigger_config=trigger_config,
        created_by=ctx.user,
    )
    await AuditLogService.log(
        user=ctx.user,
        action="create_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(workflow, "workflow")
        ),
        metadata={"team_id": str(team.id), "source": "colsland_bot"},
    )
    data = _serialize_workflow_meta(workflow)
    data["success"] = True
    data["next_action_hint"] = (
        "Created in draft status; configure nodes in the UI or via platform_update_workflow_node, then call platform_publish_workflow (requires approval)."
    )
    return json.dumps(data, ensure_ascii=False)


def _update_workflow_meta_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_workflow_meta",
            "description": "Update workflow metadata (name, description, visibility, trigger_type, variables).",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": ["string", "null"]},
                    "visibility": {
                        "type": "string",
                        "enum": sorted(_VALID_WORKFLOW_VISIBILITIES),
                        "description": "Visibility within the team (default private: creator-only until changed to team).",
                    },
                    "trigger_type": {
                        "type": "string",
                        "enum": sorted(_VALID_TRIGGER_TYPES),
                    },
                    "variables": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_workflow_meta(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(workflow.team_id, ctx.user, "workflow:update")
    audit_before = AuditLogService.snapshot(workflow, "workflow")
    changed: list[str] = []

    if "name" in args and args["name"] is not None:
        new_name = _clean_optional_str(args["name"])
        if not new_name:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "name"},
            )
        if (
            new_name != workflow.name
            and await Workflow.filter(team_id=workflow.team_id, name=new_name)
            .exclude(id=workflow.id)
            .first()
        ):
            raise BusinessError(
                code=ResponseCode.DUPLICATE_NAME,
                msg_key="workflow_name_exists",
            )
        workflow.name = new_name
        changed.append("name")
    if "description" in args:
        workflow.description = args["description"]
        changed.append("description")
    if "visibility" in args and args["visibility"] is not None:
        vis = str(args["visibility"])
        if vis not in _VALID_WORKFLOW_VISIBILITIES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "field": "visibility",
                    "allowed": sorted(_VALID_WORKFLOW_VISIBILITIES),
                },
            )
        workflow.visibility = WorkflowVisibility(vis)
        changed.append("visibility")
    if "trigger_type" in args and args["trigger_type"] is not None:
        tt = str(args["trigger_type"])
        if tt not in _VALID_TRIGGER_TYPES:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "trigger_type", "allowed": sorted(_VALID_TRIGGER_TYPES)},
            )
        workflow.trigger_type = TriggerType(tt)
        changed.append("trigger_type")
    if "variables" in args and isinstance(args["variables"], list):
        workflow.variables = args["variables"]
        changed.append("variables")

    if changed:
        await workflow.save()
        await AuditLogService.log(
            user=ctx.user,
            action="update_workflow",
            resource_type="workflow",
            resource_id=workflow.id,
            resource_name=workflow.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(
                audit_before, AuditLogService.snapshot(workflow, "workflow")
            ),
            metadata={"changed": changed, "source": "colsland_bot"},
        )

    data = _serialize_workflow_meta(workflow)
    data["success"] = True
    data["changed"] = changed
    return json.dumps(data, ensure_ascii=False)


def _update_workflow_node_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_update_workflow_node",
            "description": (
                "Controlled single-node update (label and/or data.config shallow merge) "
                "with full static validation before saving."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow_id": {"type": "string"},
                    "node_id": {"type": "string"},
                    "label": {"type": "string"},
                    "config_patch": {
                        "type": "object",
                        "description": "Shallow patch merged into node.data.toolConfig (tool nodes) or node.data.config.",
                    },
                },
                "required": ["workflow_id", "node_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_workflow_node(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    node_id = _clean_optional_str(args.get("node_id"))
    if not node_id:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "node_id"},
        )
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    await check_team_permission(workflow.team_id, ctx.user, "workflow:update")
    definition = copy.deepcopy(
        workflow.definition
        if isinstance(workflow.definition, dict)
        else {"nodes": [], "edges": []}
    )
    nodes = definition.get("nodes") if isinstance(definition.get("nodes"), list) else []
    target = next(
        (n for n in nodes if isinstance(n, dict) and str(n.get("id")) == node_id),
        None,
    )
    if target is None:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND,
            msg_key="validation_error",
            status_code=404,
            data={"field": "node_id", "detail": f"Node {node_id} not found"},
        )

    data_obj = target.get("data")
    if not isinstance(data_obj, dict):
        data_obj = {}
        target["data"] = data_obj
    if "label" in args and args["label"] is not None:
        data_obj["label"] = str(args["label"])
    if "config_patch" in args and isinstance(args["config_patch"], dict):
        node_type = str(target.get("type") or "")
        container_key = "toolConfig" if node_type == "tool" else "config"
        container = data_obj.get(container_key)
        if not isinstance(container, dict):
            container = {}
            if node_type == "tool" and isinstance(data_obj.get("config"), dict):
                container = copy.deepcopy(data_obj["config"])
        data_obj[container_key] = container
        container.update(args["config_patch"])

    errors = await _validate_workflow_definition(workflow, definition)
    if errors:
        return json.dumps(
            {
                "success": False,
                "workflow_id": str(workflow.id),
                "node_id": node_id,
                "validation_errors": errors,
            },
            ensure_ascii=False,
        )
    await ToolConnectionService.assert_definition_bindings_allowed(
        actor=ctx.user,
        team_id=workflow.team_id,
        definition=definition,
    )

    workflow.definition = definition
    workflow.version = (workflow.version or 1) + 1
    await workflow.save(update_fields=["definition", "version"])
    await AuditLogService.log(
        user=ctx.user,
        action="update_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=None,
        metadata={"updated_node_id": node_id, "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "workflow_id": str(workflow.id),
            "node_id": node_id,
            "label": data_obj.get("label"),
            "valid": True,
        },
        ensure_ascii=False,
    )


def _publish_workflow_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_publish_workflow",
            "description": (
                "Publish a workflow after static validation passes. Requires explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {"workflow_id": {"type": "string"}},
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_publish_workflow_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    definition = workflow.definition if isinstance(workflow.definition, dict) else {}
    errors = await _validate_workflow_definition(workflow, definition)
    if errors:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"validation_errors": errors},
        )
    return BotPlatformApprovalPlan(
        team_id=workflow.team_id,
        preview={
            "workflow_id": str(workflow.id),
            "name": workflow.name,
            "current_status": _enum_str(workflow.status),
        },
    )


async def _exec_publish_workflow(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    definition = workflow.definition if isinstance(workflow.definition, dict) else {}
    errors = await _validate_workflow_definition(workflow, definition)
    if errors:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"validation_errors": errors},
        )
    old_status = _enum_str(workflow.status)
    existing_version = await WorkflowVersion.filter(
        workflow_id=workflow.id, version=workflow.version
    ).first()
    if not existing_version:
        await WorkflowVersion.create(
            workflow_id=workflow.id,
            version=workflow.version,
            definition=workflow.definition,
            variables=workflow.variables,
            trigger_type=workflow.trigger_type,
            trigger_config=workflow.trigger_config,
            description=t("workflow_published_version_desc"),
            created_by=ctx.user,
        )
    workflow.status = WorkflowStatus.PUBLISHED
    await workflow.save(update_fields=["status"])
    await AuditLogService.log(
        user=ctx.user,
        action="publish_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="update",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {"status": old_status}, {"status": WorkflowStatus.PUBLISHED.value}
        ),
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "workflow_id": str(workflow.id),
            "name": workflow.name,
            "status": WorkflowStatus.PUBLISHED.value,
            "version": workflow.version,
        },
        ensure_ascii=False,
    )


def _delete_workflow_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "platform_delete_workflow",
            "description": "Permanently delete a workflow. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {"workflow_id": {"type": "string"}},
                "required": ["workflow_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_workflow_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    return BotPlatformApprovalPlan(
        team_id=workflow.team_id,
        preview={"workflow_id": str(workflow.id), "name": workflow.name},
    )


async def _exec_delete_workflow(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    workflow_id = _parse_uuid(args.get("workflow_id"), field_name="workflow_id")
    workflow = await check_workflow_access(workflow_id, ctx.user, require_write=True)
    audit_before = AuditLogService.snapshot(workflow, "workflow")
    payload = {"success": True, "workflow_id": str(workflow.id), "name": workflow.name}
    await AuditLogService.log(
        user=ctx.user,
        action="delete_workflow",
        resource_type="workflow",
        resource_id=workflow.id,
        resource_name=workflow.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={"source": "colsland_bot"},
    )
    await workflow.delete()
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Register Stage 5 AppAuthoring tools (13 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="platform_get_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_get_agent",
        build_schema=_get_agent_schema,
        execute=_exec_get_agent,
        required_permission="agent:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_create_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_create_agent",
        build_schema=_create_agent_schema,
        execute=_exec_create_agent,
        required_permission="agent:create",
    ),
    BotPlatformToolSpec(
        name="platform_update_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_update_agent",
        build_schema=_update_agent_schema,
        execute=_exec_update_agent,
        required_permission="agent:update",
    ),
    BotPlatformToolSpec(
        name="platform_duplicate_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_duplicate_agent",
        build_schema=_duplicate_agent_schema,
        execute=_exec_duplicate_agent,
        required_permission="agent:create",
    ),
    BotPlatformToolSpec(
        name="platform_publish_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_publish_agent",
        build_schema=_publish_agent_schema,
        execute=_exec_publish_agent,
        required_permission="agent:publish",
        requires_approval=True,
        prepare_approval=_prepare_agent_status_approval,
    ),
    BotPlatformToolSpec(
        name="platform_unpublish_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_unpublish_agent",
        build_schema=_unpublish_agent_schema,
        execute=_exec_unpublish_agent,
        required_permission="agent:publish",
        requires_approval=True,
        prepare_approval=_prepare_agent_status_approval,
    ),
    BotPlatformToolSpec(
        name="platform_delete_agent",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_delete_agent",
        build_schema=_delete_agent_schema,
        execute=_exec_delete_agent,
        required_permission="agent:delete",
        requires_approval=True,
        prepare_approval=_prepare_agent_status_approval,
    ),
    BotPlatformToolSpec(
        name="platform_inspect_workflow_nodes",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_inspect_workflow_nodes",
        build_schema=_inspect_workflow_nodes_schema,
        execute=_exec_inspect_workflow_nodes,
        required_permission="workflow:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="platform_create_workflow",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_create_workflow",
        build_schema=_create_workflow_schema,
        execute=_exec_create_workflow,
        required_permission="workflow:create",
    ),
    BotPlatformToolSpec(
        name="platform_update_workflow_meta",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_update_workflow_meta",
        build_schema=_update_workflow_meta_schema,
        execute=_exec_update_workflow_meta,
        required_permission="workflow:update",
    ),
    BotPlatformToolSpec(
        name="platform_update_workflow_node",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_update_workflow_node",
        build_schema=_update_workflow_node_schema,
        execute=_exec_update_workflow_node,
        required_permission="workflow:update",
    ),
    BotPlatformToolSpec(
        name="platform_publish_workflow",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_publish_workflow",
        build_schema=_publish_workflow_schema,
        execute=_exec_publish_workflow,
        required_permission="workflow:publish",
        requires_approval=True,
        prepare_approval=_prepare_publish_workflow_approval,
    ),
    BotPlatformToolSpec(
        name="platform_delete_workflow",
        group=GROUP_APP_AUTHORING,
        display_name_key="tool_platform_delete_workflow",
        build_schema=_delete_workflow_schema,
        execute=_exec_delete_workflow,
        required_permission="workflow:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_workflow_approval,
    ),
):
    register_bot_platform_tool(_spec)
