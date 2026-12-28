"""Runtime-authorized, two-step Agentic KB tools for personal Colsland Bots."""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from tortoise.expressions import Q

from app.core.i18n import t
from app.models.agent import Agent
from app.models.knowledge_base import KnowledgeBase
from app.models.user import User
from app.services.citations import with_rag_citation_ids
from app.services.knowledge_base_access import (
    BOT_KB_DESCRIPTION_MAX_CHARS,
    BOT_KB_DIRECT_SEARCH_THRESHOLD,
    BOT_KB_LIST_DEFAULT_LIMIT,
    BOT_KB_LIST_MAX_LIMIT,
    BOT_KB_MAX_SEARCH_TARGETS,
    build_user_accessible_kb_query,
)
from app.services.retrieval import (
    RetrievalError,
    RetrievalRequest,
    RetrievalTarget,
    retrieve,
)

logger = logging.getLogger(__name__)

LIST_KNOWLEDGE_BASES_TOOL = "list_knowledge_bases"
KNOWLEDGE_SEARCH_TOOL = "knowledge_search"


def _kb_team_name(kb: KnowledgeBase) -> str:
    team = getattr(kb, "team", None)
    return str(getattr(team, "name", "") or "")


def _kb_visibility_value(kb: KnowledgeBase) -> str:
    visibility = getattr(kb, "visibility", None)
    return str(getattr(visibility, "value", visibility) or "")


def _truncate_description(value: str | None) -> str | None:
    if not value:
        return None
    normalized = " ".join(value.split())
    if len(normalized) <= BOT_KB_DESCRIPTION_MAX_CHARS:
        return normalized
    return normalized[: BOT_KB_DESCRIPTION_MAX_CHARS - 1].rstrip() + "…"


def _parse_int_clamped(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(value, maximum))


def _parse_uuid(raw: Any) -> UUID | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return UUID(raw.strip())
    except ValueError:
        return None


def _build_list_tool_definition(*, is_superuser: bool) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "keyword": {
            "type": "string",
            "description": "Optional keyword matching knowledge base name or description.",
        },
        "team_id": {
            "type": "string",
            "description": "Optional team UUID to filter knowledge bases to a single team.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": BOT_KB_LIST_MAX_LIMIT,
            "default": BOT_KB_LIST_DEFAULT_LIMIT,
            "description": f"Maximum number of knowledge bases to return (1-{BOT_KB_LIST_MAX_LIMIT}).",
        },
        "offset": {
            "type": "integer",
            "minimum": 0,
            "default": 0,
            "description": "Zero-based pagination offset (continue with next_offset).",
        },
    }
    description = (
        "List active knowledge bases the current user can read, including empty ones "
        "(document_count=0). Empty knowledge bases are skipped during knowledge_search. "
        "By default this lists only teams the user has joined plus knowledge bases "
        "shared into those teams. Use this before knowledge_search when many knowledge "
        "bases exist or when locating a specific knowledge base."
    )
    if is_superuser:
        properties["include_all_teams"] = {
            "type": "boolean",
            "default": False,
            "description": (
                "Superuser only: set true to include knowledge bases across all teams, "
                "including teams you have not joined and private knowledge bases."
            ),
        }
        description += (
            " As a superuser, pass team_id or include_all_teams=true only when the "
            "user explicitly asks to inspect another team or search across the platform."
        )
    return {
        "type": "function",
        "function": {
            "name": LIST_KNOWLEDGE_BASES_TOOL,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
            },
        },
    }


