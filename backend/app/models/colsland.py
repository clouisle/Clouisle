"""Colsland project workspace models.

A project is the durable container for a team's Colsland documents, asset
folder tree, members and participating agents.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from tortoise import fields, models

from app.models.asset import Asset, AssetScopeRef, AssetScopeType, AssetSource

if TYPE_CHECKING:
    from app.models.agent import Agent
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
    icon = fields.CharField(max_length=500, null=True)
    custom_properties: list[dict[str, object]] = fields.JSONField(default=list)  # type: ignore[assignment]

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

    source = fields.CharField(max_length=20, default="project")
    source_document: fields.ForeignKeyRelation["ProjectDocument"] | None = (
        fields.ForeignKeyField(
            "models.ProjectDocument",
            related_name="attached_assets",
            on_delete=fields.SET_NULL,
            null=True,
        )
    )
    source_document_id: UUID | None  # type: ignore[assignment]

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
        indexes = (
            ("project", "folder", "created_at"),
            ("project", "source_document", "created_at"),
        )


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
    """Append-only Yjs update log for one Colsland document.

    This table is the primary history: one row per received update event. A
    row is only author-attributed when it arrived as an explicit local
    transaction whose Yjs client ids are bound to that user; sync step replies,
    plain updates and legacy rows keep ``author_id`` NULL for history reads.

    ``operation_conflict`` marks a byte-identical operation that reached the
    log from distinct declared senders (for example two clients deleting the
    same character). Such a row can never be attributed to one person.

    ``operation_group_id`` is the client-declared editing session of a
    subtype-4 local transaction. It is only stored when the row is attributed,
    so an unverified payload can never label an operation; ownership of the
    id itself is durable in ``ProjectDocumentOperationGroup``.
    """

    id = fields.BigIntField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="y_updates",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    author: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="project_document_y_updates",
        on_delete=fields.SET_NULL,
        null=True,
    )
    author_id: UUID | None  # type: ignore[assignment]

    client_id = fields.BigIntField(null=True)
    # Every Yjs client id with structs in this update. ``client_id`` above is
    # kept as the first id for backwards compatibility.
    client_ids = fields.JSONField(default=list)  # type: ignore[assignment]
    source = fields.CharField(max_length=32, null=True)
    update_hash = fields.CharField(max_length=64, null=True)
    operation_id = fields.UUIDField(null=True)
    operation_conflict = fields.BooleanField(default=False)
    # Client-declared editing-session group. Only persisted together with a
    # verified author, so an unverified payload can never join an existing
    # operation. No index belongs in Meta: startup schema generation runs
    # before the compatibility migration adds this column to existing tables.
    operation_group_id = fields.UUIDField(null=True)
    update = fields.BinaryField()
    byte_size = fields.IntField(default=0)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_y_updates"
        indexes = (("document", "id"),)


class ProjectDocumentMentionEvent(models.Model):
    """Durable, idempotent delivery intent for one document mention."""

    id = fields.UUIDField(primary_key=True, default=uuid4)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="mention_events",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]
    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="document_mention_events",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]
    team_id = fields.UUIDField()

    mention_id = fields.UUIDField()
    operation_id = fields.UUIDField()
    operation_group_id = fields.UUIDField(null=True)
    update_hash = fields.CharField(max_length=64)
    # Plain-text excerpt of the block around the mention, captured when the
    # intent is committed. NULL for events written before this field existed.
    excerpt = fields.CharField(max_length=280, null=True)

    actor: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="authored_project_document_mentions",
        on_delete=fields.SET_NULL,
        null=True,
    )
    actor_id: UUID | None  # type: ignore[assignment]
    recipient: fields.ForeignKeyRelation["User"] = fields.ForeignKeyField(
        "models.User",
        related_name="received_project_document_mentions",
        on_delete=fields.CASCADE,
    )
    recipient_id: UUID  # type: ignore[assignment]

    through_update_id = fields.BigIntField()
    # Same-socket durability proof for a leave-block release: the latest
    # update id persisted before the client's barrier frame was acknowledged.
    barrier_update_id = fields.BigIntField(null=True)
    barrier_at = fields.DatetimeField(null=True)
    # Set once the author releases the event. Activity signals can no longer
    # move ``next_attempt_at`` after this, so request reordering is harmless.
    release_requested_at = fields.DatetimeField(null=True)
    status = fields.CharField(max_length=16, default="pending")
    attempts = fields.IntField(default=0)
    next_attempt_at = fields.DatetimeField(auto_now_add=True)
    lease_expires_at = fields.DatetimeField(null=True)
    notification_id = fields.UUIDField(null=True)
    delivered_at = fields.DatetimeField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "project_document_mention_events"
        unique_together = (
            ("document", "mention_id"),
            ("document", "operation_id"),
        )
        indexes = (("status", "next_attempt_at"), ("status", "lease_expires_at"))


class ProjectDocumentClient(models.Model):
    """First-write-wins binding between a Yjs client id and its document user.

    Yjs structs carry the client id that created them, so a user's own edits
    can be recognised as long as no other user has claimed that id for this
    document. The binding is never reassigned; a binding whose user was
    deleted stays retired and can never be attributed again.
    """

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="client_bindings",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    client_id = fields.BigIntField()
    user: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="project_document_clients",
        on_delete=fields.SET_NULL,
        null=True,
    )
    user_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_clients"
        unique_together = (("document", "client_id"),)


class ProjectDocumentOperationGroup(models.Model):
    """Durable owner of one client-declared editing-session group.

    The first authenticated socket that sends subtype 4 for a group claims it.
    The binding survives room teardown and update-log archiving, so another
    user can never attach updates to an already existing group, and a new
    connection of the same user may still retransmit an old group after a
    failure. The row is no attribution source by itself: every update is
    verified individually against its Yjs client ids.
    """

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="operation_groups",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    group_id = fields.UUIDField()
    user: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="project_document_operation_groups",
        on_delete=fields.SET_NULL,
        null=True,
    )
    user_id: UUID | None  # type: ignore[assignment]
    created_at = fields.DatetimeField(auto_now_add=True)
    # Durable end event submitted by the client when the user leaves the
    # document normally. It is never derived from a socket close: a crash or
    # network failure leaves these NULL, and history reports the session as
    # unknown instead of pretending it finished.
    #
    # ``ended_update_id`` is the newest update persisted when the end was
    # accepted. Rows written later (for example a retransmit after reconnect,
    # or a delayed offline flush) fall beyond it, so the session is treated as
    # resumed rather than closed.
    ended_at = fields.DatetimeField(null=True)
    ended_update_id = fields.BigIntField(null=True)

    class Meta:
        table = "project_document_operation_groups"
        unique_together = (("document", "group_id"),)


class ProjectDocumentUpdateActor(models.Model):
    """One declared author per update hash, retained beyond log archiving.

    Byte-identical operations (concurrent deletes in particular) cannot be
    attributed to one person. Counting distinct actors for a hash is therefore
    how conflicts are detected and resolved; this table is never pruned by the
    update-log retention task, so archived operations still resolve.
    """

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="update_actors",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    update_hash = fields.CharField(max_length=64)
    author: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="project_document_update_actors",
        on_delete=fields.SET_NULL,
        null=True,
    )
    author_id: UUID | None  # type: ignore[assignment]
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_update_actors"
        unique_together = (("document", "update_hash", "author"),)
        indexes = (("document", "update_hash"),)


class ProjectDocumentCheckpoint(models.Model):
    """A replay shortcut: the full Yjs state through one update id.

    Checkpoints are derived data. Removing one may make replay slower but can
    never lose history, because the update log above remains authoritative.
    """

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="checkpoints",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    through_update_id = fields.BigIntField()
    state = fields.BinaryField()
    state_hash = fields.CharField(max_length=64)
    size_bytes = fields.IntField(default=0)
    # Legacy per-window editor aggregate. Never surfaced by the API: a
    # byte-identical operation may be proven concurrent only after this
    # checkpoint was written, so the aggregate can be stale.
    editor_ids = fields.JSONField(default=list)  # type: ignore[assignment]
    reason = fields.CharField(max_length=16, default="auto")
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_checkpoints"
        unique_together = (("document", "through_update_id"),)
        indexes = (("document", "through_update_id"),)


class ProjectDocumentUpdateArchive(models.Model):
    """A cold-storage segment of the operation log.

    The archive keeps the archived update rows readable by the history replay
    path; deleting the hot rows is only safe after this record and its object
    have both been written.
    """

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="update_archives",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    from_update_id = fields.BigIntField()
    to_update_id = fields.BigIntField()
    storage_key = fields.CharField(max_length=512)
    size_bytes = fields.IntField(default=0)
    # Number of update rows in this segment. Retained so a history total is a
    # metadata sum instead of a full scan of every archived object. NULL on
    # segments written before this field existed; they are counted lazily.
    row_count = fields.IntField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_update_archives"
        unique_together = (("document", "from_update_id", "to_update_id"),)
        indexes = (("document", "from_update_id"),)


class ProjectDocumentVersionMarker(models.Model):
    """A named bookmark on the operation log, not a copy of the document."""

    id = fields.UUIDField(primary_key=True)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="version_markers",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]

    through_update_id = fields.BigIntField()
    checkpoint: fields.ForeignKeyRelation[ProjectDocumentCheckpoint] | None = (
        fields.ForeignKeyField(
            "models.ProjectDocumentCheckpoint",
            related_name="markers",
            on_delete=fields.SET_NULL,
            null=True,
        )
    )
    checkpoint_id: UUID | None  # type: ignore[assignment]

    name = fields.CharField(max_length=255, default="")
    created_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="created_document_version_markers",
        on_delete=fields.SET_NULL,
        null=True,
    )
    created_by_id: UUID | None  # type: ignore[assignment]
    restored_from: fields.ForeignKeyRelation["ProjectDocumentVersionMarker"] | None = (
        fields.ForeignKeyField(
            "models.ProjectDocumentVersionMarker",
            related_name="restores",
            on_delete=fields.SET_NULL,
            null=True,
        )
    )
    restored_from_id: UUID | None  # type: ignore[assignment]
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_version_markers"
        indexes = (("document", "through_update_id"),)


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


class ProjectDocumentAgentTask(models.Model):
    """One explicit document-agent run started from an inline mention.

    The task is the durable identity shared by the editor block, the AgentRun
    and the chat conversation. ``operation_id`` is the client's retry key:
    ``(document, operation_id)`` is unique, so retransmitting the same explicit
    Run action returns this row instead of executing again. The snapshot is
    frozen at creation and every read tool serves only from it.
    """

    id = fields.UUIDField(primary_key=True, default=uuid4)

    document: fields.ForeignKeyRelation[ProjectDocument] = fields.ForeignKeyField(
        "models.ProjectDocument",
        related_name="agent_tasks",
        on_delete=fields.CASCADE,
    )
    document_id: UUID  # type: ignore[assignment]
    project: fields.ForeignKeyRelation[Project] = fields.ForeignKeyField(
        "models.Project",
        related_name="document_agent_tasks",
        on_delete=fields.CASCADE,
    )
    project_id: UUID  # type: ignore[assignment]
    team_id = fields.UUIDField()

    operation_id = fields.UUIDField()
    mention_id = fields.UUIDField()
    block_id = fields.CharField(max_length=128)
    anchor_block_id = fields.CharField(max_length=128, null=True)
    parent_task_id = fields.UUIDField(null=True)

    # Agent is not a FK: deleting an agent must not silently delete the
    # document's audit trail or the conversation pointer.
    agent_id = fields.UUIDField()
    initiator: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="document_agent_tasks",
        on_delete=fields.SET_NULL,
        null=True,
    )
    initiator_id: UUID | None  # type: ignore[assignment]

    conversation_id = fields.UUIDField(null=True)
    run_id = fields.UUIDField(null=True)

    instruction = fields.TextField()
    # queued -> submitted -> terminal states are derived from the AgentRun.
    # Kept only to describe the crash window before a run row is linked.
    state = fields.CharField(max_length=16, default="queued")
    error_code = fields.CharField(max_length=64, null=True)

    snapshot_title = fields.CharField(max_length=255, default="")
    snapshot_update_id = fields.BigIntField(null=True)
    snapshot_hash = fields.CharField(max_length=64)
    snapshot_blocks = fields.JSONField(default=list)  # type: ignore[assignment]

    # Final answer, copied from the canonical message when the run completes.
    # Kept on the task so deleting/editing the chat conversation cannot forge
    # or silently change the document block's saved result.
    result_text = fields.TextField(null=True)

    read_calls = fields.IntField(default=0)
    read_blocks = fields.IntField(default=0)
    read_chars = fields.IntField(default=0)
    read_truncated = fields.BooleanField(default=False)

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "project_document_agent_tasks"
        indexes = (
            ("document", "created_at"),
            ("conversation_id",),
            ("run_id",),
        )


class ProjectDocumentAgentAsset(models.Model):
    """A document snapshot resource exposed to exactly one agent run.

    The binding is the authorization provenance for an ``AssetScopeRef`` that
    was created on demand by a document task. A conversation-scoped ref alone
    outlives the run and must never keep granting access after the document,
    the resource or the initiator's access changes, so every ref resolution
    revalidates the binding against the current run and snapshot.
    """

    id = fields.UUIDField(primary_key=True, default=uuid4)

    task: fields.ForeignKeyRelation[ProjectDocumentAgentTask] = fields.ForeignKeyField(
        "models.ProjectDocumentAgentTask",
        related_name="asset_bindings",
        on_delete=fields.CASCADE,
    )
    task_id: UUID  # type: ignore[assignment]
    run_id = fields.UUIDField()

    document_id = fields.UUIDField()
    project_id = fields.UUIDField()
    block_id = fields.CharField(max_length=128)

    scope_ref: fields.ForeignKeyRelation["AssetScopeRef"] = fields.ForeignKeyField(
        "models.AssetScopeRef",
        related_name="document_agent_bindings",
        on_delete=fields.CASCADE,
    )
    scope_ref_id: UUID  # type: ignore[assignment]
    scope_type = fields.CharEnumField(AssetScopeType, max_length=32)
    scope_id = fields.UUIDField()
    ref = fields.CharField(max_length=4)

    asset: fields.ForeignKeyRelation["Asset"] = fields.ForeignKeyField(
        "models.Asset",
        related_name="document_agent_bindings",
        on_delete=fields.CASCADE,
    )
    asset_id: UUID  # type: ignore[assignment]
    # Frozen when the binding is created. A later byte change must not be
    # served under the snapshot's authorization.
    asset_checksum = fields.CharField(max_length=64)
    snapshot_hash = fields.CharField(max_length=64)

    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_agent_assets"
        unique_together = (("task", "block_id", "asset"),)
        indexes = (
            ("scope_type", "scope_id", "ref"),
            ("run_id",),
            ("document_id",),
        )


class ProjectDocumentAgentArtifact(models.Model):
    """A newly generated output promoted into the project from one run.

    The project copy in ``asset`` is created by the backend so purging it can
    never delete the conversation's generated Asset. ``origin_asset`` records
    the exact run output the copy came from and makes repeated processing
    idempotent; it is never an authorization source. ``run_id`` is the exact
    AgentRun, never the conversation, because follow-up runs reuse it.
    """

    id = fields.UUIDField(primary_key=True, default=uuid4)

    task: fields.ForeignKeyRelation[ProjectDocumentAgentTask] = fields.ForeignKeyField(
        "models.ProjectDocumentAgentTask",
        related_name="output_artifacts",
        on_delete=fields.CASCADE,
    )
    task_id: UUID  # type: ignore[assignment]
    run_id = fields.UUIDField()
    document_id = fields.UUIDField()
    project_id = fields.UUIDField()
    team_id = fields.UUIDField()

    # The run-generated asset id is durable provenance only. It deliberately
    # has no FK: deleting/purging the conversation Asset must not remove the
    # project result binding.
    origin_asset_id = fields.UUIDField()

    asset: fields.ForeignKeyRelation["Asset"] = fields.ForeignKeyField(
        "models.Asset",
        related_name="document_agent_artifact_links",
        on_delete=fields.CASCADE,
    )
    asset_id: UUID  # type: ignore[assignment]

    source = fields.CharEnumField(AssetSource, max_length=32)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_agent_artifacts"
        unique_together = (("task", "origin_asset_id"),)
        indexes = (
            ("run_id",),
            ("project_id", "document_id"),
        )


class ProjectDocumentAgentPendingVideo(models.Model):
    """A provider video task that outlived the document agent run.

    The provider task id and the *resolved* model UUID are pinned when the
    generation request returns pending. Recovery must poll the same provider
    model even if the agent default changes later; ``response.model`` is a
    provider-side name, never a database identity.

    ``status`` is the only block-visible state (``pending``/``failed``). A
    successful promotion deletes the row so the result block stops listing it.
    The lease fields implement a CAS claim: only the worker holding
    ``lease_token`` may finalize the row.
    """

    id = fields.UUIDField(primary_key=True, default=uuid4)

    task: fields.ForeignKeyRelation[ProjectDocumentAgentTask] = fields.ForeignKeyField(
        "models.ProjectDocumentAgentTask",
        related_name="pending_videos",
        on_delete=fields.CASCADE,
    )
    task_id: UUID  # type: ignore[assignment]
    run_id = fields.UUIDField()
    document_id = fields.UUIDField()
    project_id = fields.UUIDField()
    team_id = fields.UUIDField()
    conversation_id = fields.UUIDField()

    provider_task_id = fields.CharField(max_length=255)
    model_id = fields.UUIDField()
    model_provider = fields.CharField(max_length=64)
    response_model = fields.CharField(max_length=255, null=True)

    status = fields.CharField(max_length=16, default="pending")
    error = fields.TextField(null=True)
    # Frozen at submit so every retry writes the same deterministic object key,
    # even if a later poll reports a different content type.
    file_extension = fields.CharField(max_length=16, default=".mp4")

    lease_token = fields.UUIDField(null=True)
    lease_until = fields.DatetimeField(null=True)
    attempts = fields.IntField(default=0)
    deadline_at = fields.DatetimeField()
    # Due time for the next provider poll. Ordering by this keeps a batch of
    # slow generations from starving later rows indefinitely.
    next_poll_at = fields.DatetimeField(null=True)

    # Set before promotion so a crash after artifact commit is recognized
    # instead of downloading the provider result again.
    origin_asset: fields.ForeignKeyRelation["Asset"] | None = fields.ForeignKeyField(
        "models.Asset",
        related_name="document_pending_video_origins",
        on_delete=fields.SET_NULL,
        null=True,
    )
    origin_asset_id: UUID | None  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "project_document_agent_pending_videos"
        unique_together = (("task", "model_id", "provider_task_id"),)
        indexes = (
            ("status", "lease_until"),
            ("task", "created_at"),
            ("run_id",),
        )


class TodoStatus(str, Enum):
    """Lifecycle state of one Colsland todo."""

    BACKLOG = "backlog"
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"
    CANCELLED = "cancelled"


class TodoPriority(str, Enum):
    NONE = "none"
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Todo(models.Model):
    """One personal task, optionally bound to a project.

    The creator owns the task; the assignee is an optional member currently
    expected to do the work. A task with no project is personal and has no
    team; a project-bound task belongs to that project's team. A subtask has a
    nullable parent and inherits the parent's team, assignee and project; the
    API enforces the single-level nesting rule and cascades parent changes.

    Existing rows keep their assignee. New rows may be assigned during
    creation or start unassigned while the creator decides who does the work.
    Assignment is permission-checked either way. When an owner account is
    deleted the task remains under its project/team policy (a personal task
    becomes visible only to system administrators) instead of being reassigned
    to someone who never accepted it.
    """

    id = fields.UUIDField(primary_key=True, default=uuid4)

    team: fields.ForeignKeyRelation["Team"] | None = fields.ForeignKeyField(
        "models.Team",
        related_name="todos",
        on_delete=fields.CASCADE,
        null=True,
    )
    team_id: UUID | None  # type: ignore[assignment]

    assignee: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="assigned_todos",
        on_delete=fields.CASCADE,
        null=True,
    )
    assignee_id: UUID | None  # type: ignore[assignment]

    created_by: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="created_todos",
        on_delete=fields.SET_NULL,
        null=True,
    )
    created_by_id: UUID | None  # type: ignore[assignment]

    # Optional project association. A deleted project must never grant or
    # retain project visibility; serialization re-checks the canonical policy.
    project: fields.ForeignKeyRelation[Project] | None = fields.ForeignKeyField(
        "models.Project",
        related_name="todos",
        on_delete=fields.SET_NULL,
        null=True,
    )
    project_id: UUID | None  # type: ignore[assignment]

    parent: fields.ForeignKeyRelation["Todo"] | None = fields.ForeignKeyField(
        "models.Todo",
        related_name="subtasks",
        on_delete=fields.CASCADE,
        null=True,
    )
    parent_id: UUID | None  # type: ignore[assignment]

    title = fields.CharField(max_length=255)
    description = fields.TextField(null=True)
    status = fields.CharField(max_length=20, default=TodoStatus.TODO.value)
    priority = fields.CharField(max_length=20, default=TodoPriority.NONE.value)
    due_date = fields.DateField(null=True)

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "todos"
        indexes = (
            ("team", "assignee", "updated_at"),
            ("team", "status"),
            ("project",),
            ("parent", "created_at"),
        )

    def __str__(self) -> str:
        return self.title


class TodoStatusEvent(models.Model):
    """One recorded status transition of a Colsland todo.

    Events are append-only. ``actor_name`` snapshots the username at write
    time so renaming or deleting a user never rewrites past history, while
    ``actor_id`` keeps a live link for auditing. Tasks created before this
    table existed keep an empty history; they are never backfilled.
    """

    id = fields.UUIDField(primary_key=True, default=uuid4)

    todo: fields.ForeignKeyRelation[Todo] = fields.ForeignKeyField(
        "models.Todo",
        related_name="status_events",
        on_delete=fields.CASCADE,
    )
    todo_id: UUID  # type: ignore[assignment]

    previous_status = fields.CharField(max_length=20, null=True)
    status = fields.CharField(max_length=20)

    actor: fields.ForeignKeyRelation["User"] | None = fields.ForeignKeyField(
        "models.User",
        related_name="todo_status_events",
        on_delete=fields.SET_NULL,
        null=True,
    )
    actor_id: UUID | None  # type: ignore[assignment]
    actor_name = fields.CharField(max_length=50)

    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "todo_status_events"
        # The detail timeline always reads one task newest-first, with the id
        # as a deterministic tie-breaker for equal timestamps.
        indexes = (("todo", "created_at", "id"),)


class ProjectDocumentAgentRead(models.Model):
    """One read-only snapshot tool call, retained for task audit."""

    id = fields.UUIDField(primary_key=True, default=uuid4)

    task: fields.ForeignKeyRelation[ProjectDocumentAgentTask] = fields.ForeignKeyField(
        "models.ProjectDocumentAgentTask",
        related_name="reads",
        on_delete=fields.CASCADE,
    )
    task_id: UUID  # type: ignore[assignment]

    tool_name = fields.CharField(max_length=32)
    block_ids = fields.JSONField(default=list)  # type: ignore[assignment]
    chars = fields.IntField(default=0)
    snapshot_update_id = fields.BigIntField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "project_document_agent_reads"
        indexes = (("task", "created_at"),)


class ColslandBot(models.Model):
    """1:1 binding between a user and their personal Colsland Bot agent."""

    id = fields.UUIDField(primary_key=True, default=uuid4)

    user: fields.OneToOneRelation["User"] = fields.OneToOneField(
        "models.User",
        related_name="colsland_bot",
        on_delete=fields.CASCADE,
    )
    user_id: UUID  # type: ignore[assignment]

    agent: fields.OneToOneRelation["Agent"] = fields.OneToOneField(
        "models.Agent",
        related_name="colsland_bot",
        on_delete=fields.RESTRICT,
    )
    agent_id: UUID  # type: ignore[assignment]

    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "colsland_bots"
