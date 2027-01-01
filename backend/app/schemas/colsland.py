"""Schemas for the Colsland project workspace."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DEFAULT_PROJECT_ROLE = "editor"

PROJECT_ROLE_VALUES = frozenset({"owner", "editor", "viewer"})


class ProjectCreate(BaseModel):
    team_id: UUID
    name: str = Field(min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    icon: Optional[str] = Field(default=None, max_length=500)
    member_ids: list[UUID] = Field(default_factory=list)
    # None means "auto-add all available team agents"; [] means none.
    agent_ids: Optional[list[UUID]] = None


class ProjectCustomProperty(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    key: str = Field(min_length=1, max_length=50)
    type: Literal["text", "date", "tags"] = "text"
    value: Optional[str | list[str]] = None

    @model_validator(mode="after")
    def validate_value(self) -> "ProjectCustomProperty":
        self.key = self.key.strip()
        if not self.key:
            raise ValueError("Property key must not be blank")
        if self.type == "tags":
            if self.value is None:
                self.value = []
            elif not isinstance(self.value, list):
                raise ValueError("Tags property value must be a list of strings")
            else:
                self.value = [
                    item.strip()
                    for item in self.value
                    if isinstance(item, str) and item.strip()
                ]
        elif self.value is not None and not isinstance(self.value, str):
            raise ValueError("Text and date property values must be strings")
        return self


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)
    icon: Optional[str] = Field(default=None, max_length=500)
    custom_properties: Optional[list[ProjectCustomProperty]] = Field(
        default=None, max_length=50
    )
    expected_updated_at: Optional[datetime] = None

    @model_validator(mode="after")
    def validate_unique_property_ids(self) -> "ProjectUpdate":
        if self.custom_properties is not None:
            seen: set[str] = set()
            for prop in self.custom_properties:
                if prop.id in seen:
                    raise ValueError(f"Duplicate custom property id: {prop.id}")
                seen.add(prop.id)
        return self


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
    still open documents whose persisted Yjs state (or pre-bootstrap snapshot)
    only uses the original schema, but must never receive a ticket for a
    document that already contains mentions, Agent nodes or formulas.
    """

    mention_schema: bool = False
    agent_task_schema: bool = False
    math_schema: bool = False


class ProjectDocumentCollabTicket(BaseModel):
    ticket: str
    room: str
    can_edit: bool
    bootstrap_required: bool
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
    custom_properties: list[ProjectCustomProperty] = Field(default_factory=list)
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
    source: str = "project"
    source_document_id: Optional[UUID] = None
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


class ProjectDocumentAgentTaskCreate(BaseModel):
    """Explicit Run action for an agent mention in a document."""

    agent_id: UUID
    # ``result_block_id`` is the BlockNote block id the client will insert for
    # the answer. ``block_id`` is accepted as the earlier name; at least one
    # must be present and both map to the same durable column.
    result_block_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    block_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    mention_id: UUID
    instruction: str = Field(min_length=1, max_length=16000)
    anchor_block_id: Optional[str] = Field(default=None, max_length=128)
    parent_task_id: Optional[UUID] = None

    @model_validator(mode="after")
    def validate_result_block(self) -> "ProjectDocumentAgentTaskCreate":
        if not (self.result_block_id or self.block_id):
            raise ValueError("result_block_id or block_id is required")
        return self


class ProjectDocumentAgentTaskArtifactOut(BaseModel):
    """Safe project-linked output metadata; media resolves through the project API."""

    asset_id: UUID
    name: str
    content_type: str
    size: int = Field(ge=0)


class ProjectDocumentAgentTaskPendingVideoOut(BaseModel):
    """One durable video task still waiting to become a project artifact."""

    id: str
    status: Literal["pending", "failed"]
    error: Optional[str] = None


class ProjectDocumentAgentTaskResultOut(BaseModel):
    # Empty is valid when the run produced only project artifacts.
    text: str
    format: Literal["markdown"] = "markdown"
    artifacts: list[ProjectDocumentAgentTaskArtifactOut] = Field(default_factory=list)
    pending_videos: list[ProjectDocumentAgentTaskPendingVideoOut] = Field(
        default_factory=list
    )


