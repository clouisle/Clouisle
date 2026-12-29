"""
Agent schemas for API request/response.
"""

from enum import Enum
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.utils.tool_output import unwrap_persisted_display

_PROVIDER_TOOL_CALL_METADATA = frozenset({"provider_id", "thought_signature"})


def public_tool_calls(
    tool_calls: list[dict[str, Any]] | None,
) -> list[dict[str, Any]] | None:
    """Strip opaque provider metadata from tool calls leaving the API.

    Persisted history keeps the fields so a resumed provider call can replay
    them; they are an internal transport detail, never client payload.
    """
    if not tool_calls:
        return tool_calls
    cleaned: list[dict[str, Any]] = []
    for call in tool_calls:
        if isinstance(call, dict) and _PROVIDER_TOOL_CALL_METADATA.intersection(call):
            call = {
                key: value
                for key, value in call.items()
                if key not in _PROVIDER_TOOL_CALL_METADATA
            }
        cleaned.append(call)
    return cleaned


# ============ Enums ============


class AgentStatus:
    """Agent status constants"""

    DRAFT = "draft"
    PUBLISHED = "published"


class AgentVisibility:
    """Agent visibility constants"""

    PRIVATE = "private"
    TEAM = "team"


class RAGMode:
    """RAG retrieval mode constants"""

    OFF = "off"  # No RAG
    AUTO = "auto"  # Traditional RAG: auto retrieve
    AGENTIC = "agentic"  # Agentic RAG: agent decides


class MessageRole:
    """Message role constants"""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class MessageRoundRole:
    """Round-level semantic role constants"""

    USER_INPUT = "user_input"
    ASSISTANT_FINAL = "assistant_final"
    ASSISTANT_STEP = "assistant_step"
    TOOL_RESULT = "tool_result"


# ============ Shared Schemas ============


class MemoryConfig(BaseModel):
    """Memory configuration schema with validation"""

    max_memories_per_retrieval: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum number of memories to retrieve per query (1-50)",
    )
    auto_extract: bool = Field(
        default=True,
        description="Automatically extract and save memories from conversations",
    )
    importance_threshold: Literal["low", "medium", "high"] = Field(
        default="medium",
        description="Minimum importance level for auto-extracted memories",
    )


class ContextCompressionConfig(BaseModel):
    """Context compression configuration schema with validation.

    Compression is always enabled for agent runs; only the summary budget and
    SSE progress reporting are configurable.
    """

    summary_max_tokens: int = Field(
        default=1000,
        ge=128,
        le=8000,
        description="Target token budget for the generated context summary",
    )
    emit_sse_events: bool = Field(
        default=True,
        description="Emit streaming compression SSE events when summarization is applied",
    )


class ImageGenerationConfig(BaseModel):
    """Agent image generation configuration"""

    default_model_ref: str | None = Field(
        default=None,
        description="Default image model reference (model UUID)",
    )
    default_width: int = Field(
        default=1024,
        ge=256,
        le=4096,
        description="Default generated image width",
    )
    default_height: int = Field(
        default=1024,
        ge=256,
        le=4096,
        description="Default generated image height",
    )
    max_images: int = Field(
        default=4,
        ge=1,
        le=10,
        description="Maximum number of images per tool call",
    )
    allow_reference_images: bool = Field(
        default=True,
        description="Allow reference images for edit/reference generation flows",
    )
    allowed_providers: list[str] = Field(
        default_factory=list,
        description="Optional allowlist of providers for image generation",
    )
    require_confirmation: bool = Field(
        default=False,
        description="Whether generation should require explicit confirmation before execution",
    )


