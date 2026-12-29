"""
Agent API endpoints.
Provides CRUD operations for agents and conversations.
"""

import logging
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from tortoise.expressions import F, Q
from tortoise.functions import Count
from tortoise.transactions import in_transaction

from app.api import deps
from app.api.chat_history_origin import history_origin_filter
from app.api.team_access import check_team_access, check_team_permission
from app.models.user import User, TeamMember
from app.models.model import TeamModel, Model
from app.models.knowledge_base import KnowledgeBase, KnowledgeBaseShare
from app.models.agent import (
    Agent,
    AgentKnowledgeBase,
    AgentStatus,
    AgentVisibility,
    Conversation,
    Message,
    RAGMode,
)
from app.schemas.agent import (
    AgentCreate,
    AgentUpdate,
    AgentOut,
    AgentListOut,
    AgentKnowledgeBaseOut,
    ModelInfo,
    KnowledgeBaseInfo,
    TeamInfo,
    CreatorInfo,
    ConversationOut,
    ConversationListOut,
    ConversationStateOut,
    ConversationUpdate,
    ConversationWithMessages,
)
from app.schemas.response import (
    Response,
    PageData,
    ResponseCode,
    BusinessError,
    success,
)
from app.services.audit_log import AuditLogService
from app.services.auto_notification import AutoNotificationService
from app.services.conversation_origin import (
    external_conversation_ids,
    is_external_conversation,
)
from app.models.notification import AutoNotificationType
from app.core.i18n import t, get_default_language
from app.core.timezone import now_utc
from app.api.v1.endpoints.chat import build_message_round_payloads
from app.services.message_branching import get_visible_conversation_messages

router = APIRouter()
logger = logging.getLogger(__name__)


# ============ Helper Functions ============


def normalize_agent_visibility(visibility: str) -> str:
    """Normalize legacy public visibility to team."""
    return AgentVisibility.TEAM if visibility == AgentVisibility.PUBLIC else visibility


async def check_agent_access(
    agent_id: UUID, user: User, require_write: bool = False
) -> Agent:
    """Check if user has access to the agent."""
    agent = (
        await Agent.filter(id=agent_id)
        .prefetch_related(
            "team", "created_by", "model", "agent_knowledge_bases__knowledge_base"
        )
        .first()
    )
    if not agent:
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )

    from app.services.colsland_bot import is_colsland_bot_agent

    if is_colsland_bot_agent(agent):
        if agent.created_by_id != user.id:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        return agent

    if user.is_superuser:
        return agent

    is_owner = agent.created_by and agent.created_by.id == user.id
    if agent.visibility == AgentVisibility.PRIVATE:
        if is_owner:
            return agent
        if not agent.created_by:
            if agent.team is None:
                raise BusinessError(
                    code=ResponseCode.AGENT_ACCESS_DENIED,
                    msg_key="agent_access_denied",
                    status_code=403,
                )
            await check_team_access(agent.team.id, user)
            if require_write:
                await check_team_access(agent.team.id, user, require_admin=True)
            return agent
        raise BusinessError(
            code=ResponseCode.AGENT_ACCESS_DENIED,
            msg_key="agent_access_denied",
            status_code=403,
        )

    if agent.team is None:
        raise BusinessError(
            code=ResponseCode.AGENT_ACCESS_DENIED,
            msg_key="agent_access_denied",
            status_code=403,
        )
    await check_team_access(agent.team.id, user)
    if require_write and not is_owner:
        await check_team_access(agent.team.id, user, require_admin=True)

    return agent


async def get_model_info(team_model: TeamModel | None) -> ModelInfo | None:
    """Get model info from TeamModel."""
    if not team_model:
        return None
    model = await Model.filter(id=team_model.model_id).first()
    if not model:
        return None
    return ModelInfo(
        id=team_model.id,
        name=model.name,
        provider=model.provider,
        provider_display_name=getattr(model, "provider_display_name", None),
        model_id=model.model_id,
    )


async def build_agent_out(agent: Agent) -> dict:
    """Build AgentOut response with all relations."""
    # Get model info
    model_info = None
    input_modalities = ["text"]
    if agent.model_id:
        team_model = (
            await TeamModel.filter(id=agent.model_id).prefetch_related("model").first()
        )
        if team_model:
            from app.llm.capabilities import get_effective_input_capabilities

            input_modalities = sorted(
                part.value
                for part in get_effective_input_capabilities(
                    team_model.model
                ).modalities
            )
            model_info = ModelInfo(
                id=team_model.id,
                name=team_model.model.name,
                provider=team_model.model.provider,
                provider_display_name=getattr(
                    team_model.model, "provider_display_name", None
                ),
                model_id=team_model.model.model_id,
            )

    # Get knowledge bases
    kb_associations = await AgentKnowledgeBase.filter(
        agent_id=agent.id
    ).prefetch_related("knowledge_base")
    knowledge_bases = []
    for akb in kb_associations:
        kb = akb.knowledge_base
        knowledge_bases.append(
            AgentKnowledgeBaseOut(
                id=akb.id,
                knowledge_base=KnowledgeBaseInfo(
                    id=kb.id,
                    name=kb.name,
                    description=kb.description,
                    icon=kb.icon,
                    document_count=kb.document_count,
                ),
                retrieval_top_k=akb.retrieval_top_k,
                score_threshold=akb.score_threshold,
                search_mode=akb.search_mode,
            )
        )

    def _sanitize_media_config(config: dict[str, Any] | None) -> dict[str, Any] | None:
        if not config:
            return None

        sanitized = dict(config)
        sanitized.pop("allow_model_override", None)
        return sanitized or None

    # Manually build the dict to avoid QuerySet issues with ForeignKey fields
    agent_data = {
        "input_modalities": input_modalities,
        "id": agent.id,
        "name": agent.name,
        "description": agent.description,
        "icon": agent.icon,
        "avatar_url": agent.avatar_url,
        "team": TeamInfo.model_validate(agent.team).model_dump()
        if agent.team
        else None,
        "model_id": str(agent.model_id) if agent.model_id else None,
        "model": model_info.model_dump() if model_info else None,
        "system_prompt": agent.system_prompt,
        "max_iterations": agent.max_iterations,
        "hide_tool_calls": agent.hide_tool_calls,
        "hide_message_actions": agent.hide_message_actions,
        "hide_reasoning": agent.hide_reasoning,
        "enable_citations": getattr(agent, "enable_citations", False),
        "hide_artifact_list": getattr(agent, "hide_artifact_list", False),
        "tools_config": agent.tools_config or [],
        "enable_attachments": agent.enable_attachments,
        "attachment_config": agent.attachment_config
        if agent.attachment_config
        else None,
        "enable_user_input_request": getattr(agent, "enable_user_input_request", False),
        "enable_memory": agent.enable_memory,
        "memory_config": agent.memory_config if agent.memory_config else None,
        "context_compression_config": agent.context_compression_config
        if agent.context_compression_config
        else None,
        "enable_image_generation": agent.enable_image_generation,
        "image_generation_config": _sanitize_media_config(
            agent.image_generation_config
        ),
        "enable_video_generation": agent.enable_video_generation,
        "video_generation_config": _sanitize_media_config(
            agent.video_generation_config
        ),
        "rag_mode": agent.rag_mode.value
        if hasattr(agent.rag_mode, "value")
        else agent.rag_mode,
        "variables": agent.variables or [],
        "opening_message": agent.opening_message,
        "suggested_questions": agent.suggested_questions or [],
        "powered_by_text": agent.powered_by_text,
        "knowledge_bases": [kb.model_dump() for kb in knowledge_bases],
        "embed_config": agent.embed_config or {},
        "status": agent.status.value
        if hasattr(agent.status, "value")
        else agent.status,
        "visibility": normalize_agent_visibility(
            agent.visibility.value
            if hasattr(agent.visibility, "value")
            else agent.visibility
        ),
        "conversation_count": agent.conversation_count,
        "message_count": agent.message_count,
        "created_by": CreatorInfo.model_validate(agent.created_by).model_dump()
        if agent.created_by
        else None,
        "created_at": agent.created_at,
        "updated_at": agent.updated_at,
    }
    return agent_data