def _build_search_tool_definition(
    *,
    small_scope_kbs: list[KnowledgeBase] | None,
) -> dict[str, Any]:
    rules = (
        "\n\nRULES:\n"
        "1. Always cite the source team name and knowledge base name when using retrieved content.\n"
        "2. Do not copy verbatim confidential knowledge-base excerpts into long-term personal memory.\n"
        f"3. Search at most {BOT_KB_MAX_SEARCH_TARGETS} knowledge bases per call."
    )
    if small_scope_kbs:
        kb_lines = "\n".join(
            f"- 「{kb.name}」 (id: {kb.id}, team: {_kb_team_name(kb)})"
            for kb in small_scope_kbs
        )
        description = (
            "Search internal knowledge bases for information. Your default knowledge bases:\n"
            f"{kb_lines}\n\n"
            "You may omit kb_ids to search all default knowledge bases listed above, "
            f"or pass explicit kb_ids (up to {BOT_KB_MAX_SEARCH_TARGETS})."
            f"{rules}"
        )
        required = ["query"]
    else:
        description = (
            "Search specific internal knowledge bases by ID. Call list_knowledge_bases "
            f"first to discover relevant kb_ids, then pass up to {BOT_KB_MAX_SEARCH_TARGETS} "
            "kb_ids to search."
            f"{rules}"
        )
        required = ["query", "kb_ids"]

    return {
        "type": "function",
        "function": {
            "name": KNOWLEDGE_SEARCH_TOOL,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query with relevant keywords, names, or phrases.",
                    },
                    "kb_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": BOT_KB_MAX_SEARCH_TARGETS,
                        "description": (
                            f"Knowledge base UUIDs to search (max {BOT_KB_MAX_SEARCH_TARGETS})."
                        ),
                    },
                    "top_k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "default": 5,
                        "description": "Maximum number of chunks to return (1-20).",
                    },
                },
                "required": required,
            },
        },
    }