class VideoGenerationConfig(BaseModel):
    """Agent video generation configuration"""

    default_model_ref: str | None = Field(
        default=None,
        description="Default video model reference (model UUID)",
    )
    default_duration: float = Field(
        default=5.0,
        ge=1.0,
        le=30.0,
        description="Default generated video duration in seconds",
    )
    max_duration: float = Field(
        default=10.0,
        ge=1.0,
        le=30.0,
        description="Maximum video duration per tool call",
    )
    default_aspect_ratio: str = Field(
        default="16:9",
        description="Default video aspect ratio",
    )
    poll_interval_ms: int = Field(
        default=3000,
        ge=500,
        le=30000,
        description="Polling interval for provider video task status",
    )
    poll_timeout_s: int = Field(
        default=120,
        ge=5,
        le=600,
        description="Maximum synchronous polling time before returning pending",
    )
    allowed_providers: list[str] = Field(
        default_factory=list,
        description="Optional allowlist of providers for video generation",
    )
    require_confirmation: bool = Field(
        default=False,
        description="Whether generation should require explicit confirmation before execution",
    )


class CreatorInfo(BaseModel):
    """Creator user info"""

    id: UUID | None = None  # Allow None for deleted users
    username: str
    avatar_url: str | None = None

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_user(cls, user):
        """Create CreatorInfo from user, handling deleted users"""
        if user is None:
            return cls(id=None, username="Deleted User", avatar_url=None)
        return cls(id=user.id, username=user.username, avatar_url=user.avatar_url)


class TeamInfo(BaseModel):
    """Team info"""

    id: UUID
    name: str
    avatar_url: str | None = None

    model_config = ConfigDict(from_attributes=True)


class ModelInfo(BaseModel):
    """Model info for agent"""

    id: UUID
    name: str
    provider: str
    provider_display_name: str | None = None
    model_id: str

    model_config = ConfigDict(from_attributes=True)


class KnowledgeBaseInfo(BaseModel):
    """Knowledge base info for agent"""

    id: UUID
    name: str
    description: str | None = None
    icon: str | None = None
    document_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class ToolConfig(BaseModel):
    """Tool configuration"""

    type: str = Field(..., description="Tool type: builtin, custom, mcp, skill")
    name: str | None = Field(None, description="Tool name (for builtin/custom)")
    tool_id: str | None = Field(None, description="Tool ID (for custom tools)")
    server_id: str | None = Field(None, description="MCP server ID")
    skill_id: str | None = Field(None, description="Skill ID")
    config: dict[str, Any] | None = Field(None, description="Tool-specific config")
    connection_mode: str | None = Field(None, pattern="^(personal|team)$")
    connection_id: UUID | None = None
    require_approval: bool = Field(
        default=False,
        description="Require user confirmation before execution in chat",
    )

    @model_validator(mode="after")
    def restrict_web_search_config(self):
        if self.type == "builtin" and self.name == "web_search":
            config = self.config or {}
            if set(config) - {"engine"}:
                raise ValueError(
                    "Web search credentials and endpoint are managed by the site administrator"
                )
            engine = config.get("engine", "auto")
            if not isinstance(engine, str) or engine not in {
                "auto",
                "tavily",
                "bocha",
                "searxng",
                "deepseek",
            }:
                raise ValueError("Unsupported search engine")
            self.config = {"engine": engine}
        return self


class VariableDefinition(BaseModel):
    """Variable definition for agent"""

    name: str = Field(..., min_length=1, max_length=50)
    type: str = Field(
        default="text",
        description="Variable type: text, paragraph, select, number, checkbox",
    )
    label: str | None = Field(None, max_length=100, description="Display label")
    required: bool = Field(default=False)
    hidden: bool = Field(default=False, description="Hide from user input form")
    default: str | None = None
    description: str | None = None
    options: list[str] | None = Field(None, description="Options for select type")
    min: float | None = Field(None, description="Minimum value for number type")
    max: float | None = Field(None, description="Maximum value for number type")
    maxLength: int | None = Field(
        None, ge=1, description="Max length for text/paragraph type"
    )