class ProjectDocumentAgentTaskReadingPositionOut(BaseModel):
    block_id: str
    # First line / short preview from the frozen snapshot, never tool output.
    title: Optional[str] = None
    chars: Optional[int] = None


class ProjectDocumentAgentTaskReadingOut(BaseModel):
    calls: int = 0
    blocks: int = 0
    chars: int = 0
    truncated: bool = False
    # Which document positions were read, in first-read order. Visible only
    # through the document-authorized task detail projection.
    locations: list[ProjectDocumentAgentTaskReadingPositionOut] = Field(
        default_factory=list
    )
    locations_truncated: bool = False


class ProjectDocumentAgentTaskOut(BaseModel):
    id: UUID
    status: Literal[
        "queued",
        "running",
        "waiting_input",
        "waiting_approval",
        "cancelling",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
    ]
    instruction: str
    agent_id: UUID
    agent_name: Optional[str] = None
    agent_icon: Optional[str] = None
    # Display name of the caller who started the run. Null once that user no
    # longer exists; the projection never exposes email or account details.
    initiator_username: Optional[str] = None
    initiator_id: Optional[UUID] = None
    result: Optional[ProjectDocumentAgentTaskResultOut] = None
    reading: Optional[ProjectDocumentAgentTaskReadingOut] = None
    error_code: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    can_view_chat: bool
    can_manage: bool
    # Stable block navigation ids; safe for every document reader.
    anchor_block_id: Optional[str] = None
    result_block_id: Optional[str] = None
    parent_task_id: Optional[UUID] = None
    # Only populated when ``can_view_chat`` is true.
    conversation_id: Optional[UUID] = None


class ProjectDocumentAgentTaskStartOut(BaseModel):
    task_id: UUID
    status: str
    conversation_id: Optional[UUID] = None
    result_block_id: Optional[str] = None


class ProjectDocumentAgentTaskCancelOut(BaseModel):
    task_id: UUID
    status: str


TodoStatusValue = Literal[
    "backlog",
    "todo",
    "in_progress",
    "blocked",
    "done",
    "cancelled",
]
TodoPriorityValue = Literal["none", "low", "normal", "high", "urgent"]

TODO_STATUS_VALUES: tuple[str, ...] = (
    "backlog",
    "todo",
    "in_progress",
    "blocked",
    "done",
    "cancelled",
)
TODO_PRIORITY_VALUES: tuple[str, ...] = ("none", "low", "normal", "high", "urgent")


