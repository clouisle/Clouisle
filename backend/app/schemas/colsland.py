"""Schemas for the Colsland project workspace."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_PROJECT_ROLE = "editor"

PROJECT_ROLE_VALUES = frozenset({"owner", "editor", "viewer"})


class ProjectCreate(BaseModel):
    team_id: UUID
    name: str = Field(min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    icon: Optional[str] = Field(default=None, max_length=50)
    member_ids: list[UUID] = Field(default_factory=list)
    # None means "auto-add all available team agents"; [] means none.
    agent_ids: Optional[list[UUID]] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    icon: Optional[str] = Field(default=None, max_length=50)


class ProjectDeleteRequest(BaseModel):
    confirm_name: str


class ProjectMemberAdd(BaseModel):
    user_ids: list[UUID] = Field(min_length=1)
    role: str = DEFAULT_PROJECT_ROLE


class ProjectMemberUpdate(BaseModel):
    role: str


class ProjectAgentAdd(BaseModel):
    agent_ids: list[UUID] = Field(min_length=1)


class ProjectFolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    parent_id: Optional[UUID] = None


class ProjectFolderUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    parent_id: Optional[UUID] = None


class ProjectAssetMove(BaseModel):
    folder_id: Optional[UUID]


class ProjectAssetImportUrl(BaseModel):
    url: str = Field(min_length=1, max_length=4000)


class ProjectDocumentCreate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    folder_id: Optional[UUID] = None


class ProjectDocumentMove(BaseModel):
    folder_id: Optional[UUID]


class ProjectDocumentUpdate(BaseModel):
    """Derived snapshot write.

    ``content`` and ``title`` refresh the materialized snapshot used by list,
    export and API consumers. ``revision`` is accepted for backward
    compatibility only and ignored: the authoritative document body lives in
    the Yjs update log.
    """

    title: Optional[str] = Field(default=None, max_length=255)
    content: Optional[list[dict[str, Any]]] = None
    revision: Optional[int] = Field(default=None, ge=0)


class ProjectDocumentCollabTicketRequest(BaseModel):
    """Collaboration schema capabilities the requesting client understands.

    Requests that omit this body (or the field) are legacy clients. They may
    still open documents whose persisted Yjs state has no inline ``mention``
    nodes, but must never receive a ticket for a document that has one.
    """

    mention_schema: bool = False


class ProjectDocumentCollabTicket(BaseModel):
    ticket: str
    room: str
    can_edit: bool
    bootstrap_required: bool
    mentions_enabled: bool = False
    expires_in: int


class UserBrief(BaseModel):
    id: UUID
    username: str
    email: str
    avatar_url: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class TeamBrief(BaseModel):
    id: UUID
    name: str

    model_config = ConfigDict(from_attributes=True)


class ProjectOut(BaseModel):
    id: UUID
    team: TeamBrief
    name: str
    description: Optional[str] = None
    icon: Optional[str] = None
    my_role: str
    member_count: int = 0
    agent_count: int = 0
    document_count: int = 0
    asset_count: int = 0
    created_by: Optional[UserBrief] = None
    created_at: datetime
    updated_at: datetime


class ProjectMemberOut(BaseModel):
    id: UUID
    user_id: UUID
    username: str
    email: str
    avatar_url: Optional[str] = None
    role: str
    joined_at: datetime


class ProjectAgentOut(BaseModel):
    id: UUID
    agent_id: UUID
    name: str
    description: Optional[str] = None
    avatar_url: Optional[str] = None
    icon: Optional[str] = None
    status: str
    visibility: str
    created_at: datetime


class AvailableAgentOut(BaseModel):
    id: UUID
    name: str
    description: Optional[str] = None
    avatar_url: Optional[str] = None
    icon: Optional[str] = None
    status: str
    visibility: str


class ProjectDetailOut(ProjectOut):
    can_manage_trash: bool = False
    members: list[ProjectMemberOut] = Field(default_factory=list)
    agents: list[ProjectAgentOut] = Field(default_factory=list)


class ProjectFolderOut(BaseModel):
    id: UUID
    project_id: UUID
    parent_id: Optional[UUID] = None
    name: str
    asset_count: int = 0
    created_at: datetime
    updated_at: datetime


class ProjectAssetOut(BaseModel):
    id: UUID
    asset_id: UUID
    folder_id: Optional[UUID] = None
    url: str
    original_name: str
    content_type: str
    size: int
    added_by: Optional[UserBrief] = None
    created_at: datetime


class ProjectDocumentOut(BaseModel):
    id: UUID
    project_id: UUID
    folder_id: Optional[UUID] = None
    title: str
    content: list[dict[str, Any]]
    content_version: int
    revision: int
    created_by: Optional[UserBrief] = None
    updated_by: Optional[UserBrief] = None
    created_at: datetime
    updated_at: datetime


class ProjectDocumentSummaryOut(BaseModel):
    id: UUID
    project_id: UUID
    folder_id: Optional[UUID] = None
    title: str
    revision: int
    created_by: Optional[UserBrief] = None
    updated_by: Optional[UserBrief] = None
    created_at: datetime
    updated_at: datetime


class ProjectDocumentMentionCandidateOut(BaseModel):
    """A project member eligible to be @mentioned in a document."""

    id: UUID
    username: str
    avatar_url: Optional[str] = None


class ProjectDocumentMentionCandidatePageOut(BaseModel):
    items: list[ProjectDocumentMentionCandidateOut] = Field(default_factory=list)
    next_cursor: Optional[str] = None


class ProjectDocumentMentionNotificationSignal(BaseModel):
    """Client signal for one pending document mention notification.

    ``activity`` is sent while the author keeps editing the mention's block;
    ``release`` is sent after the same-socket durability barrier acknowledged
    that every preceding edit (including delete sets) was persisted.
    """

    signal: Literal["activity", "release"]


class ProjectDocumentMentionNotificationOut(BaseModel):
    status: str
    notify_at: datetime
    max_notify_at: datetime


class ProjectDocumentHistoryEntry(BaseModel):
    """One update event from the append-only log.

    ``author`` is only populated when ``author_verified`` is true; legacy and
    sync-step rows are intentionally left unattributed.
    """

    id: int
    operation_id: Optional[str] = None
    author: Optional[UserBrief] = None
    author_verified: bool = False
    attribution: str = "unknown"
    source: str = "legacy"
    client_id: Optional[int] = None
    client_ids: list[int] = Field(default_factory=list)
    update_sha256: Optional[str] = None
    operation_conflict: bool = False
    # Client-declared editing session, stable across hot and archived rows.
    # ``None`` for legacy rows, sync replies and unattributed updates.
    operation_group_id: Optional[str] = None
    byte_size: int = 0
    created_at: datetime


class ProjectDocumentHistoryUpdate(ProjectDocumentHistoryEntry):
    """One replayable update event, ``update`` is standard base64."""

    update: str


class ProjectDocumentHistoryUpdatePage(BaseModel):
    items: list[ProjectDocumentHistoryUpdate]
    has_more: bool
    next_after_id: int
    through_update_id: int
    missing_ranges: list[dict[str, int]] = Field(default_factory=list)


class ProjectDocumentVersionMarkerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    through_update_id: Optional[int] = Field(default=None, ge=0)


class ProjectDocumentVersionMarkerUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class ProjectDocumentVersionMarkerOut(BaseModel):
    id: UUID
    document_id: UUID
    through_update_id: int
    checkpoint_id: Optional[UUID] = None
    name: str
    created_by: Optional[UserBrief] = None
    restored_from_id: Optional[UUID] = None
    created_at: datetime


class ProjectDocumentRestoreRequest(BaseModel):
    through_update_id: int = Field(ge=0)
    marker_id: Optional[UUID] = None