class AgentKnowledgeBaseConfig(BaseModel):
    """Knowledge base configuration for agent"""

    knowledge_base_id: UUID
    retrieval_top_k: int = Field(default=5, ge=1, le=100)
    score_threshold: float = Field(default=0.3, ge=0, le=1)
    search_mode: str = Field(default="hybrid", pattern="^(vector|fulltext|hybrid)$")


class AttachmentConfig(BaseModel):
    """Attachment limits for an Agent."""

    max_file_size: int = Field(
        default=10 * 1024 * 1024,
        ge=1024,
        le=50 * 1024 * 1024,
        description="Maximum attachment size in bytes",
    )
    max_files: int = Field(
        default=5,
        ge=1,
        le=10,
        description="Maximum number of files per message",
    )
    allowed_extensions: list[str] = Field(
        default_factory=lambda: [
            ".pdf",
            ".docx",
            ".doc",
            ".pptx",
            ".ppt",
            ".xlsx",
            ".xls",
            ".txt",
            ".md",
            ".csv",
            ".json",
            ".html",
        ],
        description="Allowed file extensions",
    )


# ============ Agent Schemas ============


class AgentBase(BaseModel):
    """Base schema for agent"""

    name: str = Field(..., min_length=1, max_length=100, description="Agent name")
    description: str | None = Field(None, max_length=500, description="Description")
    icon: str | None = Field(None, max_length=500, description="Icon emoji or URL")


class AgentCreate(AgentBase):
    """Create agent request"""

    team_id: UUID = Field(..., description="Team ID")
    avatar_url: str | None = Field(None, max_length=500)
    model_id: UUID | None = Field(None, description="TeamModel ID")
    system_prompt: str | None = None
    max_iterations: int = Field(
        default=5, ge=1, le=200, description="Max tool call iterations"
    )
    hide_tool_calls: bool = Field(
        default=False, description="Hide tool call details in chat UI"
    )
    hide_message_actions: bool = Field(
        default=False, description="Hide token usage/speed stats in chat UI"
    )
    hide_reasoning: bool = Field(
        default=False, description="Hide reasoning/chain-of-thought in chat UI"
    )
    enable_citations: bool = Field(
        default=False, description="Enable source citations in chat"
    )
    hide_artifact_list: bool = Field(
        default=False, description="Hide generated artifact lists in chat UI"
    )
    tools_config: list[ToolConfig] = Field(default_factory=list)
    tools_credentials: dict[str, str] = Field(
        default_factory=dict, description="Tools credentials (API keys, tokens, etc.)"
    )

    @model_validator(mode="after")
    def reject_search_credentials(self):
        if {
            "TAVILY_API_KEY",
            "BOCHA_API_KEY",
            "SEARXNG_AUTH_TOKEN",
            "DEEPSEEK_API_KEY",
        } & self.tools_credentials.keys():
            raise ValueError(
                "Web search credentials are managed by the site administrator"
            )
        return self

    enable_attachments: bool = Field(
        default=False, description="Enable file and image attachments"
    )
    attachment_config: AttachmentConfig | None = Field(
        default=None, description="Attachment configuration"
    )
    enable_user_input_request: bool = Field(
        default=False, description="Enable the model-callable ask_user tool"
    )
    enable_memory: bool = Field(
        default=False,
        description="Enable memory to remember user information across conversations",
    )
    memory_config: MemoryConfig | None = Field(
        default=None,
        description="Memory configuration (max_memories_per_retrieval, auto_extract)",
    )
    context_compression_config: ContextCompressionConfig | None = Field(
        default=None,
        description="Context compression configuration",
    )
    enable_image_generation: bool = Field(
        default=False,
        description="Enable agent image generation tool",
    )
    image_generation_config: ImageGenerationConfig | None = Field(
        default=None,
        description="Agent image generation configuration",
    )
    enable_video_generation: bool = Field(
        default=False,
        description="Enable agent video generation tool",
    )
    video_generation_config: VideoGenerationConfig | None = Field(
        default=None,
        description="Agent video generation configuration",
    )
    rag_mode: str = Field(
        default=RAGMode.AGENTIC, description="RAG mode: off, auto, or agentic"
    )
    knowledge_base_configs: list[AgentKnowledgeBaseConfig] = Field(default_factory=list)
    variables: list[VariableDefinition] = Field(default_factory=list)
    opening_message: str | None = None
    suggested_questions: list[str] = Field(default_factory=list)
    powered_by_text: str | None = Field(
        default=None, max_length=200, description="Chat page footer attribution"
    )
    visibility: str = Field(default=AgentVisibility.PRIVATE)


