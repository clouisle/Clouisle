"""Personal Colsland Bot endpoint."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api import deps
from app.models.agent import Agent, Conversation
from app.models.colsland import ColslandBot
from app.models.user import User
from app.schemas.colsland import ColslandBotOut, ColslandBotUpdate
from app.schemas.response import Response, success
from app.services.audit_log import AuditLogService
from app.services.colsland_bot import ensure_colsland_bot

router = APIRouter()


def _build_bot_out(
    bot: ColslandBot,
    agent: Agent,
    conversation_id: UUID | None,
) -> ColslandBotOut:
    return ColslandBotOut(
        id=bot.id,
        agent_id=agent.id,
        conversation_id=conversation_id,
        name=agent.name,
        description=agent.description,
        system_prompt=agent.system_prompt,
        opening_message=agent.opening_message,
        icon=agent.icon,
        avatar_url=agent.avatar_url,
        created_at=bot.created_at,
        updated_at=bot.updated_at,
    )


async def _latest_conversation_id(agent_id: UUID, user_id: UUID) -> UUID | None:
    conversation = (
        await Conversation.filter(
            agent_id=agent_id,
            user_id=user_id,
            api_key_id__isnull=True,
        )
        .order_by("-updated_at")
        .first()
    )
    return conversation.id if conversation else None


@router.get("", response_model=Response[ColslandBotOut])
async def get_my_colsland_bot(
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Return the current user's unique Colsland Bot, creating it lazily once."""
    bot, agent = await ensure_colsland_bot(current_user)
    conversation_id = await _latest_conversation_id(agent.id, current_user.id)
    return success(data=_build_bot_out(bot, agent, conversation_id))


@router.patch("", response_model=Response[ColslandBotOut])
async def update_my_colsland_bot(
    data: ColslandBotUpdate,
    request: Request,
    current_user: User = Depends(deps.get_current_active_user),
) -> Any:
    """Update customizable fields on the current user's personal Colsland Bot."""
    bot, agent = await ensure_colsland_bot(current_user)
    before = AuditLogService.snapshot(agent, "agent")

    updatable_fields = ("name", "description", "system_prompt", "opening_message")
    updated_any = False
    for field_name in updatable_fields:
        if field_name in data.model_fields_set:
            setattr(agent, field_name, getattr(data, field_name))
            updated_any = True

    if updated_any:
        await agent.save()

    after = AuditLogService.snapshot(agent, "agent")
    changes = AuditLogService.build_changes(before, after)
    await AuditLogService.log(
        user=current_user,
        action="update_colsland_bot",
        resource_type="agent",
        resource_id=agent.id,
        resource_name=agent.name,
        operation="update",
        status="success",
        request=request,
        changes=changes,
    )

    conversation_id = await _latest_conversation_id(agent.id, current_user.id)
    return success(data=_build_bot_out(bot, agent, conversation_id))
