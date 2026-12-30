"""Builtin tools and runtime-authorized progressive discovery for Colsland Bots."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.core.i18n import t
from app.llm.tools import tool_registry
from app.models.agent import Agent
from app.models.model import Model, ModelType
from app.models.skill import Skill
from app.models.tool import Tool, ToolShare, ToolType, ToolVisibility
from app.models.tool_approval import ExecutionEntrypoint
from app.models.user import TeamMember, User
from app.schemas.response import BusinessError
from app.schemas.tool import BUILTIN_TOOLS_METADATA
from app.services.builtin_tools import ensure_builtin_registry, get_builtin_definition
from app.services.skill import SkillService
from app.services.tool import ToolExecutor, build_mcp_config
from app.services.tool_context import (
    coerce_execution_entrypoint,
    coerce_execution_run_kind,
    current_tool_identity,
)
from app.services.tool_execution import (
    PendingToolApproval,
    ToolCallContext,
    authorize_tool_context,
    execute_stored_tool,
    resolve_tool_connection,
)

logger = logging.getLogger(__name__)

COLSLAND_BOT_CORE_BUILTINS: tuple[str, ...] = (
    "ask_user",
    "get_current_time",
    "format_datetime",
    "calculate",
    "unit_convert",
    "web_search",
    "fetch_webpage",
    "rss_feed_reader",
    "markitdown",
    "bash",
    "read",
    "write",
    "edit",
    "artifact",
)
COLSLAND_BOT_MEDIA_BUILTINS: tuple[str, ...] = (
    "generate_image",
    "generate_video",
)
COLSLAND_BOT_EXECUTABLE_BUILTINS: frozenset[str] = frozenset(
    (set(COLSLAND_BOT_CORE_BUILTINS) - {"ask_user"}) | set(COLSLAND_BOT_MEDIA_BUILTINS)
)
COLSLAND_BOT_L1_FAST_BUILTINS: tuple[str, ...] = (
    "get_current_time",
    "format_datetime",
    "calculate",
    "unit_convert",
    "web_search",
    "fetch_webpage",
)
COLSLAND_BOT_L1_FAST_BUILTIN_SET: frozenset[str] = frozenset(
    COLSLAND_BOT_L1_FAST_BUILTINS
)

MCP_SERVER_PLACEHOLDER_PREFIX = "mcp_server_"
MCP_LAZY_LIST_TIMEOUT_SECONDS = 10.0
MCP_AUTO_LOAD_LIMIT = 8


@dataclass(frozen=True, slots=True)
class AuthorizedBotTool:
    tool: Tool
    effective_team_id: UUID
    team_name: str
    is_shared: bool
    schema_name: str
    server_slug: str | None = None


@dataclass(frozen=True, slots=True)
class AuthorizedBotSkill:
    skill: Skill
    team_name: str | None
    schema_name: str


def _tool_type_value(tool: Tool) -> str:
    raw = getattr(tool, "type", None)
    return str(getattr(raw, "value", raw) or "")


def _tool_visibility_value(tool: Tool) -> str:
    raw = getattr(tool, "visibility", None)
    return str(getattr(raw, "value", raw) or "")


def _team_name(obj: Any) -> str:
    team = getattr(obj, "team", None)
    return str(getattr(team, "name", "") or "")


def _owner_suffix(tool: Tool, user: User) -> str:
    if not getattr(user, "is_superuser", False):
        return ""
    if _tool_visibility_value(tool) != ToolVisibility.PRIVATE.value:
        return ""
    creator = getattr(tool, "created_by", None)
    if creator is None or getattr(creator, "id", None) == user.id:
        return ""
    return f" (private, owner: {creator.username})"


def _build_context_tag(entry: AuthorizedBotTool, user: User) -> str:
    parts = [f"Team: {entry.team_name}"] if entry.team_name else []
    if entry.is_shared:
        parts.append("shared")
    tag = f"[{', '.join(parts)}]" if parts else ""
    return f"{tag}{_owner_suffix(entry.tool, user)}"


def _disambiguate_name(base: str, item_id: UUID, counts: Counter[str]) -> str:
    if counts[base] > 1:
        return f"{base}__{str(item_id).replace('-', '')[:8]}"
    return base


async def resolve_colsland_bot_stored_tools(
    user: User,
    *,
    tool_types: tuple[ToolType, ...],
) -> list[AuthorizedBotTool]:
    """Resolve enabled Custom/MCP tools authorized for ``user`` without network calls."""
    user_team_ids = set(
        await TeamMember.filter(user=user).values_list("team_id", flat=True)
    )
    is_superuser = bool(getattr(user, "is_superuser", False))
    type_values = [item.value for item in tool_types]

    candidates: dict[UUID, tuple[Tool, UUID, bool]] = {}
    if is_superuser:
        rows = (
            await Tool.filter(type__in=type_values, is_enabled=True)
            .prefetch_related("team", "created_by")
            .order_by("-updated_at")
        )
        rows.sort(key=lambda item: (0 if item.team_id in user_team_ids else 1,))
        for tool in rows:
            candidates[tool.id] = (tool, tool.team_id, False)
    elif user_team_ids:
        owned_rows = (
            await Tool.filter(
                team_id__in=list(user_team_ids),
                type__in=type_values,
                is_enabled=True,
            )
            .filter(
                Q(visibility=ToolVisibility.TEAM.value)
                | Q(visibility=ToolVisibility.PRIVATE.value, created_by_id=user.id)
            )
            .prefetch_related("team", "created_by")
            .order_by("-updated_at")
        )
        for tool in owned_rows:
            candidates[tool.id] = (tool, tool.team_id, False)

        shares = (
            await ToolShare.filter(
                shared_with_team_id__in=list(user_team_ids),
                tool__type__in=type_values,
                tool__is_enabled=True,
                tool__visibility=ToolVisibility.TEAM.value,
            )
            .prefetch_related("tool", "tool__team", "tool__created_by")
            .order_by("-shared_at")
        )
        for share in shares:
            tool = share.tool
            if tool.id not in candidates:
                candidates[tool.id] = (tool, share.shared_with_team_id, True)

    custom_counts = Counter(
        tool.name
        for tool, _, _ in candidates.values()
        if _tool_type_value(tool) == ToolType.CUSTOM.value
    )
    mcp_counts = Counter(
        tool.name
        for tool, _, _ in candidates.values()
        if _tool_type_value(tool) == ToolType.MCP.value
    )

    resolved: list[AuthorizedBotTool] = []
    for tool, effective_team_id, is_shared in candidates.values():
        t_type = _tool_type_value(tool)
        if t_type == ToolType.CUSTOM.value:
            slug = _disambiguate_name(tool.name, tool.id, custom_counts)
            resolved.append(
                AuthorizedBotTool(
                    tool=tool,
                    effective_team_id=effective_team_id,
                    team_name=_team_name(tool),
                    is_shared=is_shared,
                    schema_name=f"custom_{slug}",
                )
            )
        elif t_type == ToolType.MCP.value:
            slug = _disambiguate_name(tool.name, tool.id, mcp_counts)
            resolved.append(
                AuthorizedBotTool(
                    tool=tool,
                    effective_team_id=effective_team_id,
                    team_name=_team_name(tool),
                    is_shared=is_shared,
                    schema_name=f"{MCP_SERVER_PLACEHOLDER_PREFIX}{slug}",
                    server_slug=slug,
                )
            )
    return resolved


async def resolve_colsland_bot_skills(user: User) -> list[AuthorizedBotSkill]:
    """Resolve enabled system and team Skills authorized for ``user``."""
    user_team_ids = set(
        await TeamMember.filter(user=user).values_list("team_id", flat=True)
    )
    is_superuser = bool(getattr(user, "is_superuser", False))

    if is_superuser:
        rows = (
            await Skill.filter(is_enabled=True)
            .prefetch_related("team")
            .order_by("-updated_at")
        )
        rows.sort(
            key=lambda item: (
                0
                if item.team_id is None
                else (1 if item.team_id in user_team_ids else 2),
            )
        )
    else:
        scope = Q(team_id__isnull=True)
        if user_team_ids:
            scope |= Q(team_id__in=list(user_team_ids))
        rows = (
            await Skill.filter(is_enabled=True)
            .filter(scope)
            .prefetch_related("team")
            .order_by("-updated_at")
        )

    return [
        AuthorizedBotSkill(
            skill=skill,
            team_name=_team_name(skill) or None,
            schema_name=SkillService.build_tool_name(skill),
        )
        for skill in rows
    ]


def build_colsland_bot_l1_builtin_tools() -> list[dict[str, Any]]:
    """Build fast read-only builtin schemas exposed directly on L1 Coordinator."""
    ensure_builtin_registry()
    tools: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name in COLSLAND_BOT_L1_FAST_BUILTINS:
        for schema in tool_registry.to_openai_tools([name]):
            func_name = schema.get("function", {}).get("name")
            if func_name and func_name not in seen:
                seen.add(func_name)
                tools.append(schema)
    return tools


async def build_colsland_bot_builtin_tools() -> list[dict[str, Any]]:
    """Build always-visible platform builtin schemas for a Colsland Bot."""
    ensure_builtin_registry()
    tools: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(schema: dict[str, Any]) -> None:
        name = schema.get("function", {}).get("name")
        if name and name not in seen:
            seen.add(name)
            tools.append(schema)

    for name in COLSLAND_BOT_CORE_BUILTINS:
        for schema in tool_registry.to_openai_tools([name]):
            add(schema)
        for schema in tool_registry.to_openai_sandbox_tools([name]):
            add(schema)

    if await Model.filter(model_type=ModelType.TEXT_TO_IMAGE, is_enabled=True).exists():
        for schema in tool_registry.to_openai_tools(["generate_image"]):
            add(schema)

    if await Model.filter(model_type=ModelType.TEXT_TO_VIDEO, is_enabled=True).exists():
        for schema in tool_registry.to_openai_tools(["generate_video"]):
            add(schema)

    return tools


def _custom_tool_schema(entry: AuthorizedBotTool, user: User) -> dict[str, Any]:
    tool = entry.tool
    properties: dict[str, Any] = {}
    required: list[str] = []
    for param in tool.parameters or []:
        param_name = param.get("name")
        if not param_name:
            continue
        properties[param_name] = {
            "type": param.get("type", "string"),
            "description": param.get("description", ""),
        }
        if param.get("required"):
            required.append(param_name)

    tag = _build_context_tag(entry, user)
    base_desc = tool.description or tool.display_name or tool.name
    description = f"{tag} {base_desc}".strip() if tag else base_desc
    return {
        "type": "function",
        "function": {
            "name": entry.schema_name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _mcp_server_placeholder_schema(
    entry: AuthorizedBotTool, user: User
) -> dict[str, Any]:
    tool = entry.tool
    tag = _build_context_tag(entry, user)
    base_desc = tool.description or tool.display_name or tool.name
    description = (
        f"MCP Server {tag}: {base_desc}. "
        "Call load_tools with this server name to discover and load its remote tools."
    ).strip()
    return {
        "type": "function",
        "function": {
            "name": entry.schema_name,
            "description": description,
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }


async def build_colsland_bot_discoverable_tools(
    agent: Agent,
    user_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Build metadata-only discoverable tool schemas (Custom, MCP placeholders, Skills)."""
    resolved_user_id = user_id or getattr(agent, "created_by_id", None)
    if not resolved_user_id:
        return []
    user = await User.get_or_none(id=resolved_user_id)
    if user is None:
        return []

    schemas: list[dict[str, Any]] = []
    stored_tools = await resolve_colsland_bot_stored_tools(
        user, tool_types=(ToolType.CUSTOM, ToolType.MCP)
    )
    for entry in stored_tools:
        if _tool_type_value(entry.tool) == ToolType.CUSTOM.value:
            schemas.append(_custom_tool_schema(entry, user))
        elif entry.tool.mcp_config:
            schemas.append(_mcp_server_placeholder_schema(entry, user))

    for skill_entry in await resolve_colsland_bot_skills(user):
        schema = SkillService.to_tool_info(skill_entry.skill).to_openai_schema()
        tag = (
            f"[Team: {skill_entry.team_name}]" if skill_entry.team_name else "[System]"
        )
        base_desc = (
            schema["function"].get("description") or skill_entry.skill.display_name
        )
        schema["function"]["description"] = f"{tag} {base_desc}".strip()
        schemas.append(schema)

    return schemas