class AgentUpdate(BaseModel):
    """Update agent request"""

    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    icon: str | None = Field(None, max_length=500)
    avatar_url: str | None = Field(None, max_length=500)
    model_id: UUID | None = None
    system_prompt: str | None = None
    max_iterations: int | None = Field(
        None, ge=1, le=200, description="Max tool call iterations"
    )
    hide_tool_calls: bool | None = None
    hide_message_actions: bool | None = None
    hide_reasoning: bool | None = None
    enable_citations: bool | None = None
    hide_artifact_list: bool | None = None
    tools_config: list[ToolConfig] | None = None
    tools_credentials: dict[str, str] | None = None

    @model_validator(mode="after")
    def reject_search_credentials(self):
        if (
            self.tools_credentials
            and {
                "TAVILY_API_KEY",
                "BOCHA_API_KEY",
                "SEARXNG_AUTH_TOKEN",
                "DEEPSEEK_API_KEY",
            }
            & self.tools_credentials.keys()
        ):
            raise ValueError(
                "Web search credentials are managed by the site administrator"
            )
        return self

    enable_attachments: bool | None = None
    attachment_config: AttachmentConfig | None = None
    enable_user_input_request: bool | None = None
    enable_memory: bool | None = None
    memory_config: MemoryConfig | None = None
    context_compression_config: ContextCompressionConfig | None = None
    enable_image_generation: bool | None = None
    image_generation_config: ImageGenerationConfig | None = None
    enable_video_generation: bool | None = None
    video_generation_config: VideoGenerationConfig | None = None
    rag_mode: str | None = Field(None, description="RAG mode: off, auto, or agentic")
    knowledge_base_configs: list[AgentKnowledgeBaseConfig] | None = None
    variables: list[VariableDefinition] | None = None
    opening_message: str | None = None
    suggested_questions: list[str] | None = None
    powered_by_text: str | None = Field(
        default=None, max_length=200, description="Chat page footer attribution"
    )
    visibility: str | None = None
    embed_config: dict[str, Any] | None = None


class AgentKnowledgeBaseOut(BaseModel):
    """Agent knowledge base association output"""

    id: UUID
    knowledge_base: KnowledgeBaseInfo
    retrieval_top_k: int
    score_threshold: float
    search_mode: str

    model_config = ConfigDict(from_attributes=True)


