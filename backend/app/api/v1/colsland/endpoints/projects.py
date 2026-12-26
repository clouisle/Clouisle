"""Colsland project, member and agent endpoints."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from tortoise.expressions import Q, Subquery
from tortoise.transactions import in_transaction

from app.api import deps
from app.api.team_access import check_team_permission
from app.api.v1.colsland.access import can_manage_trash, check_project_access
from app.api.v1.colsland.presenters import (
    project_counts,
    resolve_project_roles,
    serialize_agent,
    serialize_member,
    serialize_project,
)
from app.core.timezone import now_utc
from app.models.agent import Agent, AgentStatus, AgentVisibility
from app.models.colsland import Project, ProjectAgent, ProjectMember
from app.models.user import TeamMember, User
from app.schemas.colsland import (
    AvailableAgentOut,
    ProjectAgentAdd,
    ProjectAgentOut,
    ProjectCreate,
    ProjectDeleteRequest,
    ProjectDetailOut,
    ProjectMemberAdd,
    ProjectMemberOut,
    ProjectMemberUpdate,
    ProjectOut,
    ProjectUpdate,
    PROJECT_ROLE_VALUES,
)
from app.schemas.response import (
    BusinessError,
    PageData,
    PageResponse,
    Response,
    ResponseCode,
    success,
)
from app.services.audit_log import AuditLogService

router = APIRouter()

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
AVAILABLE_AGENT_VISIBILITIES = (AgentVisibility.TEAM, AgentVisibility.PUBLIC)


def _validation_error(**data: Any) -> BusinessError:
    return BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        data=data or None,
    )


def _clean_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise _validation_error(field="name")
    return name


def _validate_role(role: str) -> str:
    if role not in PROJECT_ROLE_VALUES:
        raise _validation_error(field="role", allowed=sorted(PROJECT_ROLE_VALUES))
    return role


async def _project_detail(project_id: UUID, user: User) -> dict[str, Any]:
    access = await check_project_access(project_id, user)
    project = (
        await Project.filter(id=project_id)
        .prefetch_related("team", "created_by")
        .first()
    )
    if project is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_NOT_FOUND,
            msg_key="project_not_found",
            status_code=404,
        )

    counts = (await project_counts([project.id]))[project.id]
    members = (
        await ProjectMember.filter(project_id=project.id)
        .prefetch_related("user")
        .order_by("joined_at")
    )
    agents = (
        await ProjectAgent.filter(project_id=project.id)
        .prefetch_related("agent")
        .order_by("created_at")
    )

    data = serialize_project(
        project,
        my_role=access.effective_role,
        counts=counts,
        team_name=project.team.name,
    )
    data["can_manage_trash"] = can_manage_trash(access, user)
    data["members"] = [serialize_member(member) for member in members]
    data["agents"] = [serialize_agent(link) for link in agents]
    return data


async def _available_agents(
    project: Project, keyword: str | None = None
) -> list[Agent]:
    linked_agent_ids = ProjectAgent.filter(project_id=project.id).values("agent_id")
    query = Agent.filter(
        team_id=project.team_id,
        status=AgentStatus.PUBLISHED,
        visibility__in=AVAILABLE_AGENT_VISIBILITIES,
        is_colsland_bot=False,
    ).exclude(id__in=Subquery(linked_agent_ids))
    if keyword:
        query = query.filter(
            Q(name__icontains=keyword) | Q(description__icontains=keyword)
        )
    return await query.order_by("-updated_at")


@router.get("", response_model=PageResponse[ProjectOut])
async def list_projects(
    team_id: UUID | None = None,
    keyword: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    """List projects visible to the current user."""
    from app.api.v1.colsland.access import project_access_filter

    if team_id is not None:
        await check_team_permission(team_id, current_user, "project:read")

    query = Project.filter(deleted_at__isnull=True)
    if team_id is not None:
        query = query.filter(team_id=team_id)
    if keyword:
        query = query.filter(
            Q(name__icontains=keyword) | Q(description__icontains=keyword)
        )
    access_filter = await project_access_filter(current_user)
    if access_filter is not None:
        query = query.filter(access_filter)

    total = await query.count()
    projects = (
        await query.prefetch_related("team", "created_by")
        .order_by("-updated_at")
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    ids = [project.id for project in projects]
    counts = await project_counts(ids)
    roles = await resolve_project_roles(current_user, projects)

    return success(
        data=PageData(
            items=[
                serialize_project(
                    project,
                    my_role=roles.get(project.id, "viewer"),
                    counts=counts.get(project.id),
                    team_name=project.team.name,
                )
                for project in projects
            ],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.post("", response_model=Response[ProjectDetailOut])
async def create_project(
    *,
    request: Request,
    project_in: ProjectCreate,
    current_user: User = Depends(deps.PermissionChecker("project:create")),
) -> Any:
    """Create a project, its owner membership and default agent roster."""
    team = await check_team_permission(
        project_in.team_id, current_user, "project:create"
    )
    name = _clean_name(project_in.name)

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
            visibility__in=AVAILABLE_AGENT_VISIBILITIES,
            is_colsland_bot=False,
        )
    else:
        requested_agent_ids = list(dict.fromkeys(project_in.agent_ids))
        agents = await Agent.filter(
            id__in=requested_agent_ids,
            team_id=team.id,
            status=AgentStatus.PUBLISHED,
            visibility__in=AVAILABLE_AGENT_VISIBILITIES,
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
            created_by_id=current_user.id,
        )
        await ProjectMember.create(
            project_id=project.id,
            user_id=current_user.id,
            role="owner",
            added_by_id=current_user.id,
        )
        if member_ids:
            member_rows = [
                ProjectMember(
                    project_id=project.id,
                    user_id=user_id,
                    role="editor",
                    added_by_id=current_user.id,
                )
                for user_id in member_ids
                if user_id != current_user.id
            ]
            if member_rows:
                await ProjectMember.bulk_create(member_rows)
        if agents:
            await ProjectAgent.bulk_create(
                [
                    ProjectAgent(
                        project_id=project.id,
                        agent_id=agent.id,
                        added_by_id=current_user.id,
                    )
                    for agent in agents
                ]
            )

    await AuditLogService.log(
        user=current_user,
        action="create_project",
        resource_type="project",
        resource_id=project.id,
        resource_name=project.name,
        operation="create",
        status="success",
        request=request,
        metadata={
            "team_id": str(team.id),
            "member_count": len(member_ids) + 1,
            "agent_count": len(agents),
        },
    )

    return success(
        data=await _project_detail(project.id, current_user),
        msg_key="project_created",
    )


@router.get("/{project_id}", response_model=Response[ProjectDetailOut])
async def get_project(
    project_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    return success(data=await _project_detail(project_id, current_user))


@router.patch("/{project_id}", response_model=Response[ProjectDetailOut])
async def update_project(
    *,
    request: Request,
    project_id: UUID,
    project_in: ProjectUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project

    audit_before = AuditLogService.snapshot(project, "project")
    changed: list[str] = []
    update_fields: dict[str, Any] = {}
    if "name" in project_in.model_fields_set:
        update_fields["name"] = _clean_name(project_in.name or "")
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
            user=current_user,
            action="update_project",
            resource_type="project",
            resource_id=project.id,
            resource_name=update_fields.get("name", project.name),
            operation="update",
            status="success",
            request=request,
            changes=changes,
            metadata={"changed": changed},
        )

    return success(
        data=await _project_detail(project.id, current_user),
        msg_key="project_updated",
    )


@router.delete("/{project_id}", response_model=Response[dict])
async def delete_project(
    *,
    request: Request,
    project_id: UUID,
    project_in: ProjectDeleteRequest,
    current_user: User = Depends(deps.PermissionChecker("project:delete")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project
    if project_in.confirm_name.strip() != project.name:
        raise _validation_error(field="confirm_name")

    from app.api.v1.colsland.services import delete_project_tree

    deleted = await delete_project_tree(project, current_user)

    await AuditLogService.log(
        user=current_user,
        action="delete_project",
        resource_type="project",
        resource_id=project.id,
        resource_name=project.name,
        operation="delete",
        status="success",
        request=request,
        metadata=deleted,
    )
    return success(data=deleted, msg_key="project_deleted")


@router.get("/{project_id}/members", response_model=Response[list[ProjectMemberOut]])
async def list_project_members(
    project_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    members = (
        await ProjectMember.filter(project_id=project_id)
        .prefetch_related("user")
        .order_by("joined_at")
    )
    return success(data=[serialize_member(member) for member in members])


@router.post("/{project_id}/members", response_model=Response[list[ProjectMemberOut]])
async def add_project_members(
    *,
    request: Request,
    project_id: UUID,
    member_in: ProjectMemberAdd,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project
    role = _validate_role(member_in.role)
    user_ids = list(dict.fromkeys(member_in.user_ids))

    team_member_ids = await TeamMember.filter(
        team_id=project.team_id, user_id__in=user_ids
    ).values_list("user_id", flat=True)
    missing = set(user_ids) - set(team_member_ids)
    if missing:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_IN_TEAM,
            msg_key="project_member_not_in_team",
            data={"user_ids": [str(user_id) for user_id in sorted(missing)]},
        )

    existing_ids = await ProjectMember.filter(
        project_id=project.id, user_id__in=user_ids
    ).values_list("user_id", flat=True)
    new_ids = [user_id for user_id in user_ids if user_id not in existing_ids]
    if new_ids:
        await ProjectMember.bulk_create(
            [
                ProjectMember(
                    project_id=project.id,
                    user_id=user_id,
                    role=role,
                    added_by_id=current_user.id,
                )
                for user_id in new_ids
            ]
        )
        await AuditLogService.log(
            user=current_user,
            action="add_project_members",
            resource_type="project",
            resource_id=project.id,
            resource_name=project.name,
            operation="update",
            status="success",
            request=request,
            metadata={
                "user_ids": [str(user_id) for user_id in new_ids],
                "role": role,
            },
        )

    members = (
        await ProjectMember.filter(project_id=project.id)
        .prefetch_related("user")
        .order_by("joined_at")
    )
    return success(
        data=[serialize_member(member) for member in members],
        msg_key="project_member_added",
    )


@router.patch(
    "/{project_id}/members/{user_id}",
    response_model=Response[list[ProjectMemberOut]],
)
async def update_project_member(
    *,
    request: Request,
    project_id: UUID,
    user_id: UUID,
    member_in: ProjectMemberUpdate,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project
    role = _validate_role(member_in.role)

    member = await ProjectMember.filter(project_id=project.id, user_id=user_id).first()
    if member is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_FOUND,
            msg_key="project_member_not_found",
            status_code=404,
        )
    if member.role == "owner" and role != "owner":
        await _ensure_not_last_owner(project.id)
    if member.role != role:
        audit_before = {"role": member.role}
        await ProjectMember.filter(id=member.id).update(role=role, updated_at=now_utc())
        await AuditLogService.log(
            user=current_user,
            action="update_project_member",
            resource_type="project",
            resource_id=project.id,
            resource_name=project.name,
            operation="update",
            status="success",
            request=request,
            changes=AuditLogService.build_changes(audit_before, {"role": role}),
            metadata={"user_id": str(user_id)},
        )

    members = (
        await ProjectMember.filter(project_id=project.id)
        .prefetch_related("user")
        .order_by("joined_at")
    )
    return success(
        data=[serialize_member(item) for item in members],
        msg_key="project_member_updated",
    )


@router.delete(
    "/{project_id}/members/{user_id}",
    response_model=Response[list[ProjectMemberOut]],
)
async def remove_project_member(
    *,
    request: Request,
    project_id: UUID,
    user_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project

    member = await ProjectMember.filter(project_id=project.id, user_id=user_id).first()
    if member is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_MEMBER_NOT_FOUND,
            msg_key="project_member_not_found",
            status_code=404,
        )
    if member.role == "owner":
        await _ensure_not_last_owner(project.id)

    await member.delete()
    await AuditLogService.log(
        user=current_user,
        action="remove_project_member",
        resource_type="project",
        resource_id=project.id,
        resource_name=project.name,
        operation="update",
        status="success",
        request=request,
        metadata={"user_id": str(user_id)},
    )

    members = (
        await ProjectMember.filter(project_id=project.id)
        .prefetch_related("user")
        .order_by("joined_at")
    )
    return success(
        data=[serialize_member(item) for item in members],
        msg_key="project_member_removed",
    )


async def _ensure_not_last_owner(project_id: UUID) -> None:
    owner_count = await ProjectMember.filter(
        project_id=project_id, role="owner"
    ).count()
    if owner_count <= 1:
        raise BusinessError(
            code=ResponseCode.PROJECT_LAST_OWNER,
            msg_key="project_last_owner_required",
        )


@router.get("/{project_id}/agents", response_model=Response[list[ProjectAgentOut]])
async def list_project_agents(
    project_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    await check_project_access(project_id, current_user)
    agents = (
        await ProjectAgent.filter(project_id=project_id)
        .prefetch_related("agent")
        .order_by("created_at")
    )
    return success(data=[serialize_agent(link) for link in agents])


@router.get(
    "/{project_id}/agents/available",
    response_model=Response[list[AvailableAgentOut]],
)
async def list_available_project_agents(
    project_id: UUID,
    keyword: str | None = None,
    current_user: User = Depends(deps.PermissionChecker("project:read")),
) -> Any:
    access = await check_project_access(project_id, current_user)
    agents = await _available_agents(access.project, keyword)
    return success(
        data=[
            {
                "id": agent.id,
                "name": agent.name,
                "description": agent.description,
                "avatar_url": agent.avatar_url,
                "icon": agent.icon,
                "status": agent.status.value
                if hasattr(agent.status, "value")
                else agent.status,
                "visibility": agent.visibility.value
                if hasattr(agent.visibility, "value")
                else agent.visibility,
            }
            for agent in agents
        ]
    )


@router.post("/{project_id}/agents", response_model=Response[list[ProjectAgentOut]])
async def add_project_agents(
    *,
    request: Request,
    project_id: UUID,
    agent_in: ProjectAgentAdd,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project
    agent_ids = list(dict.fromkeys(agent_in.agent_ids))

    agents = await Agent.filter(
        id__in=agent_ids,
        team_id=project.team_id,
        status=AgentStatus.PUBLISHED,
        visibility__in=AVAILABLE_AGENT_VISIBILITIES,
        is_colsland_bot=False,
    )
    if len(agents) != len(agent_ids):
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_AVAILABLE,
            msg_key="project_agent_not_available",
        )

    existing_ids = await ProjectAgent.filter(
        project_id=project.id, agent_id__in=agent_ids
    ).values_list("agent_id", flat=True)
    new_ids = [agent_id for agent_id in agent_ids if agent_id not in existing_ids]
    if new_ids:
        await ProjectAgent.bulk_create(
            [
                ProjectAgent(
                    project_id=project.id,
                    agent_id=agent_id,
                    added_by_id=current_user.id,
                )
                for agent_id in new_ids
            ]
        )
        await AuditLogService.log(
            user=current_user,
            action="add_project_agents",
            resource_type="project",
            resource_id=project.id,
            resource_name=project.name,
            operation="update",
            status="success",
            request=request,
            metadata={"agent_ids": [str(agent_id) for agent_id in new_ids]},
        )

    links = (
        await ProjectAgent.filter(project_id=project.id)
        .prefetch_related("agent")
        .order_by("created_at")
    )
    return success(
        data=[serialize_agent(link) for link in links],
        msg_key="project_agent_added",
    )


@router.delete(
    "/{project_id}/agents/{agent_id}",
    response_model=Response[list[ProjectAgentOut]],
)
async def remove_project_agent(
    *,
    request: Request,
    project_id: UUID,
    agent_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("project:update")),
) -> Any:
    access = await check_project_access(project_id, current_user, manage=True)
    project = access.project
    link = await ProjectAgent.filter(project_id=project.id, agent_id=agent_id).first()
    if link is None:
        raise BusinessError(
            code=ResponseCode.PROJECT_AGENT_NOT_FOUND,
            msg_key="project_agent_not_found",
            status_code=404,
        )
    await link.delete()
    await AuditLogService.log(
        user=current_user,
        action="remove_project_agent",
        resource_type="project",
        resource_id=project.id,
        resource_name=project.name,
        operation="update",
        status="success",
        request=request,
        metadata={"agent_id": str(agent_id)},
    )

    links = (
        await ProjectAgent.filter(project_id=project.id)
        .prefetch_related("agent")
        .order_by("created_at")
    )
    return success(
        data=[serialize_agent(item) for item in links],
        msg_key="project_agent_removed",
    )
