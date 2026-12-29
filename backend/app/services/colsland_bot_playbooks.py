"""Permission-aware operational playbooks for Colsland Bot.

Exposes a single lightweight core read-only tool (`platform_get_guide`) so the
Bot can load concise multi-step SOPs, tool-prefix mappings, and guardrails on
demand without polluting the global Skills library or requiring DB migrations.
"""

from __future__ import annotations

import json
from typing import Any

from app.api.deps import user_has_global_permission
from app.models.user import User
from app.schemas.response import BusinessError, ResponseCode
from app.services.colsland_bot_platform_tools import (
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)

GROUP_ACCOUNT = "Account"
GUIDE_TOOL_NAME = "platform_get_guide"

_APP_AUTHORING_PERMS = (
    "agent:read",
    "agent:create",
    "workflow:read",
    "workflow:create",
    "tool:read",
    "tool:create",
    "skill:read",
    "skill:create",
)

_ADMIN_PREFIX = "admin:"

_PLAYBOOKS: dict[str, dict[str, str]] = {
    "navigation": {
        "title": "Platform tool navigation & conventions",
        "summary": "Tool prefixes, core KB exception, pagination, and approval rules.",
        "guide": (
            "# Platform Tool Navigation\n"
            "\n"
            "## Prefix map\n"
            "- `platform_*`: Personal/team capabilities (Account, Team, KnowledgeBase, Authoring, AppAuthoring, Orchestration).\n"
            "- `admin_*`: Global platform administration (superuser / `admin:*` permissions only).\n"
            "- `colsland_*`: Colsland workspace (projects, folders, collaborative docs, assets, todos, trash).\n"
            "- Always-visible core tools have NO `platform_` prefix: `list_knowledge_bases`, "
            "`search_knowledge_base` / `knowledge_search`, `ask_user`, `read_tool_result`, asset & sandbox tools.\n"
            "\n"
            "## Discovery & pagination\n"
            "- Platform tools are lazy-loaded; call `discover_tools` with EN/ZH keywords then `load_tools`.\n"
            "- List/search tools support `limit` + `offset` (or `before_id` for doc history, `cursor` for observability runs/alerts).\n"
            "- Follow the footer continuation line (`Not finished; next_offset=...` / `cursor=...` / `before_id=...`) until `End of results.`.\n"
            "\n"
            "## Approval & security boundaries\n"
            "- Destructive or sensitive actions (delete, unpublish, unshare, revoke, acknowledge alert, admin mutations) trigger native user approval cards — never attempt workarounds.\n"
            "- Never expose or request plaintext passwords, TOTP secrets, API keys, or ToolConnection secrets.\n"
            "- Messages/notifications (`im_*`, `deliveries`, `notifications`) and irreversible trash purge are intentionally unavailable."
        ),
    },
    "admin-ops": {
        "title": "Admin setup & observability SOP",
        "summary": "Model onboarding, RBAC role edits, and observability triage.",
        "guide": (
            "# Admin Setup & Observability SOP\n"
            "\n"
            "## Adding & enabling a model\n"
            "1. Call `admin_list_models` to check existing entries and avoid duplicates.\n"
            "2. Call `admin_create_model` using `model_identifier` (preferred over legacy `model_id`). Any `api_key` is masked in approval previews/audit logs and never echoed back (`has_api_key` only).\n"
            "3. Authorize it for a team with `admin_add_team_model` (if needed) and verify connectivity with `admin_test_model`.\n"
            "\n"
            "## Roles & permissions\n"
            "- Always call `admin_list_permissions` (filter by `scope`/`search`) before `admin_create_role` or `admin_update_role` so permission codes are exact.\n"
            "\n"
            "## Observability triage\n"
            '1. Start with `admin_get_observability_summary(period="1h"|"24h"|"7d")`. `include_trend` defaults to `false` to save tokens — enable only when the user asks for bucketed trends.\n'
            '2. Drill into failures via `admin_list_observability_runs(status="failed", cursor=...)`.\n'
            '3. Check `admin_list_alerts(status="active")`; acknowledge only after explicit approval via `admin_acknowledge_alert`.'
        ),
    },
    "app-authoring": {
        "title": "Agent, Workflow, Tool & Skill authoring SOP",
        "summary": "Safe authoring lifecycle, validation order, and secret contract.",
        "guide": (
            "# App Authoring SOP\n"
            "\n"
            "## Workflows\n"
            "1. Discover templates/nodes with `platform_inspect_workflow_nodes` if needed.\n"
            "2. Create draft (`platform_create_workflow`), add nodes (`platform_add_workflow_node`), then connect edges (`platform_update_workflow_edges`).\n"
            "3. Confirm `valid=true` and empty `validation_errors` before calling `platform_publish_workflow`.\n"
            "- Note: `WorkflowVersionManager` is currently in-memory only, so version history/diff/rollback tools are intentionally omitted.\n"
            "- For published workflows, `platform_unpublish_workflow` requires approval; `platform_duplicate_workflow` clones into a draft.\n"
            "\n"
            "## Agents\n"
            "- Create/update with `platform_create_agent` / `platform_update_agent` (supports `model_id` and `knowledge_base_ids`).\n"
            '- `platform_get_agent_stats(period="7d")` reports rounded usage/latency/health stats.\n'
            "- Personal Colsland Bots are excluded from delegation and cannot be modified or deleted.\n"
            "\n"
            "## Custom Tools & Skills\n"
            "- Never embed plaintext secrets in custom tool definitions; reference `ToolConnection` fields.\n"
            "- Check existing shares with `platform_list_tool_shares` / `platform_list_kb_shares` before revoking via `platform_unshare_*`."
        ),
    },
    "workspace": {
        "title": "Colsland workspace & collaborative doc SOP",
        "summary": "Project members, doc edits with optimistic concurrency, todos, and trash.",
        "guide": (
            "# Colsland Workspace SOP\n"
            "\n"
            "## Collaborative documents\n"
            "- Read first with `colsland_read_document` (uses `offset_blocks` / `next_offset_blocks`).\n"
            "- Pass `expected_update_id` when editing via `colsland_edit_document`; respect `concurrent_changes.detected` warnings instead of overwriting others' edits.\n"
            "- Prefer targeted insert/update operations (`insert_after`, `update_block`) over deleting and recreating blocks (preserves block IDs for anchors/comments).\n"
            "- Use `colsland_list_document_history` with `before_id` + `through_update_id` to page older editing sessions.\n"
            "\n"
            "## Projects, assets & trash\n"
            "- Adding a project member (`colsland_add_project_members`) requires the user to already be in the owning team (`platform_add_team_member` first if needed).\n"
            "- Asset moves use `colsland_move_project_asset`; deletes (`colsland_delete_project_asset`, `colsland_delete_document`, `colsland_delete_folder`) require approval and soft-delete to trash.\n"
            "- Recover soft-deleted items via `colsland_list_trash` → `colsland_restore_from_trash`.\n"
            "\n"
            "## Todos\n"
            "- Call `colsland_list_todo_assignees(project_id=...)` before assigning a todo.\n"
            "- Use `colsland_get_todo` for single-item detail and `colsland_batch_update_todos` for bulk status/priority updates."
        ),
    },
}