class TodoCreate(BaseModel):
    """New task fields.

    The creator is always the caller. ``assignee_id`` optionally assigns the
    new task during creation and is validated with the same eligibility rules
    as a later reassignment; omitting it leaves the task unassigned. A subtask
    inherits its parent's assignee and may not name one.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    status: TodoStatusValue = "todo"
    priority: TodoPriorityValue = "none"
    due_date: Optional[date] = None
    project_id: Optional[UUID] = None
    parent_id: Optional[UUID] = None
    assignee_id: Optional[UUID] = None


class TodoUpdate(BaseModel):
    """Allowed task changes.

    ``project_id`` and ``assignee_id`` are accepted by the schema so the
    endpoint can distinguish "not supplied" from "clear" and reject them
    atomically for callers who may not change ownership fields. Unknown fields
    are rejected outright.
    """

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    status: Optional[TodoStatusValue] = None
    priority: Optional[TodoPriorityValue] = None
    due_date: Optional[date] = None
    project_id: Optional[UUID] = None
    assignee_id: Optional[UUID] = None


class TodoMemberOut(BaseModel):
    id: UUID
    name: str
    avatar_url: Optional[str] = None


class TodoSubtaskCandidateOut(BaseModel):
    id: UUID
    title: str
    status: str


class TodoSubtaskAttach(BaseModel):
    """Attach one existing top-level task as a subtask."""

    model_config = ConfigDict(extra="forbid")

    todo_id: UUID


class TodoProjectOut(BaseModel):
    id: UUID
    name: str
    icon: Optional[str] = None
    team_id: UUID
    team_name: str


class TodoManagedTeamOut(BaseModel):
    id: UUID
    name: str


class TodoOut(BaseModel):
    id: UUID
    title: str
    description: Optional[str] = None
    status: str
    priority: str
    due_date: Optional[date] = None
    project_id: Optional[UUID] = None
    project_name: Optional[str] = None
    project_icon: Optional[str] = None
    assignee_id: Optional[UUID] = None
    assignee_name: Optional[str] = None
    created_by_id: Optional[UUID] = None
    created_by_name: Optional[str] = None
    assignee_avatar_url: Optional[str] = None
    created_by_avatar_url: Optional[str] = None
    parent_id: Optional[UUID] = None
    updated_at: datetime
    created_at: datetime
    can_edit: bool
    can_delete: bool
    can_assign: bool = False
    subtask_total: int = 0
    subtask_completed: int = 0


class TodoListOut(BaseModel):
    items: list[TodoOut] = Field(default_factory=list)
    members: list[TodoMemberOut] = Field(default_factory=list)
    projects: list[TodoProjectOut] = Field(default_factory=list)
    managed_teams: list[TodoManagedTeamOut] = Field(default_factory=list)
    can_view_team: bool = False
    can_view_system: bool = False
    has_tasks: bool = False


class TodoStatusHistoryOut(BaseModel):
    """One recorded status transition, newest-first in the API response."""

    id: UUID
    previous_status: Optional[str] = None
    status: str
    actor_name: str
    created_at: datetime


class ColslandBotOut(BaseModel):
    """Current user's managed 1:1 Colsland Bot metadata."""

    id: UUID
    agent_id: UUID
    conversation_id: Optional[UUID] = None
    name: str
    system_prompt: Optional[str] = None
    icon: Optional[str] = None
    avatar_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ColslandBotUpdate(BaseModel):
    """Owner-editable customization fields for the current user's Colsland Bot."""

    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    system_prompt: Optional[str] = Field(default=None, max_length=10000)
    avatar_asset_id: Optional[UUID] = None

    @model_validator(mode="after")
    def normalize_fields(self) -> "ColslandBotUpdate":
        if "name" in self.model_fields_set:
            if self.name is None or not self.name.strip():
                raise ValueError("Bot name must not be blank")
            self.name = self.name.strip()
        if self.system_prompt is not None:
            self.system_prompt = self.system_prompt.strip() or None
        return self


class BotActivityOut(BaseModel):
    """Serialized durable Colsland Bot background activity."""

    id: UUID
    user_id: UUID
    bot_conversation_id: UUID
    source_message_id: Optional[UUID] = None
    card_message_id: Optional[UUID] = None
    target_type: str
    target_id: Optional[UUID] = None
    worker_conversation_id: Optional[UUID] = None
    underlying_run_type: Optional[str] = None
    underlying_run_id: Optional[UUID] = None
    status: str
    kind: str
    title: str
    instruction_summary: Optional[str] = None
    progress_summary: Optional[str] = None
    result_summary: Optional[str] = None
    error_message: Optional[str] = None
    artifact_refs: list[dict[str, Any]] = Field(default_factory=list)
    batch_id: Optional[UUID] = None
    callback_status: str
    pending_interaction: Optional[dict[str, Any]] = None
    parent_activity_id: Optional[UUID] = None
    mediation_state: str = "none"
    auto_answer_count: int = 0
    mediation_history: list[dict[str, Any]] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class BotActivityListOut(BaseModel):
    """Paginated/bounded list of Bot activities."""

    items: list[BotActivityOut] = Field(default_factory=list)
    active_count: int = 0


class BotActivityDetailOut(BotActivityOut):
    """Detailed activity view including recent worker execution messages."""

    worker_messages: list[dict[str, Any]] = Field(default_factory=list)


