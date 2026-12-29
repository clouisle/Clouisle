"""P0 Colsland workspace tools (todos, projects, documents) for Colsland Bot."""

from __future__ import annotations

from datetime import timedelta
import json
import logging
from typing import Any
from uuid import UUID, uuid4

from tortoise.expressions import Q
from tortoise.transactions import in_transaction

from app.api.team_access import check_team_permission
from app.api.v1.colsland.access import check_project_access, project_access_filter
from app.api.v1.colsland.endpoints import assets as assets_api
from app.api.v1.colsland.endpoints import documents as documents_api
from app.api.v1.colsland.endpoints import history as history_api
from app.api.v1.colsland.endpoints import projects as projects_api
from app.api.v1.colsland.endpoints import todos as todos_api
from app.api.v1.colsland.services import (
    collect_descendant_folder_ids,
    delete_project_tree,
)
from app.api.v1.colsland.todo_access import (
    accessible_projects,
    can_delete_todo,
    can_read_todo,
    project_is_visible,
    resolve_todo_access,
    todo_access_denied,
    todo_not_found,
)
from app.api.v1.endpoints.upload import UPLOAD_ROOT, _validate_allowed_content_type
from app.collab.protocol import YUpdateSource
from app.collab.store import append_update, build_state
from app.core.i18n import t
from app.core.timezone import now_utc
from app.models.agent import Agent, AgentStatus, AgentVisibility
from app.models.asset import Asset, AssetScopeType, AssetStatus
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectDocumentMedia,
    ProjectMember,
    Todo,
)
from app.models.user import TeamMember, User
from app.schemas.colsland import (
    ProjectCreate,
    ProjectDocumentMove,
    ProjectDocumentVersionMarkerCreate,
    ProjectFolderCreate,
    ProjectFolderUpdate,
    ProjectUpdate,
    TodoCreate,
    TodoUpdate,
)
from app.schemas.response import BusinessError, ResponseCode
from app.services.asset_url_import import fetch_external_url
from app.services.audit_log import AuditLogService
from app.services.colsland_bot_doc_edit import (
    apply_operations_to_json,
    apply_operations_to_yjs,
    broadcast_yjs_update,
    build_json_blocks,
    extract_block_metadata_from_json,
    extract_block_metadata_from_yjs,
    extract_referenced_asset_ids,
    merge_yjs_state,
    normalize_block_inputs,
)
from app.services.media_signing import sign_media_url
from app.services.colsland_bot_platform_tools import (
    BotPlatformApprovalPlan,
    BotPlatformToolContext,
    BotPlatformToolSpec,
    register_bot_platform_tool,
)
from app.services.document_agent import (
    blocks_from_json,
    blocks_from_yjs,
    resolve_agent_result_blocks,
)

GROUP_COLSLAND = "Colsland"
logger = logging.getLogger(__name__)
_TODO_DESC_MAX_CHARS = 240
_SNIPPET_MAX_CHARS = 180
_MAX_SEARCH_PROJECTS = 10
_MAX_SEARCH_DOCUMENTS = 50
_TODO_AUDIT_FIELDS = (
    "title",
    "description",
    "status",
    "priority",
    "due_date",
    "project_id",
    "assignee_id",
)


def _parse_uuid(raw: Any, *, field_name: str) -> UUID:
    if not isinstance(raw, str) or not raw.strip():
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name},
        )
    try:
        return UUID(raw.strip())
    except ValueError as exc:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name},
        ) from exc


def _parse_optional_uuid(raw: Any, *, field_name: str) -> UUID | None:
    if raw is None or raw == "":
        return None
    return _parse_uuid(raw, field_name=field_name)


def _clamp_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(value, maximum))


def _truncate_text(value: str | None, max_chars: int) -> str | None:
    if not value:
        return None
    normalized = " ".join(value.split())
    if len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 1].rstrip() + "…"


def _todo_snapshot(todo: Todo) -> dict[str, Any]:
    snap: dict[str, Any] = {}
    for field in _TODO_AUDIT_FIELDS:
        value = getattr(todo, field, None)
        if hasattr(value, "value"):
            value = value.value
        elif hasattr(value, "isoformat"):
            value = value.isoformat()
        elif isinstance(value, UUID):
            value = str(value)
        snap[field] = value
    return snap


def _serialize_todo_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id")),
        "title": item.get("title"),
        "description": _truncate_text(item.get("description"), _TODO_DESC_MAX_CHARS),
        "status": item.get("status"),
        "priority": item.get("priority"),
        "due_date": (
            item["due_date"].isoformat()
            if hasattr(item.get("due_date"), "isoformat")
            else item.get("due_date")
        ),
        "project_id": str(item["project_id"]) if item.get("project_id") else None,
        "project_name": item.get("project_name"),
        "parent_id": str(item["parent_id"]) if item.get("parent_id") else None,
        "assignee_id": str(item["assignee_id"]) if item.get("assignee_id") else None,
        "assignee_name": item.get("assignee_name"),
        "subtask_total": item.get("subtask_total", 0),
        "subtask_completed": item.get("subtask_completed", 0),
    }


async def _load_document_blocks_with_version(
    document: ProjectDocument,
    project_id: UUID,
) -> tuple[list[dict[str, Any]], int | None]:
    state: bytes | None = None
    update_id: int | None = None
    if await documents_api._document_has_authoritative_state(document.id):
        state, update_id = await build_state(document.id)
        if update_id is None:
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_NOT_READY,
                msg_key="project_document_not_ready",
                status_code=409,
            )
    if state is not None:
        source_blocks = blocks_from_yjs(state, include_agent_tasks=True)
        meta_map = extract_block_metadata_from_yjs(state)
    else:
        source_blocks = blocks_from_json(document.content, include_agent_tasks=True)
        meta_map = extract_block_metadata_from_json(document.content)
        update_id = int(document.revision or 0)
    blocks = await resolve_agent_result_blocks(
        source_blocks, document_id=document.id, project_id=project_id
    )
    if meta_map:
        for block in blocks:
            extra = meta_map.get(str(block.get("id") or ""))
            if extra:
                block.update(extra)
    return blocks, update_id


async def _load_document_blocks(
    document: ProjectDocument,
    project_id: UUID,
) -> list[dict[str, Any]]:
    blocks, _update_id = await _load_document_blocks_with_version(document, project_id)
    return blocks


def _snippet_around(text: str, needle: str) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= _SNIPPET_MAX_CHARS:
        return collapsed
    idx = collapsed.lower().find(needle.lower())
    if idx < 0:
        return collapsed[: _SNIPPET_MAX_CHARS - 1].rstrip() + "…"
    half = _SNIPPET_MAX_CHARS // 2
    start = max(0, idx - half)
    end = min(len(collapsed), start + _SNIPPET_MAX_CHARS)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(collapsed) else ""
    return f"{prefix}{collapsed[start:end].strip()}{suffix}"


def _validate_title(raw: Any, *, field_name: str = "title", max_len: int = 255) -> str:
    value = raw.strip() if isinstance(raw, str) else ""
    if not value or len(value) > max_len:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": field_name},
        )
    return value


def _iso_or_none(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _blocks_schema_property(description: str) -> dict[str, Any]:
    return {
        "type": "array",
        "description": description,
        "items": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": [
                        "paragraph",
                        "heading",
                        "bulletListItem",
                        "numberedListItem",
                        "checkListItem",
                        "codeBlock",
                        "quote",
                        "embed",
                        "table",
                        "image",
                        "file",
                        "video",
                        "audio",
                    ],
                    "default": "paragraph",
                },
                "text": {"type": "string"},
                "level": {
                    "type": "integer",
                    "enum": [1, 2, 3],
                    "description": "Heading level (1-3) for type='heading'.",
                },
                "checked": {
                    "type": "boolean",
                    "description": "Checked flag for type='checkListItem'.",
                },
                "language": {
                    "type": "string",
                    "description": "Language label for type='codeBlock'.",
                },
                "url": {
                    "type": "string",
                    "description": "HTTP/HTTPS URL for type='embed'.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional title for type='embed'.",
                },
                "asset_id": {
                    "type": "string",
                    "description": "Project asset UUID (from colsland_add_project_asset or colsland_list_project_tree) for image/file/video/audio blocks.",
                },
                "name": {
                    "type": "string",
                    "description": "Optional display filename for image/file/video/audio blocks.",
                },
                "caption": {
                    "type": "string",
                    "description": "Optional caption for image/file/video/audio blocks.",
                },
                "rows": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "string"}},
                    "description": "2D cell text matrix for type='table' (non-empty rows of strings).",
                },
                "header_row": {
                    "type": "boolean",
                    "default": True,
                    "description": "For type='table': mark row 0 as header row.",
                },
            },
        },
    }


def _media_block_type_for_mime(content_type: str | None) -> str:
    mime = (content_type or "").lower()
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    return "file"


