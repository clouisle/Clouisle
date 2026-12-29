"""Shared knowledge-base read authorization and discovery query builders."""

from __future__ import annotations

from uuid import UUID

from tortoise.expressions import Q
from tortoise.queryset import QuerySet

from app.models.knowledge_base import (
    KnowledgeBase,
    KnowledgeBaseShare,
    KnowledgeBaseStatus,
    KnowledgeBaseVisibility,
)
from app.models.user import TeamMember, User

BOT_KB_DIRECT_SEARCH_THRESHOLD = 5
BOT_KB_MAX_SEARCH_TARGETS = 8
BOT_KB_LIST_DEFAULT_LIMIT = 20
BOT_KB_LIST_MAX_LIMIT = 50
BOT_KB_DESCRIPTION_MAX_CHARS = 160


async def build_kb_read_visibility_filter(
    user: User,
    team_id: UUID | None = None,
    *,
    allow_superuser_bypass: bool = True,
    admin_mode: bool = False,
    memberships: list[UUID] | None = None,
) -> Q:
    """Build the queryset filter matching ``check_kb_access`` read rules."""
    if (allow_superuser_bypass and getattr(user, "is_superuser", False)) or admin_mode:
        if team_id:
            return Q(team_id=team_id)
        return Q()

    user_id = getattr(user, "id", None)
    if team_id:
        resolved_memberships = [team_id]
    elif memberships is not None:
        resolved_memberships = memberships
    elif user_id is not None:
        resolved_memberships = await TeamMember.filter(user_id=user_id).values_list(
            "team_id", flat=True
        )
    else:
        resolved_memberships = []
    team_or_public = Q(
        team_id__in=resolved_memberships,
        visibility__in=[
            KnowledgeBaseVisibility.TEAM.value,
            KnowledgeBaseVisibility.PUBLIC.value,
        ],
    )
    private_owner = (
        (
            Q(
                team_id__in=[team_id],
                created_by_id=user_id,
                visibility=KnowledgeBaseVisibility.PRIVATE.value,
            )
            if team_id
            else Q(
                created_by_id=user_id,
                visibility=KnowledgeBaseVisibility.PRIVATE.value,
            )
        )
        if user_id
        else Q(pk__in=[])
    )
    legacy_no_creator_private = Q(
        team_id__in=resolved_memberships,
        created_by_id__isnull=True,
        visibility=KnowledgeBaseVisibility.PRIVATE.value,
    )
    return team_or_public | private_owner | legacy_no_creator_private


async def build_user_accessible_kb_query(
    user: User,
    *,
    team_id: UUID | None = None,
    include_shared: bool = True,
    own_only: bool = False,
    include_all_teams: bool = False,
    active_only: bool = False,
    active_non_empty_only: bool = False,
) -> tuple[QuerySet[KnowledgeBase], set[UUID]]:
    """Build a live-authorized KnowledgeBase queryset and the user's team IDs.

    Default scope (``include_all_teams=False`` and ``team_id=None``) is limited
    to the caller's joined teams (plus shares into those teams) for every user,
    including superusers. Superusers may explicitly widen the scope by passing
    ``team_id`` or ``include_all_teams=True``, matching platform
    ``check_kb_access`` parity.
    """
    user_id = getattr(user, "id", None)
    user_team_ids = (
        set(await TeamMember.filter(user_id=user_id).values_list("team_id", flat=True))
        if user_id is not None
        else set()
    )
    is_superuser = bool(getattr(user, "is_superuser", False))
    query = KnowledgeBase.all()

    if is_superuser and (include_all_teams or team_id is not None):
        if team_id is not None:
            if include_shared and not own_only:
                shared_kb_ids = await KnowledgeBaseShare.filter(
                    shared_with_team_id=team_id,
                    knowledge_base__visibility__in=[
                        KnowledgeBaseVisibility.TEAM.value,
                        KnowledgeBaseVisibility.PUBLIC.value,
                    ],
                ).values_list("knowledge_base_id", flat=True)
                query = query.filter(Q(team_id=team_id) | Q(id__in=shared_kb_ids))
            else:
                query = query.filter(team_id=team_id)
    else:
        if team_id is not None and team_id not in user_team_ids:
            return KnowledgeBase.filter(pk__in=[]), user_team_ids
        target_teams = [team_id] if team_id is not None else list(user_team_ids)
        if not target_teams:
            return KnowledgeBase.filter(pk__in=[]), user_team_ids
        vis_filter = await build_kb_read_visibility_filter(
            user,
            team_id=team_id,
            allow_superuser_bypass=False,
            memberships=target_teams,
        )
        if include_shared and not own_only:
            shared_kb_ids = await KnowledgeBaseShare.filter(
                shared_with_team_id__in=target_teams,
                knowledge_base__visibility__in=[
                    KnowledgeBaseVisibility.TEAM.value,
                    KnowledgeBaseVisibility.PUBLIC.value,
                ],
            ).values_list("knowledge_base_id", flat=True)
            query = query.filter(vis_filter | Q(id__in=shared_kb_ids))
        else:
            query = query.filter(vis_filter)
        if own_only and not is_superuser:
            query = query.filter(created_by_id=user.id)

    if active_non_empty_only:
        query = query.filter(
            status=KnowledgeBaseStatus.ACTIVE.value,
            document_count__gt=0,
        )
    elif active_only:
        query = query.filter(status=KnowledgeBaseStatus.ACTIVE.value)

    return query, user_team_ids