class BotActivitySteerIn(BaseModel):
    """Follow-up correction or extra requirement sent to an existing activity."""

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=4000)


class BotScheduledEventCreateIn(BaseModel):
    """Create a one-shot or recurring proactive Bot scheduled event."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: Optional[UUID] = None
    title: str = Field(min_length=1, max_length=200)
    schedule_kind: Literal["once", "cron"] = "once"
    run_at: Optional[datetime] = None
    cron_expr: Optional[str] = Field(default=None, max_length=120)
    timezone: Optional[str] = Field(default=None, max_length=64)
    event_type: Literal["proactive.reminder", "proactive.task"] = "proactive.reminder"
    content: Optional[str] = Field(default=None, max_length=4000)
    instruction: Optional[str] = Field(default=None, max_length=4000)
    max_runs: Optional[int] = Field(default=None, ge=1)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)

    @field_validator("idempotency_key", mode="after")
    @classmethod
    def _normalize_idempotency_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return value.strip() or None


class BotScheduledEventOut(BaseModel):
    """Serialized durable Bot scheduled event."""

    id: UUID
    user_id: UUID
    bot_conversation_id: UUID
    schedule_kind: str
    run_at: Optional[datetime] = None
    cron_expr: Optional[str] = None
    timezone: str
    event_type: str
    title: str
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    run_count: int = 0
    max_runs: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class BotScheduledEventListOut(BaseModel):
    """List of durable Bot scheduled events."""

    items: list[BotScheduledEventOut] = Field(default_factory=list)
    total: int = 0


class BotTriggerCreateIn(BaseModel):
    """Create a persistent deterministic watch rule trigger."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: Optional[UUID] = None
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["rule", "script"] = "rule"
    schedule_mode: Literal["interval", "cron"] = "interval"
    interval_seconds: Optional[int] = Field(default=None, ge=60, le=2_592_000)
    cron_expr: Optional[str] = Field(default=None, max_length=120)
    timezone: Optional[str] = Field(default=None, max_length=64)
    rule_config: dict[str, Any]
    max_triggers: Optional[int] = Field(default=None, ge=1, le=10_000)
    cooldown_seconds: int = Field(default=0, ge=0, le=604_800)
    expires_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=128)
    dry_run: bool = True

    @field_validator("idempotency_key", mode="after")
    @classmethod
    def _normalize_trigger_idempotency_key(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return value.strip() or None


class BotTriggerDryRunIn(BaseModel):
    """Preview a deterministic watch rule without persisting or emitting."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="Watch Rule", max_length=200)
    kind: Literal["rule", "script"] = "rule"
    rule_config: dict[str, Any]
    prev_state: Optional[dict[str, Any]] = None


class BotTriggerDryRunOut(BaseModel):
    """Preview output returned by watch rule dry-run."""

    ok: bool = True
    would_emit: bool = False
    is_baseline: bool = False
    rendered_title: str = ""
    rendered_body: str = ""
    diff: dict[str, Any] = Field(default_factory=dict)
    next_state: dict[str, Any] = Field(default_factory=dict)
    extracted_preview: Any = None


class BotTriggerOut(BaseModel):
    """Serialized durable Bot watch rule trigger (sensitive headers redacted)."""

    id: UUID
    user_id: UUID
    bot_conversation_id: UUID
    title: str
    kind: str
    schedule_mode: str
    interval_seconds: Optional[int] = None
    cron_expr: Optional[str] = None
    timezone: str
    rule_config: dict[str, Any] = Field(default_factory=dict)
    delivery_mode: str
    status: str
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    last_triggered_at: Optional[datetime] = None
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    run_count: int = 0
    trigger_count: int = 0
    max_triggers: Optional[int] = None
    consecutive_failures: int = 0
    cooldown_seconds: int = 0
    expires_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class BotTriggerListOut(BaseModel):
    """List of durable Bot watch rule triggers."""

    items: list[BotTriggerOut] = Field(default_factory=list)
    total: int = 0