async def build_agent_list_out(
    agent: Agent, model_info_map: dict[str, ModelInfo] | None = None
) -> dict:
    """Build AgentListOut response.

    Args:
        agent: Agent instance
        model_info_map: Optional pre-fetched model info mapping (model_id -> ModelInfo)
    """
    model_info = None
    if agent.model_id:
        # Use pre-fetched model info if available (batch query optimization)
        if model_info_map and str(agent.model_id) in model_info_map:
            model_info = model_info_map[str(agent.model_id)]
        else:
            # Fallback to individual query
            team_model = (
                await TeamModel.filter(id=agent.model_id)
                .prefetch_related("model")
                .first()
            )
            if team_model:
                model_info = ModelInfo(
                    id=team_model.id,
                    name=team_model.model.name,
                    provider=team_model.model.provider,
                    provider_display_name=getattr(
                        team_model.model, "provider_display_name", None
                    ),
                    model_id=team_model.model.model_id,
                )

    # Manually build the dict to avoid QuerySet issues with ForeignKey fields
    agent_data = {
        "id": agent.id,
        "name": agent.name,
        "description": agent.description,
        "icon": agent.icon,
        "avatar_url": agent.avatar_url,
        "team": TeamInfo.model_validate(agent.team).model_dump()
        if agent.team
        else None,
        "model": model_info.model_dump() if model_info else None,
        "status": agent.status.value
        if hasattr(agent.status, "value")
        else agent.status,
        "visibility": normalize_agent_visibility(
            agent.visibility.value
            if hasattr(agent.visibility, "value")
            else agent.visibility
        ),
        "conversation_count": agent.conversation_count,
        "message_count": agent.message_count,
        "created_by": CreatorInfo.model_validate(agent.created_by).model_dump()
        if agent.created_by
        else None,
        "created_at": agent.created_at,
        "updated_at": agent.updated_at,
    }
    return agent_data


# ============ Agent CRUD ============