def _make_tool_call_context(
    *,
    actor: User,
    team_id: UUID,
    agent_id: UUID,
    conversation_id: Any = None,
    workflow_run_id: Any = None,
    require_approval: bool = False,
) -> ToolCallContext:
    runtime = current_tool_identity()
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
            str(workflow_run_id)
            if workflow_run_id is not None
            else str(conversation_id)
            if conversation_id is not None
            else str(agent_id)
        )
    )
    return ToolCallContext(
        actor=actor,
        team_id=team_id,
        entrypoint=entrypoint,
        entrypoint_id=entrypoint_id,
        run_kind=(
            coerce_execution_run_kind(getattr(runtime, "run_kind", "agent"))
            if runtime and runtime.run_id
            else None
        ),
        run_id=runtime.run_id if runtime else None,
        tool_call_id=runtime.tool_call_id if runtime else None,
        interactive=runtime.interactive if runtime else False,
        require_approval=require_approval,
        progress=runtime.progress if runtime else None,
    )


async def build_colsland_bot_lazy_mcp_loaders(
    agent: Agent,
    user_id: UUID | str | None = None,
) -> tuple[dict[str, Callable[[], Awaitable[list[dict[str, Any]]]]], dict[str, str]]:
    """Build lazy per-MCP-server loaders invoked only when selected via load_tools."""
    resolved_user_id = user_id or getattr(agent, "created_by_id", None)
    if not resolved_user_id:
        return {}, {}
    user = await User.get_or_none(id=resolved_user_id)
    if user is None:
        return {}, {}

    mcp_entries = [
        entry
        for entry in await resolve_colsland_bot_stored_tools(
            user, tool_types=(ToolType.MCP,)
        )
        if entry.tool.mcp_config and entry.server_slug
    ]

    lazy_loaders: dict[str, Callable[[], Awaitable[list[dict[str, Any]]]]] = {}
    lazy_prefix_loaders: dict[str, str] = {}

    for entry in mcp_entries:
        placeholder = entry.schema_name
        prefix = f"mcp_{entry.server_slug}_"
        lazy_prefix_loaders[prefix] = placeholder

        def _make_loader(
            captured_entry: AuthorizedBotTool = entry,
            captured_user: User = user,
        ) -> Callable[[], Awaitable[list[dict[str, Any]]]]:
            async def _load() -> list[dict[str, Any]]:
                from app.llm.tools.mcp_client import list_mcp_tools
                from app.services.agent_tool_execution import _with_tool_guidance

                context = _make_tool_call_context(
                    actor=captured_user,
                    team_id=captured_entry.effective_team_id,
                    agent_id=agent.id,
                )
                await _with_tool_guidance(
                    captured_entry.tool,
                    authorize_tool_context(captured_entry.tool, context),
                )
                resolved_conn, _binding = await _with_tool_guidance(
                    captured_entry.tool,
                    resolve_tool_connection(captured_entry.tool, context, "list:tools"),
                )
                mcp_config = await _with_tool_guidance(
                    captured_entry.tool,
                    build_mcp_config(captured_entry.tool, resolved_conn),
                )
                remote_tools = await list_mcp_tools(
                    mcp_config, timeout=MCP_LAZY_LIST_TIMEOUT_SECONDS
                )
                server_label = (
                    captured_entry.tool.display_name or captured_entry.tool.name
                )
                tag = (
                    f"[Team: {captured_entry.team_name} / MCP: {server_label}]"
                    if captured_entry.team_name
                    else f"[MCP: {server_label}]"
                )
                schemas: list[dict[str, Any]] = []
                for mt in remote_tools:
                    desc = mt.description or f"MCP tool: {mt.name}"
                    schemas.append(
                        {
                            "type": "function",
                            "function": {
                                "name": f"mcp_{captured_entry.server_slug}_{mt.name}",
                                "description": f"{tag} {desc}".strip(),
                                "parameters": (
                                    mt.parameters
                                    if mt.parameters
                                    else {
                                        "type": "object",
                                        "properties": {},
                                        "required": [],
                                    }
                                ),
                            },
                        }
                    )
                return schemas

            return _load

        lazy_loaders[placeholder] = _make_loader()

    return lazy_loaders, lazy_prefix_loaders