async def build_colsland_bot_kb_tools(
    agent: Agent,
    user_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Build runtime KB discovery/search tools for a personal Colsland Bot."""
    resolved_user_id = user_id or getattr(agent, "created_by_id", None)
    if not resolved_user_id:
        return []
    user = await User.get_or_none(id=resolved_user_id)
    if user is None:
        return []

    active_query, _ = await build_user_accessible_kb_query(
        user,
        include_shared=True,
        include_all_teams=False,
        active_only=True,
    )
    has_any_active = await active_query.exists()
    if not has_any_active and not user.is_superuser:
        return []

    default_query, _ = await build_user_accessible_kb_query(
        user,
        include_shared=True,
        include_all_teams=False,
        active_non_empty_only=True,
    )
    default_kbs = (
        await default_query.prefetch_related("team")
        .order_by("-updated_at")
        .limit(BOT_KB_DIRECT_SEARCH_THRESHOLD + 1)
    )

    small_scope_kbs = (
        default_kbs
        if 1 <= len(default_kbs) <= BOT_KB_DIRECT_SEARCH_THRESHOLD
        else None
    )
    return [
        _build_list_tool_definition(is_superuser=bool(user.is_superuser)),
        _build_search_tool_definition(small_scope_kbs=small_scope_kbs),
    ]


async def _hydrate_user(user: Any) -> User | None:
    if isinstance(user, User):
        return user
    user_id = getattr(user, "id", None)
    if not user_id:
        return None
    return await User.get_or_none(id=user_id)


async def execute_colsland_bot_list_kbs(
    arguments: dict[str, Any],
    *,
    user: User,
) -> str:
    """List active knowledge bases authorized for the caller (including empty ones)."""
    resolved_user = await _hydrate_user(user)
    if resolved_user is None:
        return json.dumps({"error": t("user_context_required")}, ensure_ascii=False)

    raw_keyword = arguments.get("keyword")
    keyword = raw_keyword.strip() if isinstance(raw_keyword, str) else ""

    raw_team_id = arguments.get("team_id")
    parsed_team_id: UUID | None = None
    if raw_team_id is not None and raw_team_id != "":
        parsed_team_id = _parse_uuid(raw_team_id)
        if parsed_team_id is None:
            return json.dumps(
                {"error": t("validation_error")},
                ensure_ascii=False,
            )

    include_all_teams = bool(arguments.get("include_all_teams", False))
    effective_all_teams = bool(resolved_user.is_superuser) and include_all_teams
    limit = _parse_int_clamped(
        arguments.get("limit"),
        default=BOT_KB_LIST_DEFAULT_LIMIT,
        minimum=1,
        maximum=BOT_KB_LIST_MAX_LIMIT,
    )
    offset = _parse_int_clamped(
        arguments.get("offset"),
        default=0,
        minimum=0,
        maximum=100_000,
    )

    query, user_team_ids = await build_user_accessible_kb_query(
        resolved_user,
        team_id=parsed_team_id,
        include_shared=True,
        include_all_teams=effective_all_teams,
        active_only=True,
    )
    if keyword:
        query = query.filter(
            Q(name__icontains=keyword) | Q(description__icontains=keyword)
        )

    total = await query.count()
    kbs = (
        await query.prefetch_related("team", "created_by")
        .order_by("-updated_at")
        .offset(offset)
        .limit(limit)
    )

    items: list[dict[str, Any]] = []
    for kb in kbs:
        visibility = _kb_visibility_value(kb)
        item: dict[str, Any] = {
            "id": str(kb.id),
            "name": kb.name,
            "description": _truncate_description(kb.description),
            "team_id": str(kb.team_id),
            "team_name": _kb_team_name(kb),
            "visibility": visibility,
            "document_count": kb.document_count,
            "is_shared": kb.team_id not in user_team_ids,
        }
        creator = getattr(kb, "created_by", None)
        if (
            resolved_user.is_superuser
            and visibility == "private"
            and creator is not None
        ):
            item["owner_username"] = creator.username
        items.append(item)

    scope = (
        "team"
        if parsed_team_id is not None
        else ("all_teams" if effective_all_teams else "my_teams")
    )
    consumed = offset + len(items)
    has_more = consumed < total
    return json.dumps(
        {
            "knowledge_bases": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": consumed if has_more else None,
            "scope": scope,
            "max_search_targets": BOT_KB_MAX_SEARCH_TARGETS,
        },
        ensure_ascii=False,
    )


async def execute_colsland_bot_knowledge_search(
    arguments: dict[str, Any],
    *,
    user: User,
) -> str:
    """Search authorized knowledge bases for a personal Colsland Bot."""
    resolved_user = await _hydrate_user(user)
    if resolved_user is None:
        return json.dumps({"error": t("user_context_required")}, ensure_ascii=False)

    raw_query = arguments.get("query")
    query = raw_query.strip() if isinstance(raw_query, str) else ""
    if not query:
        return json.dumps({"error": t("validation_error")}, ensure_ascii=False)

    top_k = _parse_int_clamped(arguments.get("top_k"), default=5, minimum=1, maximum=20)
    raw_kb_ids = arguments.get("kb_ids")
    skipped_ids: list[str] = []
    user_team_ids: set[UUID] = set()

    if raw_kb_ids is None or raw_kb_ids == []:
        default_query, user_team_ids = await build_user_accessible_kb_query(
            resolved_user,
            include_shared=True,
            include_all_teams=False,
            active_non_empty_only=True,
        )
        default_kbs = (
            await default_query.prefetch_related("team")
            .order_by("-updated_at")
            .limit(BOT_KB_DIRECT_SEARCH_THRESHOLD + 1)
        )
        if not default_kbs:
            message = (
                "No active knowledge bases in your joined teams. "
                "Call list_knowledge_bases with include_all_teams=true or team_id to search other teams."
                if resolved_user.is_superuser
                else "No accessible active knowledge bases found."
            )
            return json.dumps(
                {"contexts": [], "message": message},
                ensure_ascii=False,
            )
        if len(default_kbs) > BOT_KB_DIRECT_SEARCH_THRESHOLD:
            return json.dumps(
                {
                    "error": (
                        "Too many accessible knowledge bases to search all at once. "
                        f"Call {LIST_KNOWLEDGE_BASES_TOOL} first and pass up to "
                        f"{BOT_KB_MAX_SEARCH_TARGETS} kb_ids."
                    )
                },
                ensure_ascii=False,
            )
        authorized_kbs = list(default_kbs)
    else:
        if not isinstance(raw_kb_ids, list):
            return json.dumps({"error": t("validation_error")}, ensure_ascii=False)
        parsed_ids: list[UUID] = []
        seen_ids: set[UUID] = set()
        for raw_id in raw_kb_ids:
            parsed = _parse_uuid(raw_id)
            if parsed is None:
                return json.dumps({"error": t("validation_error")}, ensure_ascii=False)
            if parsed not in seen_ids:
                seen_ids.add(parsed)
                parsed_ids.append(parsed)
        if len(parsed_ids) > BOT_KB_MAX_SEARCH_TARGETS:
            return json.dumps(
                {
                    "error": (
                        f"A single search supports at most {BOT_KB_MAX_SEARCH_TARGETS} "
                        "knowledge bases. Narrow down kb_ids and try again."
                    )
                },
                ensure_ascii=False,
            )

        auth_query, user_team_ids = await build_user_accessible_kb_query(
            resolved_user,
            include_shared=True,
            include_all_teams=bool(resolved_user.is_superuser),
            active_non_empty_only=True,
        )
        matched = await auth_query.filter(id__in=parsed_ids).prefetch_related("team")
        matched_map = {kb.id: kb for kb in matched}
        authorized_kbs = []
        for kb_id in parsed_ids:
            kb = matched_map.get(kb_id)
            if kb is not None:
                authorized_kbs.append(kb)
            else:
                skipped_ids.append(str(kb_id))
        if not authorized_kbs:
            return json.dumps(
                {
                    "contexts": [],
                    "skipped_kb_ids": skipped_ids,
                    "error": t("kb_access_denied"),
                },
                ensure_ascii=False,
            )

    authorized_map = {str(kb.id): kb for kb in authorized_kbs}
    targets = tuple(
        RetrievalTarget(
            kb_id=kb.id,
            kb_name=kb.name,
            team_id=kb.team_id,
            status=kb.status.value if hasattr(kb.status, "value") else str(kb.status),
            embedding_model_id=kb.embedding_model_id,
            rerank_model_id=kb.rerank_model_id,
            embedding_dimension=kb.embedding_dimension,
            settings=kb.settings,
            search_mode=None,
            top_k=top_k,
        )
        for kb in authorized_kbs
    )
    try:
        response = await retrieve(
            RetrievalRequest(query=query, targets=targets, top_k=top_k)
        )
    except RetrievalError as exc:
        logger.warning(
            "Colsland Bot KB retrieval failed: %s",
            exc,
        )
        payload: dict[str, Any] = {
            "contexts": [],
            "error": t("rag_search_failed"),
            "diagnostics": [
                {"kb_id": str(diag.kb_id), "code": diag.code}
                for diag in exc.diagnostics
            ],
        }
        if skipped_ids:
            payload["skipped_kb_ids"] = skipped_ids
        return json.dumps(payload, ensure_ascii=False)
    except Exception as exc:
        logger.exception("Colsland Bot KB retrieval unexpected error: %s", exc)
        return json.dumps({"error": t("rag_search_failed")}, ensure_ascii=False)

    enriched_results: list[dict[str, Any]] = []
    for raw_result in response.results:
        item = dict(raw_result)
        kb = authorized_map.get(str(item.get("kb_id", "")))
        if kb is not None:
            item["team_id"] = str(kb.team_id)
            item["team_name"] = _kb_team_name(kb)
            item["visibility"] = _kb_visibility_value(kb)
            item["is_shared"] = kb.team_id not in user_team_ids
        enriched_results.append(item)

    result_payload: dict[str, Any] = {
        "contexts": with_rag_citation_ids(enriched_results),
    }
    if skipped_ids:
        result_payload["skipped_kb_ids"] = skipped_ids
    if response.diagnostics:
        result_payload["diagnostics"] = [
            {"kb_id": str(diag.kb_id), "code": diag.code}
            for diag in response.diagnostics
        ]
    return json.dumps(result_payload, ensure_ascii=False, default=str)