class AgentOut(AgentBase):
    """Agent response schema"""

    id: UUID
    team: TeamInfo
    avatar_url: str | None = None
    model_id: UUID | None = None
    model: ModelInfo | None = None
    input_modalities: list[str] = Field(default_factory=lambda: ["text"])
    system_prompt: str | None = None
    max_iterations: int = 5
    hide_tool_calls: bool = False
    hide_message_actions: bool = False
    hide_reasoning: bool = False
    enable_citations: bool = False
    hide_artifact_list: bool = False
    tools_config: list[ToolConfig] = []
    tools_credentials: dict[str, str] = {}
    enable_attachments: bool = False
    attachment_config: AttachmentConfig | None = None
    enable_user_input_request: bool = False
    enable_memory: bool = False
    memory_config: MemoryConfig | None = None
    context_compression_config: ContextCompressionConfig | None = None
    enable_image_generation: bool = False
    image_generation_config: ImageGenerationConfig | None = None
    enable_video_generation: bool = False
    video_generation_config: VideoGenerationConfig | None = None
    rag_mode: str = RAGMode.AGENTIC
    variables: list[VariableDefinition] = []
    opening_message: str | None = None
    suggested_questions: list[str] = []
    powered_by_text: str | None = None
    knowledge_bases: list[AgentKnowledgeBaseOut] = []
    embed_config: dict[str, Any] = {}
    status: str
    visibility: str
    conversation_count: int = 0
    message_count: int = 0
    created_by: CreatorInfo | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AgentPublicOut(BaseModel):
    """Public agent info for chat page (minimal info exposed)"""

    id: UUID
    name: str
    description: str | None = None
    icon: str | None = None
    avatar_url: str | None = None
    opening_message: str | None = None
    suggested_questions: list[str] = []
    powered_by_text: str | None = None
    input_modalities: list[str] = Field(default_factory=lambda: ["text"])
    variables: list[dict[str, Any]] = Field(default_factory=list)
    enable_attachments: bool = False
    attachment_config: dict[str, Any] | None = None
    hide_tool_calls: bool = False
    hide_message_actions: bool = False
    hide_reasoning: bool = False
    enable_citations: bool = False
    hide_artifact_list: bool = False
    created_by: CreatorInfo | None = None

    model_config = ConfigDict(from_attributes=True)


class EmbedAgentInfo(BaseModel):
    """Agent info for embed page (minimal, no auth-sensitive data)"""

    id: UUID
    name: str
    description: str | None = None
    icon: str | None = None
    avatar_url: str | None = None
    opening_message: str | None = None
    suggested_questions: list[str] = []
    variables: list[dict[str, Any]] = []
    enable_attachments: bool = False
    attachment_config: dict[str, Any] | None = None
    hide_tool_calls: bool = False
    hide_message_actions: bool = False
    hide_reasoning: bool = False
    enable_citations: bool = False
    hide_artifact_list: bool = False
    embed_config: dict[str, Any] = {}

    model_config = ConfigDict(from_attributes=True)


class AgentListOut(BaseModel):
    """Simplified agent for list view"""

    id: UUID
    name: str
    description: str | None = None
    icon: str | None = None
    avatar_url: str | None = None
    team: TeamInfo
    model: ModelInfo | None = None
    status: str
    visibility: str
    conversation_count: int = 0
    message_count: int = 0
    created_by: CreatorInfo | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ============ Conversation Schemas ============


class ConversationCreate(BaseModel):
    """Create conversation request (implicit, created on first message)"""

    variables: dict[str, Any] = Field(
        default_factory=dict, description="Variable values"
    )


class ConversationUpdate(BaseModel):
    """Update conversation request"""

    title: str | None = Field(None, min_length=1, max_length=200)


class ConversationDocumentSource(BaseModel):
    """Safe origin marker for a conversation started by a document agent task.

    A viewer who can no longer read the document gets ``available=False`` and
    no locator values, so a revoked document never leaks its title or path
    through chat history.
    """

    available: bool = False
    task_id: UUID | None = None
    project_id: UUID | None = None
    document_id: UUID | None = None
    document_title: str | None = None
    block_id: str | None = None


class ConversationOut(BaseModel):
    """Conversation response schema"""

    id: UUID
    agent_id: UUID
    agent_name: str | None = None
    agent_icon: str | None = None
    title: str | None = None
    variables: dict[str, Any] = {}
    message_count: int = 0
    token_usage: int = 0
    created_at: datetime
    updated_at: datetime
    document_source: ConversationDocumentSource | None = None

    model_config = ConfigDict(from_attributes=True)


class ConversationListOut(BaseModel):
    """Simplified conversation for list view"""

    id: UUID
    agent_id: UUID
    agent_name: str | None = None
    agent_icon: str | None = None
    title: str | None = None
    message_count: int = 0
    created_at: datetime
    updated_at: datetime
    document_source: ConversationDocumentSource | None = None
    # User info for admin view
    user_id: UUID | None = None
    user_name: str | None = None

    model_config = ConfigDict(from_attributes=True)