def _user_can_view_topic(user: User, topic: str) -> bool:
    if topic in {"navigation", "workspace"}:
        return True
    if getattr(user, "is_superuser", False):
        return True
    if topic == "app-authoring":
        return any(
            user_has_global_permission(user, perm) for perm in _APP_AUTHORING_PERMS
        )
    if topic == "admin-ops":
        roles = getattr(user, "roles", None) or []
        for role in roles:
            for perm in getattr(role, "permissions", None) or []:
                code = getattr(perm, "code", "")
                if isinstance(code, str) and code.startswith(_ADMIN_PREFIX):
                    return True
        return False
    return False


def _authorized_topics(user: User) -> list[str]:
    return [topic for topic in _PLAYBOOKS if _user_can_view_topic(user, topic)]


def _get_guide_schema(user: User) -> dict[str, Any]:
    topics = _authorized_topics(user)
    return {
        "type": "function",
        "function": {
            "name": GUIDE_TOOL_NAME,
            "description": (
                "Load concise operational playbooks and tool-navigation guides for Colsland Bot "
                f"(topics: {', '.join(topics)}). Call with no topic to list available guides."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "enum": ["index", *topics],
                        "description": "Playbook topic to load (omit or 'index' to list topics).",
                    },
                },
                "additionalProperties": False,
            },
        },
    }


async def _exec_get_guide(args: dict[str, Any], ctx: BotPlatformToolContext) -> str:
    raw_topic = args.get("topic")
    topic = raw_topic.strip() if isinstance(raw_topic, str) else ""
    topics = _authorized_topics(ctx.user)

    if not topic or topic == "index":
        return json.dumps(
            {
                "topic": "index",
                "topics": [
                    {
                        "name": name,
                        "title": _PLAYBOOKS[name]["title"],
                        "summary": _PLAYBOOKS[name]["summary"],
                    }
                    for name in topics
                ],
            },
            ensure_ascii=False,
        )

    if topic not in _PLAYBOOKS:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "topic", "allowed": ["index", *topics]},
        )

    if not _user_can_view_topic(ctx.user, topic):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="permission_denied",
            status_code=403,
        )

    entry = _PLAYBOOKS[topic]
    return json.dumps(
        {
            "topic": topic,
            "title": entry["title"],
            "guide": entry["guide"],
        },
        ensure_ascii=False,
    )


register_bot_platform_tool(
    BotPlatformToolSpec(
        name=GUIDE_TOOL_NAME,
        group=GROUP_ACCOUNT,
        display_name_key="tool_platform_get_guide",
        build_schema=_get_guide_schema,
        execute=_exec_get_guide,
        tier="core",
        clearable_after_idle=True,
    )
)
