"""Lifecycle helpers for the 1:1 personal Colsland Bot agent."""

from __future__ import annotations

from uuid import UUID, uuid4

from tortoise.exceptions import IntegrityError
from tortoise.transactions import in_transaction

from app.core.i18n import resolve_language, t
from app.models.agent import Agent, AgentStatus, AgentVisibility, RAGMode
from app.models.colsland import ColslandBot
from app.models.user import User
from app.schemas.response import BusinessError, ResponseCode


def is_colsland_bot_agent(agent: Agent | None) -> bool:
    """Return True when ``agent`` is a managed personal Colsland Bot."""
    return bool(getattr(agent, "is_colsland_bot", False))


def assert_not_colsland_bot_agent(agent: Agent, *, deleting: bool = False) -> None:
    """Reject deletion or general management mutations on a Colsland Bot."""
    if not is_colsland_bot_agent(agent):
        return
    if deleting:
        raise BusinessError(
            code=ResponseCode.CANNOT_DELETE_COLSLAND_BOT,
            msg_key="cannot_delete_colsland_bot",
            status_code=403,
        )
    raise BusinessError(
        code=ResponseCode.CANNOT_MODIFY_COLSLAND_BOT,
        msg_key="cannot_modify_colsland_bot",
        status_code=403,
    )


async def ensure_colsland_bot(user: User) -> tuple[ColslandBot, Agent]:
    """Return the user's unique Colsland Bot, lazily provisioning it once."""
    bot = (
        await ColslandBot.filter(user_id=user.id)
        .prefetch_related("agent", "agent__created_by")
        .first()
    )
    if bot is not None:
        return bot, bot.agent

    lang = await resolve_language(getattr(user, "locale", None))
    try:
        async with in_transaction() as conn:
            bot = (
                await ColslandBot.filter(user_id=user.id)
                .using_db(conn)
                .prefetch_related("agent", "agent__created_by")
                .first()
            )
            if bot is not None:
                return bot, bot.agent

            agent = await Agent.create(
                id=uuid4(),
                team=None,
                is_colsland_bot=True,
                name=t("colsland_bot_default_name", lang=lang),
                description=t("colsland_bot_default_description", lang=lang),
                model=None,
                status=AgentStatus.PUBLISHED,
                visibility=AgentVisibility.PRIVATE,
                rag_mode=RAGMode.OFF,
                enable_attachments=False,
                enable_memory=False,
                created_by=user,
                using_db=conn,
            )
            bot = await ColslandBot.create(
                id=uuid4(),
                user=user,
                agent=agent,
                using_db=conn,
            )
            bot.agent = agent
            return bot, agent
    except IntegrityError:
        bot = (
            await ColslandBot.filter(user_id=user.id)
            .prefetch_related("agent", "agent__created_by")
            .first()
        )
        if bot is None:
            raise
        return bot, bot.agent


async def delete_user_colsland_bot(user_id: UUID) -> None:
    """Remove a user's Colsland Bot binding and managed Agent during account deletion."""
    bot = await ColslandBot.filter(user_id=user_id).first()
    if bot is None:
        return
    agent_id = bot.agent_id
    await bot.delete()
    await Agent.filter(id=agent_id, is_colsland_bot=True).delete()
