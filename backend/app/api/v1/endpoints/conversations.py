"""
Conversation management API endpoints for admin dashboard.
Provides administrative access to all conversations across the system.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, TypedDict
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from tortoise.expressions import Q
from tortoise.functions import Count

from app.api import deps
from app.api.conversation_access import (
    has_conversation_team_admin_access,
    has_global_conversation_access as _has_global_dashboard_access,
)
from app.api.team_access import check_team_access

__all__ = [
    "_has_global_dashboard_access",
    "has_conversation_team_admin_access",
    "router",
]
from app.core.i18n import t
from app.core.timezone import now, to_utc
from app.models.user import User, TeamMember
from app.models.agent import Agent, Conversation, Message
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
from app.services.audit_log import AuditLogService


router = APIRouter()


# ============ Helper Functions ============


class UserUsage(TypedDict):
    name: str
    conversations: int
    tokens: int


def _token_count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


async def get_user_team_agent_ids(
    user: User, team_id: UUID | None = None
) -> list[UUID]:
    """Get agent IDs that the user has access to."""
    if team_id:
        # Verify access to specific team
        await check_team_access(team_id, user)
        agent_id_rows = await Agent.filter(team_id=team_id).values_list("id", flat=True)
        agent_ids = [row[0] if isinstance(row, tuple) else row for row in agent_id_rows]
    elif user.is_superuser:
        # Superuser can access all agents
        agent_id_rows = await Agent.all().values_list("id", flat=True)
        agent_ids = [row[0] if isinstance(row, tuple) else row for row in agent_id_rows]
    else:
        # Get teams user belongs to
        membership_rows = await TeamMember.filter(user=user).values_list(
            "team_id", flat=True
        )
        memberships = [
            row[0] if isinstance(row, tuple) else row for row in membership_rows
        ]
        agent_ids = await Agent.filter(team_id__in=memberships).values_list(
            "id", flat=True
        )

    return list(agent_ids)


# ============ Admin Conversation Management ============


@router.get("", response_model=Response[PageData[ConversationListOut]])
async def list_all_conversations(
    team_id: UUID | None = Query(None, description="Filter by team"),
    agent_id: UUID | None = Query(None, description="Filter by agent"),
    user_id: UUID | None = Query(None, description="Filter by user"),
    api_key_id: UUID | None = None,
    search: str | None = Query(None, description="Search in title"),
    untitled_only: bool = Query(False, description="Show only untitled conversations"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker("conversation:read")),
) -> Any:
    """
    List conversations.

    - Super Admin: Can see all conversations
    - Admin (has admin:dashboard:access): Can see all conversations in their teams
    - Member/Viewer: Can only see their own conversations
    """
    has_dashboard_access = await has_conversation_team_admin_access(
        current_user, team_id
    )

    # Get agent IDs user has access to (team isolation for non-superusers)
    accessible_agent_ids = await get_user_team_agent_ids(current_user, team_id)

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

    # Start with accessible agents filter (exclude hidden L2 Bot worker sessions)
    query = Conversation.filter(
        agent_id__in=accessible_agent_ids,
        is_internal_worker=False,
    )

    # Member/Viewer can only see their own conversations
    if not has_dashboard_access:
        query = query.filter(user_id=current_user.id)

    # Apply additional filters
    if agent_id:
        # Verify agent is in accessible list
        if agent_id not in accessible_agent_ids:
            return success(
                data={
                    "items": [],
                    "total": 0,
                    "page": page,
                    "page_size": page_size,
                }
            )
        query = query.filter(agent_id=agent_id)

    # user_id filter only applies for admins (members already filtered to own)
    if user_id and has_dashboard_access:
        query = query.filter(user_id=user_id)

    if api_key_id is not None:
        query = query.filter(api_key_id=api_key_id)

    if untitled_only:
        # Filter conversations with null or empty title
        query = query.filter(Q(title__isnull=True) | Q(title=""))
    elif search:
        query = query.filter(title__icontains=search)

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
    current_user: User = Depends(deps.PermissionChecker("conversation:read")),
    *,
    own_only: bool = Query(False, description="Filter to current user only"),
) -> Any:
    """
    Get conversation statistics.

    - Super Admin/Admin: Stats for all conversations in accessible teams
    - Member/Viewer: Stats for their own conversations only
    """
    has_dashboard_access = (
        await has_conversation_team_admin_access(current_user, team_id)
        and own_only is not True
    )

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
            agent_id__in=agent_ids,
            is_internal_worker=False,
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
    current_user: User = Depends(deps.PermissionChecker("conversation:read")),
    *,
    own_only: bool = Query(False, description="Filter to current user only"),
) -> Any:
    """
    Get conversation and message trends.

    - Super Admin/Admin: Trends for all conversations in accessible teams
    - Member/Viewer: Trends for their own conversations only
    """
    has_dashboard_access = (
        await has_conversation_team_admin_access(current_user, team_id)
        and own_only is not True
    )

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
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_creation_tokens": 0,
                    "cache_hit_rate": None,
                }
            )
        return success(
            data={
                "period": period,
                "data": data_points,
            }
        )

    # Get all conversations in the period for accessible agents (exclude hidden L2 Bot workers)
    conv_query = Conversation.filter(
        created_at__gte=start_time_utc,
        agent_id__in=agent_ids,
        is_internal_worker=False,
    )
    # Member/Viewer can only see their own conversations
    if not has_dashboard_access:
        conv_query = conv_query.filter(user_id=current_user.id)

    user_map: dict[UUID, str] = {}
    if has_dashboard_access and team_id:
        team_user_rows = await TeamMember.filter(team_id=team_id).prefetch_related(
            "user"
        )
        user_map = {member.user.id: member.user.username for member in team_user_rows}

    # Use database-level aggregation for conversation counts by day
    # Build time series data grouped by day
    data_points = []
    for i in range(num_points):
        point_date = (now_local - timedelta(days=num_points - i - 1)).date()
        point_start = datetime.combine(point_date, datetime.min.time()).replace(
            tzinfo=now_local.tzinfo
        )
        point_end = point_start + timedelta(days=1)

        point_start_utc = to_utc(point_start)
        point_end_utc = to_utc(point_end)

        # Count conversations created in this day using database query
        day_conv_query = conv_query.filter(
            created_at__gte=point_start_utc, created_at__lt=point_end_utc
        )
        conv_count = await day_conv_query.count()

        # Count messages for conversations in accessible scope (not just today's conversations)
        all_conv_ids = await conv_query.values_list("id", flat=True)
        user_usage: dict[str, UserUsage] = {
            str(user_id): {"name": username, "conversations": 0, "tokens": 0}
            for user_id, username in user_map.items()
        }
        if has_dashboard_access:
            day_conversations = await day_conv_query.all()
            for conversation in day_conversations:
                if conversation.user_id in user_map:
                    user_usage[str(conversation.user_id)]["conversations"] += 1
        if all_conv_ids:
            msg_count = await Message.filter(
                conversation_id__in=list(all_conv_ids),
                created_at__gte=point_start_utc,
                created_at__lt=point_end_utc,
            ).count()

            # Get token usage for this day
            token_messages = await Message.filter(
                conversation_id__in=list(all_conv_ids),
                created_at__gte=point_start_utc,
                created_at__lt=point_end_utc,
                token_usage__isnull=False,
            ).values("token_usage")

            tokens = 0
            prompt_tokens = 0
            completion_tokens = 0
            cache_read_tokens = 0
            cache_creation_tokens = 0
            for m in token_messages:
                usage = m["token_usage"]
                if usage:
                    p = _token_count(usage.get("prompt"))
                    c = _token_count(usage.get("completion"))
                    ti = _token_count(usage.get("total_input")) or p
                    cr = _token_count(usage.get("cache_read"))
                    cc = _token_count(usage.get("cache_creation"))
                    tokens += ti + c
                    prompt_tokens += ti
                    completion_tokens += c
                    cache_read_tokens += cr
                    cache_creation_tokens += cc

            if has_dashboard_access:
                token_rows = await Message.filter(
                    conversation_id__in=list(all_conv_ids),
                    created_at__gte=point_start_utc,
                    created_at__lt=point_end_utc,
                    token_usage__isnull=False,
                ).prefetch_related("conversation")
                for message in token_rows:
                    user_id = message.conversation.user_id
                    if user_id in user_map and message.token_usage:
                        user_usage[str(user_id)]["tokens"] += _token_count(
                            message.token_usage.get("prompt")
                        ) + _token_count(message.token_usage.get("completion"))
        else:
            msg_count = 0
            tokens = 0
            prompt_tokens = 0
            completion_tokens = 0
            cache_read_tokens = 0
            cache_creation_tokens = 0

        # Format label based on locale (use simple format for now)
        label = point_date.strftime("%m/%d")

        data_points.append(
            {
                "date": label,
                "conversations": conv_count,
                "messages": msg_count,
                "tokens": tokens,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cache_read_tokens": cache_read_tokens,
                "cache_creation_tokens": cache_creation_tokens,
                "cache_hit_rate": (
                    round(min(1.0, max(0.0, cache_read_tokens / prompt_tokens)), 4)
                    if prompt_tokens > 0
                    else None
                ),
                "users": user_usage,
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
    current_user: User = Depends(deps.PermissionChecker("conversation:read")),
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
    messages_out = await build_message_round_payloads(messages)
    canonical_messages = [m for m in messages if not m.round_id or m.is_round_canonical]
    for msg_data, m in zip(messages_out, canonical_messages, strict=False):
        root_id = m.parent_id if m.parent_id else m.id
        msg_data["version_count"] = version_counts.get(str(root_id), 1)

    # Build response
    conv_data = ConversationOut.model_validate(conversation).model_dump()
    conv_data["agent_name"] = conversation.agent.name if conversation.agent else None
    conv_data["agent_icon"] = conversation.agent.icon if conversation.agent else None
    from app.services.document_agent_source import resolve_document_source

    detail_source = await resolve_document_source(conversation.id, current_user)
    conv_data["document_source"] = detail_source.model_dump() if detail_source else None
    conv_data["messages"] = messages_out
    # Extra admin fields
    conv_data["user_id"] = str(conversation.user_id)
    conv_data["user_name"] = conversation.user.username if conversation.user else None

    return success(data=conv_data)


@router.delete("/{conversation_id}", response_model=Response[dict])
async def delete_conversation_admin(
    conversation_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("conversation:delete")),
) -> Any:
    """
    Delete a conversation.

    - Super Admin/Admin: Can delete any conversation in accessible teams
    - Member/Viewer: Can only delete their own conversations
    """
    conversation = await Conversation.filter(id=conversation_id).first()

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
    from tortoise.expressions import F

    await Agent.filter(id=conversation.agent_id).update(
        conversation_count=F("conversation_count") - 1,
        message_count=F("message_count") - conversation.message_count,
    )

    conv_title = conversation.title or str(conversation_id)
    audit_before = AuditLogService.snapshot(conversation, "conversation")
    # Delete conversation (cascades to messages)
    await conversation.delete()

    await AuditLogService.log(
        user=current_user,
        action="delete_conversation",
        resource_type="conversation",
        resource_id=conversation_id,
        resource_name=conv_title,
        operation="delete",
        status="success",
        request=request,
        changes={"before": audit_before},
    )

    return success(data={"id": str(conversation_id)}, msg_key="conversation_deleted")


@router.delete("", response_model=Response[dict])
async def batch_delete_conversations(
    *,
    ids: list[UUID] = Query(..., description="Conversation IDs to delete"),
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("conversation:delete")),
) -> Any:
    """
    Batch delete conversations.

    - Super Admin/Admin: Can delete any conversation in accessible teams
    - Member/Viewer: Can only delete their own conversations
    """
    from tortoise.expressions import F

    # Get conversations to delete
    conversations = await Conversation.filter(id__in=ids)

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

    # Update agent stats for each conversation
    for conv in conversations:
        await Agent.filter(id=conv.agent_id).update(
            conversation_count=F("conversation_count") - 1,
            message_count=F("message_count") - conv.message_count,
        )

    # Delete conversations
    deleted_titles = sorted(
        getattr(conv, "title", None) or "" for conv in conversations
    )
    deleted_count = await Conversation.filter(id__in=ids).delete()

    await AuditLogService.log(
        user=current_user,
        action="batch_delete_conversations",
        resource_type="conversation",
        resource_id=ids[0],
        resource_name=f"{deleted_count} conversations",
        operation="delete",
        status="success",
        request=request,
        changes={"before": {"titles": deleted_titles}},
        metadata={"deleted_count": deleted_count, "ids": [str(id) for id in ids]},
    )

    return success(
        data={
            "deleted_count": deleted_count,
            "ids": [str(id) for id in ids],
        },
        msg_key="conversations_deleted",
    )
