"""Shared cleanup helpers for Colsland projects and assets."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from uuid import UUID

from app.core.timezone import now_utc
from app.models.asset import Asset, AssetScopeRef, AssetScopeType, AssetStatus
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectAsset,
    ProjectAssetFolder,
    ProjectDocument,
    ProjectMember,
    Todo,
)
from app.models.user import User
from app.services.upload_storage import get_upload_storage_backend

logger = logging.getLogger(__name__)

UPLOAD_ROOT = Path(__file__).resolve().parents[5] / "uploads"


async def delete_storage_keys(keys: list[str]) -> None:
    if not keys:
        return
    try:
        storage = await get_upload_storage_backend(UPLOAD_ROOT)
    except Exception as error:  # pragma: no cover - storage configuration failure
        logger.warning("Colsland asset storage unavailable: %s", error)
        return
    for key in keys:
        try:
            await storage.delete(key)
        except Exception as error:  # pragma: no cover - best effort cleanup
            logger.warning("Failed to delete Colsland asset %s: %s", key, error)


async def load_asset_storage_keys(asset_ids: list[UUID]) -> list[str]:
    if not asset_ids:
        return []
    return list(
        await Asset.filter(id__in=asset_ids).values_list("storage_key", flat=True)
    )


async def mark_assets_deleted(asset_ids: list[UUID]) -> None:
    if not asset_ids:
        return
    await Asset.filter(id__in=asset_ids).update(
        status=AssetStatus.DELETED, deleted_at=now_utc()
    )
    await AssetScopeRef.filter(asset_id__in=asset_ids).delete()


async def collect_descendant_folder_ids(
    project_id: UUID, folder_id: UUID
) -> list[UUID]:
    """Return the folder and every descendant folder id (breadth-first)."""
    collected = [folder_id]
    frontier = [folder_id]
    while frontier:
        children = list(
            await ProjectAssetFolder.filter(
                project_id=project_id, parent_id__in=frontier
            ).values_list("id", flat=True)
        )
        collected.extend(children)
        frontier = children
    return collected


async def delete_assets_by_ids(asset_ids: list[UUID]) -> int:
    if not asset_ids:
        return 0
    storage_keys = await load_asset_storage_keys(asset_ids)
    await ProjectAsset.filter(asset_id__in=asset_ids).delete()
    await mark_assets_deleted(asset_ids)
    await delete_storage_keys(storage_keys)
    return len(asset_ids)


async def remove_user_from_team_projects(team_id: UUID, user_id: UUID) -> None:
    """Best-effort cleanup when a user leaves a team.

    Project authorization already rejects non-team members, so a failure here
    only leaves a stale membership row behind. Never fail the team operation.
    """
    try:
        await ProjectMember.filter(project__team_id=team_id, user_id=user_id).delete()
    except Exception as error:  # pragma: no cover - defensive cleanup path
        logger.warning(
            "Failed to remove project memberships for user %s in team %s: %s",
            user_id,
            team_id,
            error,
        )


async def detach_project_todos(project_id: UUID, *, now: datetime | None = None) -> int:
    """Make every task of a hard-deleted project personal.

    The project FK nulls ``project_id`` on delete, but a task with no project
    must also have no team: otherwise a later team deletion would cascade the
    now-personal task away, and a team admin could keep seeing it. Clearing
    both columns together preserves the personal invariant.
    """
    updated = await Todo.filter(project_id=project_id).update(
        project_id=None,
        team_id=None,
        updated_at=now or now_utc(),
    )
    return int(updated or 0)


async def delete_project_tree(project: Project, user: User) -> dict[str, int]:
    """Remove a project and all of its owned data, then delete stored files."""
    project_id = project.id
    asset_ids = list(
        await ProjectAsset.filter(project_id=project_id).values_list(
            "asset_id", flat=True
        )
    )
    storage_keys = await load_asset_storage_keys(asset_ids)
    document_count = await ProjectDocument.filter(project_id=project_id).count()
    folder_count = await ProjectAssetFolder.filter(project_id=project_id).count()
    member_count = await ProjectMember.filter(project_id=project_id).count()
    agent_count = await ProjectAgent.filter(project_id=project_id).count()

    now = now_utc()
    # The project row is hard-deleted after a soft delete; clear the todo team
    # binding before that FK sets project_id to NULL.
    await detach_project_todos(project_id, now=now)
    await AssetScopeRef.filter(
        scope_type=AssetScopeType.PROJECT, scope_id=project_id
    ).delete()
    await ProjectAsset.filter(project_id=project_id).delete()
    await ProjectAssetFolder.filter(project_id=project_id).delete()
    await ProjectDocument.filter(project_id=project_id).delete()
    await ProjectMember.filter(project_id=project_id).delete()
    await ProjectAgent.filter(project_id=project_id).delete()
    await mark_assets_deleted(asset_ids)
    await Project.filter(id=project_id).update(deleted_at=now, deleted_by_id=user.id)
    await Project.filter(id=project_id).delete()
    await delete_storage_keys(storage_keys)

    return {
        "assets_deleted": len(asset_ids),
        "documents_deleted": document_count,
        "folders_deleted": folder_count,
        "members_deleted": member_count,
        "agents_deleted": agent_count,
    }
