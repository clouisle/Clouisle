"""Ultra-slim L1 Coordinator tools and prompt rules for Colsland Bot.

The primary Colsland Bot conversation runs ONLY these lightweight non-blocking
coordination tools (plus memory tools when enabled). All heavy platform tools,
KB search, sandbox/code execution, MCP tools, and workflows execute inside
isolated L2 background ``BotActivity`` runs so the primary conversation stays
instant and interruptible at all times.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.api.workflow_access import workflow_read_visibility_filter
from app.core.i18n import t
from app.models.agent import Agent, AgentStatus, AgentVisibility
from app.models.bot_activity import BotActivityKind, BotActivityTargetType
from app.models.user import TeamMember, User
from app.models.workflow import Workflow, WorkflowStatus
from app.schemas.response import BusinessError

logger = logging.getLogger(__name__)

COORDINATOR_DISPATCH_TOOL = "dispatch_activity"
COORDINATOR_STEER_TOOL = "steer_activity"
COORDINATOR_CANCEL_TOOL = "cancel_activity"
COORDINATOR_DETAIL_TOOL = "get_activity_detail"
COORDINATOR_CAPABILITIES_TOOL = "lookup_capabilities"

COORDINATOR_TOOL_NAMES: frozenset[str] = frozenset(
    {
        COORDINATOR_DISPATCH_TOOL,
        COORDINATOR_STEER_TOOL,
        COORDINATOR_CANCEL_TOOL,
        COORDINATOR_DETAIL_TOOL,
        COORDINATOR_CAPABILITIES_TOOL,
    }
)


def is_colsland_bot_coordinator_tool(tool_name: str) -> bool:
    return tool_name in COORDINATOR_TOOL_NAMES


def build_coordinator_system_instruction(locale: str | None = None) -> str:
    """Static routing instruction kept at a stable prefix for Prompt Caching."""
    is_zh = (locale or "").lower().startswith("zh")
    if is_zh:
        return (
            "## 协屿 Bot 实时调度规范\n"
            "你是前台实时调度员（Coordinator），按**耗时与复杂度**决定自己快答还是派发后台执行：\n"
            "1. **可以直接前台回复（快速、一步完成、无需重工具）**：\n"
            "   - 寒暄、简单问答、概念解释、简短改写或翻译、单次记忆读写（`search_memory` / `create_memory_entity` 等）；\n"
            "   - 查询、补充/纠偏（`steer_activity`）或取消（`cancel_activity`）已有后台任务；\n"
            "   - 需求过于模糊无法开工时，先简短追问确认。\n"
            "2. **必须立刻调用 `dispatch_activity` 交给后台（耗时、多步或需要外部工具）**：\n"
            "   - 任何重型/耗时任务：如 PPT/演示文稿制作、深度调研、完整攻略/方案/报告撰写、批量整理、代码开发与文件生成；\n"
            "   - 任何需要调用外部工具的任务：联网搜索、查实时信息（天气/票价/时刻）、读/写附件与文件、知识库检索、"
            "操作文档/项目/待办/日历/清单、调用团队 Agent 或运行 Workflow。\n"
            "   - 拿到 `activity_id` 后用一两句话告知用户已开始处理，完成后会把完整结果直接发在这里。\n"
            "3. 用户一句话包含多个独立后台任务时，同轮并行调用多次 `dispatch_activity`。\n"
            "4. 若需派给特定团队 Agent 或 Workflow，先调用 `lookup_capabilities`。\n"
            "5. 绝不要在后台任务完成前编造结果；任务完成后系统会把完整结果交给你，由你直接完整回复给用户。"
        )
    return (
        "## Colsland Bot Real-Time Coordination Rules\n"
        "You are a fast front-desk Coordinator. Route by **effort and latency**:\n"
        "1. **Handle directly in the foreground (fast, single-step, no heavy tools)**:\n"
        "   - Greetings, simple Q&A, quick explanations, short rewrites/translations, and memory reads/writes;\n"
        "   - Checking, steering (`steer_activity`), or cancelling (`cancel_activity`) existing background tasks;\n"
        "   - Asking a brief clarifying question when the request is too ambiguous to start.\n"
        "2. **MUST call `dispatch_activity` immediately (slow, multi-step, or requires external tools)**:\n"
        "   - Heavy/time-consuming deliverables: PPT/deck creation, in-depth research, full itineraries/plans/reports, "
        "batch processing, coding, or file generation;\n"
        "   - Any task requiring external tools: web search, live info (weather/prices/schedules), files/attachments, "
        "knowledge base search, documents/projects/todos/calendars/checklists, team Agents, or Workflows.\n"
        "   - After getting `activity_id`, briefly confirm work has started and that you will share the full "
        "result right here once ready.\n"
        "3. For multiple independent background tasks in one message, call `dispatch_activity` in parallel.\n"
        "4. Use `lookup_capabilities` before dispatching to a specific team Agent or Workflow.\n"
        "5. Never fabricate results before a background task finishes; once finished, you will deliver "
        "the complete result directly in this chat."
    )


def get_coordinator_tools_openai() -> list[dict[str, Any]]:
    """Return the fixed ultra-slim OpenAI tool definitions for L1 Coordinator."""
    return [
        {
            "type": "function",
            "function": {
                "name": COORDINATOR_DISPATCH_TOOL,
                "description": (
                    "Dispatch a heavy or multi-step task to run asynchronously in the background. "
                    "Returns immediately with an activity_id; never waits for completion."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Concise human-readable title for the background task (max 80 chars).",
                        },
                        "instruction": {
                            "type": "string",
                            "description": "Complete self-contained instruction for the background worker.",
                        },
                        "target_type": {
                            "type": "string",
                            "enum": ["default_worker", "agent", "workflow"],
                            "description": "Use default_worker unless targeting a specific team Agent or Workflow.",
                        },
                        "target_id": {
                            "type": "string",
                            "description": "UUID of the target Agent or Workflow (required for agent/workflow).",
                        },
                        "kind": {
                            "type": "string",
                            "enum": ["task", "file", "audio", "workflow", "agent"],
                            "description": "Task category.",
                        },
                        "batch_id": {
                            "type": "string",
                            "description": "Optional shared UUID grouping parallel tasks dispatched together.",
                        },
                    },
                    "required": ["title", "instruction"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": COORDINATOR_STEER_TOOL,
                "description": (
                    "Send a follow-up correction or extra requirement to an existing background activity. "
                    "Reuses and continues the SAME task in place (preserving full prior context, tool outputs, "
                    "and workspace state) whether it is still running or already finished. Prefer this over "
                    "dispatch_activity for follow-ups on an existing task."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "activity_id": {
                            "type": "string",
                            "description": "UUID of the target activity.",
                        },
                        "instruction": {
                            "type": "string",
                            "description": "Additional requirement or correction.",
                        },
                    },
                    "required": ["activity_id", "instruction"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": COORDINATOR_CANCEL_TOOL,
                "description": "Cancel a queued, running, or waiting background activity.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "activity_id": {
                            "type": "string",
                            "description": "UUID of the activity to cancel.",
                        },
                    },
                    "required": ["activity_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": COORDINATOR_DETAIL_TOOL,
                "description": "Inspect the full status, summary, errors, and artifacts of a background activity.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "activity_id": {
                            "type": "string",
                            "description": "UUID of the activity to inspect.",
                        },
                    },
                    "required": ["activity_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": COORDINATOR_CAPABILITIES_TOOL,
                "description": "List published team Agents and Workflows the user can dispatch tasks to.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Optional keyword filter.",
                        },
                    },
                },
            },
        },
    ]


def get_coordinator_tool_display_names(locale: str | None = None) -> dict[str, str]:
    is_zh = (locale or "").lower().startswith("zh")
    if is_zh:
        return {
            COORDINATOR_DISPATCH_TOOL: "派发后台任务",
            COORDINATOR_STEER_TOOL: "补充任务指令",
            COORDINATOR_CANCEL_TOOL: "取消后台任务",
            COORDINATOR_DETAIL_TOOL: "查看任务详情",
            COORDINATOR_CAPABILITIES_TOOL: "查询可用能力",
        }
    return {
        COORDINATOR_DISPATCH_TOOL: "Dispatch Activity",
        COORDINATOR_STEER_TOOL: "Steer Activity",
        COORDINATOR_CANCEL_TOOL: "Cancel Activity",
        COORDINATOR_DETAIL_TOOL: "Get Activity Detail",
        COORDINATOR_CAPABILITIES_TOOL: "Lookup Capabilities",
    }


def _parse_optional_uuid(value: Any, *, field_name: str) -> UUID | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return UUID(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"Invalid UUID for {field_name}") from exc


async def execute_coordinator_tool(
    tool_name: str,
    arguments: dict[str, Any] | str | None,
    *,
    user: User,
    bot_conversation_id: UUID | None,
    source_message_id: UUID | None = None,
) -> str:
    """Execute one L1 Coordinator tool strictly scoped to ``user``."""
    from app.services.bot_activity import (
        cancel_bot_activity,
        dispatch_bot_activity,
        get_owned_bot_activity,
        resolve_pending_interaction_for_activity,
        serialize_bot_activity,
        steer_bot_activity,
    )

    if isinstance(arguments, str):
        try:
            args = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError:
            return json.dumps({"error": "Invalid JSON arguments"}, ensure_ascii=False)
    else:
        args = dict(arguments or {})

    try:
        if tool_name == COORDINATOR_DISPATCH_TOOL:
            if bot_conversation_id is None:
                return json.dumps(
                    {"error": "Missing bot conversation context"}, ensure_ascii=False
                )
            title = str(args.get("title") or "").strip()
            instruction = str(args.get("instruction") or "").strip()
            if not title or not instruction:
                return json.dumps(
                    {"error": "Both title and instruction are required"},
                    ensure_ascii=False,
                )
            raw_target_type = str(
                args.get("target_type") or BotActivityTargetType.DEFAULT_WORKER.value
            )
            target_id = _parse_optional_uuid(
                args.get("target_id"), field_name="target_id"
            )
            batch_id = _parse_optional_uuid(args.get("batch_id"), field_name="batch_id")
            raw_kind = args.get("kind")
            kind = BotActivityKind(str(raw_kind)) if raw_kind else None
            activity = await dispatch_bot_activity(
                user=user,
                bot_conversation_id=bot_conversation_id,
                title=title,
                instruction=instruction,
                target_type=raw_target_type,
                target_id=target_id,
                kind=kind,
                source_message_id=source_message_id,
                batch_id=batch_id,
            )
            return json.dumps(
                {
                    "activity_id": str(activity.id),
                    "status": activity.status.value,
                    "title": activity.title,
                    "target_type": activity.target_type.value,
                },
                ensure_ascii=False,
            )

        if tool_name == COORDINATOR_STEER_TOOL:
            activity_id = _parse_optional_uuid(
                args.get("activity_id"), field_name="activity_id"
            )
            instruction = str(args.get("instruction") or "").strip()
            if activity_id is None or not instruction:
                return json.dumps(
                    {"error": "Both activity_id and instruction are required"},
                    ensure_ascii=False,
                )
            result = await steer_bot_activity(
                activity_id=activity_id,
                user=user,
                instruction=instruction,
            )
            return json.dumps(result, ensure_ascii=False)

        if tool_name == COORDINATOR_CANCEL_TOOL:
            activity_id = _parse_optional_uuid(
                args.get("activity_id"), field_name="activity_id"
            )
            if activity_id is None:
                return json.dumps(
                    {"error": "activity_id is required"}, ensure_ascii=False
                )
            activity = await cancel_bot_activity(activity_id=activity_id, user=user)
            return json.dumps(
                {
                    "activity_id": str(activity.id),
                    "status": activity.status.value,
                },
                ensure_ascii=False,
            )

        if tool_name == COORDINATOR_DETAIL_TOOL:
            activity_id = _parse_optional_uuid(
                args.get("activity_id"), field_name="activity_id"
            )
            if activity_id is None:
                return json.dumps(
                    {"error": "activity_id is required"}, ensure_ascii=False
                )
            activity = await get_owned_bot_activity(activity_id, user.id)
            pending = await resolve_pending_interaction_for_activity(activity)
            return json.dumps(
                serialize_bot_activity(activity, pending_interaction=pending),
                ensure_ascii=False,
            )

        if tool_name == COORDINATOR_CAPABILITIES_TOOL:
            keyword = str(args.get("query") or "").strip()
            is_superuser = bool(getattr(user, "is_superuser", False))
            team_ids: list[Any] = []
            if not is_superuser:
                team_ids = list(
                    await TeamMember.filter(user_id=user.id).values_list(
                        "team_id", flat=True
                    )
                )
            agents_list: list[dict[str, Any]] = []
            workflows_list: list[dict[str, Any]] = []
            if is_superuser or team_ids:
                agent_query = Agent.filter(
                    is_colsland_bot=False,
                    status=AgentStatus.PUBLISHED,
                )
                if not is_superuser:
                    agent_query = agent_query.filter(team_id__in=team_ids).filter(
                        Q(
                            visibility__in=[
                                AgentVisibility.TEAM,
                                AgentVisibility.PUBLIC,
                            ]
                        )
                        | Q(created_by_id=user.id, visibility=AgentVisibility.PRIVATE)
                        | Q(
                            created_by_id__isnull=True,
                            visibility=AgentVisibility.PRIVATE,
                        )
                    )
                if keyword:
                    agent_query = agent_query.filter(
                        Q(name__icontains=keyword) | Q(description__icontains=keyword)
                    )
                agents = await agent_query.order_by("name", "id").limit(30)
                agents_list = [
                    {
                        "id": str(ag.id),
                        "name": ag.name,
                        "description": (ag.description or "")[:160],
                    }
                    for ag in agents
                ]

                wf_query = Workflow.filter(status=WorkflowStatus.PUBLISHED)
                if not is_superuser:
                    wf_query = wf_query.filter(team_id__in=team_ids)
                wf_vis_filter = await workflow_read_visibility_filter(user)
                if wf_vis_filter is not None:
                    wf_query = wf_query.filter(wf_vis_filter)
                if keyword:
                    wf_query = wf_query.filter(
                        Q(name__icontains=keyword) | Q(description__icontains=keyword)
                    )
                workflows = await wf_query.order_by("name", "id").limit(30)
                workflows_list = [
                    {
                        "id": str(wf.id),
                        "name": wf.name,
                        "description": (wf.description or "")[:160],
                    }
                    for wf in workflows
                ]
            return json.dumps(
                {
                    "agents": agents_list,
                    "workflows": workflows_list,
                },
                ensure_ascii=False,
            )

        return json.dumps({"error": f"Unknown coordinator tool: {tool_name}"})
    except BusinessError as exc:
        return json.dumps(
            {"error": t(exc.msg_key) if exc.msg_key else str(exc.code)},
            ensure_ascii=False,
        )
    except Exception as exc:
        logger.warning("Coordinator tool %s failed: %s", tool_name, exc, exc_info=True)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


__all__ = [
    "COORDINATOR_CANCEL_TOOL",
    "COORDINATOR_CAPABILITIES_TOOL",
    "COORDINATOR_DETAIL_TOOL",
    "COORDINATOR_DISPATCH_TOOL",
    "COORDINATOR_STEER_TOOL",
    "COORDINATOR_TOOL_NAMES",
    "build_coordinator_system_instruction",
    "execute_coordinator_tool",
    "get_coordinator_tool_display_names",
    "get_coordinator_tools_openai",
    "is_colsland_bot_coordinator_tool",
]