async def _resolve_project_media_assets(
    project_id: UUID,
    raw_asset_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Verify every referenced asset belongs to ``project_id`` and mint signed URLs."""
    resolved: dict[str, dict[str, Any]] = {}
    for raw_id in raw_asset_ids:
        asset_uuid = _parse_uuid(raw_id, field_name="asset_id")
        link = (
            await ProjectAsset.filter(project_id=project_id, deleted_at__isnull=True)
            .filter(Q(id=asset_uuid) | Q(asset_id=asset_uuid))
            .prefetch_related("asset")
            .first()
        )
        if link is None or link.asset.status != AssetStatus.AVAILABLE:
            raise BusinessError(
                code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
                msg_key="project_asset_not_found",
                status_code=404,
                data={"asset_id": raw_id, "project_id": str(project_id)},
            )
        signed_url, _expires_at = sign_media_url(link.asset.storage_key)
        resolved[raw_id] = {
            "asset_id": str(link.asset_id),
            "project_asset_id": str(link.id),
            "url": signed_url,
            "name": link.asset.display_filename or link.asset.original_filename or "",
            "mime": link.asset.content_type or "",
        }
    return resolved


def _collect_yjs_media_refs(state: bytes) -> tuple[set[UUID], set[str]]:
    asset_ids: set[UUID] = set()
    storage_keys: set[str] = set()
    for block in blocks_from_yjs(state, include_agent_tasks=True):
        media = block.get("media")
        if not isinstance(media, list):
            continue
        for entry in media:
            if not isinstance(entry, dict):
                continue
            raw_id = entry.get("asset_id")
            if isinstance(raw_id, str) and raw_id:
                try:
                    asset_ids.add(UUID(raw_id))
                except ValueError:
                    pass
            key = entry.get("storage_key")
            if isinstance(key, str) and key:
                storage_keys.add(key)
    return asset_ids, storage_keys


async def _record_yjs_document_media(
    document_id: UUID,
    project_id: UUID,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
    *,
    state: bytes | None = None,
    using_db: Any = None,
) -> None:
    """Reconcile ProjectDocumentMedia rows after a Yjs media edit.

    When ``state`` is supplied the full Yjs state is authoritative: rows for
    removed assets are deleted and only visible referenced assets remain,
    matching the JSON ``_sync_document_media`` behavior. Without ``state`` the
    legacy add-only behavior is retained for direct callers and tests.
    """
    resolved_ids: set[UUID] = set()
    for meta in (resolved_assets or {}).values():
        try:
            resolved_ids.add(UUID(str(meta["asset_id"])))
        except (KeyError, TypeError, ValueError):
            continue

    if state is None:
        for aid in resolved_ids:
            await ProjectDocumentMedia.get_or_create(
                document_id=document_id,
                project_id=project_id,
                asset_id=aid,
                defaults={"id": uuid4()},
                using_db=using_db,
            )
        return

    desired_ids, storage_keys = _collect_yjs_media_refs(state)
    desired_ids |= resolved_ids
    if storage_keys:
        desired_ids |= set(
            await Asset.filter(storage_key__in=storage_keys)
            .using_db(using_db)
            .values_list("id", flat=True)
        )
    if desired_ids:
        visible = set(
            await ProjectAsset.filter(
                project_id=project_id,
                asset_id__in=desired_ids,
                deleted_at__isnull=True,
            )
            .using_db(using_db)
            .values_list("asset_id", flat=True)
        )
        desired_ids &= visible

    existing = set(
        await ProjectDocumentMedia.filter(document_id=document_id)
        .using_db(using_db)
        .values_list("asset_id", flat=True)
    )
    if existing == desired_ids:
        return
    await (
        ProjectDocumentMedia.filter(document_id=document_id)
        .using_db(using_db)
        .delete()
    )
    for asset_id in desired_ids:
        await ProjectDocumentMedia(
            id=uuid4(),
            document_id=document_id,
            project_id=project_id,
            asset_id=asset_id,
        ).save(using_db=using_db)


# ---------------------------------------------------------------------------
# Todos (3 tools)
# ---------------------------------------------------------------------------


def _list_todos_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_list_todos",
            "description": (
                "查看协屿待办 / List Colsland todos (任务, 清单, todo). "
                "Supports personal ('mine'), managed team ('team'), and superuser ('system') scopes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {
                        "type": "string",
                        "enum": ["mine", "team", "system"],
                        "default": "mine",
                        "description": "Scope: mine (default), team (requires team_id & admin), or system (superuser).",
                    },
                    "team_id": {
                        "type": "string",
                        "description": "Team UUID when scope='team'.",
                    },
                    "project_id": {
                        "type": "string",
                        "description": "Optional project UUID filter.",
                    },
                    "status": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional status filter (backlog, todo, in_progress, blocked, done, cancelled).",
                    },
                    "priority": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional priority filter (none, low, normal, high, urgent).",
                    },
                    "keyword": {
                        "type": "string",
                        "description": "Optional search keyword.",
                    },
                    "due": {
                        "type": "string",
                        "enum": ["overdue", "today", "week", "none"],
                        "description": "Optional due date bucket filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                        "description": "Maximum number of todos to return (1-50).",
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
            },
        },
    }


async def _exec_list_todos(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    scope = str(arguments.get("scope") or "mine").strip() or "mine"
    team_id = _parse_optional_uuid(arguments.get("team_id"), field_name="team_id")
    project_id = _parse_optional_uuid(
        arguments.get("project_id"), field_name="project_id"
    )
    raw_status = arguments.get("status")
    status_list = (
        [str(s) for s in raw_status if s]
        if isinstance(raw_status, list) and raw_status
        else None
    )
    raw_priority = arguments.get("priority")
    priority_list = (
        [str(p) for p in raw_priority if p]
        if isinstance(raw_priority, list) and raw_priority
        else None
    )
    keyword = arguments.get("keyword")
    q = keyword.strip() if isinstance(keyword, str) and keyword.strip() else None
    due = arguments.get("due")
    due_val = due.strip() if isinstance(due, str) and due.strip() else None
    limit = _clamp_int(arguments.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)

    response = await todos_api.list_todos(
        scope=scope,
        team_id=team_id,
        member=None,
        q=q,
        status=status_list,
        priority=priority_list,
        project_id=[project_id] if project_id is not None else None,
        due=due_val,
        today=None,
        sort="updated_at",
        direction="desc",
        current_user=ctx.user,
    )
    data = response["data"]
    all_items = data.get("items") or []
    page_items = all_items[offset : offset + limit]
    total = len(all_items)
    consumed = offset + len(page_items)
    has_more = consumed < total
    return json.dumps(
        {
            "todos": [_serialize_todo_item(item) for item in page_items],
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "scope": scope,
            "can_view_team": data.get("can_view_team", False),
            "can_view_system": data.get("can_view_system", False),
            "managed_teams": [
                {"id": str(team["id"]), "name": team["name"]}
                for team in (data.get("managed_teams") or [])
            ],
        },
        ensure_ascii=False,
        default=str,
    )


def _create_todo_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_create_todo",
            "description": (
                "创建协屿待办 / Create a Colsland todo (新建任务, 添加待办, subtask, 子任务)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "Todo title (1-255 chars).",
                    },
                    "description": {
                        "type": "string",
                        "description": "Optional details.",
                    },
                    "status": {
                        "type": "string",
                        "enum": [
                            "backlog",
                            "todo",
                            "in_progress",
                            "blocked",
                            "done",
                            "cancelled",
                        ],
                        "default": "todo",
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["none", "low", "normal", "high", "urgent"],
                        "default": "none",
                    },
                    "due_date": {
                        "type": "string",
                        "description": "Optional due date (YYYY-MM-DD).",
                    },
                    "project_id": {
                        "type": "string",
                        "description": "Optional project UUID.",
                    },
                    "parent_id": {
                        "type": "string",
                        "description": "Optional parent todo UUID for a subtask.",
                    },
                    "assignee_id": {
                        "type": "string",
                        "description": "Optional assignee user UUID.",
                    },
                },
                "required": ["title"],
            },
        },
    }


async def _exec_create_todo(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    payload: dict[str, Any] = {}
    for key in (
        "title",
        "description",
        "status",
        "priority",
        "due_date",
        "project_id",
        "parent_id",
        "assignee_id",
    ):
        if key in arguments:
            payload[key] = arguments[key]
    todo_in = TodoCreate(**payload)
    response = await todos_api.create_todo(todo_in=todo_in, current_user=ctx.user)
    created = response["data"]
    await AuditLogService.log(
        user=ctx.user,
        action="create_todo",
        resource_type="todo",
        resource_id=created["id"],
        resource_name=created["title"],
        operation="create",
        status="success",
        request=None,
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(_serialize_todo_item(created), ensure_ascii=False, default=str)


def _update_todo_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_update_todo",
            "description": (
                "更新协屿待办 / Update a Colsland todo (修改任务, 完成待办, 改状态, 改截止日期, 指派成员). "
                "Only fields explicitly passed are modified; pass null to clear nullable fields."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {
                        "type": "string",
                        "description": "Todo UUID to update.",
                    },
                    "title": {"type": "string"},
                    "description": {"type": ["string", "null"]},
                    "status": {
                        "type": "string",
                        "enum": [
                            "backlog",
                            "todo",
                            "in_progress",
                            "blocked",
                            "done",
                            "cancelled",
                        ],
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["none", "low", "normal", "high", "urgent"],
                    },
                    "due_date": {
                        "type": ["string", "null"],
                        "description": "YYYY-MM-DD or null to clear.",
                    },
                    "project_id": {
                        "type": ["string", "null"],
                        "description": "Project UUID or null for personal.",
                    },
                    "assignee_id": {
                        "type": ["string", "null"],
                        "description": "User UUID or null to unassign.",
                    },
                },
                "required": ["todo_id"],
            },
        },
    }


async def _exec_update_todo(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    todo_id = _parse_uuid(arguments.get("todo_id"), field_name="todo_id")
    update_kwargs = {key: value for key, value in arguments.items() if key != "todo_id"}
    todo_in = TodoUpdate(**update_kwargs)
    before_row = await Todo.get_or_none(id=todo_id)
    before_snap = _todo_snapshot(before_row) if before_row is not None else None

    response = await todos_api.update_todo(
        todo_id=todo_id,
        todo_in=todo_in,
        current_user=ctx.user,
    )
    updated = response["data"]
    after_row = await Todo.get_or_none(id=todo_id)
    after_snap = _todo_snapshot(after_row) if after_row is not None else None
    changes = (
        AuditLogService.build_changes(before_snap, after_snap)
        if before_snap is not None and after_snap is not None
        else None
    )
    await AuditLogService.log(
        user=ctx.user,
        action="update_todo",
        resource_type="todo",
        resource_id=todo_id,
        resource_name=updated["title"],
        operation="update",
        status="success",
        request=None,
        changes=changes,
        metadata={"source": "colsland_bot"},
    )
    return json.dumps(_serialize_todo_item(updated), ensure_ascii=False, default=str)


def _delete_todo_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_delete_todo",
            "description": (
                "删除协屿待办 / Delete a Colsland todo (删除任务, 移除待办, delete todo). "
                "Permanently removes the todo and any subtasks (creator-only). "
                "High-risk operation: requires user approval before execution."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "todo_id": {
                        "type": "string",
                        "description": "Todo UUID to delete.",
                    },
                },
                "required": ["todo_id"],
            },
        },
    }


async def _prepare_delete_todo_approval(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    todo_id = _parse_uuid(arguments.get("todo_id"), field_name="todo_id")
    todo = await Todo.get_or_none(id=todo_id)
    if todo is None:
        raise todo_not_found()
    access = await resolve_todo_access(ctx.user)
    allowed_project_ids = (
        None
        if access.is_superuser
        else {project.id for project in await accessible_projects(ctx.user)}
    )
    if not can_read_todo(todo, ctx.user, access) or not project_is_visible(
        todo, allowed_project_ids
    ):
        raise todo_access_denied()
    if not can_delete_todo(todo, ctx.user):
        raise todo_access_denied()

    subtask_count = (
        await Todo.filter(parent_id=todo.id).count() if todo.parent_id is None else 0
    )
    team_id = todo.team_id
    if team_id is None and todo.project_id is not None:
        project = await Project.get_or_none(id=todo.project_id)
        if project is not None:
            team_id = project.team_id
    return BotPlatformApprovalPlan(
        team_id=team_id,
        preview={
            "todo_id": str(todo.id),
            "title": todo.title,
            "status": todo.status,
            "subtask_count": subtask_count,
            "project_id": str(todo.project_id) if todo.project_id else None,
        },
    )


async def _exec_delete_todo(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    todo_id = _parse_uuid(arguments.get("todo_id"), field_name="todo_id")
    before_row = await Todo.get_or_none(id=todo_id)
    before_snap = _todo_snapshot(before_row) if before_row is not None else None
    subtask_count = (
        await Todo.filter(parent_id=todo_id).count()
        if before_row is not None and before_row.parent_id is None
        else 0
    )
    await todos_api.delete_todo(todo_id=todo_id, current_user=ctx.user)
    await AuditLogService.log(
        user=ctx.user,
        action="delete_todo",
        resource_type="todo",
        resource_id=todo_id,
        resource_name=before_row.title if before_row is not None else str(todo_id),
        operation="delete",
        status="success",
        request=None,
        changes=(
            AuditLogService.build_changes(before_snap, {})
            if before_snap is not None
            else None
        ),
        metadata={"source": "colsland_bot", "subtasks_deleted": subtask_count},
    )
    return json.dumps(
        {
            "deleted": True,
            "id": str(todo_id),
            "subtasks_deleted": subtask_count,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Projects, Documents, Folders & Trash (15 tools)
# ---------------------------------------------------------------------------


def _list_projects_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_list_projects",
            "description": (
                "查看协屿项目 / List Colsland projects (项目列表, project, workspace)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "Optional name/description filter.",
                    },
                    "team_id": {
                        "type": "string",
                        "description": "Optional team UUID filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 20,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based pagination offset (continue with next_offset).",
                    },
                },
            },
        },
    }


async def _exec_list_projects(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    team_id = _parse_optional_uuid(arguments.get("team_id"), field_name="team_id")
    raw_keyword = arguments.get("keyword")
    keyword = (
        raw_keyword.strip()
        if isinstance(raw_keyword, str) and raw_keyword.strip()
        else None
    )
    limit = _clamp_int(arguments.get("limit"), default=20, minimum=1, maximum=50)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)

    response = await projects_api.list_projects(
        team_id=team_id,
        keyword=keyword,
        page=1,
        page_size=offset + limit,
        current_user=ctx.user,
    )
    page = response["data"]
    raw_items = (page.items if hasattr(page, "items") else page.get("items", []))[
        offset : offset + limit
    ]
    items = []
    for item in raw_items:
        team_obj = item.get("team") if isinstance(item.get("team"), dict) else {}
        raw_team_id = item.get("team_id") or team_obj.get("id")
        team_id_value = str(raw_team_id) if raw_team_id else None
        team_name = item.get("team_name") or team_obj.get("name")
        items.append(
            {
                "id": str(item.get("id")),
                "name": item.get("name"),
                "description": _truncate_text(
                    item.get("description"), _TODO_DESC_MAX_CHARS
                ),
                "team_id": team_id_value,
                "team_name": team_name,
                "my_role": item.get("my_role"),
                "document_count": item.get("document_count", 0),
                "asset_count": item.get("asset_count", 0),
            }
        )
    total = page.total if hasattr(page, "total") else page.get("total", len(items))
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "projects": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
        },
        ensure_ascii=False,
        default=str,
    )


def _list_project_tree_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_list_project_tree",
            "description": (
                "浏览项目文件树 / Browse Colsland project folders, documents, and assets "
                "(文件夹, 文档列表, 项目资产, tree)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "folder_id": {
                        "type": "string",
                        "description": "Optional folder UUID filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "default": 50,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based pagination offset applied to each section (continue with next_offset).",
                    },
                },
                "required": ["project_id"],
            },
        },
    }


async def _exec_list_project_tree(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    folder_id = _parse_optional_uuid(arguments.get("folder_id"), field_name="folder_id")
    limit = _clamp_int(arguments.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)

    access = await check_project_access(project_id, ctx.user)
    folder_q = ProjectAssetFolder.filter(project_id=project_id, deleted_at__isnull=True)
    doc_q = ProjectDocument.filter(
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    )
    asset_q = ProjectAsset.filter(
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    )
    if folder_id is not None:
        folder_q = folder_q.filter(parent_id=folder_id)
        doc_q = doc_q.filter(folder_id=folder_id)
        asset_q = asset_q.filter(folder_id=folder_id)

    folder_total = await folder_q.count()
    doc_total = await doc_q.count()
    asset_total = await asset_q.count()
    folders = await folder_q.order_by("name").offset(offset).limit(limit)
    docs = await doc_q.order_by("-updated_at").offset(offset).limit(limit)
    assets = (
        await asset_q.prefetch_related("asset")
        .order_by("-created_at")
        .offset(offset)
        .limit(limit)
    )
    has_more = (
        offset + len(folders) < folder_total
        or offset + len(docs) < doc_total
        or offset + len(assets) < asset_total
    )

    return json.dumps(
        {
            "project_id": str(access.project.id),
            "project_name": access.project.name,
            "role": access.effective_role,
            "can_write": access.can_write,
            "offset": offset,
            "limit": limit,
            "folder_total": folder_total,
            "document_total": doc_total,
            "asset_total": asset_total,
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
            "folders": [
                {
                    "id": str(f.id),
                    "name": f.name,
                    "parent_id": str(f.parent_id) if f.parent_id else None,
                }
                for f in folders
            ],
            "documents": [
                {
                    "id": str(d.id),
                    "title": d.title,
                    "folder_id": str(d.folder_id) if d.folder_id else None,
                    "updated_at": d.updated_at.isoformat() if d.updated_at else None,
                }
                for d in docs
            ],
            "assets": [
                {
                    "id": str(a.id),
                    "asset_id": str(a.asset_id),
                    "filename": getattr(a.asset, "display_filename", None),
                    "folder_id": str(a.folder_id) if a.folder_id else None,
                }
                for a in assets
            ],
        },
        ensure_ascii=False,
        default=str,
    )


def _read_document_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_read_document",
            "description": (
                "阅读协屿文档 / Read a Colsland project document with block pagination and character budget "
                "(查看文档内容, read doc, document)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "document_id": {"type": "string", "description": "Document UUID."},
                    "offset_blocks": {"type": "integer", "minimum": 0, "default": 0},
                    "offset_chars": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Character offset within the block at offset_blocks (continue with next_offset_chars).",
                    },
                    "max_blocks": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "default": 40,
                    },
                    "max_chars": {
                        "type": "integer",
                        "minimum": 500,
                        "maximum": 20000,
                        "default": 12000,
                    },
                },
                "required": ["project_id", "document_id"],
            },
        },
    }


async def _exec_read_document(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    offset_blocks = _clamp_int(
        arguments.get("offset_blocks"), default=0, minimum=0, maximum=100_000
    )
    offset_chars = _clamp_int(
        arguments.get("offset_chars"), default=0, minimum=0, maximum=10_000_000
    )
    max_blocks = _clamp_int(
        arguments.get("max_blocks"), default=40, minimum=1, maximum=100
    )
    max_chars = _clamp_int(
        arguments.get("max_chars"), default=12000, minimum=500, maximum=20000
    )

    access = await check_project_access(project_id, ctx.user)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    document = documents_api._document_or_404(document)
    all_blocks, latest_update_id = await _load_document_blocks_with_version(
        document, project_id
    )

    total_blocks = len(all_blocks)
    sliced: list[dict[str, Any]] = []
    used_chars = 0
    truncated = False
    next_offset: int | None = None
    next_char_offset: int | None = None
    block_index = offset_blocks
    while block_index < total_blocks:
        if len(sliced) >= max_blocks:
            truncated = True
            next_offset = block_index
            break
        block = all_blocks[block_index]
        block_text = str(block.get("text") or "")
        start_char = offset_chars if block_index == offset_blocks else 0
        if start_char > len(block_text):
            start_char = len(block_text)
        remaining_text = block_text[start_char:]
        if not remaining_text and start_char > 0 and block_index == offset_blocks:
            # Character cursor landed exactly at the end of this block; continue
            # with the next block instead of returning an empty slice.
            block_index += 1
            continue
        remaining_budget = max_chars - used_chars
        if sliced and len(remaining_text) > remaining_budget:
            truncated = True
            next_offset = block_index
            if start_char > 0:
                next_char_offset = start_char
            break
        chunk = remaining_text[:remaining_budget]
        entry: dict[str, Any] = {
            "id": block.get("id"),
            "type": block.get("type"),
            "text": chunk,
            "depth": block.get("depth", 0),
            "level": block.get("level"),
        }
        for extra_key in (
            "asset_id",
            "name",
            "caption",
            "url",
            "mime",
            "title",
            "header_row",
            "checked",
            "language",
        ):
            if extra_key in block:
                entry[extra_key] = block[extra_key]
        sliced.append(entry)
        used_chars += len(chunk)
        if len(chunk) < len(remaining_text):
            truncated = True
            next_offset = block_index
            next_char_offset = start_char + len(chunk)
            break
        block_index += 1
        if len(sliced) >= max_blocks and block_index < total_blocks:
            truncated = True
            next_offset = block_index
            break

    return json.dumps(
        {
            "project_id": str(access.project.id),
            "project_name": access.project.name,
            "document_id": str(document.id),
            "title": document.title,
            "latest_update_id": latest_update_id,
            "total_blocks": total_blocks,
            "offset_blocks": offset_blocks,
            "offset_chars": offset_chars,
            "returned_blocks": len(sliced),
            "truncated": truncated,
            "next_offset_blocks": next_offset if truncated else None,
            "next_offset_chars": next_char_offset if truncated else None,
            "blocks": sliced,
        },
        ensure_ascii=False,
    )


def _search_documents_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_search_documents",
            "description": (
                "搜索协屿文档 / Search Colsland project documents by title and text "
                "(查找文档, search docs, document search)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search keyword or phrase.",
                    },
                    "project_id": {
                        "type": "string",
                        "description": "Optional project UUID.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 10,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based match offset (continue with next_offset).",
                    },
                },
                "required": ["query"],
            },
        },
    }


async def _exec_search_documents(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    raw_query = arguments.get("query")
    needle = raw_query.strip() if isinstance(raw_query, str) else ""
    if not needle:
        return json.dumps({"error": t("validation_error")}, ensure_ascii=False)
    project_id = _parse_optional_uuid(
        arguments.get("project_id"), field_name="project_id"
    )
    limit = _clamp_int(arguments.get("limit"), default=10, minimum=1, maximum=20)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)
    needle_lower = needle.lower()

    if project_id is not None:
        access = await check_project_access(project_id, ctx.user)
        project_map = {access.project.id: access.project}
    else:
        proj_query = Project.filter(deleted_at__isnull=True)
        access_filter = await project_access_filter(ctx.user)
        if access_filter is not None:
            proj_query = proj_query.filter(access_filter)
        projects = await proj_query.order_by("-updated_at").limit(_MAX_SEARCH_PROJECTS)
        project_map = {p.id: p for p in projects}

    if not project_map:
        return json.dumps(
            {"query": needle, "matches": [], "searched_documents": 0},
            ensure_ascii=False,
        )

    docs = (
        await ProjectDocument.filter(
            project_id__in=list(project_map.keys()),
            deleted_at__isnull=True,
            folder__deleted_at__isnull=True,
        )
        .order_by("-updated_at")
        .limit(_MAX_SEARCH_DOCUMENTS)
    )

    all_matches: list[dict[str, Any]] = []
    target_matches = offset + limit + 1
    for doc in docs:
        if len(all_matches) >= target_matches:
            break
        project = project_map[doc.project_id]
        title = doc.title or ""
        if needle_lower in title.lower():
            all_matches.append(
                {
                    "project_id": str(doc.project_id),
                    "project_name": project.name,
                    "document_id": str(doc.id),
                    "title": title,
                    "block_id": None,
                    "snippet": title,
                }
            )
            continue
        try:
            blocks = await _load_document_blocks(doc, doc.project_id)
        except BusinessError as exc:
            if exc.code == ResponseCode.PROJECT_DOCUMENT_NOT_READY:
                continue
            raise
        for block in blocks:
            text = str(block.get("text") or "")
            if needle_lower in text.lower():
                all_matches.append(
                    {
                        "project_id": str(doc.project_id),
                        "project_name": project.name,
                        "document_id": str(doc.id),
                        "title": title,
                        "block_id": block.get("id"),
                        "snippet": _snippet_around(text, needle),
                    }
                )
                break

    matches = all_matches[offset : offset + limit]
    has_more = len(all_matches) > offset + len(matches)
    return json.dumps(
        {
            "query": needle,
            "matches": matches,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(matches) if has_more else None,
            "searched_documents": len(docs),
        },
        ensure_ascii=False,
    )


def _create_document_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_create_document",
            "description": (
                "创建协屿文档 / Create a new Colsland project document "
                "(新建文档, 写文档, create doc, new document). "
                "Supports rich BlockNote blocks (heading, lists, checklist, codeBlock, quote, paragraph)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "Target project UUID.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Document title (1-255 chars).",
                    },
                    "folder_id": {
                        "type": "string",
                        "description": "Optional target folder UUID.",
                    },
                    "paragraphs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional initial plain-text paragraphs.",
                    },
                    "blocks": _blocks_schema_property(
                        "Optional rich blocks (heading, bulletListItem, numberedListItem, checkListItem, codeBlock, quote, paragraph)."
                    ),
                },
                "required": ["project_id", "title"],
            },
        },
    }


async def _exec_create_document(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    title = _validate_title(arguments.get("title"), field_name="title", max_len=255)
    folder_id = _parse_optional_uuid(arguments.get("folder_id"), field_name="folder_id")
    access = await check_project_access(project_id, ctx.user, write=True)
    await documents_api._validate_folder(project_id, folder_id)

    ref_ids = extract_referenced_asset_ids(blocks=arguments.get("blocks"))
    resolved_assets = (
        await _resolve_project_media_assets(project_id, ref_ids) if ref_ids else {}
    )
    specs = normalize_block_inputs(
        arguments.get("blocks"),
        arguments.get("paragraphs"),
        resolved_assets=resolved_assets,
    )
    blocks = build_json_blocks(specs)
    documents_api._validate_content_size(blocks)

    document = await ProjectDocument.create(
        id=uuid4(),
        project_id=project_id,
        folder_id=folder_id,
        title=title,
        content=blocks,
        created_by_id=ctx.user.id,
        updated_by_id=ctx.user.id,
    )
    if resolved_assets:
        await documents_api._sync_document_media(document, blocks)
    await AuditLogService.log(
        user=ctx.user,
        action="create_project_document",
        resource_type="project_document",
        resource_id=document.id,
        resource_name=document.title,
        operation="create",
        status="success",
        request=None,
        metadata={"project_id": str(access.project.id), "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "id": str(document.id),
            "project_id": str(access.project.id),
            "project_name": access.project.name,
            "folder_id": str(document.folder_id) if document.folder_id else None,
            "title": document.title,
            "block_count": len(blocks),
            "created_at": _iso_or_none(document.created_at),
        },
        ensure_ascii=False,
    )


def _edit_document_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_edit_document",
            "description": (
                "编辑协屿文档 / Edit a Colsland project document (修改文档, 插入到中间, 追加内容, 局部替换, 改标题, 嵌入网页, 更新块, 删除块, edit doc). "
                "Supported ops: append (blocks/paragraphs), insert_after/insert_before (target_block_id + blocks/paragraphs; '__start__'/'__end__' supported), "
                "update_block (block_id + text OR find/replace + optional type/level/checked/language/url/title), delete_blocks (block_ids), replace_all (blocks/paragraphs). "
                "Unknown fields on any op are rejected. Pass expected_update_id from colsland_read_document to detect concurrent edits."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "document_id": {"type": "string", "description": "Document UUID."},
                    "title": {
                        "type": "string",
                        "description": "Optional new document title (1-255 chars).",
                    },
                    "expected_update_id": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Optional latest_update_id from colsland_read_document to detect concurrent collaborator edits.",
                    },
                    "strict_version": {
                        "type": "boolean",
                        "default": False,
                        "description": "If true and expected_update_id is stale, abort with a conflict error instead of merging.",
                    },
                    "operations": {
                        "type": "array",
                        "description": "Ordered block edit operations.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "op": {
                                    "type": "string",
                                    "enum": [
                                        "append",
                                        "insert_after",
                                        "insert_before",
                                        "update_block",
                                        "delete_blocks",
                                        "replace_all",
                                    ],
                                },
                                "target_block_id": {
                                    "type": "string",
                                    "description": "For insert_after/insert_before: target block ID ('__start__' for insert_after, '__end__' for insert_before).",
                                },
                                "block_id": {
                                    "type": "string",
                                    "description": "For update_block: target block ID.",
                                },
                                "block_ids": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "For delete_blocks: list of block IDs to remove.",
                                },
                                "text": {
                                    "type": "string",
                                    "description": "For update_block: full replacement text (cannot combine with find/replace).",
                                },
                                "find": {
                                    "type": "string",
                                    "description": "For update_block: substring to replace while preserving the rest of the block.",
                                },
                                "replace": {
                                    "type": "string",
                                    "description": "For update_block: replacement text used with find.",
                                },
                                "replace_all_matches": {
                                    "type": "boolean",
                                    "description": "For update_block with find: replace every occurrence instead of only the first.",
                                },
                                "type": {
                                    "type": "string",
                                    "enum": [
                                        "paragraph",
                                        "heading",
                                        "bulletListItem",
                                        "numberedListItem",
                                        "checkListItem",
                                        "codeBlock",
                                        "quote",
                                        "embed",
                                        "table",
                                        "image",
                                        "file",
                                        "video",
                                        "audio",
                                    ],
                                },
                                "level": {"type": "integer", "enum": [1, 2, 3]},
                                "checked": {"type": "boolean"},
                                "language": {"type": "string"},
                                "url": {
                                    "type": "string",
                                    "description": "HTTP/HTTPS URL for type='embed'.",
                                },
                                "title": {
                                    "type": "string",
                                    "description": "Optional title for type='embed'.",
                                },
                                "asset_id": {
                                    "type": "string",
                                    "description": "Project asset UUID for image/file/video/audio blocks.",
                                },
                                "name": {
                                    "type": "string",
                                    "description": "Optional display filename for media blocks.",
                                },
                                "caption": {
                                    "type": "string",
                                    "description": "Optional caption for media blocks.",
                                },
                                "rows": {
                                    "type": "array",
                                    "items": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "description": "2D cell text matrix for type='table'.",
                                },
                                "header_row": {
                                    "type": "boolean",
                                    "description": "For type='table': mark row 0 as header row.",
                                },
                                "paragraphs": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                                "blocks": _blocks_schema_property(
                                    "Structured blocks to insert or append."
                                ),
                            },
                            "required": ["op"],
                        },
                    },
                },
                "required": ["project_id", "document_id"],
            },
        },
    }


async def _exec_edit_document(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    has_title = "title" in arguments and arguments.get("title") is not None
    new_title = (
        _validate_title(arguments.get("title"), field_name="title", max_len=255)
        if has_title
        else None
    )
    raw_expected = arguments.get("expected_update_id")
    expected_update_id: int | None = None
    if raw_expected is not None:
        if (
            isinstance(raw_expected, bool)
            or not isinstance(raw_expected, int)
            or raw_expected < 0
        ):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={
                    "field": "expected_update_id",
                    "detail": "must be a non-negative integer",
                },
            )
        expected_update_id = raw_expected
    strict_version = bool(arguments.get("strict_version", False))
    operations = arguments.get("operations")
    has_ops = operations is not None
    if not has_title and not has_ops:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "operations",
                "detail": "provide 'title' and/or 'operations'",
            },
        )
    if has_ops and (not isinstance(operations, list) or not operations):
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "operations", "detail": "must be a non-empty array"},
        )

    access = await check_project_access(project_id, ctx.user, write=True)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    document = documents_api._document_or_404(document)

    before_snap = {"title": document.title}
    effective_title = new_title if new_title is not None else document.title
    update_fields: dict[str, Any] = {
        "updated_by_id": ctx.user.id,
        "updated_at": now_utc(),
    }
    if new_title is not None:
        update_fields["title"] = new_title

    mode = "title_only"
    applied_count = 0
    total_blocks_before: int | None = None
    total_blocks: int | None = None
    previous_update_id: int | None = None
    latest_update_id: int | None = None
    broadcasted = False
    concurrent_changes: dict[str, Any] | None = None
    delta: bytes | None = None
    resolved_assets: dict[str, dict[str, Any]] = {}

    if has_ops:
        assert isinstance(operations, list)
        ref_ids = extract_referenced_asset_ids(operations=operations)
        resolved_assets = (
            await _resolve_project_media_assets(project_id, ref_ids) if ref_ids else {}
        )

    async with in_transaction() as connection:
        # Lock only the ProjectDocument row (avoid FOR UPDATE on LEFT JOIN in Postgres).
        locked_doc = (
            await ProjectDocument.filter(
                id=document_id,
                project_id=project_id,
                deleted_at__isnull=True,
            )
            .using_db(connection)
            .select_for_update()
            .first()
        )
        locked_doc = documents_api._document_or_404(locked_doc)
        if locked_doc.folder_id is not None:
            folder_alive = (
                await ProjectAssetFolder.filter(
                    id=locked_doc.folder_id,
                    deleted_at__isnull=True,
                )
                .using_db(connection)
                .exists()
            )
            if not folder_alive:
                documents_api._document_or_404(None)
        before_snap = {"title": locked_doc.title}
        effective_title = new_title if new_title is not None else locked_doc.title

        if has_ops:
            assert isinstance(operations, list)
            if await documents_api._document_has_authoritative_state(locked_doc.id):
                state, update_id = await build_state(locked_doc.id)
                if update_id is None:
                    raise BusinessError(
                        code=ResponseCode.PROJECT_DOCUMENT_NOT_READY,
                        msg_key="project_document_not_ready",
                        status_code=409,
                    )
                previous_update_id = update_id
                total_blocks_before = len(
                    blocks_from_yjs(state, include_agent_tasks=True)
                )
                if expected_update_id is not None and update_id > expected_update_id:
                    if strict_version:
                        raise BusinessError(
                            code=ResponseCode.PROJECT_DOCUMENT_CONFLICT,
                            msg_key="project_document_version_conflict",
                            status_code=409,
                            data={
                                "expected_update_id": expected_update_id,
                                "current_update_id": update_id,
                                "total_blocks": total_blocks_before,
                                "detail": "Document was modified concurrently; re-read before editing.",
                            },
                        )
                    concurrent_changes = {
                        "detected": True,
                        "expected_update_id": expected_update_id,
                        "previous_update_id": update_id,
                        "warning": (
                            "Document received concurrent edits since your last read. "
                            "Your operations were applied safely to the latest state; "
                            "re-read if you need to inspect other collaborators' changes."
                        ),
                    }
                delta, total_blocks, applied_count = apply_operations_to_yjs(
                    state, operations, resolved_assets=resolved_assets
                )
                state_after = merge_yjs_state(state, delta)
                documents_api._validate_content_size(
                    blocks_from_yjs(state_after, include_agent_tasks=True)
                )
                await append_update(
                    locked_doc.id,
                    delta,
                    source=YUpdateSource.LOCAL_TRANSACTION,
                    author_id=ctx.user.id,
                    using_db=connection,
                )
                await _record_yjs_document_media(
                    locked_doc.id,
                    project_id,
                    resolved_assets,
                    state=state_after,
                    using_db=connection,
                )
                updated_rows = (
                    await ProjectDocument.filter(id=locked_doc.id)
                    .using_db(connection)
                    .update(**update_fields)
                )
                if updated_rows == 0:
                    raise BusinessError(
                        code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
                        msg_key="project_document_not_found",
                        status_code=404,
                    )
                mode = "yjs"
            else:
                current_revision = int(locked_doc.revision or 0)
                existing_json = locked_doc.content or []
                total_blocks_before = len(existing_json)
                if (
                    expected_update_id is not None
                    and current_revision > expected_update_id
                ):
                    if strict_version:
                        raise BusinessError(
                            code=ResponseCode.PROJECT_DOCUMENT_CONFLICT,
                            msg_key="project_document_version_conflict",
                            status_code=409,
                            data={
                                "expected_update_id": expected_update_id,
                                "current_update_id": current_revision,
                                "current_revision": current_revision,
                                "total_blocks": total_blocks_before,
                                "detail": "Document was modified concurrently; re-read before editing.",
                            },
                        )
                    concurrent_changes = {
                        "detected": True,
                        "expected_update_id": expected_update_id,
                        "previous_update_id": current_revision,
                        "warning": (
                            "Document received concurrent edits since your last read. "
                            "Your operations were applied safely to the latest state; "
                            "re-read if you need to inspect other collaborators' changes."
                        ),
                    }
                new_content, applied_count = apply_operations_to_json(
                    existing_json, operations, resolved_assets=resolved_assets
                )
                documents_api._validate_content_size(new_content)
                previous_update_id = current_revision
                latest_update_id = current_revision + 1
                update_fields["content"] = new_content
                update_fields["revision"] = latest_update_id
                total_blocks = len(new_content)
                updated_rows = (
                    await ProjectDocument.filter(
                        id=locked_doc.id,
                        revision=current_revision,
                    )
                    .using_db(connection)
                    .update(**update_fields)
                )
                if updated_rows == 0:
                    raise BusinessError(
                        code=ResponseCode.PROJECT_DOCUMENT_CONFLICT,
                        msg_key="project_document_version_conflict",
                        status_code=409,
                        data={
                            "expected_update_id": (
                                expected_update_id
                                if expected_update_id is not None
                                else current_revision
                            ),
                            "current_update_id": current_revision,
                            "current_revision": current_revision,
                            "total_blocks": total_blocks_before,
                            "detail": "Document was modified concurrently; re-read before editing.",
                        },
                    )
                await documents_api._sync_document_media(locked_doc, new_content)
                mode = "json"
        else:
            updated_rows = (
                await ProjectDocument.filter(id=locked_doc.id)
                .using_db(connection)
                .update(**update_fields)
            )
            if updated_rows == 0:
                raise BusinessError(
                    code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
                    msg_key="project_document_not_found",
                    status_code=404,
                )

    # Post-commit side effects: version lookup, live broadcast, and best-effort audit log.
    if mode == "yjs" and delta is not None:
        try:
            _, latest_update_id = await build_state(locked_doc.id)
        except Exception:
            logger.warning(
                "Failed to read post-commit version for document %s",
                locked_doc.id,
                exc_info=True,
            )
        try:
            broadcasted = await broadcast_yjs_update(locked_doc.id, delta)
        except Exception:
            logger.warning(
                "Failed to broadcast committed document edit %s",
                locked_doc.id,
                exc_info=True,
            )

    after_snap = {"title": effective_title}
    try:
        await AuditLogService.log(
            user=ctx.user,
            action="update_project_document",
            resource_type="project_document",
            resource_id=locked_doc.id,
            resource_name=effective_title,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes(before_snap, after_snap),
            metadata={
                "project_id": str(access.project.id),
                "mode": mode,
                "operations_applied": applied_count,
                "source": "colsland_bot",
            },
        )
    except Exception:
        logger.warning(
            "Failed to record audit log for committed document edit %s",
            locked_doc.id,
            exc_info=True,
        )
    payload: dict[str, Any] = {
        "document_id": str(document.id),
        "project_id": str(access.project.id),
        "title": effective_title,
        "mode": mode,
        "operations_applied": applied_count,
        "total_blocks_before": total_blocks_before,
        "total_blocks": total_blocks,
        "blocks_delta": (
            total_blocks - total_blocks_before
            if total_blocks is not None and total_blocks_before is not None
            else None
        ),
        "previous_update_id": previous_update_id,
        "latest_update_id": latest_update_id,
        "broadcasted": broadcasted,
    }
    if concurrent_changes is not None:
        payload["concurrent_changes"] = concurrent_changes
    return json.dumps(payload, ensure_ascii=False)


def _move_document_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_move_document",
            "description": (
                "移动协屿文档 / Move a Colsland document to another folder or project root "
                "(移动文档, 挪到文件夹, move doc). Pass folder_id=null to move to root."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "document_id": {"type": "string", "description": "Document UUID."},
                    "folder_id": {
                        "type": ["string", "null"],
                        "description": "Target folder UUID, or null to move to project root.",
                    },
                },
                "required": ["project_id", "document_id", "folder_id"],
            },
        },
    }


async def _exec_move_document(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    folder_id = _parse_optional_uuid(arguments.get("folder_id"), field_name="folder_id")
    response = await documents_api.move_document(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        document_id=document_id,
        document_in=ProjectDocumentMove(folder_id=folder_id),
        current_user=ctx.user,
    )
    doc = response["data"]
    return json.dumps(
        {
            "id": str(doc["id"]),
            "project_id": str(doc["project_id"]),
            "title": doc["title"],
            "folder_id": str(doc["folder_id"]) if doc.get("folder_id") else None,
        },
        ensure_ascii=False,
    )


def _delete_document_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_delete_document",
            "description": (
                "删除协屿文档 / Soft-delete a Colsland document into project trash "
                "(删除文档, 移入回收站, delete doc). "
                "High-risk operation: requires user approval before execution."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "document_id": {"type": "string", "description": "Document UUID."},
                },
                "required": ["project_id", "document_id"],
            },
        },
    }


async def _prepare_delete_document_approval(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    access = await check_project_access(project_id, ctx.user, write=True)
    document = await ProjectDocument.filter(
        id=document_id,
        project_id=project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).first()
    document = documents_api._document_or_404(document)
    return BotPlatformApprovalPlan(
        team_id=access.project.team_id,
        preview={
            "project_id": str(access.project.id),
            "project_name": access.project.name,
            "document_id": str(document.id),
            "title": document.title,
        },
    )


async def _exec_delete_document(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    await documents_api.delete_document(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        document_id=document_id,
        current_user=ctx.user,
    )
    return json.dumps(
        {
            "trashed": True,
            "document_id": str(document_id),
            "project_id": str(project_id),
        },
        ensure_ascii=False,
    )


def _list_document_history_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_list_document_history",
            "description": (
                "查看文档历史 / List recent editing sessions and named version markers for a Colsland document "
                "(历史版本, 修改记录, 版本列表, document history)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "document_id": {"type": "string", "description": "Document UUID."},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "default": 15,
                    },
                    "before_id": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Cursor from previous next_before_id to fetch older sessions.",
                    },
                    "through_update_id": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Pin the snapshot upper bound from the first page when paging history.",
                    },
                },
                "required": ["project_id", "document_id"],
            },
        },
    }


async def _exec_list_document_history(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    limit = _clamp_int(arguments.get("limit"), default=15, minimum=1, maximum=50)
    raw_before_id = arguments.get("before_id")
    before_id = (
        _clamp_int(raw_before_id, default=0, minimum=0, maximum=1_000_000_000)
        if raw_before_id is not None
        else None
    )
    raw_through = arguments.get("through_update_id")
    through_update_id = (
        _clamp_int(raw_through, default=0, minimum=0, maximum=1_000_000_000)
        if raw_through is not None
        else None
    )

    sessions_resp = await history_api.list_document_history_sessions(
        project_id=project_id,
        document_id=document_id,
        before_id=before_id,
        through_update_id=through_update_id,
        limit=limit,
        current_user=ctx.user,
    )
    markers_resp = await history_api.list_version_markers(
        project_id=project_id,
        document_id=document_id,
        current_user=ctx.user,
    )
    sessions_data = sessions_resp["data"]
    markers_data = markers_resp["data"] or []
    raw_sessions = sessions_data.get("items") or []
    total_sessions = sessions_data.get("total_sessions", 0)
    has_more = bool(sessions_data.get("has_more")) or (
        before_id is None and len(raw_sessions) < total_sessions
    )
    next_before_id = (
        (
            sessions_data.get("next_before_id")
            if sessions_data.get("next_before_id") is not None
            else (raw_sessions[-1].get("end_update_id") if raw_sessions else None)
        )
        if has_more
        else None
    )
    return json.dumps(
        {
            "project_id": str(project_id),
            "document_id": str(document_id),
            "latest_update_id": sessions_data.get("latest_update_id"),
            "through_update_id": through_update_id
            if through_update_id is not None
            else sessions_data.get("latest_update_id"),
            "total_sessions": total_sessions,
            "limit": limit,
            "has_more": has_more,
            "next_before_id": next_before_id,
            "sessions": [
                {
                    "id": str(item.get("id")),
                    "author": (item.get("author") or {}).get("username")
                    if isinstance(item.get("author"), dict)
                    else None,
                    "start_update_id": item.get("start_update_id"),
                    "end_update_id": item.get("end_update_id"),
                    "update_count": item.get("update_count", 0),
                    "started_at": _iso_or_none(item.get("started_at")),
                    "ended_at": _iso_or_none(item.get("ended_at")),
                    "status": item.get("status"),
                }
                for item in raw_sessions
            ],
            "version_markers": [
                {
                    "id": str(marker.get("id")),
                    "name": marker.get("name"),
                    "through_update_id": marker.get("through_update_id"),
                    "checkpoint_id": str(marker["checkpoint_id"])
                    if marker.get("checkpoint_id")
                    else None,
                    "created_at": _iso_or_none(marker.get("created_at")),
                }
                for marker in markers_data
            ],
        },
        ensure_ascii=False,
    )


def _create_document_version_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_create_document_version",
            "description": (
                "创建文档版本 / Save a named version checkpoint marker for a Colsland document "
                "(保存版本, 打版本标签, 版本快照, version marker)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "document_id": {"type": "string", "description": "Document UUID."},
                    "name": {
                        "type": "string",
                        "description": "Version name (1-255 chars).",
                    },
                    "through_update_id": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Optional update ID to pin; defaults to latest.",
                    },
                },
                "required": ["project_id", "document_id", "name"],
            },
        },
    }


async def _exec_create_document_version(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    document_id = _parse_uuid(arguments.get("document_id"), field_name="document_id")
    name = _validate_title(arguments.get("name"), field_name="name", max_len=255)
    raw_through = arguments.get("through_update_id")
    through_update_id = None
    if raw_through is not None:
        if (
            isinstance(raw_through, bool)
            or not isinstance(raw_through, int)
            or raw_through < 0
        ):
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"field": "through_update_id"},
            )
        through_update_id = raw_through

    response = await history_api.create_version_marker(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        document_id=document_id,
        body=ProjectDocumentVersionMarkerCreate(
            name=name, through_update_id=through_update_id
        ),
        current_user=ctx.user,
    )
    marker = response["data"]
    return json.dumps(
        {
            "id": str(marker["id"]),
            "document_id": str(marker["document_id"]),
            "name": marker["name"],
            "through_update_id": marker["through_update_id"],
            "checkpoint_id": str(marker["checkpoint_id"])
            if marker.get("checkpoint_id")
            else None,
            "created_at": _iso_or_none(marker.get("created_at")),
        },
        ensure_ascii=False,
    )


def _create_folder_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_create_folder",
            "description": (
                "创建项目文件夹 / Create a folder in a Colsland project "
                "(新建文件夹, create folder, directory)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "name": {
                        "type": "string",
                        "description": "Folder name (1-100 chars).",
                    },
                    "parent_id": {
                        "type": ["string", "null"],
                        "description": "Optional parent folder UUID.",
                    },
                },
                "required": ["project_id", "name"],
            },
        },
    }


async def _exec_create_folder(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    name = _validate_title(arguments.get("name"), field_name="name", max_len=100)
    parent_id = _parse_optional_uuid(arguments.get("parent_id"), field_name="parent_id")
    response = await assets_api.create_folder(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        folder_in=ProjectFolderCreate(name=name, parent_id=parent_id),
        current_user=ctx.user,
    )
    folder = response["data"]
    return json.dumps(
        {
            "id": str(folder["id"]),
            "project_id": str(folder["project_id"]),
            "name": folder["name"],
            "parent_id": str(folder["parent_id"]) if folder.get("parent_id") else None,
        },
        ensure_ascii=False,
    )


def _update_folder_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_update_folder",
            "description": (
                "更新项目文件夹 / Rename or move a folder in a Colsland project "
                "(重命名文件夹, 移动文件夹, rename folder, move folder). "
                "Omit parent_id to keep its location; pass parent_id=null to move to root."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "folder_id": {"type": "string", "description": "Folder UUID."},
                    "name": {
                        "type": "string",
                        "description": "Optional new folder name (1-100 chars).",
                    },
                    "parent_id": {
                        "type": ["string", "null"],
                        "description": "Optional new parent folder UUID, or null for root.",
                    },
                },
                "required": ["project_id", "folder_id"],
            },
        },
    }


async def _exec_update_folder(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    folder_id = _parse_uuid(arguments.get("folder_id"), field_name="folder_id")
    update_kwargs: dict[str, Any] = {}
    if "name" in arguments:
        update_kwargs["name"] = _validate_title(
            arguments.get("name"), field_name="name", max_len=100
        )
    if "parent_id" in arguments:
        update_kwargs["parent_id"] = _parse_optional_uuid(
            arguments.get("parent_id"), field_name="parent_id"
        )
    if not update_kwargs:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "name"},
        )
    response = await assets_api.update_folder(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        folder_id=folder_id,
        folder_in=ProjectFolderUpdate(**update_kwargs),
        current_user=ctx.user,
    )
    folder = response["data"]
    return json.dumps(
        {
            "id": str(folder["id"]),
            "project_id": str(folder["project_id"]),
            "name": folder["name"],
            "parent_id": str(folder["parent_id"]) if folder.get("parent_id") else None,
        },
        ensure_ascii=False,
    )


def _delete_folder_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_delete_folder",
            "description": (
                "删除项目文件夹 / Soft-delete a project folder into trash "
                "(删除文件夹, 移入回收站, delete folder). "
                "Set recursive=true to delete a non-empty folder subtree. "
                "High-risk operation: requires user approval before execution."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "folder_id": {"type": "string", "description": "Folder UUID."},
                    "recursive": {
                        "type": "boolean",
                        "default": False,
                        "description": "Allow deleting non-empty folder subtree.",
                    },
                },
                "required": ["project_id", "folder_id"],
            },
        },
    }


async def _prepare_delete_folder_approval(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    folder_id = _parse_uuid(arguments.get("folder_id"), field_name="folder_id")
    recursive = bool(arguments.get("recursive", False))

    access = await check_project_access(project_id, ctx.user, write=True)
    folder = await ProjectAssetFolder.filter(
        id=folder_id, project_id=project_id, deleted_at__isnull=True
    ).first()
    if folder is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_NOT_FOUND,
            msg_key="project_folder_not_found",
            status_code=404,
        )

    has_children = await ProjectAssetFolder.filter(
        project_id=project_id, parent_id=folder.id, deleted_at__isnull=True
    ).exists()
    has_assets = await ProjectAsset.filter(
        project_id=project_id, folder_id=folder.id, deleted_at__isnull=True
    ).exists()
    has_documents = await ProjectDocument.filter(
        project_id=project_id, folder_id=folder.id, deleted_at__isnull=True
    ).exists()
    if not recursive and (has_children or has_assets or has_documents):
        raise BusinessError(
            code=ResponseCode.PROJECT_FOLDER_NOT_EMPTY,
            msg_key="project_folder_not_empty",
        )

    preview: dict[str, Any] = {
        "project_id": str(access.project.id),
        "project_name": access.project.name,
        "folder_id": str(folder.id),
        "folder_name": folder.name,
        "recursive": recursive,
    }
    if recursive:
        descendant_ids = await collect_descendant_folder_ids(project_id, folder.id)
        preview["affected_folders"] = len(descendant_ids)
        preview["affected_documents"] = await ProjectDocument.filter(
            project_id=project_id,
            folder_id__in=descendant_ids,
            deleted_at__isnull=True,
        ).count()
        preview["affected_assets"] = await ProjectAsset.filter(
            project_id=project_id,
            folder_id__in=descendant_ids,
            deleted_at__isnull=True,
        ).count()
    return BotPlatformApprovalPlan(
        team_id=access.project.team_id,
        preview=preview,
    )


async def _exec_delete_folder(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    folder_id = _parse_uuid(arguments.get("folder_id"), field_name="folder_id")
    recursive = bool(arguments.get("recursive", False))
    await assets_api.delete_folder(
        request=None,  # type: ignore[arg-type]
        project_id=project_id,
        folder_id=folder_id,
        recursive=recursive,
        current_user=ctx.user,
    )
    return json.dumps(
        {
            "trashed": True,
            "folder_id": str(folder_id),
            "project_id": str(project_id),
            "recursive": recursive,
        },
        ensure_ascii=False,
    )


def _list_trash_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_list_trash",
            "description": (
                "查看项目回收站 / List trashed folders, documents, and assets in a Colsland project "
                "(回收站, 已删除文档, 已删除文件夹, trash). Requires trash manager access."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "default": 50,
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Zero-based pagination offset applied to each section (continue with next_offset).",
                    },
                },
                "required": ["project_id"],
            },
        },
    }


async def _exec_list_trash(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    limit = _clamp_int(arguments.get("limit"), default=50, minimum=1, maximum=100)
    offset = _clamp_int(arguments.get("offset"), default=0, minimum=0, maximum=100_000)
    response = await assets_api.list_trash(project_id=project_id, current_user=ctx.user)
    data = response["data"]
    all_folders = data.get("folders") or []
    all_documents = data.get("documents") or []
    all_assets = data.get("assets") or []
    folders = [
        {
            "id": str(f["id"]),
            "name": f.get("name"),
            "path": f.get("path"),
            "parent_id": str(f["parent_id"]) if f.get("parent_id") else None,
            "folder_count": f.get("folder_count", 0),
            "document_count": f.get("document_count", 0),
            "asset_count": f.get("asset_count", 0),
            "deleted_at": _iso_or_none(f.get("deleted_at")),
        }
        for f in all_folders[offset : offset + limit]
    ]
    documents = [
        {
            "id": str(d["id"]),
            "title": d.get("title"),
            "folder_id": str(d["folder_id"]) if d.get("folder_id") else None,
            "updated_at": _iso_or_none(d.get("updated_at")),
        }
        for d in all_documents[offset : offset + limit]
    ]
    assets = [
        {
            "id": str(a["id"]),
            "asset_id": str(a["asset_id"]) if a.get("asset_id") else None,
            "original_name": a.get("original_name"),
            "content_type": a.get("content_type"),
            "size": a.get("size", 0),
            "folder_id": str(a["folder_id"]) if a.get("folder_id") else None,
        }
        for a in all_assets[offset : offset + limit]
    ]
    has_more = (
        offset + len(folders) < len(all_folders)
        or offset + len(documents) < len(all_documents)
        or offset + len(assets) < len(all_assets)
    )
    return json.dumps(
        {
            "project_id": str(project_id),
            "offset": offset,
            "limit": limit,
            "folder_total": len(all_folders),
            "document_total": len(all_documents),
            "asset_total": len(all_assets),
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
            "folders": folders,
            "documents": documents,
            "assets": assets,
            "total_items": len(all_folders) + len(all_documents) + len(all_assets),
        },
        ensure_ascii=False,
    )


def _restore_from_trash_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_restore_from_trash",
            "description": (
                "从回收站恢复 / Restore a trashed document, folder, or asset in a Colsland project "
                "(恢复文档, 恢复文件夹, 恢复文件, restore trash). "
                "For assets, pass the project asset link 'id' returned by colsland_list_trash. "
                "Requires trash manager access."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "Project UUID."},
                    "item_type": {
                        "type": "string",
                        "enum": ["document", "folder", "asset"],
                        "description": "Type of trashed item to restore.",
                    },
                    "item_id": {
                        "type": "string",
                        "description": "UUID of the trashed document, folder, or project asset link ('id' from colsland_list_trash).",
                    },
                },
                "required": ["project_id", "item_type", "item_id"],
            },
        },
    }


async def _exec_restore_from_trash(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    item_id = _parse_uuid(arguments.get("item_id"), field_name="item_id")
    raw_type = arguments.get("item_type")
    item_type = raw_type.strip() if isinstance(raw_type, str) else ""

    if item_type == "document":
        response = await documents_api.restore_document(
            request=None,  # type: ignore[arg-type]
            project_id=project_id,
            document_id=item_id,
            current_user=ctx.user,
        )
        restored = response["data"]
        item = {
            "id": str(restored["id"]),
            "title": restored.get("title"),
            "folder_id": str(restored["folder_id"])
            if restored.get("folder_id")
            else None,
        }
    elif item_type == "folder":
        response = await assets_api.restore_folder(
            request=None,  # type: ignore[arg-type]
            project_id=project_id,
            folder_id=item_id,
            current_user=ctx.user,
        )
        restored = response["data"]
        item = {
            "id": str(restored["id"]),
            "name": restored.get("name"),
            "parent_id": str(restored["parent_id"])
            if restored.get("parent_id")
            else None,
        }
    elif item_type == "asset":
        response = await assets_api.restore_asset(
            request=None,  # type: ignore[arg-type]
            project_id=project_id,
            asset_id=item_id,
            current_user=ctx.user,
        )
        restored = response["data"]
        item = {
            "id": str(restored["id"]),
            "asset_id": str(restored["asset_id"]) if restored.get("asset_id") else None,
            "original_name": restored.get("original_name"),
            "folder_id": str(restored["folder_id"])
            if restored.get("folder_id")
            else None,
        }
    else:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "item_type"},
        )

    return json.dumps(
        {
            "restored": True,
            "item_type": item_type,
            "item_id": str(item_id),
            "project_id": str(project_id),
            "item": item,
        },
        ensure_ascii=False,
    )


def _batch_update_todos_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_batch_update_todos",
            "description": (
                "批量更新协屿待办 / Batch update up to 50 Colsland todos in one call "
                "(批量修改任务, 批量完成待办, 批量改状态, batch update todos). "
                "Each item is updated independently with audit logging; partial failures are reported per item."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 50,
                        "items": {
                            "type": "object",
                            "properties": {
                                "todo_id": {
                                    "type": "string",
                                    "description": "Todo UUID.",
                                },
                                "title": {"type": "string"},
                                "description": {"type": ["string", "null"]},
                                "status": {
                                    "type": "string",
                                    "enum": [
                                        "backlog",
                                        "todo",
                                        "in_progress",
                                        "blocked",
                                        "done",
                                        "cancelled",
                                    ],
                                },
                                "priority": {
                                    "type": "string",
                                    "enum": ["none", "low", "normal", "high", "urgent"],
                                },
                                "due_date": {"type": ["string", "null"]},
                                "project_id": {"type": ["string", "null"]},
                                "assignee_id": {"type": ["string", "null"]},
                            },
                            "required": ["todo_id"],
                        },
                    },
                },
                "required": ["items"],
            },
        },
    }


async def _exec_batch_update_todos(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    raw_items = arguments.get("items")
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 50:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "items",
                "detail": "must be an array of 1-50 update objects",
            },
        )
    updated: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            failed.append(
                {"index": index, "todo_id": None, "error": t("validation_error")}
            )
            continue
        raw_id = entry.get("todo_id")
        try:
            todo_id = _parse_uuid(raw_id, field_name="todo_id")
            update_kwargs = {k: v for k, v in entry.items() if k != "todo_id"}
            todo_in = TodoUpdate(**update_kwargs)
            before_row = await Todo.get_or_none(id=todo_id)
            before_snap = _todo_snapshot(before_row) if before_row is not None else None
            response = await todos_api.update_todo(
                todo_id=todo_id,
                todo_in=todo_in,
                current_user=ctx.user,
            )
            row_data = response["data"]
            after_row = await Todo.get_or_none(id=todo_id)
            after_snap = _todo_snapshot(after_row) if after_row is not None else None
            changes = (
                AuditLogService.build_changes(before_snap, after_snap)
                if before_snap is not None and after_snap is not None
                else None
            )
            await AuditLogService.log(
                user=ctx.user,
                action="update_todo",
                resource_type="todo",
                resource_id=todo_id,
                resource_name=row_data["title"],
                operation="update",
                status="success",
                request=None,
                changes=changes,
                metadata={"source": "colsland_bot", "batch": True},
            )
            updated.append(_serialize_todo_item(row_data))
        except Exception as exc:
            from app.services.colsland_bot_platform_tools import (
                _format_platform_tool_error,
            )

            err_payload = _format_platform_tool_error(
                exc, "colsland_batch_update_todos"
            )
            failed.append({"index": index, "todo_id": raw_id, **err_payload})

    return json.dumps(
        {
            "updated": updated,
            "failed": failed,
            "succeeded_count": len(updated),
            "failed_count": len(failed),
        },
        ensure_ascii=False,
        default=str,
    )


def _add_project_asset_schema(_user: User) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_add_project_asset",
            "description": (
                "上传文件到项目 / Add an image, video, audio, or document file to a Colsland project "
                "(上传图片, 上传文件, 添加附件到项目, 导入图片URL, upload asset). "
                "Provide exactly one source: asset_ref (from list_assets in current chat), "
                "sandbox_path (file in sandbox /workspace), or url (external http/https URL). "
                "Returns asset_id, signed url, and suggested block_type ('image'|'file'|'video'|'audio') "
                "to insert into a document via colsland_edit_document or colsland_create_document."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "Target project UUID.",
                    },
                    "folder_id": {
                        "type": ["string", "null"],
                        "description": "Optional target folder UUID.",
                    },
                    "document_id": {
                        "type": ["string", "null"],
                        "description": "Optional source document UUID to associate the asset with.",
                    },
                    "asset_ref": {
                        "type": "string",
                        "description": "4-hex asset ref from list_assets in the current conversation/run.",
                    },
                    "sandbox_path": {
                        "type": "string",
                        "description": "Path inside the sandbox workspace (e.g. '/workspace/chart.png').",
                    },
                    "url": {
                        "type": "string",
                        "description": "External HTTP/HTTPS URL to download and store in the project.",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional override display filename.",
                    },
                },
                "required": ["project_id"],
            },
        },
    }


async def _exec_add_project_asset(
    arguments: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(arguments.get("project_id"), field_name="project_id")
    folder_id = _parse_optional_uuid(arguments.get("folder_id"), field_name="folder_id")
    document_id = _parse_optional_uuid(
        arguments.get("document_id"), field_name="document_id"
    )
    raw_ref = arguments.get("asset_ref")
    raw_sandbox_path = arguments.get("sandbox_path")
    raw_url = arguments.get("url")
    asset_ref = (
        raw_ref.strip() if isinstance(raw_ref, str) and raw_ref.strip() else None
    )
    sandbox_path = (
        raw_sandbox_path.strip()
        if isinstance(raw_sandbox_path, str) and raw_sandbox_path.strip()
        else None
    )
    url = raw_url.strip() if isinstance(raw_url, str) and raw_url.strip() else None
    sources = [s for s in (asset_ref, sandbox_path, url) if s]
    if len(sources) != 1:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={
                "field": "asset_ref",
                "detail": "provide exactly one of 'asset_ref', 'sandbox_path', or 'url'",
            },
        )
    override_filename = (
        arguments.get("filename").strip()
        if isinstance(arguments.get("filename"), str)
        and arguments.get("filename").strip()
        else None
    )

    access = await check_project_access(project_id, ctx.user, write=True)
    await documents_api._validate_folder(project_id, folder_id)
    if document_id is not None:
        doc_exists = await ProjectDocument.filter(
            id=document_id, project_id=project_id, deleted_at__isnull=True
        ).exists()
        if not doc_exists:
            raise BusinessError(
                code=ResponseCode.PROJECT_DOCUMENT_NOT_FOUND,
                msg_key="project_document_not_found",
                status_code=404,
            )

    provenance: dict[str, Any] = {"source": "colsland_bot"}
    if url is not None:
        fetched = await fetch_external_url(
            url, max_bytes=assets_api.MAX_PROJECT_ASSET_SIZE
        )
        content = fetched.content
        filename = override_filename or fetched.filename
        content_type = _validate_allowed_content_type(
            content_type=fetched.content_type,
            filename=filename,
            allowed_types=assets_api.PROJECT_MEDIA_TYPES,
        )
        provenance["imported_from"] = fetched.final_url
    else:
        if ctx.workflow_run_id is not None:
            scope_type = AssetScopeType.WORKFLOW_RUN
            scope_id = UUID(str(ctx.workflow_run_id))
        elif ctx.conversation_id:
            scope_type = AssetScopeType.CONVERSATION
            scope_id = UUID(str(ctx.conversation_id))
        else:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key="validation_error",
                data={"detail": "conversation or workflow run scope is required"},
            )

        resolved_ref = asset_ref
        if sandbox_path is not None:
            if not ctx.session_id:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="sandbox_session_required",
                )
            from app.core.config import settings
            from app.llm.tools.sandbox_paths import normalize_workspace_path
            from app.services.sandbox.gateway import sandbox_gateway
            from app.services.sandbox.models import (
                SandboxArtifactLimits,
                SandboxArtifactSpec,
                SandboxJob,
                SandboxJobSource,
                SandboxLimits,
            )

            try:
                safe_path = normalize_workspace_path(sandbox_path)
            except ValueError as exc:
                raise BusinessError(
                    code=ResponseCode.VALIDATION_ERROR,
                    msg_key="validation_error",
                    data={"field": "sandbox_path", "detail": str(exc)},
                ) from exc

            export_job = SandboxJob(
                source=SandboxJobSource.TOOL,
                language="python",
                code="return {'exported': True}",
                cwd="/workspace",
                limits=SandboxLimits(timeout_seconds=10, disk_mb=1024),
                artifacts=[SandboxArtifactSpec(path=safe_path)],
                artifact_limits=SandboxArtifactLimits(
                    max_size_mb=float(settings.SANDBOX_ARTIFACT_MAX_FILE_SIZE_MB),
                    max_total_size_mb=float(
                        settings.SANDBOX_ARTIFACT_MAX_TOTAL_SIZE_MB
                    ),
                ),
                metadata={},
            )
            export_result = await sandbox_gateway.submit_and_wait(
                export_job,
                session_id=ctx.session_id,
                agent_id=str(ctx.agent.id),
                team_id=str(ctx.agent.team_id) if ctx.agent.team_id else None,
                timeout_seconds=15,
            )
            if not export_result.success:
                raise BusinessError(
                    code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
                    msg_key="file_not_found",
                    status_code=404,
                    data={"detail": export_result.error or "sandbox export failed"},
                )
            exported_ref = next(
                (
                    getattr(item, "asset_ref", None)
                    for item in getattr(export_result, "artifacts", [])
                    if getattr(item, "asset_ref", None)
                ),
                None,
            )
            if not isinstance(exported_ref, str) or not exported_ref:
                raise BusinessError(
                    code=ResponseCode.PROJECT_ASSET_NOT_FOUND,
                    msg_key="file_not_found",
                    status_code=404,
                )
            resolved_ref = exported_ref
            provenance["sandbox_path"] = safe_path

        assert resolved_ref is not None
        from app.services.asset_access import resolve_authorized_asset_ref
        from app.services.upload_storage import get_upload_storage_backend

        source_asset = await resolve_authorized_asset_ref(
            resolved_ref,
            scope_type=scope_type,
            scope_id=scope_id,
            user=ctx.user,
            expected_team_id=getattr(ctx.agent, "team_id", None),
        )
        storage = await get_upload_storage_backend(UPLOAD_ROOT)
        content = await storage.read_limited(
            source_asset.storage_key, assets_api.MAX_PROJECT_ASSET_SIZE
        )
        filename = (
            override_filename
            or source_asset.display_filename
            or source_asset.original_filename
            or "file"
        )
        content_type = _validate_allowed_content_type(
            content_type=source_asset.content_type or "application/octet-stream",
            filename=filename,
            allowed_types=assets_api.PROJECT_MEDIA_TYPES,
        )
        provenance["source_asset_id"] = str(source_asset.id)

    link = await assets_api._create_project_asset(
        project=access.project,
        folder_id=folder_id,
        user=ctx.user,
        content=content,
        content_type=content_type,
        filename=filename,
        source_document_id=document_id,
        provenance=provenance,
    )
    asset = link.asset
    signed_url, _expires_at = sign_media_url(asset.storage_key)
    await AuditLogService.log(
        user=ctx.user,
        action="upload_project_asset",
        resource_type="project_asset",
        resource_id=asset.id,
        resource_name=asset.display_filename,
        operation="create",
        status="success",
        request=None,
        metadata={
            "project_id": str(access.project.id),
            "content_type": content_type,
            "size": asset.size,
            "source": "colsland_bot",
        },
    )
    return json.dumps(
        {
            "id": str(link.id),
            "asset_id": str(asset.id),
            "project_id": str(access.project.id),
            "folder_id": str(link.folder_id) if link.folder_id else None,
            "source_document_id": (
                str(link.source_document_id) if link.source_document_id else None
            ),
            "url": signed_url,
            "original_name": asset.display_filename,
            "content_type": content_type,
            "size": asset.size,
            "block_type": _media_block_type_for_mime(content_type),
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Project lifecycle tools (create, update, delete)
# ---------------------------------------------------------------------------


def _json_default(value: Any) -> str:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _create_project_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_create_project",
            "description": (
                "Create a new Colsland project inside a team. "
                "Omit agent_ids to auto-attach all published team agents; pass [] to attach none."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "team_id": {"type": "string", "description": "Target team UUID."},
                    "name": {
                        "type": "string",
                        "description": "Project name (1-100 chars).",
                    },
                    "description": {
                        "type": "string",
                        "description": "Optional project description.",
                    },
                    "icon": {
                        "type": "string",
                        "description": "Optional project icon identifier or URL.",
                    },
                    "member_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of team member UUIDs to add as editors.",
                    },
                    "agent_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional list of published team agent UUIDs to attach. "
                            "Omit to auto-attach all available team agents; pass [] for none."
                        ),
                    },
                },
                "required": ["team_id", "name"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_create_project(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_in = ProjectCreate(
        team_id=args.get("team_id"),  # type: ignore[arg-type]
        name=args.get("name"),  # type: ignore[arg-type]
        description=args.get("description"),
        icon=args.get("icon"),
        member_ids=args.get("member_ids") or [],
        agent_ids=args["agent_ids"] if "agent_ids" in args else None,
    )
    team = await check_team_permission(project_in.team_id, ctx.user, "project:create")
    name = projects_api._clean_name(project_in.name)

    member_ids = list(dict.fromkeys(project_in.member_ids))
    if member_ids:
        team_member_ids = await TeamMember.filter(
            team_id=team.id, user_id__in=member_ids
        ).values_list("user_id", flat=True)
        missing = set(member_ids) - set(team_member_ids)
        if missing:
            raise BusinessError(
                code=ResponseCode.PROJECT_MEMBER_NOT_IN_TEAM,
                msg_key="project_member_not_in_team",
                data={"user_ids": [str(user_id) for user_id in sorted(missing)]},
            )

    if project_in.agent_ids is None:
        agents = await Agent.filter(
            team_id=team.id,
            status=AgentStatus.PUBLISHED,
            visibility__in=(AgentVisibility.TEAM, AgentVisibility.PUBLIC),
            is_colsland_bot=False,
        )
    else:
        requested_agent_ids = list(dict.fromkeys(project_in.agent_ids))
        agents = await Agent.filter(
            id__in=requested_agent_ids,
            team_id=team.id,
            status=AgentStatus.PUBLISHED,
            visibility__in=(AgentVisibility.TEAM, AgentVisibility.PUBLIC),
            is_colsland_bot=False,
        )
        if len(agents) != len(requested_agent_ids):
            raise BusinessError(
                code=ResponseCode.PROJECT_AGENT_NOT_AVAILABLE,
                msg_key="project_agent_not_available",
            )

    async with in_transaction():
        project = await Project.create(
            team_id=team.id,
            name=name,
            description=project_in.description,
            icon=project_in.icon,
            created_by_id=ctx.user.id,
        )
        await ProjectMember.create(
            project_id=project.id,
            user_id=ctx.user.id,
            role="owner",
            added_by_id=ctx.user.id,
        )
        member_rows = [
            ProjectMember(
                project_id=project.id,
                user_id=user_id,
                role="editor",
                added_by_id=ctx.user.id,
            )
            for user_id in member_ids
            if user_id != ctx.user.id
        ]
        if member_rows:
            await ProjectMember.bulk_create(member_rows)
        if agents:
            await ProjectAgent.bulk_create(
                [
                    ProjectAgent(
                        project_id=project.id,
                        agent_id=agent.id,
                        added_by_id=ctx.user.id,
                    )
                    for agent in agents
                ]
            )

    await AuditLogService.log(
        user=ctx.user,
        action="create_project",
        resource_type="project",
        resource_id=project.id,
        resource_name=project.name,
        operation="create",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(
            {}, AuditLogService.snapshot(project, "project")
        ),
        metadata={
            "team_id": str(team.id),
            "member_count": len(member_rows) + 1,
            "agent_count": len(agents),
            "source": "colsland_bot",
        },
    )
    detail = await projects_api._project_detail(project.id, ctx.user)
    return json.dumps(
        {"success": True, "project": detail},
        ensure_ascii=False,
        default=_json_default,
    )


def _update_project_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_update_project",
            "description": (
                "Update metadata or custom properties of a Colsland project. "
                "Requires project owner/manage access."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "UUID of the project.",
                    },
                    "name": {"type": "string", "description": "New project name."},
                    "description": {
                        "type": ["string", "null"],
                        "description": "New description.",
                    },
                    "icon": {
                        "type": ["string", "null"],
                        "description": "New icon identifier or URL.",
                    },
                    "custom_properties": {
                        "type": "array",
                        "description": (
                            "Full replacement list of custom properties ({id, key, type, value}); "
                            "existing properties omitted from this array will be removed."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "key": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": ["text", "date", "tags"],
                                },
                                "value": {},
                            },
                            "required": ["id", "key"],
                        },
                    },
                    "expected_updated_at": {
                        "type": "string",
                        "description": "Optional ISO timestamp for optimistic concurrency check.",
                    },
                },
                "required": ["project_id"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_project(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    payload = {key: value for key, value in args.items() if key != "project_id"}
    project_in = ProjectUpdate(**payload)

    access = await check_project_access(project_id, ctx.user, manage=True)
    project = access.project

    audit_before = AuditLogService.snapshot(project, "project")
    changed: list[str] = []
    update_fields: dict[str, Any] = {}
    if "name" in project_in.model_fields_set:
        update_fields["name"] = projects_api._clean_name(project_in.name or "")
        changed.append("name")
    if "description" in project_in.model_fields_set:
        update_fields["description"] = project_in.description
        changed.append("description")
    if "icon" in project_in.model_fields_set:
        update_fields["icon"] = project_in.icon
        changed.append("icon")
    if "custom_properties" in project_in.model_fields_set:
        update_fields["custom_properties"] = [
            prop.model_dump() for prop in (project_in.custom_properties or [])
        ]
        changed.append("custom_properties")

    if update_fields:
        next_updated_at = now_utc()
        if project.updated_at is not None and next_updated_at <= project.updated_at:
            next_updated_at = project.updated_at + timedelta(microseconds=1)
        update_fields["updated_at"] = next_updated_at
        if project_in.expected_updated_at is not None:
            updated_rows = await Project.filter(
                id=project.id, updated_at=project_in.expected_updated_at
            ).update(**update_fields)
            if updated_rows == 0:
                raise BusinessError(
                    code=ResponseCode.PROJECT_CONFLICT,
                    msg_key="project_conflict",
                    status_code=409,
                )
        else:
            await Project.filter(id=project.id).update(**update_fields)
        for field, value in update_fields.items():
            setattr(project, field, value)
        changes = AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(project, "project")
        )
        await AuditLogService.log(
            user=ctx.user,
            action="update_project",
            resource_type="project",
            resource_id=project.id,
            resource_name=update_fields.get("name", project.name),
            operation="update",
            status="success",
            request=None,
            changes=changes,
            metadata={"changed": changed, "source": "colsland_bot"},
        )

    detail = await projects_api._project_detail(project.id, ctx.user)
    return json.dumps(
        {"success": True, "changed": changed, "project": detail},
        ensure_ascii=False,
        default=_json_default,
    )


def _delete_project_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_delete_project",
            "description": (
                "Permanently delete a Colsland project and its owned data (documents, folders, "
                "assets, memberships). Requires project owner/manage access and explicit user approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "UUID of the project to delete.",
                    },
                },
                "required": ["project_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_delete_project_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    return BotPlatformApprovalPlan(
        team_id=access.project.team_id,
        preview={
            "project_id": str(access.project.id),
            "project_name": access.project.name,
            "team_id": str(access.project.team_id),
        },
    )


async def _exec_delete_project(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    project = access.project
    audit_before = AuditLogService.snapshot(project, "project")
    deleted = await delete_project_tree(project, ctx.user)
    await AuditLogService.log(
        user=ctx.user,
        action="delete_project",
        resource_type="project",
        resource_id=project.id,
        resource_name=project.name,
        operation="delete",
        status="success",
        request=None,
        changes=AuditLogService.build_changes(audit_before, {}),
        metadata={**deleted, "source": "colsland_bot"},
    )
    return json.dumps(
        {
            "success": True,
            "project_id": str(project.id),
            "project_name": project.name,
            "deleted": deleted,
        },
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Project member & agent management tools (5 total)
# ---------------------------------------------------------------------------


def _add_project_members_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_add_project_members",
            "description": "Add team members to a Colsland project with a role (owner, editor, viewer).",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "user_ids": {"type": "array", "items": {"type": "string"}},
                    "role": {"type": "string", "enum": ["owner", "editor", "viewer"]},
                },
                "required": ["project_id", "user_ids"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_add_project_members(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    project = access.project
    role = projects_api._validate_role(str(args.get("role") or "editor"))
    raw_ids = args.get("user_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "user_ids", "detail": "non-empty array required"},
        )
    user_ids = list(
        dict.fromkeys(_parse_uuid(u, field_name="user_ids") for u in raw_ids)
    )
    team_member_ids = await TeamMember.filter(
        team_id=project.team_id, user_id__in=user_ids
    ).values_list("user_id", flat=True)
    missing = set(user_ids) - set(team_member_ids)
    if missing:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_IN_TEAM,
            msg_key="project_member_not_in_team",
            data={"user_ids": [str(uid) for uid in sorted(missing)]},
        )
    existing_ids = set(
        await ProjectMember.filter(
            project_id=project.id, user_id__in=user_ids
        ).values_list("user_id", flat=True)
    )
    new_ids = [uid for uid in user_ids if uid not in existing_ids]
    if new_ids:
        await ProjectMember.bulk_create(
            [
                ProjectMember(
                    project_id=project.id,
                    user_id=uid,
                    role=role,
                    added_by_id=ctx.user.id,
                )
                for uid in new_ids
            ]
        )
        await AuditLogService.log(
            user=ctx.user,
            action="add_project_members",
            resource_type="project",
            resource_id=project.id,
            resource_name=project.name,
            operation="update",
            status="success",
            request=None,
            metadata={
                "user_ids": [str(uid) for uid in new_ids],
                "role": role,
                "source": "colsland_bot",
            },
        )
    return json.dumps(
        {
            "success": True,
            "project_id": str(project.id),
            "added_user_ids": [str(uid) for uid in new_ids],
            "role": role,
        },
        ensure_ascii=False,
    )


def _update_project_member_role_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_update_project_member_role",
            "description": "Change a project member's role (owner, editor, viewer); preserves at least one owner.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "user_id": {"type": "string"},
                    "role": {"type": "string", "enum": ["owner", "editor", "viewer"]},
                },
                "required": ["project_id", "user_id", "role"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_update_project_member_role(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    project = access.project
    role = projects_api._validate_role(str(args.get("role") or ""))
    member = await ProjectMember.filter(project_id=project.id, user_id=user_id).first()
    if member is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_FOUND,
            msg_key="project_member_not_found",
            status_code=404,
        )
    if member.role == "owner" and role != "owner":
        await projects_api._ensure_not_last_owner(project.id)
    old_role = member.role
    if old_role != role:
        await ProjectMember.filter(id=member.id).update(role=role, updated_at=now_utc())
        await AuditLogService.log(
            user=ctx.user,
            action="update_project_member",
            resource_type="project",
            resource_id=project.id,
            resource_name=project.name,
            operation="update",
            status="success",
            request=None,
            changes=AuditLogService.build_changes({"role": old_role}, {"role": role}),
            metadata={"user_id": str(user_id), "source": "colsland_bot"},
        )
    return json.dumps(
        {
            "success": True,
            "project_id": str(project.id),
            "user_id": str(user_id),
            "old_role": old_role,
            "role": role,
        },
        ensure_ascii=False,
    )


def _remove_project_member_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_remove_project_member",
            "description": "Remove a member from a Colsland project (preserves at least one owner). Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "user_id": {"type": "string"},
                },
                "required": ["project_id", "user_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_remove_project_member_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    member = await ProjectMember.filter(
        project_id=access.project.id, user_id=user_id
    ).first()
    if member is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_FOUND,
            msg_key="project_member_not_found",
            status_code=404,
        )
    if member.role == "owner":
        await projects_api._ensure_not_last_owner(access.project.id)
    return BotPlatformApprovalPlan(
        team_id=access.project.team_id,
        preview={
            "project_id": str(project_id),
            "user_id": str(user_id),
            "role": member.role,
        },
    )


async def _exec_remove_project_member(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    user_id = _parse_uuid(args.get("user_id"), field_name="user_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    member = await ProjectMember.filter(
        project_id=access.project.id, user_id=user_id
    ).first()
    if member is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_FOUND,
            msg_key="project_member_not_found",
            status_code=404,
        )
    if member.role == "owner":
        await projects_api._ensure_not_last_owner(access.project.id)
    await member.delete()
    await AuditLogService.log(
        user=ctx.user,
        action="remove_project_member",
        resource_type="project",
        resource_id=access.project.id,
        resource_name=access.project.name,
        operation="update",
        status="success",
        request=None,
        metadata={"user_id": str(user_id), "source": "colsland_bot"},
    )
    return json.dumps(
        {"success": True, "project_id": str(project_id), "user_id": str(user_id)},
        ensure_ascii=False,
    )


def _add_project_agents_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_add_project_agents",
            "description": "Attach published team agents to a Colsland project.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "agent_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["project_id", "agent_ids"],
                "additionalProperties": False,
            },
        },
    }


async def _exec_add_project_agents(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    project = access.project
    raw_ids = args.get("agent_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise BusinessError(
            code=ResponseCode.VALIDATION_ERROR,
            msg_key="validation_error",
            data={"field": "agent_ids", "detail": "non-empty array required"},
        )
    agent_ids = list(
        dict.fromkeys(_parse_uuid(a, field_name="agent_ids") for a in raw_ids)
    )
    agents = await Agent.filter(
        id__in=agent_ids,
        team_id=project.team_id,
        status=AgentStatus.PUBLISHED,
        visibility__in=(AgentVisibility.TEAM, AgentVisibility.PUBLIC),
        is_colsland_bot=False,
    )
    if len(agents) != len(agent_ids):
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_AVAILABLE,
            msg_key="project_agent_not_available",
        )
    existing_ids = set(
        await ProjectAgent.filter(
            project_id=project.id, agent_id__in=agent_ids
        ).values_list("agent_id", flat=True)
    )
    new_ids = [aid for aid in agent_ids if aid not in existing_ids]
    if new_ids:
        await ProjectAgent.bulk_create(
            [
                ProjectAgent(
                    project_id=project.id,
                    agent_id=aid,
                    added_by_id=ctx.user.id,
                )
                for aid in new_ids
            ]
        )
        await AuditLogService.log(
            user=ctx.user,
            action="add_project_agents",
            resource_type="project",
            resource_id=project.id,
            resource_name=project.name,
            operation="update",
            status="success",
            request=None,
            metadata={
                "agent_ids": [str(aid) for aid in new_ids],
                "source": "colsland_bot",
            },
        )
    return json.dumps(
        {
            "success": True,
            "project_id": str(project.id),
            "added_agent_ids": [str(aid) for aid in new_ids],
        },
        ensure_ascii=False,
    )


def _remove_project_agent_schema(_user: Any) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "colsland_remove_project_agent",
            "description": "Detach an agent from a Colsland project. Requires explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "agent_id": {"type": "string"},
                },
                "required": ["project_id", "agent_id"],
                "additionalProperties": False,
            },
        },
    }


async def _prepare_remove_project_agent_approval(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> BotPlatformApprovalPlan:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    link = await ProjectAgent.filter(
        project_id=access.project.id, agent_id=agent_id
    ).first()
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_FOUND,
            msg_key="project_agent_not_found",
            status_code=404,
        )
    return BotPlatformApprovalPlan(
        team_id=access.project.team_id,
        preview={"project_id": str(project_id), "agent_id": str(agent_id)},
    )


async def _exec_remove_project_agent(
    args: dict[str, Any], ctx: BotPlatformToolContext
) -> str:
    project_id = _parse_uuid(args.get("project_id"), field_name="project_id")
    agent_id = _parse_uuid(args.get("agent_id"), field_name="agent_id")
    access = await check_project_access(project_id, ctx.user, manage=True)
    link = await ProjectAgent.filter(
        project_id=access.project.id, agent_id=agent_id
    ).first()
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_FOUND,
            msg_key="project_agent_not_found",
            status_code=404,
        )
    await link.delete()
    await AuditLogService.log(
        user=ctx.user,
        action="remove_project_agent",
        resource_type="project",
        resource_id=access.project.id,
        resource_name=access.project.name,
        operation="update",
        status="success",
        request=None,
        metadata={"agent_id": str(agent_id), "source": "colsland_bot"},
    )
    return json.dumps(
        {"success": True, "project_id": str(project_id), "agent_id": str(agent_id)},
        ensure_ascii=False,
    )


# ---------------------------------------------------------------------------
# Register all Colsland tools (29 total)
# ---------------------------------------------------------------------------

for _spec in (
    BotPlatformToolSpec(
        name="colsland_list_todos",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_list_todos",
        build_schema=_list_todos_schema,
        execute=_exec_list_todos,
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_create_todo",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_create_todo",
        build_schema=_create_todo_schema,
        execute=_exec_create_todo,
    ),
    BotPlatformToolSpec(
        name="colsland_update_todo",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_update_todo",
        build_schema=_update_todo_schema,
        execute=_exec_update_todo,
    ),
    BotPlatformToolSpec(
        name="colsland_batch_update_todos",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_batch_update_todos",
        build_schema=_batch_update_todos_schema,
        execute=_exec_batch_update_todos,
    ),
    BotPlatformToolSpec(
        name="colsland_delete_todo",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_delete_todo",
        build_schema=_delete_todo_schema,
        execute=_exec_delete_todo,
        requires_approval=True,
        prepare_approval=_prepare_delete_todo_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_list_projects",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_list_projects",
        build_schema=_list_projects_schema,
        execute=_exec_list_projects,
        required_permission="project:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_list_project_tree",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_list_project_tree",
        build_schema=_list_project_tree_schema,
        execute=_exec_list_project_tree,
        required_permission="project:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_read_document",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_read_document",
        build_schema=_read_document_schema,
        execute=_exec_read_document,
        required_permission="project:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_search_documents",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_search_documents",
        build_schema=_search_documents_schema,
        execute=_exec_search_documents,
        required_permission="project:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_create_document",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_create_document",
        build_schema=_create_document_schema,
        execute=_exec_create_document,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_edit_document",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_edit_document",
        build_schema=_edit_document_schema,
        execute=_exec_edit_document,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_move_document",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_move_document",
        build_schema=_move_document_schema,
        execute=_exec_move_document,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_delete_document",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_delete_document",
        build_schema=_delete_document_schema,
        execute=_exec_delete_document,
        required_permission="project:update",
        requires_approval=True,
        prepare_approval=_prepare_delete_document_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_list_document_history",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_list_document_history",
        build_schema=_list_document_history_schema,
        execute=_exec_list_document_history,
        required_permission="project:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_create_document_version",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_create_document_version",
        build_schema=_create_document_version_schema,
        execute=_exec_create_document_version,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_create_folder",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_create_folder",
        build_schema=_create_folder_schema,
        execute=_exec_create_folder,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_update_folder",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_update_folder",
        build_schema=_update_folder_schema,
        execute=_exec_update_folder,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_delete_folder",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_delete_folder",
        build_schema=_delete_folder_schema,
        execute=_exec_delete_folder,
        required_permission="project:update",
        requires_approval=True,
        prepare_approval=_prepare_delete_folder_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_list_trash",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_list_trash",
        build_schema=_list_trash_schema,
        execute=_exec_list_trash,
        required_permission="project:read",
        clearable_after_idle=True,
    ),
    BotPlatformToolSpec(
        name="colsland_restore_from_trash",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_restore_from_trash",
        build_schema=_restore_from_trash_schema,
        execute=_exec_restore_from_trash,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_add_project_asset",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_add_project_asset",
        build_schema=_add_project_asset_schema,
        execute=_exec_add_project_asset,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_create_project",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_create_project",
        build_schema=_create_project_schema,
        execute=_exec_create_project,
        required_permission="project:create",
    ),
    BotPlatformToolSpec(
        name="colsland_update_project",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_update_project",
        build_schema=_update_project_schema,
        execute=_exec_update_project,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_delete_project",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_delete_project",
        build_schema=_delete_project_schema,
        execute=_exec_delete_project,
        required_permission="project:delete",
        requires_approval=True,
        prepare_approval=_prepare_delete_project_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_add_project_members",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_add_project_members",
        build_schema=_add_project_members_schema,
        execute=_exec_add_project_members,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_update_project_member_role",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_update_project_member_role",
        build_schema=_update_project_member_role_schema,
        execute=_exec_update_project_member_role,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_remove_project_member",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_remove_project_member",
        build_schema=_remove_project_member_schema,
        execute=_exec_remove_project_member,
        required_permission="project:update",
        requires_approval=True,
        prepare_approval=_prepare_remove_project_member_approval,
    ),
    BotPlatformToolSpec(
        name="colsland_add_project_agents",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_add_project_agents",
        build_schema=_add_project_agents_schema,
        execute=_exec_add_project_agents,
        required_permission="project:update",
    ),
    BotPlatformToolSpec(
        name="colsland_remove_project_agent",
        group=GROUP_COLSLAND,
        display_name_key="tool_colsland_remove_project_agent",
        build_schema=_remove_project_agent_schema,
        execute=_exec_remove_project_agent,
        required_permission="project:update",
        requires_approval=True,
        prepare_approval=_prepare_remove_project_agent_approval,
    ),
):
    register_bot_platform_tool(_spec)