# ============ Message Schemas ============


class MessageVersion(BaseModel):
    """Message version info"""

    id: UUID
    version_number: int
    is_active: bool
    content: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MessageRoundStep(BaseModel):
    """Nested internal step data for a canonical round message."""

    id: UUID
    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    tool_name: str | None = None
    reasoning_content: str | None = None
    model_used: str | None = None
    token_usage: dict[str, int] | None = None
    duration_ms: int | None = None
    first_token_ms: int | None = None
    is_manually_stopped: bool = False
    rag_context: list[dict[str, Any]] | None = None
    created_at: datetime
    round_id: UUID | None = None
    round_index: int = 0
    round_role: str | None = None
    is_round_canonical: bool = False
    iteration_index: int | None = None
    round_status: str | None = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("tool_calls", mode="after")
    @classmethod
    def _public_tool_calls(
        cls, value: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]] | None:
        return public_tool_calls(value)

    @model_validator(mode="after")
    def _unwrap_tool_display(self) -> "MessageRoundStep":
        if self.role == "tool":
            self.content = unwrap_persisted_display(self.content)
        return self


class MessageOut(BaseModel):
    """Message response schema"""

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    # Attachments
    images: list[dict[str, Any]] | None = None
    file_urls: list[dict[str, Any]] | None = None
    # Tool calls
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    tool_name: str | None = None
    # Reasoning (chain-of-thought)
    reasoning_content: str | None = None
    # Metadata
    model_used: str | None = None
    token_usage: dict[str, int] | None = None
    duration_ms: int | None = None
    first_token_ms: int | None = None
    is_manually_stopped: bool = False
    rag_context: list[dict[str, Any]] | None = None
    created_at: datetime
    round_id: UUID | None = None
    round_index: int = 0
    round_role: str | None = None
    is_round_canonical: bool = False
    iteration_index: int | None = None
    round_status: str | None = None
    # Associated AgentRun and terminal failure metadata for errored canonical messages.
    run_id: UUID | None = None
    origin: str | None = None
    linked_activity_id: UUID | None = None
    error_code: str | None = None
    error_message: str | None = None
    error_detail: str | None = None
    steps: list[MessageRoundStep] | None = None
    compression_events: list[dict[str, Any]] | None = None
    # Version info
    parent_id: UUID | None = None
    branch_parent_id: UUID | None = None
    is_active: bool = True
    version_number: int = 1
    version_count: int = 1  # Total versions in this group
    versions: list[MessageVersion] | None = (
        None  # All versions (optional, for detail view)
    )

    model_config = ConfigDict(from_attributes=True)

    @field_validator("tool_calls", mode="after")
    @classmethod
    def _public_tool_calls(
        cls, value: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]] | None:
        return public_tool_calls(value)

    @model_validator(mode="after")
    def _unwrap_tool_display(self) -> "MessageOut":
        if self.role == "tool":
            self.content = unwrap_persisted_display(self.content)
        return self


class SwitchVersionRequest(BaseModel):
    """Request to switch message version"""

    version_id: UUID = Field(..., description="Target version message ID")


class RegenerateRequest(BaseModel):
    """Request to regenerate a message"""

    # Optional: override variables for this regeneration
    variables: dict[str, Any] = Field(default_factory=dict)


class EditMessageRequest(BaseModel):
    """Request to edit a user message"""

    content: str = Field(..., description="Updated message content")


class ConversationWithMessages(ConversationOut):
    """Conversation with messages"""

    active_run_id: UUID | None = None
    messages: list[MessageOut] = []


class ConversationStateOut(BaseModel):
    updated_at: datetime
    active_run_id: UUID | None


# ============ Chat Schemas ============


class ImageContent(BaseModel):
    """Image content for vision"""

    asset_id: UUID | None = Field(default=None, description="Durable Asset ID")
    asset_ref: str | None = Field(
        default=None, description="Conversation-scoped Asset reference"
    )
    type: str = Field(default="image_url", description="Content type")
    url: str = Field(..., description="Image URL (data:image/... or https://...)")


