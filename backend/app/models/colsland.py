"""Colsland project workspace models.

A project is the durable container for a team's Colsland documents, asset
folder tree, members and participating agents.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID

from tortoise import fields, models

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.asset import Asset
    from app.models.user import Team, User


class ProjectMemberRole(str, Enum):
    """Per-project role. Team owner/admin always acts as project owner."""

    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class Project(models.Model):
    id = fields.UUIDField(primary_key=True)

    team: fields.ForeignKeyRelation["Team"] = fields.ForeignKeyField(
        "models.Team",
        related_name="projects",
        on_delete=fields.CASCADE,
    )
    team_id: UUID  # type: ignore[assignment]

    name = fields.CharField(max_length=100)
    description = fields.CharField(max_length=500, null=True)
    icon = fields.CharField(max_length=50, null=True)

    created_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="created_projects",
        on_delete=fields.SET_NULL,
        null=True,
    )
    created_by_id: UUID | None  # type: ignore[assignment]

    # Soft delete keeps the row until document/asset cleanup has completed.
    deleted_at = fields.DatetimeField(null=True)
    deleted_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="deleted_projects",
        on_delete=fields.SET_NULL,
        null=True,
    )
    deleted_by_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "projects"
        indexes = (("team", "deleted_at", "updated_at"),)

    def __str__(self) -> str:
        return self.name


class ProjectMember(models.Model):
    id = fields.UUIDField(primary_key=True)

    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="members",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]
    user: fields.ForeignKeyRelation["User"] = fields.ForeignKeyField(
        "models.User",
        related_name="project_memberships",
        on_delete=fields.CASCADE,
    )
    user_id: UUID  # type: ignore[assignment]

    role = fields.CharField(max_length=20, default=ProjectMemberRole.EDITOR.value)

    added_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="added_project_members",
        on_delete=fields.SET_NULL,
        null=True,
    )
    added_by_id: UUID | None  # type: ignore[assignment]

    joined_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "project_members"
        unique_together = (("project", "user"),)

    def __str__(self) -> str:
        return f"{self.user_id} in {self.project_id} ({self.role})"


class ProjectAgent(models.Model):
    id = fields.UUIDField(primary_key=True)

    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="agents",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]
    agent: fields.ForeignKeyRelation["Agent"] = fields.ForeignKeyField(
        "models.Agent",
        related_name="project_links",
        on_delete=fields.CASCADE,
    )
    agent_id: UUID  # type: ignore[assignment]

    added_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="added_project_agents",
        on_delete=fields.SET_NULL,
        null=True,
    )
    added_by_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_agents"
        unique_together = (("project", "agent"),)


class ProjectAssetFolder(models.Model):
    """Hierarchical asset folder. A NULL parent means the project root."""

    id = fields.UUIDField(primary_key=True)

    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="asset_folders",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]

    parent: fields.ForeignKeyRelation["ProjectAssetFolder"] | None = (
        fields.ForeignKeyField(
            "models.ProjectAssetFolder",
            related_name="children",
            on_delete=fields.CASCADE,
            null=True,
        )
    )
    parent_id: UUID | None  # type: ignore[assignment]

    name = fields.CharField(max_length=100)

    created_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="created_project_asset_folders",
        on_delete=fields.SET_NULL,
        null=True,
    )
    created_by_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    deleted_at = fields.DatetimeField(null=True)
    deleted_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="deleted_project_asset_folders",
        on_delete=fields.SET_NULL,
        null=True,
    )
    deleted_by_id: UUID | None  # type: ignore[assignment]

    class Meta:
        table = "project_asset_folders"
        indexes = (("project", "parent"),)

    def __str__(self) -> str:
        return self.name


class ProjectAsset(models.Model):
    """A durable Asset attached to a project folder."""

    id = fields.UUIDField(primary_key=True)

    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="asset_links",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]

    folder: fields.ForeignKeyRelation[ProjectAssetFolder] | None = (
        fields.ForeignKeyField(
            "models.ProjectAssetFolder",
            related_name="assets",
            on_delete=fields.CASCADE,
            null=True,
        )
    )
    folder_id: UUID | None  # type: ignore[assignment]

    asset: fields.ForeignKeyRelation["Asset"] = fields.ForeignKeyField(
        "models.Asset",
        related_name="project_links",
        on_delete=fields.CASCADE,
    )
    asset_id: UUID  # type: ignore[assignment]

    added_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="added_project_assets",
        on_delete=fields.SET_NULL,
        null=True,
    )
    added_by_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    deleted_at = fields.DatetimeField(null=True)
    deleted_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="deleted_project_assets",
        on_delete=fields.SET_NULL,
        null=True,
    )
    deleted_by_id: UUID | None  # type: ignore[assignment]

    class Meta:
        table = "project_assets"
        unique_together = (("project", "asset"),)
        indexes = (("project", "folder", "created_at"),)


class ProjectDocument(models.Model):
    """A Colsland document stored as a BlockNote JSON snapshot."""

    id = fields.UUIDField(primary_key=True)

    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="documents",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]

    folder: fields.ForeignKeyRelation[ProjectAssetFolder] | None = (
        fields.ForeignKeyField(
            "models.ProjectAssetFolder",
            related_name="documents",
            on_delete=fields.SET_NULL,
            null=True,
        )
    )
    folder_id: UUID | None  # type: ignore[assignment]

    title = fields.CharField(max_length=255, default="")
    content: list = fields.JSONField(default=list)  # type: ignore[assignment]
    content_version = fields.IntField(default=1)
    revision = fields.IntField(default=0)

    created_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="created_project_documents",
        on_delete=fields.SET_NULL,
        null=True,
    )
    created_by_id: UUID | None  # type: ignore[assignment]
    updated_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="updated_project_documents",
        on_delete=fields.SET_NULL,
        null=True,
    )
    updated_by_id: UUID | None  # type: ignore[assignment]

    deleted_at = fields.DatetimeField(null=True)
    deleted_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="deleted_project_documents",
        on_delete=fields.SET_NULL,
        null=True,
    )
    deleted_by_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "project_documents"
        indexes = (("project", "deleted_at", "updated_at"),)

    def __str__(self) -> str:
        return self.title or str(self.id)


class ProjectDocumentYUpdate(models.Model):
    """Append-only Yjs update log for one Colsland document."""

    id = fields.BigIntField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="y_updates",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    update = fields.BinaryField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_y_updates"
        indexes = (("document", "id"),)


class ProjectDocumentCollab(models.Model):
    """Collaboration bookkeeping for one Colsland document."""

    document: fields.OneToOneRelation[ProjectDocument] = fields.OneToOneField(
        "models.ProjectDocument",
        related_name="collab",
        on_delete=fields.CASCADE,
        pk=True,
    )
    document_id: UUID  # type: ignore[assignment]

    bootstrapped_at = fields.DatetimeField(null=True)
    claim_expires_at = fields.DatetimeField(null=True)

    last_edited_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="collab_edited_project_documents",
        on_delete=fields.SET_NULL,
        null=True,
    )
    last_edited_by_id: UUID | None  # type: ignore[assignment]

    class Meta:
        table = "project_document_collab"


class ProjectDocumentMedia(models.Model):
    """Assets referenced by a Colsland document snapshot."""

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="media_links",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    project_id = fields.UUIDField()
    asset: fields.ForeignKeyRelation["Asset"] = fields.ForeignKeyField(
        "models.Asset",
        related_name="project_document_links",
        on_delete=fields.CASCADE,
    )
    asset_id: UUID  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_media"
        unique_together = (("document", "asset"),)
        indexes = (("asset",), ("project_id",))