async def execute_colsland_bot_stored_tool(
    agent: Agent,
    name: str,
    arguments: dict[str, Any],
    user: User | None,
) -> Any:
    """Execute a live-authorized Custom or MCP tool for a personal Colsland Bot."""
    from app.llm.tools.interaction import ToolInteractionRequest
    from app.services.agent_tool_execution import _with_tool_guidance

    user_id = getattr(user, "id", None) if user is not None else None
    if user_id is None or getattr(agent, "created_by_id", None) != user_id:
        raise BusinessError(code=403, msg_key="agent_access_denied", status_code=403)
    actor = await User.get_or_none(id=user_id)
    if actor is None:
        raise BusinessError(code=403, msg_key="user_context_required", status_code=403)

    matched_entry: AuthorizedBotTool | None = None
    operation: str | None = None

    if name.startswith("custom_"):
        for entry in await resolve_colsland_bot_stored_tools(
            actor, tool_types=(ToolType.CUSTOM,)
        ):
            if entry.schema_name == name:
                matched_entry = entry
                operation = entry.tool.name
                break
    elif name.startswith("mcp_"):
        best_prefix_len = -1
        for entry in await resolve_colsland_bot_stored_tools(
            actor, tool_types=(ToolType.MCP,)
        ):
            if not entry.server_slug or not entry.tool.mcp_config:
                continue
            prefix = f"mcp_{entry.server_slug}_"
            if name.startswith(prefix) and len(prefix) > best_prefix_len:
                matched_entry = entry
                operation = name[len(prefix) :]
                best_prefix_len = len(prefix)

    if matched_entry is None or not operation:
        raise BusinessError(code=404, msg_key="tool_not_found", status_code=404)

    context = _make_tool_call_context(
        actor=actor,
        team_id=matched_entry.effective_team_id,
        agent_id=agent.id,
    )
    result = await _with_tool_guidance(
        matched_entry.tool,
        ToolExecutor().execute(
            matched_entry.tool,
            arguments,
            context=context,
            operation=operation,
        ),
    )
    if isinstance(result, PendingToolApproval):
        return ToolInteractionRequest(
            tool_name=name,
            arguments={
                "interaction_kind": "tool_approval",
                "execution_id": str(result.execution_id),
            },
        )
    return result