class FileContent(BaseModel):
    """Parsed file content for chat (deprecated, use FileUrl instead)"""

    filename: str = Field(..., description="Original filename")
    content: str = Field(..., description="Parsed content (markdown format)")
    mime_type: str = Field(..., description="MIME type of the file")
    size: int = Field(..., ge=0, description="Original file size in bytes")
    truncated: bool = Field(default=False, description="Whether content was truncated")
    original_length: int | None = Field(
        default=None, description="Original content length before truncation"
    )


class FileUrl(BaseModel):
    """Raw uploaded file with a durable Asset identity."""

    asset_id: UUID | None = Field(default=None, description="Durable Asset ID")
    asset_ref: str | None = Field(
        default=None, description="Conversation-scoped Asset ref"
    )
    filename: str = Field(..., description="Original filename")
    url: str = Field(..., description="Legacy download URL")
    size: int = Field(..., ge=0, description="File size in bytes")
    mime_type: str = Field(..., description="MIME type of the file")


class HistoryToolCall(BaseModel):
    """Tool call for history override assistant messages"""

    id: str = Field(..., description="Tool call ID")
    name: str = Field(..., description="Tool/function name")
    arguments: dict[str, Any] | str = Field(
        default_factory=dict,
        description="Tool arguments payload",
    )


class HistoryMessage(BaseModel):
    """Message for history override"""

    role: str = Field(..., description="Message role: user, assistant or tool")
    content: str = Field(..., description="Message content")
    reasoning_content: str | None = Field(
        default=None,
        description="Assistant reasoning replay content",
    )
    tool_calls: list[HistoryToolCall] | None = Field(
        default=None,
        description="Assistant tool calls for replay",
    )
    tool_call_id: str | None = Field(
        default=None,
        description="Tool result tool_call_id",
    )
    tool_name: str | None = Field(
        default=None,
        description="Tool result tool name",
    )
    round_id: UUID | None = Field(
        default=None,
        description="Round ID shared by messages in the same execution round",
    )
    round_index: int = Field(
        default=0,
        description="Stable order of the message within its round",
    )
    round_role: str | None = Field(
        default=None,
        description="Round semantic role for the history message",
    )
    is_round_canonical: bool = Field(
        default=False,
        description="Whether this message is the canonical visible message of its round",
    )
    iteration_index: int | None = Field(
        default=None,
        description="Tool-loop iteration index for this message",
    )
    round_status: str | None = Field(
        default=None,
        description="Terminal round status for canonical assistant messages",
    )


class WorkflowAssetRef(BaseModel):
    """Asset ref scoped to a workflow run, imported into this chat conversation."""

    workflow_run_id: UUID
    ref: str = Field(..., min_length=4, max_length=4)


class ChatRequest(BaseModel):
    """Chat request"""

    message: str = Field(
        ...,
        min_length=0,
        max_length=32000,
        description="User message; attachments may be sent without text",
    )

    @model_validator(mode="after")
    def validate_message_or_attachment(self) -> "ChatRequest":
        if (
            self.message.strip()
            or self.images
            or self.files
            or self.file_urls
            or self.variable_asset_ids
            or self.workflow_asset_refs
        ):
            return self
        raise ValueError("message must not be empty unless an attachment is provided")

    images: list[ImageContent] = Field(
        default_factory=list, description="Images for vision"
    )
    files: list[FileContent] = Field(
        default_factory=list,
        description="Parsed files for file upload (deprecated, use file_urls instead)",
    )
    file_urls: list[FileUrl] = Field(
        default_factory=list,
        description="Raw uploaded Asset metadata; legacy URL-only entries remain supported.",
    )
    variable_asset_ids: list[UUID] = Field(
        default_factory=list,
        description="Uploaded Asset IDs used by Agent file variables.",
    )
    workflow_asset_refs: list[WorkflowAssetRef] = Field(
        default_factory=list,
        description="Workflow-run-scoped Asset refs to import into this conversation.",
    )
    conversation_id: UUID | None = Field(
        None, description="Continue existing conversation"
    )
    variables: dict[str, Any] = Field(
        default_factory=dict, description="Variable values"
    )
    history_override: list[HistoryMessage] | None = Field(
        None,
        description="Override conversation history. If provided, use these messages instead of loading from database. Used for version switching and regeneration.",
    )