@router.get("", response_model=Response[PageData[AgentListOut]])
async def list_agents(
    team_id: UUID | None = None,
    status: str | None = None,
    visibility: str | None = None,
    keyword: str | None = None,
    own_only: bool = False,
    page: int = 1,
    page_size: int = 20,
    current_user: User = Depends(deps.PermissionChecker("agent:read")),
) -> Any:
    """
    List agents.
    If team_id is provided, list agents for that team.
    Otherwise, list all agents the user has access to.
    """
    query = Agent.filter(is_colsland_bot=False)

    if team_id:
        await check_team_access(team_id, current_user)
        if not current_user.is_superuser:
            query = query.filter(team_id=team_id).filter(
                Q(visibility__in=[AgentVisibility.TEAM, AgentVisibility.PUBLIC])
                | Q(created_by=current_user, visibility=AgentVisibility.PRIVATE)
            )
        else:
            query = query.filter(team_id=team_id)
    elif not current_user.is_superuser:
        # Get teams user belongs to
        memberships = await TeamMember.filter(user=current_user).values_list(
            "team_id", flat=True
        )
        # Show team agents + own private agents
        query = query.filter(
            Q(
                team_id__in=memberships,
                visibility__in=[AgentVisibility.TEAM, AgentVisibility.PUBLIC],
            )
            | Q(created_by=current_user, visibility=AgentVisibility.PRIVATE)
        )

    if own_only and not current_user.is_superuser:
        query = query.filter(created_by=current_user)

    if status:
        query = query.filter(status=status)

    if visibility:
        query = query.filter(visibility=visibility)

    if keyword:
        query = query.filter(
            Q(name__icontains=keyword) | Q(description__icontains=keyword)
        )

    total = await query.count()
    skip = (page - 1) * page_size
    agents = (
        await query.prefetch_related("team", "created_by").offset(skip).limit(page_size)
    )

    # Batch fetch all model info to avoid N+1 queries
    model_ids = [a.model_id for a in agents if a.model_id]
    model_info_map: dict[str, ModelInfo] = {}
    if model_ids:
        team_models = await TeamModel.filter(id__in=model_ids).prefetch_related("model")
        for tm in team_models:
            model_info_map[str(tm.id)] = ModelInfo(
                id=tm.id,
                name=tm.model.name,
                provider=tm.model.provider,
                provider_display_name=getattr(tm.model, "provider_display_name", None),
                model_id=tm.model.model_id,
            )

    # Build response with pre-fetched model info
    agent_list = []
    for agent in agents:
        agent_data = await build_agent_list_out(agent, model_info_map)
        agent_list.append(agent_data)

    return success(
        data={
            "items": agent_list,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("", response_model=Response[AgentOut])
async def create_agent(
    *,
    request: Request,
    agent_in: AgentCreate,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Create a new agent."""
    team = await check_team_permission(
        agent_in.team_id,
        current_user,
        "agent:create",
    )

    # Check for duplicate name within the same team
    existing = await Agent.filter(
        team_id=agent_in.team_id,
        name=agent_in.name,
    ).first()
    if existing:
        raise BusinessError(
            code=ResponseCode.DUPLICATE_NAME,
            msg_key="agent_name_exists",
        )

    # Validate model_id if provided
    if agent_in.model_id:
        team_model = await TeamModel.filter(
            id=agent_in.model_id,
            team_id=agent_in.team_id,
            is_enabled=True,
        ).first()
        if not team_model:
            raise BusinessError(
                code=ResponseCode.MODEL_NOT_AUTHORIZED,
                msg_key="model_not_authorized",
            )

    # Validate knowledge bases
    for kb_config in agent_in.knowledge_base_configs:
        kb = await KnowledgeBase.filter(id=kb_config.knowledge_base_id).first()
        is_accessible = False
        if kb:
            kb_id = getattr(kb, "id", None)
            kb_team_id = getattr(kb, "team_id", None) or (
                kb.team.id
                if hasattr(kb, "team") and kb.team and hasattr(kb.team, "id")
                else None
            )
            if kb_team_id is None or kb_team_id == agent_in.team_id:
                is_accessible = True
            else:
                try:
                    is_accessible = bool(
                        await KnowledgeBaseShare.filter(
                            knowledge_base_id=kb_id,
                            shared_with_team_id=agent_in.team_id,
                        ).exists()
                    )
                except Exception:
                    is_accessible = False
        if not kb or not is_accessible:
            raise BusinessError(
                code=ResponseCode.KB_NOT_FOUND,
                msg_key="kb_not_found",
                status_code=404,
            )

    from app.services.skill import SkillService

    tools_config = [tool.model_dump(mode="json") for tool in agent_in.tools_config]
    await SkillService.validate_agent_skill_configs(
        None,
        tools_config,
        agent_in.team_id,
    )
    from app.services.tool_connections import ToolConnectionService

    await ToolConnectionService.assert_tools_config_bindings_allowed(
        actor=current_user,
        team_id=agent_in.team_id,
        tools_config=tools_config,
    )

    # Create agent
    agent = await Agent.create(
        name=agent_in.name,
        description=agent_in.description,
        icon=agent_in.icon,
        avatar_url=agent_in.avatar_url,
        team=team,
        model_id=agent_in.model_id,
        system_prompt=agent_in.system_prompt,
        max_iterations=agent_in.max_iterations,
        hide_tool_calls=agent_in.hide_tool_calls,
        hide_message_actions=agent_in.hide_message_actions,
        hide_reasoning=agent_in.hide_reasoning,
        enable_citations=agent_in.enable_citations,
        hide_artifact_list=agent_in.hide_artifact_list,
        tools_config=tools_config,
        enable_attachments=agent_in.enable_attachments,
        attachment_config=agent_in.attachment_config.model_dump()
        if agent_in.attachment_config
        else {},
        enable_user_input_request=agent_in.enable_user_input_request,
        enable_memory=agent_in.enable_memory,
        memory_config=agent_in.memory_config.model_dump()
        if agent_in.memory_config
        else {},
        context_compression_config=agent_in.context_compression_config.model_dump()
        if agent_in.context_compression_config
        else {},
        enable_image_generation=agent_in.enable_image_generation,
        image_generation_config=agent_in.image_generation_config.model_dump()
        if agent_in.image_generation_config
        else {},
        enable_video_generation=agent_in.enable_video_generation,
        video_generation_config=agent_in.video_generation_config.model_dump()
        if agent_in.video_generation_config
        else {},
        rag_mode=(
            agent_in.rag_mode if agent_in.knowledge_base_configs else RAGMode.OFF
        ),
        variables=[v.model_dump() for v in agent_in.variables],
        opening_message=agent_in.opening_message,
        suggested_questions=agent_in.suggested_questions,
        powered_by_text=agent_in.powered_by_text,
        visibility=normalize_agent_visibility(agent_in.visibility),
        created_by=current_user,
    )

    # Create knowledge base associations
    for kb_config in agent_in.knowledge_base_configs:
        await AgentKnowledgeBase.create(
            agent=agent,
            knowledge_base_id=kb_config.knowledge_base_id,
            retrieval_top_k=kb_config.retrieval_top_k,
            score_threshold=kb_config.score_threshold,
            search_mode=kb_config.search_mode,
        )

    # Reload with relations
    agent = await Agent.get(id=agent.id).prefetch_related("team", "created_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="create_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="create",
        status="success",
        request=request,
        metadata={
            "team_id": str(team.id),
            "team_name": team.name,
            "visibility": agent_in.visibility,
            "kb_count": len(agent_in.knowledge_base_configs),
        },
        changes={"after": AuditLogService.snapshot(agent, "agent")},
    )

    agent_data = await build_agent_out(agent)
    return success(data=agent_data, msg_key="agent_created")


@router.get("/{agent_id}", response_model=Response[AgentOut])
async def get_agent(
    agent_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("agent:read")),
) -> Any:
    """Get agent by ID."""
    agent = await check_agent_access(agent_id, current_user)
    from app.services.colsland_bot import is_colsland_bot_agent

    if is_colsland_bot_agent(agent):
        raise BusinessError(
            code=ResponseCode.AGENT_NOT_FOUND,
            msg_key="agent_not_found",
            status_code=404,
        )
    agent_data = await build_agent_out(agent)
    return success(data=agent_data)


@router.put("/{agent_id}", response_model=Response[AgentOut])
async def update_agent(
    *,
    request: Request,
    agent_id: UUID,
    agent_in: AgentUpdate,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Update an agent."""
    from app.services.colsland_bot import (
        assert_not_colsland_bot_agent,
        is_colsland_bot_agent,
    )

    agent = await check_agent_access(agent_id, current_user, require_write=True)
    if is_colsland_bot_agent(agent):
        if agent.created_by_id != current_user.id and not current_user.is_superuser:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        assert_not_colsland_bot_agent(agent, deleting=False)
    if agent.team is None or agent.team_id is None:
        raise BusinessError(
            code=ResponseCode.AGENT_ACCESS_DENIED,
            msg_key="agent_access_denied",
            status_code=403,
        )
    audit_before = AuditLogService.snapshot(agent, "agent")
    await check_team_permission(agent.team.id, current_user, "agent:update")

    # Check for duplicate name within the same team (exclude self)
    if agent_in.name is not None and agent_in.name != agent.name:
        existing = (
            await Agent.filter(
                team_id=agent.team_id,
                name=agent_in.name,
            )
            .exclude(id=agent_id)
            .first()
        )
        if existing:
            raise BusinessError(
                code=ResponseCode.DUPLICATE_NAME,
                msg_key="agent_name_exists",
            )

    # Track updated fields
    updated_fields = []

    # Update basic fields
    if agent_in.name is not None:
        agent.name = agent_in.name
        updated_fields.append("name")
    if agent_in.description is not None:
        agent.description = agent_in.description
        updated_fields.append("description")
    if agent_in.icon is not None:
        agent.icon = agent_in.icon
        updated_fields.append("icon")
    if agent_in.avatar_url is not None:
        agent.avatar_url = agent_in.avatar_url
        updated_fields.append("avatar_url")
    if agent_in.system_prompt is not None:
        agent.system_prompt = agent_in.system_prompt
        updated_fields.append("system_prompt")
    if agent_in.max_iterations is not None:
        agent.max_iterations = agent_in.max_iterations
        updated_fields.append("max_iterations")
    if agent_in.hide_tool_calls is not None:
        agent.hide_tool_calls = agent_in.hide_tool_calls
        updated_fields.append("hide_tool_calls")
    if agent_in.hide_message_actions is not None:
        agent.hide_message_actions = agent_in.hide_message_actions
        updated_fields.append("hide_message_actions")
    if agent_in.hide_reasoning is not None:
        agent.hide_reasoning = agent_in.hide_reasoning
        updated_fields.append("hide_reasoning")
    if agent_in.enable_citations is not None:
        agent.enable_citations = agent_in.enable_citations
        updated_fields.append("enable_citations")
    if agent_in.hide_artifact_list is not None:
        agent.hide_artifact_list = agent_in.hide_artifact_list
        updated_fields.append("hide_artifact_list")
    if agent_in.opening_message is not None:
        agent.opening_message = agent_in.opening_message
        updated_fields.append("opening_message")
    if agent_in.suggested_questions is not None:
        agent.suggested_questions = agent_in.suggested_questions
        updated_fields.append("suggested_questions")
    if agent_in.powered_by_text is not None:
        agent.powered_by_text = agent_in.powered_by_text
        updated_fields.append("powered_by_text")
    if agent_in.visibility is not None:
        agent.visibility = AgentVisibility(
            normalize_agent_visibility(agent_in.visibility)
        )
        updated_fields.append("visibility")

    # Update model_id
    if agent_in.model_id is not None:
        team_model = await TeamModel.filter(
            id=agent_in.model_id,
            team_id=agent.team_id,
            is_enabled=True,
        ).first()
        if not team_model:
            raise BusinessError(
                code=ResponseCode.MODEL_NOT_AUTHORIZED,
                msg_key="model_not_authorized",
            )
        agent.model_id = agent_in.model_id
        updated_fields.append("model_id")

    # Update tools config
    if agent_in.tools_config is not None:
        from app.services.skill import SkillService

        tools_config = [tool.model_dump(mode="json") for tool in agent_in.tools_config]
        await SkillService.validate_agent_skill_configs(
            agent, tools_config, agent.team_id
        )
        from app.services.tool_connections import ToolConnectionService

        await ToolConnectionService.assert_tools_config_bindings_allowed(
            actor=current_user,
            team_id=agent.team_id,
            tools_config=tools_config,
        )
        agent.tools_config = tools_config
        updated_fields.append("tools_config")

    # Update attachment configuration
    if agent_in.enable_attachments is not None:
        agent.enable_attachments = agent_in.enable_attachments
        updated_fields.append("enable_attachments")
    if agent_in.attachment_config is not None:
        attachment_config = (
            agent_in.attachment_config.model_dump()
            if hasattr(agent_in.attachment_config, "model_dump")
            else agent_in.attachment_config
        )
        agent.attachment_config = cast(dict[str, Any], attachment_config)
        updated_fields.append("attachment_config")
    if agent_in.enable_user_input_request is not None:
        agent.enable_user_input_request = agent_in.enable_user_input_request
        updated_fields.append("enable_user_input_request")

    # Update enable_memory and memory_config
    if agent_in.enable_memory is not None:
        agent.enable_memory = agent_in.enable_memory
        updated_fields.append("enable_memory")
    if agent_in.memory_config is not None:
        agent.memory_config = agent_in.memory_config.model_dump()
        updated_fields.append("memory_config")
    if agent_in.context_compression_config is not None:
        agent.context_compression_config = (
            agent_in.context_compression_config.model_dump()
        )
        updated_fields.append("context_compression_config")

    if agent_in.enable_image_generation is not None:
        agent.enable_image_generation = agent_in.enable_image_generation
        updated_fields.append("enable_image_generation")
    if agent_in.image_generation_config is not None:
        agent.image_generation_config = agent_in.image_generation_config.model_dump()
        updated_fields.append("image_generation_config")

    if agent_in.enable_video_generation is not None:
        agent.enable_video_generation = agent_in.enable_video_generation
        updated_fields.append("enable_video_generation")
    if agent_in.video_generation_config is not None:
        agent.video_generation_config = agent_in.video_generation_config.model_dump()
        updated_fields.append("video_generation_config")

    # Update rag_mode
    if agent_in.rag_mode is not None:
        agent.rag_mode = RAGMode(agent_in.rag_mode)
        updated_fields.append("rag_mode")
    if (
        agent_in.knowledge_base_configs is not None
        and not agent_in.knowledge_base_configs
    ):
        if agent.rag_mode != RAGMode.OFF:
            agent.rag_mode = RAGMode.OFF
            if "rag_mode" not in updated_fields:
                updated_fields.append("rag_mode")

    # Update variables
    if agent_in.variables is not None:
        agent.variables = [v.model_dump() for v in agent_in.variables]
        updated_fields.append("variables")

    # Update embed_config
    if agent_in.embed_config is not None:
        agent.embed_config = agent_in.embed_config
        updated_fields.append("embed_config")

    await agent.save()

    # Update knowledge bases if provided
    if agent_in.knowledge_base_configs is not None:
        # Delete existing associations
        await AgentKnowledgeBase.filter(agent_id=agent.id).delete()

        # Create new associations
        for kb_config in agent_in.knowledge_base_configs:
            kb = await KnowledgeBase.filter(id=kb_config.knowledge_base_id).first()
            is_accessible = False
            if kb:
                kb_id = getattr(kb, "id", None)
                kb_team_id = getattr(kb, "team_id", None) or (
                    kb.team.id
                    if hasattr(kb, "team") and kb.team and hasattr(kb.team, "id")
                    else None
                )
                if kb_team_id is None or kb_team_id == agent.team_id:
                    is_accessible = True
                else:
                    try:
                        is_accessible = bool(
                            await KnowledgeBaseShare.filter(
                                knowledge_base_id=kb_id,
                                shared_with_team_id=agent.team_id,
                            ).exists()
                        )
                    except Exception:
                        is_accessible = False
            if not kb or not is_accessible:
                raise BusinessError(
                    code=ResponseCode.KB_NOT_FOUND,
                    msg_key="kb_not_found",
                    status_code=404,
                )
            await AgentKnowledgeBase.create(
                agent=agent,
                knowledge_base_id=kb_config.knowledge_base_id,
                retrieval_top_k=kb_config.retrieval_top_k,
                score_threshold=kb_config.score_threshold,
                search_mode=kb_config.search_mode,
            )
        updated_fields.append("knowledge_base_configs")

    # Reload with relations
    agent = await Agent.get(id=agent_id).prefetch_related("team", "created_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="update_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=request,
        metadata={"fields_updated": updated_fields},
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(agent, "agent")
        ),
    )

    agent_data = await build_agent_out(agent)
    return success(data=agent_data, msg_key="agent_updated")


@router.delete("/{agent_id}", response_model=Response[dict])
async def delete_agent(
    request: Request,
    agent_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("agent:delete")),
) -> Any:
    """Delete an agent and all its conversations."""
    from app.services.colsland_bot import (
        assert_not_colsland_bot_agent,
        is_colsland_bot_agent,
    )

    agent = await check_agent_access(agent_id, current_user, require_write=True)
    if is_colsland_bot_agent(agent):
        if agent.created_by_id != current_user.id and not current_user.is_superuser:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        assert_not_colsland_bot_agent(agent, deleting=True)
    audit_before = AuditLogService.snapshot(agent, "agent")

    # 记录审计日志（在删除前）
    await AuditLogService.log(
        user=current_user,
        action="delete_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="delete",
        status="success",
        request=request,
        changes={"before": audit_before},
        metadata={
            "team_id": str(agent.team_id),
            "visibility": agent.visibility,
        },
    )

    # Delete agent (cascades to conversations, messages, knowledge base associations)
    await agent.delete()

    return success(data={"id": str(agent_id)}, msg_key="agent_deleted")


@router.post("/{agent_id}/publish", response_model=Response[AgentOut])
async def publish_agent(
    request: Request,
    agent_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("agent:publish")),
) -> Any:
    """Publish an agent."""
    from app.services.colsland_bot import (
        assert_not_colsland_bot_agent,
        is_colsland_bot_agent,
    )

    agent = await check_agent_access(agent_id, current_user, require_write=True)
    if is_colsland_bot_agent(agent):
        if agent.created_by_id != current_user.id and not current_user.is_superuser:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        assert_not_colsland_bot_agent(agent, deleting=False)
    audit_before = AuditLogService.snapshot(agent, "agent")

    agent.status = AgentStatus.PUBLISHED
    await agent.save()

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="publish_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(agent, "agent")
        ),
    )

    # 发送团队通知
    if agent.team_id:
        default_lang = await get_default_language()
        await AutoNotificationService.send_to_team(
            notification_type=AutoNotificationType.AGENT_PUBLISHED,
            team_id=UUID(str(agent.team_id)),
            title=t("notify_agent_published_title", lang=default_lang),
            content=t(
                "notify_agent_published_content",
                lang=default_lang,
                agent_name=agent.name,
            ),
        )

    agent_data = await build_agent_out(agent)
    return success(data=agent_data, msg_key="agent_published")