async def execute_colsland_bot_skill_tool(
    agent: Agent,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    user: User | None,
    conversation_id: Any = None,
    workflow_run_id: Any = None,
    session_id: str | None = None,
) -> Any:
    """Execute a live-authorized Skill tool for a personal Colsland Bot."""
    from app.api.v1.endpoints.chat_tools import _skill_definition_version
    from app.llm.tools.interaction import ToolInteractionRequest

    user_id = getattr(user, "id", None) if user is not None else None
    if user_id is None or getattr(agent, "created_by_id", None) != user_id:
        raise BusinessError(code=403, msg_key="agent_access_denied", status_code=403)
    actor = await User.get_or_none(id=user_id)
    if actor is None:
        raise BusinessError(code=403, msg_key="user_context_required", status_code=403)

    matched_skill: Skill | None = None
    for entry in await resolve_colsland_bot_skills(actor):
        if entry.schema_name == tool_name:
            matched_skill = entry.skill
            break
    if matched_skill is None:
        raise BusinessError(code=404, msg_key="skill_not_found", status_code=404)

    skill_tool = SkillService.to_tool_info(matched_skill)
    if matched_skill.team_id is None:
        return await tool_registry.execute_tool_info(
            skill_tool,
            arguments,
            agent=agent,
            session_id=session_id,
        )

    descriptor = {
        "name": tool_name,
        "description": (
            matched_skill.description
            or matched_skill.display_name
            or matched_skill.name
            or tool_name
        ),
        "parameters": [],
        "definition_version": _skill_definition_version(matched_skill, {}),
    }
    definition = await get_builtin_definition(
        matched_skill.team_id, tool_name, descriptor=descriptor
    )
    context = _make_tool_call_context(
        actor=actor,
        team_id=matched_skill.team_id,
        agent_id=agent.id,
        conversation_id=conversation_id,
        workflow_run_id=workflow_run_id,
    )

    async def invoke(parameters: dict[str, Any], _resolved: Any) -> Any:
        return await tool_registry.execute_tool_info(
            skill_tool,
            parameters,
            agent=agent,
            session_id=session_id,
        )

    result = await execute_stored_tool(
        definition,
        tool_name,
        arguments,
        context,
        invoke,
    )
    if isinstance(result, PendingToolApproval):
        return ToolInteractionRequest(
            tool_name=tool_name,
            arguments={
                "interaction_kind": "tool_approval",
                "execution_id": str(result.execution_id),
            },
        )
    return result


def get_colsland_bot_builtin_display_names(
    user_locale: str | None = None,
) -> dict[str, str]:
    """Return localized display names for all Colsland Bot builtin tools."""
    display_names: dict[str, str] = {"ask_user": "Ask user"}
    for name in (*COLSLAND_BOT_CORE_BUILTINS, *COLSLAND_BOT_MEDIA_BUILTINS):
        if name == "ask_user":
            continue
        metadata = BUILTIN_TOOLS_METADATA.get(name, {})
        key = metadata.get("display_name_key")
        display_names[name] = t(key, lang=user_locale) if key else name
    return display_names