class ChatResponse(BaseModel):
    """Chat response (non-streaming)"""

    conversation_id: UUID
    message: MessageOut
    usage: dict[str, int] | None = None


# SSE Event Types for streaming
class SSEEventType:
    """SSE event types for streaming chat"""

    MESSAGE_START = "message_start"
    CONTENT_DELTA = "content_delta"
    REASONING_START = "reasoning_start"  # 思维链开始
    REASONING_DELTA = "reasoning_delta"  # 思维链内容增量
    REASONING_END = "reasoning_end"  # 思维链结束
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    TOOL_PROGRESS = "tool_progress"  # 工具执行进度（服务器上报）
    MEDIA_RESULT = "media_result"
    RAG_START = "rag_start"  # RAG检索开始
    RAG_CONTEXT = "rag_context"
    COMPRESSION_START = "compression_start"  # 上下文压缩开始
    COMPRESSION_END = "compression_end"  # 上下文压缩结束
    OUTPUT_TRUNCATED = "output_truncated"  # 输出被截断（达到max_tokens限制）
    ITERATION_CAP_REACHED = "iteration_cap_reached"
    MESSAGE_END = "message_end"
    ERROR = "error"


# ==================== AgentRun Schemas ====================


class AgentRunStatusEnum(str, Enum):
    """Run lifecycle status (mirrors the backend model)."""

    QUEUED = "queued"
    RUNNING = "running"
    STOPPING = "stopping"
    COMPLETING = "completing"
    COMPLETED = "completed"
    STOPPED = "stopped"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    WAITING = "waiting"


class AgentRunInputKindEnum(str, Enum):
    """Queued control input kinds."""

    STEER = "steer"
    FOLLOW_UP = "follow_up"
    STOP = "stop"


class RunOut(BaseModel):
    """Run status summary for the UI."""

    id: UUID
    agent_id: UUID
    conversation_id: UUID
    mode: str
    status: str
    source_message_id: UUID | None = None
    canonical_message_id: UUID | None = None
    canonical_version_number: int | None = None
    canonical_version_count: int | None = None
    active_round_id: UUID | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    pending_tool_call_id: str | None = None
    pending_tool_name: str | None = None
    pending_tool_input: dict[str, Any] | None = None


class RunStartOut(BaseModel):
    """Identifiers and stream location returned when a run is queued."""

    run_id: UUID
    conversation_id: UUID
    user_message_id: UUID
    status: AgentRunStatusEnum
    stream_url: str


class RunEventOut(BaseModel):
    """One replayable run event envelope."""

    run_id: str
    sequence: int
    stream_epoch: str | None = None
    timestamp: str
    round_id: str | None = None
    message_id: str | None = None
    type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class RunAnswerCreate(BaseModel):
    """One structured answer payload for a pending ask_user call."""

    tool_call_id: str = Field(..., min_length=1, max_length=200)
    answers: dict[str, Any] = Field(default_factory=dict)
    skipped: bool = Field(
        default=False, description="User declined every pending question"
    )


class RunInputCreate(BaseModel):
    """Queued steering / follow-up / stop command."""

    delivery: str = Field(
        default="auto",
        description="steer | follow_up | auto; auto is resolved by the worker",
    )
    content: str | None = Field(default=None, description="Steer/follow-up text")
    attachments: list[dict[str, Any]] = Field(
        default_factory=list, description="Supported attachment metadata"
    )
    request_id: str | None = Field(default=None, description="Idempotency key")