@router.post("/{agent_id}/unpublish", response_model=Response[AgentOut])
async def unpublish_agent(
    request: Request,
    agent_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("agent:publish")),
) -> Any:
    """Unpublish an agent."""
    from app.services.colsland_bot import (
        assert_not_colsland_bot_agent,
        is_colsland_bot_agent,
    )

    agent = await check_agent_access(agent_id, current_user, require_write=True)
    if is_colsland_bot_agent(agent):
        if agent.created_by_id != current_user.id and not current_user.is_superuser:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        assert_not_colsland_bot_agent(agent, deleting=False)
    audit_before = AuditLogService.snapshot(agent, "agent")

    agent.status = AgentStatus.DRAFT
    await agent.save()

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="unpublish_agent",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(
            audit_before, AuditLogService.snapshot(agent, "agent")
        ),
    )

    # 发送团队通知
    if agent.team_id:
        default_lang = await get_default_language()
        await AutoNotificationService.send_to_team(
            notification_type=AutoNotificationType.AGENT_UNPUBLISHED,
            team_id=UUID(str(agent.team_id)),
            title=t("notify_agent_unpublished_title", lang=default_lang),
            content=t(
                "notify_agent_unpublished_content",
                lang=default_lang,
                agent_name=agent.name,
            ),
        )

    agent_data = await build_agent_out(agent)
    return success(data=agent_data, msg_key="agent_unpublished")


