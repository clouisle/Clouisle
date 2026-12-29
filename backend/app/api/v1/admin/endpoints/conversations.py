"""
Conversation management API endpoints for admin dashboard.
Provides administrative access to all conversations across the system.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any, TypeVar, TypedDict, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from tortoise.expressions import Q, F
from tortoise.functions import Count

from app.api import deps
from app.core.i18n import t
from app.core.timezone import now, to_local, to_utc
from app.models.user import User, TeamMember
from app.models.agent import Agent, Conversation, Message
from app.api.team_access import check_team_access
from app.schemas.agent import (
    ConversationListOut,
    ConversationOut,
    ConversationWithMessages,
)
from app.schemas.response import (
    Response,
    ResponseCode,
    BusinessError,
    PageData,
    success,
)
from app.api.v1.endpoints.chat import build_message_round_payloads
from app.services.message_branching import get_visible_conversation_messages


router = APIRouter()


# ============ Helper Functions ============


FlatValue = TypeVar("FlatValue")


class ConversationTrendRow(TypedDict):
    id: UUID
    created_at: datetime


class MessageTrendRow(TypedDict):
    created_at: datetime
    token_usage: dict[str, int] | None


def _normalize_flat_values(
    values: Iterable[FlatValue | tuple[FlatValue]],
) -> list[FlatValue]:
    return [value[0] if isinstance(value, tuple) else value for value in values]


async def get_user_team_agent_ids(
    user: User, team_id: UUID | None = None
) -> list[UUID]:
    """Get agent IDs that the user has access to."""
    if team_id:
        # Verify access to specific team
        await check_team_access(team_id, user)
        agent_id_rows = cast(
            list[UUID | tuple[UUID]],
            await Agent.filter(team_id=team_id).values_list("id", flat=True),
        )
        agent_ids = _normalize_flat_values(agent_id_rows)
    elif user.is_superuser:
        # Superuser can access all agents
        agent_id_rows = cast(
            list[UUID | tuple[UUID]],
            await Agent.all().values_list("id", flat=True),
        )
        agent_ids = _normalize_flat_values(agent_id_rows)
    else:
        # Get teams user belongs to
        membership_rows = cast(
            list[UUID | tuple[UUID]],
            await TeamMember.filter(user=user).values_list("team_id", flat=True),
        )
        memberships = _normalize_flat_values(membership_rows)
        agent_id_rows = cast(
            list[UUID | tuple[UUID]],
            await Agent.filter(team_id__in=memberships).values_list("id", flat=True),
        )
        agent_ids = _normalize_flat_values(agent_id_rows)

    return list(agent_ids)


# ============ Admin Conversation Management ============


@router.get("", response_model=Response[PageData[ConversationListOut]])
async def list_all_conversations(
    team_id: list[UUID] | None = Query(None, description="Filter by team"),
    agent_id: list[UUID] | None = Query(None, description="Filter by agent"),
    user_id: list[UUID] | None = Query(None, description="Filter by user"),
    api_key_id: UUID | None = None,
    search: str | None = Query(None, description="Search in title"),
    untitled_only: bool = Query(False, description="Show only untitled conversations"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker("admin:conversation:read")),
) -> Any:
    """
    List conversations.

    - Super Admin: Can see all conversations
    - Admin (has admin:dashboard:access): Can see all conversations in their teams
    - Member/Viewer: Can only see their own conversations
    """
    # Check if user has admin dashboard access permission (Admin level)
    has_dashboard_access = current_user.is_superuser
    if not has_dashboard_access:
        for role in current_user.roles:
            for perm in role.permissions:
                if perm.code == "admin:dashboard:access" or perm.code == "*":
                    has_dashboard_access = True
                    break
            if has_dashboard_access:
                break

    # Get agent IDs user has access to (team isolation for non-superusers)
    if team_id:
        for current_team_id in team_id:
            await check_team_access(current_team_id, current_user)
        agent_id_rows = cast(
            list[UUID | tuple[UUID]],
            await Agent.filter(team_id__in=team_id).values_list("id", flat=True),
        )
        accessible_agent_ids = _normalize_flat_values(agent_id_rows)
    else:
        accessible_agent_ids = await get_user_team_agent_ids(current_user)

    if not accessible_agent_ids:
        # User has no access to any agents
        return success(
            data={
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
            }
        )

    # Start with accessible agents filter (exclude hidden L2 Bot workers)
    query = Conversation.filter(
        agent_id__in=accessible_agent_ids,
        is_internal_worker=False,
    )

    # Member/Viewer can only see their own conversations
    if not has_dashboard_access:
        query = query.filter(user_id=current_user.id)

    # Apply additional filters
    if agent_id:
        selected_agent_ids = set(agent_id)
        accessible_agent_id_set = set(accessible_agent_ids)
        if not selected_agent_ids & accessible_agent_id_set:
            return success(
                data={
                    "items": [],
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                }
            )
        query = query.filter(
            agent_id__in=list(selected_agent_ids & accessible_agent_id_set)
        )

    # user_id filter only applies for admins (members already filtered to own)
    if user_id and has_dashboard_access:
        query = query.filter(user_id__in=user_id)

    if api_key_id is not None:
        query = query.filter(api_key_id=api_key_id)

    if untitled_only:
        # Filter conversations with null or empty title
        query = query.filter(Q(title__isnull=True) | Q(title=""))
    if search:
        query = query.filter(Q(title__icontains=search) | Q(id__icontains=search))

    # Get total count
    total = await query.count()

    # Paginate
    skip = (page - 1) * page_size
    conversations = (
        await query.select_related("agent", "user")
        .order_by("-updated_at")
        .offset(skip)
        .limit(page_size)
    )

    from app.services.document_agent_source import resolve_document_sources

    sources = await resolve_document_sources(
        [conv.id for conv in conversations], current_user
    )

    # Build response with additional info
    conv_list = []
    for conv in conversations:
        source = sources.get(conv.id)
        conv_data = {
            "id": str(conv.id),
            "agent_id": str(conv.agent_id),
            "agent_name": conv.agent.name if conv.agent else None,
            "agent_icon": conv.agent.icon if conv.agent else None,
            "title": conv.title,
            "message_count": conv.message_count,
            "created_at": conv.created_at,
            "updated_at": conv.updated_at,
            "document_source": source.model_dump() if source else None,
            # Extra fields for admin view
            "user_id": str(conv.user_id) if conv.user_id else None,
            "user_name": conv.user.username if conv.user else None,
        }
        conv_list.append(conv_data)

    return success(
        data={
            "items": conv_list,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get("/stats", response_model=Response[dict])
async def get_conversation_stats(
    team_id: UUID | None = Query(None, description="Filter by team"),
    current_user: User = Depends(deps.PermissionChecker("admin:conversation:read")),
) -> Any:
    """
    Get conversation statistics.

    - Super Admin/Admin: Stats for all conversations in accessible teams
    - Member/Viewer: Stats for their own conversations only
    """
    # Check if user has admin dashboard access permission (Admin level)
    has_dashboard_access = current_user.is_superuser
    if not has_dashboard_access:
        for role in current_user.roles:
            for perm in role.permissions:
                if perm.code == "admin:dashboard:access" or perm.code == "*":
                    has_dashboard_access = True
                    break
            if has_dashboard_access:
                break

    # Get agent IDs user has access to
    agent_ids = await get_user_team_agent_ids(current_user, team_id)

    if not agent_ids:
        # User has no access to any agents
        return success(
            data={
                "total_conversations": 0,
                "total_messages": 0,
                "conversations_by_agent": [],
            }
        )

    # Get conversations for accessible agents (exclude hidden L2 Bot workers)
    query = Conversation.filter(agent_id__in=agent_ids, is_internal_worker=False)

    # Member/Viewer can only see their own conversations
    if not has_dashboard_access:
        query = query.filter(user_id=current_user.id)

    total_conversations = await query.count()

    # Get total messages
    conv_ids = await query.values_list("id", flat=True)
    message_query = Message.filter(conversation_id__in=conv_ids)
    total_messages = await message_query.count()

    # Get conversations by agent (top 10) - also apply user filter for non-admins
    if has_dashboard_access:
        agent_stats_query = Conversation.filter(
            agent_id__in=agent_ids, is_internal_worker=False
        )
    else:
        agent_stats_query = Conversation.filter(
            agent_id__in=agent_ids,
            user_id=current_user.id,
            is_internal_worker=False,
        )

    agent_stats = (
        await agent_stats_query.annotate(count=Count("id"))
        .group_by("agent_id")
        .order_by("-count")
        .limit(10)
        .values("agent_id", "count")
    )

    # Get agent names for stats
    agent_ids_list = [s["agent_id"] for s in agent_stats]
    agents = await Agent.filter(id__in=agent_ids_list).values("id", "name", "icon")
    agent_map = {str(a["id"]): a for a in agents}

    conversations_by_agent = [
        {
            "agent_id": str(s["agent_id"]),
            "agent_name": agent_map.get(str(s["agent_id"]), {}).get(
                "name", t("unknown")
            ),
            "agent_icon": agent_map.get(str(s["agent_id"]), {}).get("icon"),
            "count": s["count"],
        }
        for s in agent_stats
    ]

    return success(
        data={
            "total_conversations": total_conversations,
            "total_messages": total_messages,
            "conversations_by_agent": conversations_by_agent,
        }
    )


@router.get("/stats/trends", response_model=Response[dict])
async def get_conversation_trends(
    team_id: UUID | None = Query(None, description="Filter by team"),
    period: str = Query("7d", description="Time period: 7d, 30d"),
    current_user: User = Depends(deps.PermissionChecker("admin:conversation:read")),
) -> Any:
    """
    Get conversation and message trends.

    - Super Admin/Admin: Trends for all conversations in accessible teams
    - Member/Viewer: Trends for their own conversations only
    """
    # Check if user has admin dashboard access permission (Admin level)
    has_dashboard_access = current_user.is_superuser
    if not has_dashboard_access:
        for role in current_user.roles:
            for perm in role.permissions:
                if perm.code == "admin:dashboard:access" or perm.code == "*":
                    has_dashboard_access = True
                    break
            if has_dashboard_access:
                break

    now_local = now()

    # Determine time range
    if period == "30d":
        start_time = now_local - timedelta(days=30)
        num_points = 30
    else:  # Default to 7d
        start_time = now_local - timedelta(days=7)
        num_points = 7

    start_time_utc = to_utc(start_time)

    # Get agent IDs user has access to
    agent_ids = await get_user_team_agent_ids(current_user, team_id)

    if not agent_ids:
        # User has no access to any agents, return empty data
        data_points = []
        for i in range(num_points):
            point_date = (now_local - timedelta(days=num_points - i - 1)).date()
            label = point_date.strftime("%m/%d")
            data_points.append(
                {
                    "date": label,
                    "conversations": 0,
                    "messages": 0,
                    "tokens": 0,
                }
            )
        return success(
            data={
                "period": period,
                "data": data_points,
            }
        )

    # Get all conversations in the period for accessible agents
    # (exclude hidden L2 Bot workers)
    conv_query = Conversation.filter(
        created_at__gte=start_time_utc,
        agent_id__in=agent_ids,
        is_internal_worker=False,
    )
    # Member/Viewer can only see their own conversations
    if not has_dashboard_access:
        conv_query = conv_query.filter(user_id=current_user.id)

    conversations = cast(
        list[ConversationTrendRow],
        await conv_query.values("id", "created_at"),
    )
    conversation_ids = [row["id"] for row in conversations]

    message_rows: list[MessageTrendRow] = []
    if conversation_ids:
        message_rows = cast(
            list[MessageTrendRow],
            await Message.filter(
                conversation_id__in=conversation_ids,
                created_at__gte=start_time_utc,
            ).values("created_at", "token_usage"),
        )

    conv_counts_by_date: dict[date, int] = {}
    for row in conversations:
        date_key = to_local(row["created_at"]).date()
        conv_counts_by_date[date_key] = conv_counts_by_date.get(date_key, 0) + 1

    msg_counts_by_date: dict[date, int] = {}
    token_counts_by_date: dict[date, int] = {}
    for message_row in message_rows:
        date_key = to_local(message_row["created_at"]).date()
        msg_counts_by_date[date_key] = msg_counts_by_date.get(date_key, 0) + 1

        token_usage = message_row["token_usage"] or {}
        token_counts_by_date[date_key] = token_counts_by_date.get(date_key, 0) + (
            (token_usage.get("prompt", 0) or 0)
            + (token_usage.get("completion", 0) or 0)
        )
    # Build time series data grouped by day
    data_points = []
    for i in range(num_points):
        point_date = (now_local - timedelta(days=num_points - i - 1)).date()
        label = point_date.strftime("%m/%d")

        data_points.append(
            {
                "date": label,
                "conversations": conv_counts_by_date.get(point_date, 0),
                "messages": msg_counts_by_date.get(point_date, 0),
                "tokens": token_counts_by_date.get(point_date, 0),
            }
        )

    return success(
        data={
            "period": period,
            "data": data_points,
        }
    )


@router.get("/{conversation_id}", response_model=Response[ConversationWithMessages])
async def get_conversation_detail(
    conversation_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("admin:conversation:read")),
) -> Any:
    """
    Get conversation detail with messages.

    - Super Admin/Admin: Can access any conversation in accessible teams
    - Member/Viewer: Can only access their own conversations
    """
    conversation = (
        await Conversation.filter(id=conversation_id)
        .prefetch_related("agent", "user")
        .first()
    )

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    # Check access permissions
    has_dashboard_access = current_user.is_superuser
    if not has_dashboard_access:
        # Check if user has admin:dashboard:access permission (Admin level)
        for role in current_user.roles:
            for perm in role.permissions:
                if perm.code == "admin:dashboard:access" or perm.code == "*":
                    has_dashboard_access = True
                    break
            if has_dashboard_access:
                break

        if has_dashboard_access:
            # Admin can access any conversation in their teams
            if conversation.agent_id:
                accessible_agent_ids = await get_user_team_agent_ids(current_user)
                if conversation.agent_id not in accessible_agent_ids:
                    raise BusinessError(
                        code=ResponseCode.PERMISSION_DENIED,
                        msg_key="not_team_member",
                        status_code=403,
                    )
        else:
            # Member/Viewer can only access their own conversations
            if conversation.user_id != current_user.id:
                raise BusinessError(
                    code=ResponseCode.PERMISSION_DENIED,
                    msg_key="conversation_not_found",
                    status_code=404,
                )

    # Get visible branch messages
    messages = await get_visible_conversation_messages(conversation.id)

    # Batch calculate version counts
    root_ids = set()
    for m in messages:
        root_id = m.parent_id if m.parent_id else m.id
        root_ids.add(root_id)

    version_counts: dict[str, int] = {}
    if root_ids:
        child_counts = (
            await Message.filter(parent_id__in=list(root_ids))
            .filter(Q(round_id__isnull=True) | Q(is_round_canonical=True))
            .annotate(count=Count("id"))
            .group_by("parent_id")
            .values("parent_id", "count")
        )
        for item in child_counts:
            version_counts[str(item["parent_id"])] = item["count"] + 1
        for root_id in root_ids:
            if str(root_id) not in version_counts:
                version_counts[str(root_id)] = 1

    # Build message outputs
    messages_out = await build_message_round_payloads(
        messages, include_error_detail=has_dashboard_access
    )
    canonical_messages = [m for m in messages if not m.round_id or m.is_round_canonical]
    for msg_data, m in zip(messages_out, canonical_messages, strict=False):
        root_id = m.parent_id if m.parent_id else m.id
        msg_data["version_count"] = version_counts.get(str(root_id), 1)

    # Build response
    conv_data = ConversationOut.model_validate(conversation).model_dump()
    conv_data["agent_name"] = conversation.agent.name if conversation.agent else None
    conv_data["agent_icon"] = conversation.agent.icon if conversation.agent else None
    conv_data["messages"] = messages_out
    # Extra admin fields
    conv_data["user_id"] = str(conversation.user_id)
    conv_data["user_name"] = conversation.user.username if conversation.user else None

    return success(data=conv_data)


@router.delete("/{conversation_id}", response_model=Response[dict])
async def delete_conversation_admin(
    conversation_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("admin:conversation:delete")),
) -> Any:
    """
    Delete a conversation.

    - Super Admin/Admin: Can delete any conversation in accessible teams
    - Member/Viewer: Can only delete their own conversations
    """
    conversation = await Conversation.filter(
        id=conversation_id, is_internal_worker=False
    ).first()

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    # Check access permissions
    if not current_user.is_superuser:
        # Check if user has admin:dashboard:access permission (Admin level)
        has_dashboard_access = False
        for role in current_user.roles:
            for perm in role.permissions:
                if perm.code == "admin:dashboard:access" or perm.code == "*":
                    has_dashboard_access = True
                    break
            if has_dashboard_access:
                break

        if has_dashboard_access:
            # Admin can delete any conversation in their teams
            if conversation.agent_id:
                accessible_agent_ids = await get_user_team_agent_ids(current_user)
                if conversation.agent_id not in accessible_agent_ids:
                    raise BusinessError(
                        code=ResponseCode.PERMISSION_DENIED,
                        msg_key="not_team_member",
                        status_code=403,
                    )
        else:
            # Member/Viewer can only delete their own conversations
            if conversation.user_id != current_user.id:
                raise BusinessError(
                    code=ResponseCode.PERMISSION_DENIED,
                    msg_key="conversation_not_found",
                    status_code=404,
                )

    # Update agent stats
    await Agent.filter(id=conversation.agent_id).update(
        conversation_count=F("conversation_count") - 1,
        message_count=F("message_count") - conversation.message_count,
    )

    # Delete conversation (cascades to messages)
    await conversation.delete()

    return success(data={"id": str(conversation_id)}, msg_key="conversation_deleted")


@router.delete("", response_model=Response[dict])
async def batch_delete_conversations(
    ids: list[UUID] = Query(..., description="Conversation IDs to delete"),
    current_user: User = Depends(deps.PermissionChecker("admin:conversation:delete")),
) -> Any:
    """
    Batch delete conversations.

    - Super Admin/Admin: Can delete any conversation in accessible teams
    - Member/Viewer: Can only delete their own conversations
    """
    # Get conversations to delete (exclude hidden L2 Bot workers)
    conversations = await Conversation.filter(id__in=ids, is_internal_worker=False)

    if not conversations:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    # Check access permissions
    if not current_user.is_superuser:
        # Check if user has admin:dashboard:access permission (Admin level)
        has_dashboard_access = False
        for role in current_user.roles:
            for perm in role.permissions:
                if perm.code == "admin:dashboard:access" or perm.code == "*":
                    has_dashboard_access = True
                    break
            if has_dashboard_access:
                break

        if has_dashboard_access:
            # Admin can delete any conversation in their teams
            accessible_agent_ids = await get_user_team_agent_ids(current_user)
            for conv in conversations:
                if conv.agent_id and conv.agent_id not in accessible_agent_ids:
                    raise BusinessError(
                        code=ResponseCode.PERMISSION_DENIED,
                        msg_key="not_team_member",
                        status_code=403,
                    )
        else:
            # Member/Viewer can only delete their own conversations
            for conv in conversations:
                if conv.user_id != current_user.id:
                    raise BusinessError(
                        code=ResponseCode.PERMISSION_DENIED,
                        msg_key="conversation_not_found",
                        status_code=404,
                    )

    # Update agent stats - group by agent_id to reduce queries
    from collections import defaultdict

    agent_updates: dict[UUID, dict[str, int]] = defaultdict(
        lambda: {"conv_count": 0, "msg_count": 0}
    )

    for conv in conversations:
        if conv.agent_id:
            agent_updates[conv.agent_id]["conv_count"] += 1
            agent_updates[conv.agent_id]["msg_count"] += conv.message_count

    # Batch update agents
    for agent_id, updates in agent_updates.items():
        await Agent.filter(id=agent_id).update(
            conversation_count=F("conversation_count") - updates["conv_count"],
            message_count=F("message_count") - updates["msg_count"],
        )

    # Delete conversations (exclude hidden L2 Bot workers)
    deleted_count = await Conversation.filter(
        id__in=ids, is_internal_worker=False
    ).delete()

    return success(
        data={
            "deleted_count": deleted_count,
            "ids": [str(id) for id in ids],
        },
        msg_key="conversations_deleted",
    )
