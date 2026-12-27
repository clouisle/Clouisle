"""Serialization and bulk lookup helpers for Colsland endpoints."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from tortoise.functions import Count

from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectAsset,
    ProjectDocument,
    ProjectMember,
)
from app.models.user import TeamMember, User
from app.api.team_access import TEAM_ADMIN_ROLES


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def user_brief(user: User | None) -> dict[str, Any] | None:
    if user is None:
        return None
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "avatar_url": user.avatar_url,
    }


def asset_url(storage_key: str) -> str:
    return f"/api/v1/upload/files/{storage_key}"


async def project_counts(project_ids: list[UUID]) -> dict[UUID, dict[str, int]]:
    counts = {
        project_id: {
            "member_count": 0,
            "agent_count": 0,
            "document_count": 0,
            "asset_count": 0,
        }
        for project_id in project_ids
    }
    if not project_ids:
        return counts

    async def fill(
        model: type,
        key: str,
        *,
        only_active: bool = False,
    ) -> None:
        query = model.filter(project_id__in=project_ids)
        if only_active:
            query = query.filter(deleted_at__isnull=True)
            if model in (ProjectAsset, ProjectDocument):
                query = query.filter(folder__deleted_at__isnull=True)
        rows = (
            await query.annotate(count=Count("id"))
            .group_by("project_id")
            .values("project_id", "count")
        )
        for row in rows:
            counts[row["project_id"]][key] = int(row["count"])

    await fill(ProjectMember, "member_count")
    await fill(ProjectAgent, "agent_count")
    await fill(ProjectDocument, "document_count", only_active=True)
    await fill(ProjectAsset, "asset_count", only_active=True)
    return counts


async def resolve_project_roles(user: User, projects: list[Project]) -> dict[UUID, str]:
    """Bulk-resolve each project's effective role for list rendering."""
    if not projects:
        return {}
    if user.is_superuser:
        return {project.id: "owner" for project in projects}

    team_memberships = await TeamMember.filter(user_id=user.id).values(
        "team_id", "role"
    )
    admin_team_ids = {
        membership["team_id"]
        for membership in team_memberships
        if membership["role"] in TEAM_ADMIN_ROLES
    }
    rows = await ProjectMember.filter(
        user_id=user.id, project_id__in=[project.id for project in projects]
    ).values("project_id", "role")
    member_roles = {row["project_id"]: row["role"] for row in rows}

    return {
        project.id: (
            "owner"
            if project.team_id in admin_team_ids
            else member_roles.get(project.id, "viewer")
        )
        for project in projects
    }


def serialize_project(
    project: Project,
    *,
    my_role: str,
    counts: dict[str, int] | None = None,
    team_name: str | None = None,
) -> dict[str, Any]:
    counts = counts or {}
    return {
        "id": project.id,
        "team": {
            "id": project.team_id,
            "name": team_name
            if team_name is not None
            else getattr(getattr(project, "team", None), "name", ""),
        },
        "name": project.name,
        "description": project.description,
        "icon": project.icon,
        "custom_properties": getattr(project, "custom_properties", None) or [],
        "my_role": my_role,
        "member_count": counts.get("member_count", 0),
        "agent_count": counts.get("agent_count", 0),
        "document_count": counts.get("document_count", 0),
        "asset_count": counts.get("asset_count", 0),
        "created_by": user_brief(getattr(project, "created_by", None)),
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


def serialize_member(membership: ProjectMember) -> dict[str, Any]:
    user = membership.user
    return {
        "id": membership.id,
        "user_id": user.id,
        "username": user.username,
        "email": user.email,
        "avatar_url": user.avatar_url,
        "role": membership.role,
        "joined_at": membership.joined_at,
    }


def serialize_agent(link: ProjectAgent) -> dict[str, Any]:
    agent = link.agent
    return {
        "id": link.id,
        "agent_id": agent.id,
        "name": agent.name,
        "description": agent.description,
        "avatar_url": agent.avatar_url,
        "icon": agent.icon,
        "status": _enum_value(agent.status),
        "visibility": _enum_value(agent.visibility),
        "created_at": link.created_at,
    }


def serialize_asset(link: ProjectAsset) -> dict[str, Any]:
    asset = link.asset
    return {
        "id": link.id,
        "asset_id": asset.id,
        "folder_id": link.folder_id,
        "source": getattr(link, "source", "project") or "project",
        "source_document_id": getattr(link, "source_document_id", None),
        "url": asset_url(asset.storage_key),
        "original_name": asset.display_filename or asset.original_filename,
        "content_type": asset.content_type,
        "size": asset.size,
        "added_by": user_brief(getattr(link, "added_by", None)),
        "created_at": link.created_at,
    }


def serialize_document(document: ProjectDocument) -> dict[str, Any]:
    return {
        "id": document.id,
        "project_id": document.project_id,
        "folder_id": document.folder_id,
        "title": document.title,
        "content": document.content,
        "content_version": document.content_version,
        "revision": document.revision,
        "created_by": user_brief(getattr(document, "created_by", None)),
        "updated_by": user_brief(getattr(document, "updated_by", None)),
        "created_at": document.created_at,
        "updated_at": document.updated_at,
    }


def serialize_document_summary(document: ProjectDocument) -> dict[str, Any]:
    return {
        "id": document.id,
        "project_id": document.project_id,
        "folder_id": document.folder_id,
        "title": document.title,
        "revision": document.revision,
        "created_by": user_brief(getattr(document, "created_by", None)),
        "updated_by": user_brief(getattr(document, "updated_by", None)),
        "created_at": document.created_at,
        "updated_at": document.updated_at,
    }