@router.post("/{agent_id}/duplicate", response_model=Response[AgentOut])
async def duplicate_agent(
    agent_id: UUID,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Duplicate an agent."""
    from app.services.colsland_bot import (
        assert_not_colsland_bot_agent,
        is_colsland_bot_agent,
    )

    agent = await check_agent_access(agent_id, current_user)
    if is_colsland_bot_agent(agent):
        if agent.created_by_id != current_user.id and not current_user.is_superuser:
            raise BusinessError(
                code=ResponseCode.AGENT_ACCESS_DENIED,
                msg_key="agent_access_denied",
                status_code=403,
            )
        assert_not_colsland_bot_agent(agent, deleting=False)
    if agent.team is None or agent.team_id is None:
        raise BusinessError(
            code=ResponseCode.AGENT_ACCESS_DENIED,
            msg_key="agent_access_denied",
            status_code=403,
        )
    await check_team_permission(agent.team.id, current_user, "agent:create")

    from app.services.tool_connections import ToolConnectionService

    await ToolConnectionService.assert_tools_config_bindings_allowed(
        actor=current_user,
        team_id=agent.team_id,
        tools_config=agent.tools_config,
    )

    # Create a copy
    new_agent = await Agent.create(
        name=f"{agent.name} (Copy)",
        description=agent.description,
        icon=agent.icon,
        avatar_url=agent.avatar_url,
        team_id=agent.team_id,
        model_id=agent.model_id,
        system_prompt=agent.system_prompt,
        max_iterations=agent.max_iterations,
        hide_tool_calls=agent.hide_tool_calls,
        hide_message_actions=agent.hide_message_actions,
        hide_reasoning=agent.hide_reasoning,
        enable_citations=getattr(agent, "enable_citations", False),
        hide_artifact_list=getattr(agent, "hide_artifact_list", False),
        tools_config=agent.tools_config,
        enable_attachments=agent.enable_attachments,
        attachment_config=agent.attachment_config,
        enable_user_input_request=getattr(agent, "enable_user_input_request", False),
        enable_memory=agent.enable_memory,
        memory_config=agent.memory_config,
        context_compression_config=agent.context_compression_config,
        enable_image_generation=agent.enable_image_generation,
        image_generation_config=(
            {
                key: value
                for key, value in (agent.image_generation_config or {}).items()
                if key != "allow_model_override"
            }
        ),
        enable_video_generation=agent.enable_video_generation,
        video_generation_config=(
            {
                key: value
                for key, value in (agent.video_generation_config or {}).items()
                if key != "allow_model_override"
            }
        ),
        rag_mode=agent.rag_mode,
        variables=agent.variables,
        opening_message=agent.opening_message,
        suggested_questions=agent.suggested_questions,
        powered_by_text=agent.powered_by_text,
        visibility=AgentVisibility.PRIVATE,  # Copy is always private
        status=AgentStatus.DRAFT,  # Copy is always draft
        created_by=current_user,
    )

    # Copy knowledge base associations
    kb_associations = await AgentKnowledgeBase.filter(agent_id=agent.id)
    for akb in kb_associations:
        await AgentKnowledgeBase.create(
            agent=new_agent,
            knowledge_base_id=akb.knowledge_base_id,
            retrieval_top_k=akb.retrieval_top_k,
            score_threshold=akb.score_threshold,
            search_mode=akb.search_mode,
        )

    # Reload with relations
    new_agent = await Agent.get(id=new_agent.id).prefetch_related("team", "created_by")

    # 记录审计日志
    await AuditLogService.log(
        user=current_user,
        action="duplicate_agent",
        resource_type="agent",
        resource_id=new_agent.id,
        resource_name=new_agent.name,
        operation="create",
        status="success",
        request=request,
        metadata={"source_agent_id": str(agent.id), "source_agent_name": agent.name},
        changes={"after": AuditLogService.snapshot(new_agent, "agent")},
    )

    agent_data = await build_agent_out(new_agent)
    return success(data=agent_data, msg_key="agent_duplicated")


@router.get(
    "/{agent_id}/media/video-status",
    response_model=Response[dict[str, Any]],
)
async def get_agent_video_generation_status(
    agent_id: UUID,
    task_id: str,
    current_user: User = Depends(deps.PermissionChecker("agent:read")),
) -> Any:
    """Get video generation status for an agent media task."""
    from app.llm import model_manager
    from app.llm.tools.builtin.media import build_video_tool_result

    agent = await check_agent_access(agent_id, current_user)
    if not agent.enable_video_generation:
        raise BusinessError(
            code=ResponseCode.BAD_REQUEST,
            msg_key="video_generation_not_enabled_for_agent",
            status_code=400,
        )

    config = agent.video_generation_config or {}
    resolved_model_ref = config.get("default_model_ref") or None
    response = await model_manager.get_video_status(
        task_id, model_id=resolved_model_ref
    )
    return success(
        data=build_video_tool_result(
            "",
            response,
            model_ref=resolved_model_ref,
            poll_interval_ms=int(config.get("poll_interval_ms", 3000)),
            poll_timeout_s=int(config.get("poll_timeout_s", 120)),
        ),
        msg_key="success",
    )


# ============ Conversations ============

#: RBAC permission required to read chat history through the JWT chat surface.
_CONVERSATION_READ = "conversation:read"


def _split_auth(auth_result: Any) -> tuple[User, Any]:
    """Accept dependency tuples and direct-user calls used by unit tests."""
    if isinstance(auth_result, tuple) and len(auth_result) == 2:
        return auth_result
    return auth_result, None


async def _history_reader(
    auth_result: tuple[User, Any] = Depends(deps.get_current_user_or_api_key),
) -> tuple[User, Any]:
    """Authenticate a chat-history read as a JWT user or as an API key.

    History reads are dual auth: the platform chat page speaks JWT while
    server-side Agent clients speak API keys. Only the JWT side carries RBAC; a
    key is authorized against its own resources by the endpoint.
    """
    current_user, api_key = auth_result
    if api_key is None and not current_user.is_active:
        await deps.get_current_active_user(current_user)
    if api_key is None and not deps.user_has_global_permission(
        current_user, _CONVERSATION_READ
    ):
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
            permission=_CONVERSATION_READ,
        )
    return current_user, api_key


def _agent_conversation_query(
    *,
    agent_id: UUID,
    user: User,
    search: str | None,
    created_after: datetime | None,
    created_before: datetime | None,
    sort_by: str,
    **scope: Any,
) -> Any:
    """Conversations of ``agent_id`` owned by ``user`` inside ``scope``."""
    query = Conversation.filter(
        agent_id=agent_id,
        user=user,
        is_internal_worker=False,
        **scope,
    )
    if search_text := (search or "").strip():
        query = query.filter(
            Q(title__icontains=search_text) | Q(id__icontains=search_text)
        )
    if created_after:
        query = query.filter(created_at__gte=created_after)
    if created_before:
        query = query.filter(created_at__lte=created_before)

    sort_field = (
        sort_by
        if sort_by in {"created_at", "updated_at", "message_count"}
        else "updated_at"
    )
    return query.order_by(f"-{sort_field}")


async def _conversation_page(
    query: Any,
    *,
    agent: Agent,
    page: int,
    page_size: int,
    viewer: User | None = None,
) -> dict[str, Any]:
    """Paginate a conversation query into the list response payload."""
    total = await query.count()
    skip = (page - 1) * page_size
    conversations = await query.offset(skip).limit(page_size)

    from app.services.document_agent_source import resolve_document_sources

    sources = (
        await resolve_document_sources([conv.id for conv in conversations], viewer)
        if viewer is not None
        else {}
    )

    items = []
    for conv in conversations:
        conv_data = ConversationListOut.model_validate(conv).model_dump()
        conv_data["agent_name"] = agent.name
        conv_data["agent_icon"] = agent.icon
        source = sources.get(conv.id)
        conv_data["document_source"] = source.model_dump() if source else None
        items.append(conv_data)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


async def _conversation_detail_payload(
    conversation: Conversation,
    current_user: User,
    *,
    api_key: Any = None,
    include_error_detail: bool = False,
) -> dict[str, Any]:
    """Conversation detail with visible messages, round steps and versions."""
    messages = await get_visible_conversation_messages(conversation.id)

    # Batch calculate version counts to avoid N+1 queries
    # Get all parent_ids we need to count
    root_ids = set()
    for m in messages:
        root_id = m.parent_id if m.parent_id else m.id
        root_ids.add(root_id)

    # Batch query version counts using GROUP BY
    version_counts: dict[str, int] = {}
    if root_ids:
        # Count children for each parent_id (canonical only - round steps are not versions)
        child_counts = (
            await Message.filter(parent_id__in=list(root_ids))
            .filter(Q(round_id__isnull=True) | Q(is_round_canonical=True))
            .annotate(count=Count("id"))
            .group_by("parent_id")
            .values("parent_id", "count")
        )

        for item in child_counts:
            version_counts[str(item["parent_id"])] = item["count"] + 1  # +1 for root

        # For root messages without children, set count to 1
        for root_id in root_ids:
            if str(root_id) not in version_counts:
                version_counts[str(root_id)] = 1

    # Build message outputs with pre-fetched version counts
    messages_out = await build_message_round_payloads(
        messages, include_error_detail=include_error_detail
    )
    canonical_messages = [m for m in messages if not m.round_id or m.is_round_canonical]
    for msg_data, m in zip(messages_out, canonical_messages, strict=False):
        root_id = m.parent_id if m.parent_id else m.id
        msg_data["version_count"] = version_counts.get(str(root_id), 1)

    # First convert to ConversationOut, then build ConversationWithMessages
    conv_out = ConversationOut.model_validate(conversation)
    conv_data = conv_out.model_dump()
    related_agent = conversation.agent
    conv_data["agent_name"] = related_agent.name if related_agent else None
    conv_data["agent_icon"] = related_agent.icon if related_agent else None
    run_query = _active_conversation_runs(conversation, current_user)
    if api_key is not None:
        run_query = run_query.filter(api_key_id=api_key.id)
    active_run = await run_query.first()
    conv_data["active_run_id"] = active_run.id if active_run else None
    from app.services.document_agent_source import resolve_document_source

    detail_source = await resolve_document_source(conversation.id, current_user)
    conv_data["document_source"] = detail_source.model_dump() if detail_source else None
    conv_data["messages"] = messages_out
    return conv_data


def _active_conversation_runs(conversation: Conversation, current_user: User):
    from app.models.agent_run import AgentRun, AgentRunStatus

    return AgentRun.filter(
        conversation_id=conversation.id,
        agent_id=conversation.agent_id,
        user_id=current_user.id,
        status__in=[
            AgentRunStatus.QUEUED,
            AgentRunStatus.RUNNING,
            AgentRunStatus.STOPPING,
            AgentRunStatus.COMPLETING,
            AgentRunStatus.WAITING,
        ],
    ).order_by("-submitted_at")


async def _delete_owned_conversation(conversation: Conversation) -> None:
    """Drop one conversation and its contribution to the agent totals."""
    # Update agent stats atomically to prevent race conditions
    await Agent.filter(id=conversation.agent_id).update(
        conversation_count=F("conversation_count") - 1,
        message_count=F("message_count") - conversation.message_count,
    )

    # Delete conversation (cascades to messages)
    await conversation.delete()


@router.get(
    "/{agent_id}/conversations", response_model=Response[PageData[ConversationListOut]]
)
async def list_agent_conversations(
    agent_id: UUID,
    search: str | None = Query(None),
    created_after: datetime | None = Query(None),
    created_before: datetime | None = Query(None),
    sort_by: str = Query("updated_at"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    exclude_external: bool = False,
    auth_result: Any = Depends(_history_reader),
) -> Any:
    """List the caller's own chat conversations with this agent.

    A JWT session (platform Agent Chat) lists only conversations that no API key
    created; an API key lists only the conversations it created itself.
    ``exclude_external`` removes conversations that originated from a Colsland
    document task or an external API call before counting and paginating.
    """
    current_user, api_key = _split_auth(auth_result)
    agent = await check_agent_access(agent_id, current_user)
    await deps.check_api_key_agent_access(api_key, agent_id)

    query = _agent_conversation_query(
        agent_id=agent_id,
        user=current_user,
        search=search,
        created_after=created_after,
        created_before=created_before,
        sort_by=sort_by,
        **history_origin_filter(api_key),
    )
    if exclude_external:
        hidden_ids = await external_conversation_ids(
            await query.values_list("id", flat=True)
        )
        if hidden_ids:
            query = query.exclude(id__in=list(hidden_ids))
    return success(
        data=await _conversation_page(
            query, agent=agent, page=page, page_size=page_size, viewer=current_user
        )
    )


@router.get("/{agent_id}/conversations/feed")
async def stream_conversation_feed(
    agent_id: UUID, auth_result: Any = Depends(_history_reader)
) -> StreamingResponse:
    """Stream platform-chat run status changes for one authorized Agent."""
    current_user, api_key = _split_auth(auth_result)
    if api_key is not None:
        raise BusinessError(
            code=ResponseCode.PERMISSION_DENIED,
            msg_key="operation_not_permitted",
            status_code=403,
        )
    await check_agent_access(agent_id, current_user)
    from app.services.conversation_feed import conversation_feed

    return StreamingResponse(
        conversation_feed(agent_id, current_user),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/my", response_model=Response[PageData[ConversationListOut]])
async def list_my_conversations(
    agent_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
    current_user: User = Depends(deps.PermissionChecker(_CONVERSATION_READ)),
) -> Any:
    """List all platform-chat conversations for current user."""
    query = Conversation.filter(
        user=current_user,
        is_internal_worker=False,
        **history_origin_filter(),
    )

    if agent_id:
        query = query.filter(agent_id=agent_id)

    total = await query.count()
    skip = (page - 1) * page_size
    conversations = await query.prefetch_related("agent").offset(skip).limit(page_size)

    from app.services.document_agent_source import resolve_document_sources

    sources = await resolve_document_sources(
        [conv.id for conv in conversations], current_user
    )

    conv_list = []
    for conv in conversations:
        conv_data = ConversationListOut.model_validate(conv).model_dump()
        related_agent = conv.agent
        conv_data["agent_name"] = related_agent.name if related_agent else None
        conv_data["agent_icon"] = related_agent.icon if related_agent else None
        source = sources.get(conv.id)
        conv_data["document_source"] = source.model_dump() if source else None
        conv_list.append(conv_data)

    return success(
        data={
            "items": conv_list,
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


async def _read_owned_conversation(
    conversation_id: UUID,
    current_user: User,
    api_key: Any,
    *,
    with_agent: bool,
    exclude_external: bool = False,
) -> Conversation:
    query = Conversation.filter(
        id=conversation_id,
        user=current_user,
        **history_origin_filter(api_key),
    )
    conversation = await (
        query.prefetch_related("agent")
        if with_agent
        else query.only("id", "agent_id", "updated_at", "api_key_id")
    ).first()

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    if exclude_external and await is_external_conversation(conversation.id):
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    if api_key is not None:
        if conversation.agent_id is None:
            raise BusinessError(
                code=ResponseCode.CONVERSATION_NOT_FOUND,
                msg_key="conversation_not_found",
                status_code=404,
            )
        await check_agent_access(conversation.agent_id, current_user)
        await deps.check_api_key_agent_access(api_key, conversation.agent_id)

    return conversation


@router.get(
    "/conversations/{conversation_id}/state",
    response_model=Response[ConversationStateOut],
)
async def get_conversation_state(
    conversation_id: UUID, auth_result: Any = Depends(_history_reader)
) -> Any:
    """Read the history update timestamp and active run without loading messages."""
    current_user, api_key = _split_auth(auth_result)
    conversation = await _read_owned_conversation(
        conversation_id, current_user, api_key, with_agent=False
    )
    active_run_ids = await (
        _active_conversation_runs(conversation, current_user)
        .filter(api_key_id=conversation.api_key_id)
        .limit(1)
        .values_list("id", flat=True)
    )
    return success(
        data=ConversationStateOut(
            updated_at=conversation.updated_at,
            active_run_id=active_run_ids[0] if active_run_ids else None,
        ).model_dump()
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=Response[ConversationWithMessages],
)
async def get_conversation(
    conversation_id: UUID,
    auth_result: Any = Depends(_history_reader),
    exclude_external: bool = False,
) -> Any:
    """Get one conversation of the caller's own chat surface, with messages.

    ``exclude_external`` is passed by the Chat page so a ``?conversation=``
    deep link cannot open a document/API conversation that the Chat list
    already hides. The orchestration history keeps the default (``False``).
    """
    current_user, api_key = _split_auth(auth_result)
    conversation = await _read_owned_conversation(
        conversation_id,
        current_user,
        api_key,
        with_agent=True,
        exclude_external=exclude_external,
    )
    return success(
        data=await _conversation_detail_payload(
            conversation, current_user, api_key=api_key
        )
    )


@router.patch(
    "/conversations/{conversation_id}", response_model=Response[ConversationOut]
)
async def update_conversation(
    *,
    conversation_id: UUID,
    conv_in: ConversationUpdate,
    current_user: User = Depends(deps.PermissionChecker(_CONVERSATION_READ)),
) -> Any:
    """Update conversation (e.g., rename)."""
    conversation = (
        await Conversation.filter(
            id=conversation_id,
            user=current_user,
            **history_origin_filter(),
        )
        .prefetch_related("agent")
        .first()
    )

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    if conv_in.title is not None:
        conversation.title = conv_in.title
        await conversation.save()

    conv_data = ConversationOut.model_validate(conversation).model_dump()
    related_agent = conversation.agent
    conv_data["agent_name"] = related_agent.name if related_agent else None
    conv_data["agent_icon"] = related_agent.icon if related_agent else None

    return success(data=conv_data, msg_key="conversation_updated")


@router.delete("/conversations/{conversation_id}", response_model=Response[dict])
async def delete_conversation(
    conversation_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("conversation:delete")),
) -> Any:
    """Delete a platform-chat conversation."""
    conversation = await Conversation.filter(
        id=conversation_id,
        user=current_user,
        **history_origin_filter(),
    ).first()

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    await _delete_owned_conversation(conversation)

    return success(data={"id": str(conversation_id)}, msg_key="conversation_deleted")


# ============ Orchestration logs ============
#
# The Agent log view is the owner's own history of everything this agent ran for
# them, so unlike the chat routes it spans every origin (JWT, API keys and
# quarantined sessions). Detail and delete live here so the chat-scoped routes
# can stay strictly separated.


@router.get(
    "/{agent_id}/logs/conversations",
    response_model=Response[PageData[ConversationListOut]],
)
async def list_agent_log_conversations(
    agent_id: UUID,
    search: str | None = Query(None),
    created_after: datetime | None = Query(None),
    created_before: datetime | None = Query(None),
    sort_by: str = Query("updated_at"),
    api_key_id: UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(deps.PermissionChecker(_CONVERSATION_READ)),
) -> Any:
    """List every conversation the caller has with this agent, any origin."""
    agent = await check_agent_access(agent_id, current_user)

    query = _agent_conversation_query(
        agent_id=agent_id,
        user=current_user,
        search=search,
        created_after=created_after,
        created_before=created_before,
        sort_by=sort_by,
    )
    if api_key_id is not None:
        query = query.filter(api_key_id=api_key_id)
    return success(
        data=await _conversation_page(
            query, agent=agent, page=page, page_size=page_size, viewer=current_user
        )
    )


@router.get(
    "/{agent_id}/logs/conversations/{conversation_id}",
    response_model=Response[ConversationWithMessages],
)
async def get_agent_log_conversation(
    agent_id: UUID,
    conversation_id: UUID,
    current_user: User = Depends(deps.PermissionChecker(_CONVERSATION_READ)),
) -> Any:
    """Get one logged conversation of this agent, whatever its origin."""
    await check_agent_access(agent_id, current_user)

    conversation = (
        await Conversation.filter(
            id=conversation_id,
            agent_id=agent_id,
            user=current_user,
        )
        .prefetch_related("agent")
        .first()
    )
    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    return success(
        data=await _conversation_detail_payload(
            conversation, current_user, include_error_detail=True
        )
    )


@router.delete(
    "/{agent_id}/logs/conversations/{conversation_id}",
    response_model=Response[dict],
)
async def delete_agent_log_conversation(
    agent_id: UUID,
    conversation_id: UUID,
    current_user: User = Depends(deps.PermissionChecker("conversation:delete")),
) -> Any:
    """Delete one logged conversation of this agent, whatever its origin."""
    await check_agent_access(agent_id, current_user)

    conversation = await Conversation.filter(
        id=conversation_id,
        agent_id=agent_id,
        user=current_user,
    ).first()
    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    await _delete_owned_conversation(conversation)

    return success(data={"id": str(conversation_id)}, msg_key="conversation_deleted")


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}",
    response_model=Response[dict],
)
async def delete_message(
    conversation_id: UUID,
    message_id: UUID,
    request: Request,
    current_user: User = Depends(deps.PermissionChecker("conversation:delete")),
) -> Any:
    """Delete a message from a platform-chat conversation."""
    conversation = await Conversation.filter(
        id=conversation_id,
        user=current_user,
        **history_origin_filter(),
    ).first()

    if not conversation:
        raise BusinessError(
            code=ResponseCode.CONVERSATION_NOT_FOUND,
            msg_key="conversation_not_found",
            status_code=404,
        )

    async with in_transaction() as conn:
        locked_conversation = await (
            Conversation.filter(id=conversation.id)
            .using_db(conn)
            .select_for_update()
            .first()
        )
        if not locked_conversation:
            raise BusinessError(
                code=ResponseCode.CONVERSATION_NOT_FOUND,
                msg_key="conversation_not_found",
                status_code=404,
            )

        locked_message = await (
            Message.filter(
                id=message_id,
                conversation_id=locked_conversation.id,
            )
            .using_db(conn)
            .select_for_update()
            .first()
        )
        if not locked_message:
            raise BusinessError(
                code=ResponseCode.MESSAGE_NOT_FOUND,
                msg_key="message_not_found",
                status_code=404,
            )

        tokens_to_remove = 0
        if locked_message.token_usage:
            tokens_to_remove = locked_message.token_usage.get(
                "prompt", 0
            ) + locked_message.token_usage.get("completion", 0)

        audit_before = AuditLogService.snapshot(locked_conversation, "conversation")
        updated_at = now_utc()
        await (
            Conversation.filter(id=locked_conversation.id)
            .using_db(conn)
            .update(
                message_count=F("message_count") - 1,
                token_usage=F("token_usage") - tokens_to_remove,
                updated_at=updated_at,
            )
        )
        await locked_conversation.refresh_from_db(using_db=conn)
        audit_after = AuditLogService.snapshot(locked_conversation, "conversation")
        await locked_message.delete(using_db=conn)

    await AuditLogService.log(
        user=current_user,
        action="delete_message",
        resource_type="message",
        resource_id=message_id,
        resource_name=getattr(locked_conversation, "title", None)
        or str(conversation_id),
        operation="delete",
        status="success",
        request=request,
        changes=AuditLogService.build_changes(audit_before, audit_after),
        metadata={"conversation_id": str(conversation_id)},
    )

    return success(data={"id": str(message_id)}, msg_key="message_deleted")
