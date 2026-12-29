"""Shared chat context preparation helpers for agent chat flows."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID


from app.llm.errors import ContextLengthError
from clouisle_harness.context import (
    DEFAULT_OUTPUT_TOKEN_RESERVE,
    DEFAULT_SAFETY_MARGIN_TOKENS,
    TokenBudget,
    build_token_budget,
)
from app.schemas.response import BusinessError
from app.llm.token_counter import count_message_tokens, count_tokens
from app.llm.types import (
    ContentPart,
    ContentType,
    FunctionCall,
    Message,
    MessageRole,
    ToolCall,
)
from app.models.agent import (
    Agent,
    Conversation,
    Message as ConversationMessage,
    MessageRole as ConversationMessageRole,
    MessageRoundRole,
    MessageRoundStatus,
)
from app.services.message_branching import (
    get_visible_conversation_messages,
    get_visible_conversation_messages_after,
    is_message_on_active_branch,
)
from app.services.system_prompt import (
    CHAT_MODE,
    FILE_CONTENT_PLACEHOLDER,
    LANGUAGE_INSTRUCTIONS,
    MARKDOWN_IMAGE_DISPLAY_INSTRUCTION,
    MEMORY_SYSTEM_INSTRUCTION,
    SANDBOX_SYSTEM_INSTRUCTION,
    append_prompt_section as _append_prompt_section,
    build_system_prompt,
    build_system_prompt_with_language,
    get_language_instruction,
    has_sandbox_tools as _has_sandbox_tools,
)

# Re-exported from ``system_prompt`` so existing imports
# ``from app.services.chat_context import ...`` keep working.
__all__ = [
    "CHAT_MODE",
    "FILE_CONTENT_PLACEHOLDER",
    "LANGUAGE_INSTRUCTIONS",
    "MARKDOWN_IMAGE_DISPLAY_INSTRUCTION",
    "MEMORY_SYSTEM_INSTRUCTION",
    "SANDBOX_SYSTEM_INSTRUCTION",
    "_append_prompt_section",
    "_build_system_prompt",
    "_has_sandbox_tools",
    "build_system_prompt",
    "build_system_prompt_with_language",
    "get_language_instruction",
]

logger = logging.getLogger(__name__)

DEFAULT_SUMMARY_MAX_TOKENS = 1000
DEFAULT_SUMMARY_TRIGGER_RATIO = 0.9
DEFAULT_SUMMARY_RESERVE_RATIO = 0.15
DEFAULT_SUMMARY_SOFT_TRIGGER_TOKENS = 160_000
DEFAULT_MAX_REHYDRATED_ASSET_VIEWS = 6
DEFAULT_RECENT_TAIL_TOKENS = 20000
# Minimum tokens kept verbatim after the summary when the window is small.
MIN_RECENT_TAIL_TOKENS = 0
CONTEXT_SUMMARY_TIMEOUT_SECONDS = 180.0
CONTEXT_SUMMARY_MAX_ATTEMPTS = 3
CONTEXT_SUMMARY_RETRY_DELAY_SECONDS = 2.0
CONTEXT_SUMMARY_PREFIX = (
    "Earlier conversation summary (older history was replaced by this summary):"
)
_HISTORICAL_SUMMARY_CONTEXT = (
    f"{CONTEXT_SUMMARY_PREFIX}\n"
    "This is a historical snapshot, not a new request. For task status and next "
    "steps, newer explicit updates in the messages that follow supersede this "
    "snapshot. Keep older facts and constraints that have not been superseded."
)
# Active-round checkpoint summaries run inside a live tool loop: one bounded
# attempt, and only when the whole covered transcript fits without truncation.
ACTIVE_ROUND_SUMMARY_TIMEOUT_SECONDS = 45.0
ACTIVE_ROUND_SUMMARY_MAX_TOKENS = 600
ACTIVE_ROUND_SUMMARY_TRANSCRIPT_TOKENS = 8000
DEFAULT_CONTEXT_COMPRESSION_CONFIG = {
    "summary_max_tokens": DEFAULT_SUMMARY_MAX_TOKENS,
    "emit_sse_events": True,
}


@dataclass(slots=True)
class PreparedModelContext:
    messages: list[Message]
    token_budget: TokenBudget
    compression: CompressionMeta
    protected_indexes: set[int] = field(default_factory=set)


@dataclass(slots=True)
class CompressionMeta:
    stage: Literal["none", "macro", "micro", "fallback"]
    before_tokens: int
    after_tokens: int
    input_budget: int
    summary_turns: int = 0
    pressure_level: Literal["normal", "auto_compact", "over_budget"] = "normal"
    trigger_ratio: float = DEFAULT_SUMMARY_TRIGGER_RATIO
    utilization_before: float = 0.0
    utilization_after: float = 0.0
    policy_used: str = "preflight_summary"
    actions: list[str] | None = None
    context_limit: int = 0
    output_reserve: int = 0
    safety_margin: int = 0
    summary_source_tokens: int = 0
    summary_result_tokens: int = 0
    summary_saved_tokens: int = 0
    system_tokens: int = 0
    tool_definition_tokens: int = 0
    current_turn_tokens: int = 0
    context_limit_source: str = "configured"
    # Content-free diagnostics for the durable active-round checkpoint.
    active_round_checkpoint: dict[str, Any] | None = None


def _history_override_is_active_delta(
    history_override: Sequence[Any] | None,
    protected_round_id: UUID | str | None,
) -> bool:
    return bool(
        history_override
        and protected_round_id is not None
        and not any(
            _normalize_override_role(_get_override_value(item, "role")) == "user"
            for item in history_override
        )
        and any(
            _matches_protected_round(
                _get_override_value(item, "round_id"), protected_round_id
            )
            for item in history_override
        )
    )


def _normalize_round_history_order(
    history: Sequence[ConversationMessage],
) -> list[ConversationMessage]:
    """Ensure each round's canonical assistant_final follows its step/tool rows."""
    round_buckets: dict[str, list[ConversationMessage]] = {}
    for msg in history:
        rid = getattr(msg, "round_id", None)
        if rid is not None:
            round_buckets.setdefault(str(rid), []).append(msg)

    if not round_buckets:
        return list(history)

    def _round_sort_key(msg: ConversationMessage) -> tuple[int, int]:
        r_role = getattr(msg, "round_role", None)
        r_role_val = getattr(r_role, "value", r_role)
        is_canonical = bool(getattr(msg, "is_round_canonical", False))
        if (
            msg.role == ConversationMessageRole.USER
            or r_role_val == MessageRoundRole.USER_INPUT.value
        ):
            bucket = 0
        elif is_canonical and r_role_val == MessageRoundRole.ASSISTANT_FINAL.value:
            bucket = 2
        else:
            bucket = 1
        r_idx = getattr(msg, "round_index", 0) or 0
        return (bucket, int(r_idx))

    ordered: list[ConversationMessage] = []
    emitted_rounds: set[str] = set()
    for msg in history:
        rid = getattr(msg, "round_id", None)
        if rid is None:
            ordered.append(msg)
            continue
        key = str(rid)
        if key in emitted_rounds:
            continue
        emitted_rounds.add(key)
        bucket_msgs = round_buckets[key]
        if len(bucket_msgs) > 1:
            bucket_msgs.sort(key=_round_sort_key)
        ordered.extend(bucket_msgs)
    return ordered


def _matches_protected_round(
    round_id: Any,
    protected_round_id: UUID | str | None,
) -> bool:
    return (
        protected_round_id is not None
        and round_id is not None
        and str(round_id) == str(protected_round_id)
    )


def _append_message(
    messages: list[Message],
    protected_indexes: set[int],
    message: Message,
    *,
    protect: bool = False,
    meta: list[dict[str, Any]] | None = None,
    round_id: UUID | str | None = None,
    round_role: str | None = None,
    is_round_canonical: bool | None = None,
    tool_call_id: str | None = None,
    tool_calls: Any = None,
    source_role: str | None = None,
    source_message_id: Any = None,
    **extra: Any,
) -> None:
    """Append a flattened message.

    When ``meta`` is provided it records round/protocol metadata (parallel to
    ``messages``) that turn-aware compaction uses to select safe cut points.
    """
    messages.append(message)
    index = len(messages) - 1
    if protect:
        protected_indexes.add(index)
    if meta is not None:
        entry: dict[str, Any] = {
            "index": index,
            "role": message.role.value
            if hasattr(message.role, "value")
            else str(message.role),
            "round_id": round_id,
            "round_role": round_role,
            "is_round_canonical": is_round_canonical,
            "tool_call_id": tool_call_id,
            "tool_calls": tool_calls,
            "source_role": source_role,
            "source_message_id": source_message_id,
        }
        entry.update(extra)
        meta.append(entry)


def _safe_json_loads(value: str | None) -> dict[str, Any] | None:
    if not value:
        return None
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _build_skill_llm_summary(payload: dict[str, Any]) -> str | None:
    result = payload.get("result")
    if not isinstance(result, dict) or result.get("type") != "skill_instructions":
        return None

    raw_skill = result.get("skill")
    skill = raw_skill if isinstance(raw_skill, dict) else {}
    display_name = skill.get("display_name") or skill.get("name") or "Skill"
    status = result.get("status") or "loaded"
    return f"Skill instructions for {display_name} were {status}."


def _build_media_llm_summary(
    tool_name: str | None, payload: dict[str, Any]
) -> str | None:
    kind = payload.get("kind")
    if kind == "media.image":
        if payload.get("error"):
            return f"Image generation failed: {payload['error']}"
        count = len(payload.get("images") or [])
        model = payload.get("model")
        model_suffix = f" using model {model}" if model else ""
        return (
            f"Image generation succeeded. Generated {count} image"
            f"{'s' if count != 1 else ''}{model_suffix}."
        )

    if kind == "media.video":
        status = payload.get("status") or "unknown"
        if payload.get("error") or status == "failed":
            message = payload.get("error") or "unknown error"
            return f"Video generation failed: {message}"
        if status in {"pending", "processing"}:
            task_id = payload.get("task_id") or "unknown"
            return f"Video generation started. Task {task_id} is {status}."
        model = payload.get("model")
        model_suffix = f" using model {model}" if model else ""
        return f"Video generation succeeded{model_suffix}."

    return None


def summarize_tool_result_for_llm(
    tool_name: str | None,
    stored_content: str,
) -> str:
    from app.utils.tool_output import render_tool_output

    payload = _safe_json_loads(stored_content)
    if not payload:
        return stored_content
    return (
        _build_media_llm_summary(tool_name, payload)
        or _build_skill_llm_summary(payload)
        or render_tool_output(tool_name, payload)
    )


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def _truncate_text(value: str | None, max_chars: int) -> str:
    normalized = _normalize_text(value)
    if len(normalized) <= max_chars:
        return normalized
    return f"{normalized[: max_chars - 3].rstrip()}..."


def _limit_summary_text(value: str, max_chars: int) -> str:
    if len(value) <= max_chars:
        return value
    return f"{value[: max_chars - 3].rstrip()}..."


def _stringify_content(content: str | list[ContentPart] | None) -> str:
    if isinstance(content, str):
        return content
    if not content:
        return ""

    parts: list[str] = []
    for part in content:
        if part.type == ContentType.TEXT and part.text:
            parts.append(part.text)
        elif part.type == ContentType.IMAGE:
            parts.append("[image]")
    return "\n".join(parts)


def _get_override_value(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _normalize_override_role(role: Any) -> str | None:
    if role is None:
        return None
    if hasattr(role, "value"):
        return str(role.value)
    return str(role)


def _build_system_prompt(
    agent: Agent,
    conversation: Conversation,
    user_locale: str | None,
) -> str:
    """Build the system prompt for the chat endpoint.

    Thin adapter over :func:`app.services.system_prompt.build_system_prompt`:
    extracts conversation template variables and fixes the invocation mode to
    chat. Kept so existing callers/tests keep their signature.
    """
    variables = getattr(conversation, "variables", None)
    is_bot_coordinator = bool(
        getattr(agent, "is_colsland_bot", False)
        and not getattr(conversation, "is_internal_worker", False)
    )
    return build_system_prompt(
        agent,
        variables=dict(variables) if variables else None,
        user_locale=user_locale,
        invocation_mode=CHAT_MODE,
        is_bot_coordinator=is_bot_coordinator,
    )


async def _resolve_message_asset_parts(
    attachments: Sequence[Any],
    *,
    conversation: Conversation,
    user: Any,
    agent: Agent,
    model_config: Any,
    input_capabilities: Any,
) -> tuple[list[ContentPart], str]:
    from app.services.asset_view import resolve_view_content

    from app.models.asset import AssetScopeType
    from app.services.asset_access import resolve_authorized_asset_ref

    parts: list[ContentPart] = []
    documents: list[dict[str, Any]] = []
    seen: set[str] = set()
    for attachment in attachments:
        source = (
            attachment.get("image", attachment)
            if isinstance(attachment, dict)
            else attachment
        )
        ref = (
            source.get("asset_ref")
            if isinstance(source, dict)
            else getattr(source, "asset_ref", None)
        )
        if not ref or ref in seen:
            continue
        seen.add(ref)
        asset = await resolve_authorized_asset_ref(
            ref,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation.id,
            user=user,
            expected_team_id=getattr(agent, "team_id", None),
        )
        mime_type = asset.content_type.split(";", 1)[0].strip().lower()
        if not mime_type.startswith(("image/", "audio/", "video/")):
            documents.append(
                {
                    "ref": ref,
                    "filename": asset.display_filename,
                    "mime_type": mime_type,
                    "size": asset.size,
                    "reading": "Use read_asset for bounded lines and search_asset to locate text; continue until eof to read the entire document.",
                }
            )
            continue
        asset, part, marker = await resolve_view_content(
            ref,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation.id,
            user=user,
            agent=agent,
            model_config=model_config,
            input_capabilities=input_capabilities,
        )
        if part is not None:
            parts.append(part)
    return parts, json.dumps(
        {"documents": documents}, ensure_ascii=False
    ) if documents else ""


def _build_current_user_content(
    user_message: str,
    current_images: Sequence[Any] | None,
    input_capabilities: Any,
    resolved_parts: Sequence[ContentPart] = (),
) -> str | list[ContentPart]:
    if resolved_parts:
        return [ContentPart(type=ContentType.TEXT, text=user_message), *resolved_parts]
    return user_message


def _append_file_content_to_user_content(
    content: str | list[ContentPart],
    file_content: str | None,
) -> str | list[ContentPart]:
    if not file_content:
        return content
    section = f"<uploaded_files>\n{file_content.strip()}\n</uploaded_files>"
    if isinstance(content, list):
        return [
            *content,
            ContentPart(type=ContentType.TEXT, text=section),
        ]
    if not content:
        return section
    return f"{content}\n\n{section}"


async def _build_file_content_for_user_message(
    *,
    agent: Agent,
    file_urls: Sequence[Any] | None,
    legacy_files: Sequence[Any] | None = None,
    user_locale: str | None,
    tool_timeouts: dict[str, Any] | None,
    user: Any,
    source_message: ConversationMessage | None = None,
) -> str:
    if not file_urls and not legacy_files:
        return ""
    from app.api.v1.endpoints.chat_tools import build_file_content_for_context

    content, updated_file_urls = await build_file_content_for_context(
        agent=agent,
        file_urls=list(file_urls) if file_urls else None,
        legacy_files=list(legacy_files) if legacy_files else None,
        user_locale=user_locale,
        tool_timeouts=tool_timeouts,
        user=user,
    )
    if source_message is not None and updated_file_urls is not None:
        if source_message.file_urls != updated_file_urls:
            source_message.file_urls = updated_file_urls
            await source_message.save(update_fields=["file_urls"])
    return content


async def _rehydrate_asset_view_marker(
    marker_content: str,
    *,
    tool_name: str | None,
    user: Any,
    conversation: Conversation,
    agent: Agent,
    model_config: Any,
) -> list[ContentPart] | None:
    if tool_name != "view_asset":
        return None
    try:
        persisted = json.loads(marker_content)
    except (TypeError, ValueError):
        return None
    if (
        isinstance(persisted, dict)
        and persisted.get("kind") == "asset.view.persisted"
        and persisted.get("version") == 1
    ):
        marker_content = persisted.get("marker")
    if not isinstance(marker_content, str):
        return None
    try:
        marker = json.loads(marker_content)
    except (TypeError, ValueError):
        return None
    if (
        not isinstance(marker, dict)
        or marker.get("kind") != "asset.view"
        or marker.get("version") != 1
    ):
        return None
    if not isinstance(marker.get("ref"), str) or not isinstance(
        marker.get("checksum"), str
    ):
        return None
    from app.models.asset import AssetScopeType
    from app.services.asset_view import resolve_view_content

    if marker.get("scope_type") != AssetScopeType.CONVERSATION.value or marker.get(
        "scope_id"
    ) != str(conversation.id):
        raise BusinessError(code=4040, msg_key="file_not_found", status_code=404)

    try:
        asset, part, resolved_marker = await resolve_view_content(
            marker["ref"],
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation.id,
            user=user,
            model_config=model_config,
            agent=agent,
            extracted_text=bool(marker.get("extracted_text")),
            selection=marker.get("selection"),
        )
    except BusinessError:
        from app.services.document_agent_assets import is_document_bound_ref

        if await is_document_bound_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation.id,
            ref=marker["ref"],
        ):
            return None
        raise
    resolved = json.loads(resolved_marker)
    if (
        str(asset.id) != marker.get("asset_id")
        or asset.checksum != marker["checksum"]
        or asset.content_type.split(";", 1)[0].strip().lower()
        != str(marker.get("mime_type", "")).lower()
        or resolved.get("wire_mime_type") != marker.get("wire_mime_type")
        or resolved.get("modality") != marker.get("modality")
        or resolved.get("representation", {}).get("kind")
        != marker.get("representation", {}).get("kind")
        or part is None
        or part.type.value != marker.get("modality")
    ):
        raise BusinessError(code=4040, msg_key="file_not_found", status_code=404)
    return [
        ContentPart(
            type=ContentType.TEXT,
            text=f"Viewed attachment {asset.display_filename} ({part.type.value}).",
        ),
        part,
    ]


def _build_omitted_asset_view_content(
    marker_content: str, *, tool_name: str | None
) -> str | None:
    """Return a compact text placeholder for older ``view_asset`` results outside the window."""
    if tool_name != "view_asset" or not isinstance(marker_content, str):
        return None
    try:
        persisted = json.loads(marker_content)
    except (TypeError, ValueError):
        return None
    display: dict[str, Any] = {}
    inner_raw: Any = persisted
    if (
        isinstance(persisted, dict)
        and persisted.get("kind") == "asset.view.persisted"
        and persisted.get("version") == 1
    ):
        if isinstance(persisted.get("display"), dict):
            display = dict(persisted["display"])
        inner_raw = persisted.get("marker")
        if isinstance(inner_raw, str):
            try:
                inner_raw = json.loads(inner_raw)
            except (TypeError, ValueError):
                return None
    if (
        not isinstance(inner_raw, dict)
        or inner_raw.get("kind") != "asset.view"
        or inner_raw.get("version") != 1
        or not isinstance(inner_raw.get("ref"), str)
    ):
        return None
    summary: dict[str, Any] = {**display}
    summary.setdefault("kind", "asset.view")
    summary["ref"] = inner_raw["ref"]
    if inner_raw.get("modality"):
        summary.setdefault("modality", inner_raw["modality"])
    summary["omitted_from_context"] = True
    summary["note"] = (
        f"Older viewed asset payload omitted to save context; "
        f"call view_asset(ref={inner_raw['ref']!r}) to inspect again."
    )
    return json.dumps(summary, ensure_ascii=False)


async def _rehydrate_asset_views_windowed(
    items: Sequence[tuple[int, str | None, str]],
    *,
    max_rehydrated: int,
    conversation: Conversation,
    user: Any,
    agent: Agent,
    model_config: Any,
) -> tuple[dict[int, list[ContentPart] | None], dict[int, str]]:
    """Concurrently rehydrate only the most recent ``max_rehydrated`` asset views.

    Older ``view_asset`` tool messages are downgraded to compact text notices
    without loading image/media bytes, preserving prompt budget and latency.
    """
    view_items = [
        (key, tool_name, content)
        for key, tool_name, content in items
        if tool_name == "view_asset"
    ]
    if not view_items:
        return {}, {}
    keep_count = max(int(max_rehydrated), 0)
    keep_start = max(len(view_items) - keep_count, 0)
    to_rehydrate = view_items[keep_start:]
    older = view_items[:keep_start]

    replay_map: dict[int, list[ContentPart] | None] = {}
    omitted_map: dict[int, str] = {}

    for key, tool_name, content in older:
        omitted = _build_omitted_asset_view_content(content, tool_name=tool_name)
        if omitted is not None:
            omitted_map[key] = omitted
            replay_map[key] = None
        else:
            # Malformed markers still go through the fail-closed validator.
            to_rehydrate.append((key, tool_name, content))

    if to_rehydrate:
        resolved = await asyncio.gather(
            *(
                _rehydrate_asset_view_marker(
                    content,
                    tool_name=tool_name,
                    conversation=conversation,
                    user=user,
                    agent=agent,
                    model_config=model_config,
                )
                for _, tool_name, content in to_rehydrate
            )
        )
        for (key, _, _), parts in zip(to_rehydrate, resolved, strict=True):
            replay_map[key] = parts

    return replay_map, omitted_map


def _build_assistant_tool_calls(
    raw_tool_calls: list[dict[str, Any]] | None,
) -> tuple[list[ToolCall] | None, set[str]]:
    if not raw_tool_calls:
        return None, set()

    tool_calls: list[ToolCall] = []
    valid_tool_call_ids: set[str] = set()
    for tool_call in raw_tool_calls:
        tool_call_id = tool_call.get("id", "")
        valid_tool_call_ids.add(tool_call_id)
        arguments = tool_call.get("arguments", {})
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments)
        payload: dict[str, Any] = {
            "id": tool_call_id,
            "type": "function",
            "function": FunctionCall(
                name=tool_call.get("name", ""),
                arguments=arguments,
            ),
        }
        for metadata_key in ("provider_id", "thought_signature"):
            value = tool_call.get(metadata_key)
            if value is not None:
                payload[metadata_key] = value
        tool_calls.append(ToolCall.model_validate(payload))
    return tool_calls, valid_tool_call_ids


def _parallel_step_key(
    message: Message, entry: dict[str, Any]
) -> tuple[str, int] | None:
    """Identify one original model turn persisted as split assistant steps.

    Per-tool persistence writes each parallel call as its own assistant step,
    and a durable pause may persist the executed prefix and the resumed suffix
    separately. Gemini requires every parallel ``function_call`` of one model
    turn to precede all of its ``function_response`` parts, so those steps are
    merged again before the provider view is built.
    """
    if message.role != MessageRole.ASSISTANT or not message.tool_calls:
        return None
    if entry.get("round_role") != "assistant_step":
        return None
    round_id = entry.get("round_id")
    iteration = entry.get("iteration_index")
    if round_id is None or iteration is None:
        return None
    try:
        return str(round_id), int(iteration)
    except (TypeError, ValueError):
        return None


def _merge_split_parallel_tool_steps(
    messages: list[Message],
    protected_indexes: set[int],
    meta: list[dict[str, Any]],
) -> tuple[list[Message], set[int], list[dict[str, Any]]]:
    """Re-group split parallel calls of one model turn ahead of their results."""
    if len(messages) < 2 or len(meta) != len(messages):
        return messages, protected_indexes, meta

    merged_messages: list[Message] = []
    merged_meta: list[dict[str, Any]] = []
    merged_protected: set[int] = set()

    def emit(message: Message, entry: dict[str, Any], source: int) -> None:
        merged_meta.append({**entry, "index": len(merged_messages)})
        merged_messages.append(message)
        if source in protected_indexes:
            merged_protected.add(len(merged_messages) - 1)

    index = 0
    while index < len(messages):
        key = _parallel_step_key(messages[index], meta[index])
        if key is None:
            emit(messages[index], meta[index], index)
            index += 1
            continue

        step_indexes: list[int] = []
        tool_indexes: list[int] = []
        asset_indexes: list[int] = []
        call_ids: set[str] = set()
        scan = index
        while scan < len(messages):
            message = messages[scan]
            if _parallel_step_key(message, meta[scan]) == key:
                step_indexes.append(scan)
                call_ids.update(call.id for call in message.tool_calls or () if call.id)
                scan += 1
                continue
            if (
                message.role == MessageRole.TOOL
                and message.tool_call_id
                and message.tool_call_id in call_ids
            ):
                tool_indexes.append(scan)
                scan += 1
                continue
            if (
                message.role == MessageRole.USER
                and meta[scan].get("source_role") == "asset_view"
            ):
                asset_indexes.append(scan)
                scan += 1
                continue
            break

        if len(step_indexes) <= 1:
            emit(messages[index], meta[index], index)
            index += 1
            continue

        calls: list[ToolCall] = []
        seen_ids: set[str] = set()
        content: Any = None
        reasoning: str | None = None
        provider_parts: list[dict[str, Any]] | None = None
        for step_index in step_indexes:
            step = messages[step_index]
            if content is None and step.content:
                content = step.content
            if reasoning is None and step.reasoning_content:
                reasoning = step.reasoning_content
            if provider_parts is None and step.provider_parts:
                provider_parts = [dict(part) for part in step.provider_parts]
            for call in step.tool_calls or ():
                if call.id and call.id in seen_ids:
                    continue
                if call.id:
                    seen_ids.add(call.id)
                calls.append(call)

        merged_entry = {
            **meta[step_indexes[0]],
            "index": len(merged_messages),
            "tool_calls": tuple(calls),
        }
        merged_messages.append(
            Message(
                role=MessageRole.ASSISTANT,
                content=content,
                reasoning_content=reasoning,
                tool_calls=tuple(calls),
                provider_parts=provider_parts,
            )
        )
        merged_meta.append(merged_entry)
        if any(step in protected_indexes for step in step_indexes):
            merged_protected.add(len(merged_messages) - 1)
        for tool_index in tool_indexes:
            emit(messages[tool_index], meta[tool_index], tool_index)
        for asset_index in asset_indexes:
            emit(messages[asset_index], meta[asset_index], asset_index)
        index = scan

    return merged_messages, merged_protected, merged_meta


def _message_to_token_payload(message: Message) -> dict[str, Any]:
    return message.model_dump(exclude_none=True, mode="json")


def _estimate_message_tokens(
    messages: Sequence[Message], model_id: str | None, provider: str | None
) -> int:
    payload = [_message_to_token_payload(message) for message in messages]
    return count_message_tokens(
        payload,
        model_id=model_id,
        provider=provider,
        include_tool_calls=True,
    )


def get_context_compression_config(agent: Agent) -> dict[str, Any]:
    """Get agent context compression config merged with defaults.

    Compression cannot be switched off: legacy stored ``enabled`` values are
    dropped so an old agent document cannot disable the runtime safety net.
    """
    config = dict(DEFAULT_CONTEXT_COMPRESSION_CONFIG)
    raw_config = getattr(agent, "context_compression_config", None) or {}
    if isinstance(raw_config, dict):
        config.update(raw_config)
    config.pop("enabled", None)
    return config


async def _build_messages_with_file_content(
    *,
    agent: Agent,
    conversation: Conversation,
    user_message: str,
    file_content: str | None,
    user_locale: str | None,
    history_override: Sequence[Any] | None,
    current_images: Sequence[Any] | None,
    input_capabilities: Any,
    model_config: Any,
    current_user_message_id: UUID | None = None,
    include_current_user_message: bool,
    exclude_message_ids: Sequence[UUID] | None,
    history_before_message_created_at: datetime | None,
    tool_timeouts: dict[str, Any] | None = None,
    user: Any = None,
    protected_round_id: UUID | str | None = None,
    context_summary_text: str | None = None,
    history_after_message_id: UUID | None = None,
) -> tuple[list[Message], set[int], list[dict[str, Any]]]:
    """Build the model-ready message list plus parallel round metadata.

    The third return value is a ``meta`` list aligned with ``messages``; each
    entry records the source round/protocol fields (round_id, round_role,
    canonical flag, tool_call_id, source message id) needed by turn-aware
    compaction to select cut points at complete round boundaries.
    """
    active_round_delta = _history_override_is_active_delta(
        history_override, protected_round_id
    )
    messages: list[Message] = []
    protected_indexes: set[int] = set()
    meta: list[dict[str, Any]] = []
    valid_tool_call_ids: set[str] = set()
    deferred_asset_parts: list[ContentPart] = []

    def flush_asset_parts() -> None:
        if not deferred_asset_parts:
            return
        _append_message(
            messages,
            protected_indexes,
            Message(role=MessageRole.USER, content=list(deferred_asset_parts)),
            protect=protected_round_id is not None,
            meta=meta,
            round_id=protected_round_id,
            round_role="user_input",
            is_round_canonical=False,
            source_role="asset_view",
        )
        deferred_asset_parts.clear()

    system_prompt_content = _build_system_prompt(
        agent=agent,
        conversation=conversation,
        user_locale=user_locale,
    )

    activity_ledger = ""
    if bool(getattr(agent, "is_colsland_bot", False)) and not bool(
        getattr(conversation, "is_internal_worker", False)
    ):
        from app.services.bot_activity import build_active_activities_ledger
        from app.services.colsland_bot_coordinator_tools import (
            build_coordinator_system_instruction,
        )

        # Keep static Coordinator instructions in the system prompt for prefix
        # prompt caching; untrusted dynamic activity data is injected below as
        # a delimited user-context message instead of system instructions.
        system_prompt_content = (
            f"{system_prompt_content}\n\n"
            f"{build_coordinator_system_instruction(user_locale)}"
        ).strip()
        conv_user_id = getattr(conversation, "user_id", None)
        conv_id = getattr(conversation, "id", None)
        if conv_user_id is not None and conv_id is not None:
            try:
                activity_ledger = await build_active_activities_ledger(
                    conv_user_id, conv_id
                )
            except Exception:
                logger.debug(
                    "Failed to build active activities ledger for conversation %s",
                    conv_id,
                    exc_info=True,
                )

    _append_message(
        messages,
        protected_indexes,
        Message(
            role=MessageRole.SYSTEM,
            content=system_prompt_content,
        ),
        meta=meta,
    )
    if activity_ledger:
        _append_message(
            messages,
            protected_indexes,
            Message(
                role=MessageRole.USER,
                content=activity_ledger,
            ),
            meta=meta,
            source_role="activity_ledger",
        )
    if context_summary_text:
        _append_message(
            messages,
            protected_indexes,
            Message(
                role=MessageRole.USER,
                content=f"{_HISTORICAL_SUMMARY_CONTEXT}\n\n{context_summary_text}",
            ),
            meta=meta,
            source_role="summary",
        )

    current_attachments = list(current_images or ())
    (
        resolved_current_parts,
        extracted_current_files,
    ) = await _resolve_message_asset_parts(
        current_attachments,
        conversation=conversation,
        user=user,
        agent=agent,
        model_config=model_config,
        input_capabilities=input_capabilities,
    )
    current_content = _build_current_user_content(
        user_message=user_message,
        current_images=current_images,
        input_capabilities=input_capabilities,
        resolved_parts=resolved_current_parts,
    )
    current_content = _append_file_content_to_user_content(
        current_content,
        "\n\n".join(filter(None, [file_content, extracted_current_files])),
    )
    if history_override is not None and not active_round_delta:
        compression_cfg = get_context_compression_config(agent)
        max_rehydrated_views = int(
            compression_cfg.get(
                "max_rehydrated_asset_views", DEFAULT_MAX_REHYDRATED_ASSET_VIEWS
            )
        )
        override_view_items: list[tuple[int, str | None, str]] = []
        preview_valid_ids: set[str] = set()
        for idx, hist_msg in enumerate(history_override):
            role = _normalize_override_role(_get_override_value(hist_msg, "role"))
            if role == "assistant":
                _, new_ids = _build_assistant_tool_calls(
                    _get_override_value(hist_msg, "tool_calls")
                )
                preview_valid_ids.update(new_ids)
            elif role == "tool":
                tc_id = _get_override_value(hist_msg, "tool_call_id")
                t_name = _get_override_value(hist_msg, "tool_name")
                if tc_id and tc_id in preview_valid_ids and t_name == "view_asset":
                    override_view_items.append(
                        (idx, t_name, _get_override_value(hist_msg, "content") or "")
                    )
        override_replays, override_omitted = await _rehydrate_asset_views_windowed(
            override_view_items,
            max_rehydrated=max_rehydrated_views,
            conversation=conversation,
            user=user,
            agent=agent,
            model_config=model_config,
        )
        has_current_round_user_in_override = any(
            _normalize_override_role(_get_override_value(hist_msg, "role")) == "user"
            and _matches_protected_round(
                _get_override_value(hist_msg, "round_id"),
                protected_round_id,
            )
            for hist_msg in history_override
        )
        current_user_inserted = False
        for idx, hist_msg in enumerate(history_override):
            role = _normalize_override_role(_get_override_value(hist_msg, "role"))
            if role != "tool":
                flush_asset_parts()
            content = _get_override_value(hist_msg, "content")
            protect = _matches_protected_round(
                _get_override_value(hist_msg, "round_id"),
                protected_round_id,
            )
            if (
                protect
                and role != "user"
                and not current_user_inserted
                and not has_current_round_user_in_override
            ):
                _append_message(
                    messages,
                    protected_indexes,
                    Message(role=MessageRole.USER, content=current_content),
                    protect=True,
                    meta=meta,
                    **{
                        "round_id": _get_override_value(hist_msg, "round_id"),
                        "round_role": "user_input",
                        "is_round_canonical": True,
                        "source_role": "user",
                        "source_message_id": None,
                    },
                )
                current_user_inserted = True
            if role == "user":
                override_file_content = await _build_file_content_for_user_message(
                    agent=agent,
                    file_urls=[],
                    legacy_files=_get_override_value(hist_msg, "files"),
                    user_locale=user_locale,
                    tool_timeouts=tool_timeouts,
                    user=user,
                )
                override_parts, extracted_files = await _resolve_message_asset_parts(
                    _get_override_value(hist_msg, "file_urls", []) or [],
                    conversation=conversation,
                    user=user,
                    agent=agent,
                    model_config=model_config,
                    input_capabilities=input_capabilities,
                )
                override_file_content = "\n\n".join(
                    filter(None, [override_file_content, extracted_files])
                )
                _append_message(
                    messages,
                    protected_indexes,
                    Message(
                        role=MessageRole.USER,
                        content=_append_file_content_to_user_content(
                            [
                                ContentPart(type=ContentType.TEXT, text=content or ""),
                                *override_parts,
                            ]
                            if override_parts
                            else (content or ""),
                            override_file_content,
                        ),
                    ),
                    protect=protect,
                    meta=meta,
                    **{
                        "round_id": _get_override_value(hist_msg, "round_id"),
                        "round_role": _get_override_value(hist_msg, "round_role"),
                        "is_round_canonical": _get_override_value(
                            hist_msg, "is_round_canonical"
                        ),
                        "source_role": "user",
                        "source_message_id": None,
                    },
                )
            elif role == "assistant":
                tool_calls, new_tool_call_ids = _build_assistant_tool_calls(
                    _get_override_value(hist_msg, "tool_calls")
                )
                valid_tool_call_ids.update(new_tool_call_ids)
                _append_message(
                    messages,
                    protected_indexes,
                    Message(
                        role=MessageRole.ASSISTANT,
                        content=content,
                        reasoning_content=_get_override_value(
                            hist_msg,
                            "reasoning_content",
                        ),
                        tool_calls=tool_calls,
                        provider_parts=_get_override_value(hist_msg, "provider_parts"),
                    ),
                    protect=protect,
                    meta=meta,
                    **{
                        "round_id": _get_override_value(hist_msg, "round_id"),
                        "round_role": _get_override_value(hist_msg, "round_role"),
                        "is_round_canonical": _get_override_value(
                            hist_msg, "is_round_canonical"
                        ),
                        "tool_calls": tool_calls,
                        "provider_parts": _get_override_value(
                            hist_msg, "provider_parts"
                        ),
                        "iteration_index": _get_override_value(
                            hist_msg, "iteration_index"
                        ),
                        "source_role": "assistant",
                        "source_message_id": None,
                    },
                )
            elif role == "tool":
                tool_call_id = _get_override_value(hist_msg, "tool_call_id")
                tool_name = _get_override_value(hist_msg, "tool_name")
                if tool_call_id and tool_call_id in valid_tool_call_ids:
                    replay_parts = override_replays.get(idx)
                    omitted_content = override_omitted.get(idx)
                    _append_message(
                        messages,
                        protected_indexes,
                        Message(
                            role=MessageRole.TOOL,
                            name=tool_name,
                            content=json.dumps(
                                json.loads(content or "{}").get(
                                    "display", {"kind": "asset.view"}
                                ),
                                ensure_ascii=False,
                            )
                            if replay_parts
                            else omitted_content
                            if omitted_content is not None
                            else summarize_tool_result_for_llm(
                                tool_name, content or ""
                            ),
                            tool_call_id=tool_call_id,
                        ),
                        protect=protect,
                        meta=meta,
                        **{
                            "round_id": _get_override_value(hist_msg, "round_id"),
                            "round_role": _get_override_value(hist_msg, "round_role"),
                            "is_round_canonical": _get_override_value(
                                hist_msg, "is_round_canonical"
                            ),
                            "source_role": "tool",
                            "source_message_id": None,
                        },
                    )
                    if replay_parts:
                        deferred_asset_parts.extend(replay_parts)
        flush_asset_parts()
        if not current_user_inserted and not has_current_round_user_in_override:
            _append_message(
                messages,
                protected_indexes,
                Message(role=MessageRole.USER, content=current_content),
                protect=protected_round_id is not None,
                meta=meta,
                round_role="user_input",
                is_round_canonical=True,
                source_role="user",
            )
        messages, protected_indexes, meta = _merge_split_parallel_tool_steps(
            messages, protected_indexes, meta
        )
        return messages, protected_indexes, meta

    if history_after_message_id:
        after_history = await get_visible_conversation_messages_after(
            conversation.id,
            after_message_id=history_after_message_id,
            before_created_at=history_before_message_created_at,
            exclude_message_ids=exclude_message_ids,
        )
        history = (
            after_history
            if after_history is not None
            else await get_visible_conversation_messages(
                conversation.id,
                before_created_at=history_before_message_created_at,
                exclude_message_ids=exclude_message_ids,
            )
        )
    else:
        history = await get_visible_conversation_messages(
            conversation.id,
            before_created_at=history_before_message_created_at,
            exclude_message_ids=exclude_message_ids,
        )
    if active_round_delta:
        history = [
            message
            for message in history
            if not _matches_protected_round(message.round_id, protected_round_id)
        ]
    history = _normalize_round_history_order(history)
    compression_cfg = get_context_compression_config(agent)
    max_rehydrated_views = int(
        compression_cfg.get(
            "max_rehydrated_asset_views", DEFAULT_MAX_REHYDRATED_ASSET_VIEWS
        )
    )
    combined_view_items: list[tuple[int, str | None, str]] = []
    preview_valid_ids: set[str] = set()
    for hist_idx, msg in enumerate(history):
        if msg.role == ConversationMessageRole.ASSISTANT:
            _, new_ids = _build_assistant_tool_calls(msg.tool_calls)
            preview_valid_ids.update(new_ids)
        elif (
            msg.role == ConversationMessageRole.TOOL
            and msg.tool_call_id
            and msg.tool_call_id in preview_valid_ids
            and msg.tool_name == "view_asset"
        ):
            combined_view_items.append((hist_idx, msg.tool_name, msg.content or ""))
    delta_offset = len(history)
    if active_round_delta:
        for delta_idx, hist_msg in enumerate(history_override or ()):
            role = _normalize_override_role(_get_override_value(hist_msg, "role"))
            if role == "assistant":
                _, new_ids = _build_assistant_tool_calls(
                    _get_override_value(hist_msg, "tool_calls")
                )
                preview_valid_ids.update(new_ids)
            elif role == "tool":
                tc_id = _get_override_value(hist_msg, "tool_call_id")
                t_name = _get_override_value(hist_msg, "tool_name")
                if tc_id and tc_id in preview_valid_ids and t_name == "view_asset":
                    combined_view_items.append(
                        (
                            delta_offset + delta_idx,
                            t_name,
                            _get_override_value(hist_msg, "content") or "",
                        )
                    )
    combined_replays, combined_omitted = await _rehydrate_asset_views_windowed(
        combined_view_items,
        max_rehydrated=max_rehydrated_views,
        conversation=conversation,
        user=user,
        agent=agent,
        model_config=model_config,
    )
    current_user_inserted = any(
        msg.role == ConversationMessageRole.USER
        and current_user_message_id
        and msg.id == current_user_message_id
        and include_current_user_message
        for msg in history
    )
    for hist_idx, msg in enumerate(history):
        protect = _matches_protected_round(msg.round_id, protected_round_id)
        if msg.role != ConversationMessageRole.TOOL:
            flush_asset_parts()
        if msg.role == ConversationMessageRole.USER:
            if current_user_message_id and msg.id == current_user_message_id:
                if include_current_user_message:
                    _append_message(
                        messages,
                        protected_indexes,
                        Message(role=MessageRole.USER, content=current_content),
                        protect=protect or protected_round_id is not None,
                        meta=meta,
                        round_id=msg.round_id,
                        round_role=(
                            msg.round_role.value if msg.round_role else "user_input"
                        ),
                        is_round_canonical=True,
                        source_role="user",
                        source_message_id=msg.id,
                    )
                    current_user_inserted = True
                continue
            historical_attachments = list(msg.file_urls or [])
            from app.models.asset import AssetScopeRef, AssetScopeType, MessageAsset

            links = (
                await MessageAsset.filter(message_id=msg.id)
                .prefetch_related("asset")
                .order_by("position")
            )
            for link in links:
                binding = await AssetScopeRef.get_or_none(
                    scope_type=AssetScopeType.CONVERSATION,
                    scope_id=conversation.id,
                    asset_id=link.asset_id,
                )
                if binding is not None:
                    historical_attachments.append(
                        {
                            "asset_ref": binding.ref,
                            "filename": link.asset.display_filename,
                            "mime_type": link.asset.content_type,
                        }
                    )
            historical_parts, extracted_files = await _resolve_message_asset_parts(
                historical_attachments,
                conversation=conversation,
                user=user,
                agent=agent,
                model_config=model_config,
                input_capabilities=input_capabilities,
            )
            _append_message(
                messages,
                protected_indexes,
                Message(
                    role=MessageRole.USER,
                    content=_append_file_content_to_user_content(
                        [
                            ContentPart(type=ContentType.TEXT, text=msg.content),
                            *historical_parts,
                        ]
                        if historical_parts
                        else msg.content,
                        extracted_files,
                    ),
                ),
                protect=protect,
                meta=meta,
                round_id=msg.round_id,
                round_role=(msg.round_role.value if msg.round_role else "user_input"),
                is_round_canonical=True,
                source_role="user",
                source_message_id=msg.id,
            )
            continue

        if msg.role == ConversationMessageRole.ASSISTANT:
            round_status = getattr(msg, "round_status", None)
            round_status_val = getattr(round_status, "value", round_status)
            round_role = getattr(msg, "round_role", None)
            round_role_val = getattr(round_role, "value", round_role)
            if (
                getattr(msg, "is_round_canonical", False)
                and round_role_val == MessageRoundRole.ASSISTANT_FINAL.value
                and round_status_val in (MessageRoundStatus.STEERED.value, None)
                and not (msg.content or "").strip()
                and not (msg.reasoning_content or "").strip()
                and not getattr(msg, "provider_parts", None)
                and not msg.tool_calls
            ):
                continue
            tool_calls, new_tool_call_ids = _build_assistant_tool_calls(msg.tool_calls)
            valid_tool_call_ids.update(new_tool_call_ids)
            _append_message(
                messages,
                protected_indexes,
                Message(
                    role=MessageRole.ASSISTANT,
                    content=msg.content,
                    reasoning_content=msg.reasoning_content,
                    tool_calls=tool_calls,
                    provider_parts=getattr(msg, "provider_parts", None),
                ),
                protect=protect,
                meta=meta,
                round_id=msg.round_id,
                round_role=(msg.round_role.value if msg.round_role else None),
                is_round_canonical=msg.is_round_canonical,
                tool_calls=tool_calls,
                iteration_index=getattr(msg, "iteration_index", None),
                source_role="assistant",
                source_message_id=msg.id,
                created_at=getattr(msg, "created_at", None),
            )
            continue

        if (
            msg.role == ConversationMessageRole.TOOL
            and msg.tool_call_id
            and msg.tool_call_id in valid_tool_call_ids
        ):
            replay_parts = combined_replays.get(hist_idx)
            omitted_content = combined_omitted.get(hist_idx)
            _append_message(
                messages,
                protected_indexes,
                Message(
                    role=MessageRole.TOOL,
                    name=msg.tool_name,
                    content=json.dumps(
                        json.loads(msg.content).get("display", {"kind": "asset.view"}),
                        ensure_ascii=False,
                    )
                    if replay_parts
                    else omitted_content
                    if omitted_content is not None
                    else summarize_tool_result_for_llm(msg.tool_name, msg.content),
                    tool_call_id=msg.tool_call_id,
                ),
                protect=protect,
                meta=meta,
                round_id=msg.round_id,
                round_role=(msg.round_role.value if msg.round_role else "tool_result"),
                is_round_canonical=msg.is_round_canonical,
                tool_call_id=msg.tool_call_id,
                source_role="tool",
                source_message_id=msg.id,
                created_at=getattr(msg, "created_at", None),
            )
            if replay_parts:
                marker = json.loads(msg.content)
                current_message_parts = (
                    current_content if isinstance(current_content, list) else []
                )
                already_in_current = any(
                    getattr(getattr(part, part.type.value, None), "asset_ref", None)
                    == marker.get("ref")
                    for part in current_message_parts
                )
                if not already_in_current:
                    deferred_asset_parts.extend(replay_parts)
    flush_asset_parts()
    if (
        active_round_delta
        and include_current_user_message
        and not current_user_inserted
    ):
        _append_message(
            messages,
            protected_indexes,
            Message(role=MessageRole.USER, content=current_content),
            protect=True,
            meta=meta,
            round_role="user_input",
            is_round_canonical=True,
            source_role="user",
        )

    if not include_current_user_message:
        _append_message(
            messages,
            protected_indexes,
            Message(role=MessageRole.USER, content=current_content),
            protect=protected_round_id is not None,
            meta=meta,
            round_role="user_input",
            is_round_canonical=True,
            source_role="user",
        )
    if active_round_delta:
        for delta_idx, hist_msg in enumerate(history_override or ()):
            role = _normalize_override_role(_get_override_value(hist_msg, "role"))
            if role != "tool":
                flush_asset_parts()
            round_role = _get_override_value(hist_msg, "round_role")
            if role == "user" and round_role != "user_input":
                continue
            protect = _matches_protected_round(
                _get_override_value(hist_msg, "round_id"), protected_round_id
            )
            content = _get_override_value(hist_msg, "content") or ""
            if role == "user":
                _append_message(
                    messages,
                    protected_indexes,
                    Message(
                        role=MessageRole.USER,
                        content=content,
                    ),
                    protect=protect,
                    meta=meta,
                    **{
                        "round_id": _get_override_value(hist_msg, "round_id"),
                        "round_role": round_role or "user_input",
                        "is_round_canonical": _get_override_value(
                            hist_msg, "is_round_canonical"
                        ),
                        "source_role": "user",
                        "source_message_id": None,
                    },
                )
            elif role == "assistant":
                tool_calls, new_tool_call_ids = _build_assistant_tool_calls(
                    _get_override_value(hist_msg, "tool_calls")
                )
                valid_tool_call_ids.update(new_tool_call_ids)
                _append_message(
                    messages,
                    protected_indexes,
                    Message(
                        role=MessageRole.ASSISTANT,
                        content=content,
                        reasoning_content=_get_override_value(
                            hist_msg, "reasoning_content"
                        ),
                        tool_calls=tool_calls,
                        provider_parts=_get_override_value(hist_msg, "provider_parts"),
                    ),
                    protect=protect,
                    meta=meta,
                    **{
                        "round_id": _get_override_value(hist_msg, "round_id"),
                        "round_role": _get_override_value(hist_msg, "round_role"),
                        "is_round_canonical": _get_override_value(
                            hist_msg, "is_round_canonical"
                        ),
                        "tool_calls": tool_calls,
                        "provider_parts": _get_override_value(
                            hist_msg, "provider_parts"
                        ),
                        "iteration_index": _get_override_value(
                            hist_msg, "iteration_index"
                        ),
                        "source_role": "assistant",
                        "source_message_id": None,
                    },
                )
            elif role == "tool":
                tool_call_id = _get_override_value(hist_msg, "tool_call_id")
                tool_name = _get_override_value(hist_msg, "tool_name")
                if tool_call_id and tool_call_id in valid_tool_call_ids:
                    replay_parts = combined_replays.get(delta_offset + delta_idx)
                    omitted_content = combined_omitted.get(delta_offset + delta_idx)
                    _append_message(
                        messages,
                        protected_indexes,
                        Message(
                            role=MessageRole.TOOL,
                            name=tool_name,
                            content=content
                            if replay_parts
                            else omitted_content
                            if omitted_content is not None
                            else summarize_tool_result_for_llm(tool_name, content),
                            tool_call_id=tool_call_id,
                        ),
                        protect=protect,
                        meta=meta,
                        round_id=_get_override_value(hist_msg, "round_id"),
                        round_role=_get_override_value(hist_msg, "round_role"),
                        is_round_canonical=_get_override_value(
                            hist_msg, "is_round_canonical"
                        ),
                        tool_call_id=tool_call_id,
                        source_role="tool",
                        source_message_id=None,
                    )
                    if replay_parts:
                        deferred_asset_parts.extend(replay_parts)
    flush_asset_parts()

    messages, protected_indexes, meta = _merge_split_parallel_tool_steps(
        messages, protected_indexes, meta
    )
    return messages, protected_indexes, meta


async def build_model_messages(
    *,
    agent: Agent,
    conversation: Conversation,
    user_message: str,
    file_content: str | None = None,
    user_locale: str | None = None,
    history_override: Sequence[Any] | None = None,
    current_images: Sequence[Any] | None = None,
    model_config: Any = None,
    input_capabilities: Any = None,
    current_user_message_id: UUID | None = None,
    include_current_user_message: bool = False,
    exclude_message_ids: Sequence[UUID] | None = None,
    history_before_message_created_at: datetime | None = None,
    tool_timeouts: dict[str, Any] | None = None,
    user: Any = None,
    protected_round_id: UUID | str | None = None,
) -> list[Message]:
    """Build model-ready messages for agent chat flows."""
    messages, _, _meta = await _build_messages_with_file_content(
        agent=agent,
        conversation=conversation,
        user_message=user_message,
        file_content=file_content,
        user_locale=user_locale,
        history_override=history_override,
        current_images=current_images,
        input_capabilities=input_capabilities,
        model_config=model_config,
        current_user_message_id=current_user_message_id,
        include_current_user_message=include_current_user_message,
        exclude_message_ids=exclude_message_ids,
        history_before_message_created_at=history_before_message_created_at,
        tool_timeouts=tool_timeouts,
        user=user,
        protected_round_id=protected_round_id,
    )
    return messages


def truncate_text_to_tokens(
    text: str,
    *,
    max_tokens: int,
    model_id: str | None = None,
    provider: str | None = None,
    marker: str = "\n...[truncated]...\n",
) -> tuple[str, bool]:
    """Keep the head and tail of text within a model-token limit."""
    if not text:
        return "", False
    token_count = count_tokens(text, model_id=model_id, provider=provider)
    if token_count <= max_tokens:
        return text, False
    chars_per_token = max(len(text) / token_count, 1)
    budget_chars = max(int(max_tokens * chars_per_token), 1)
    head_chars = max(int(budget_chars * 0.7), 1)
    tail_chars = max(budget_chars - head_chars, 0)
    marker = "\n...[truncated]...\n"
    return f"{text[:head_chars]}{marker}{text[len(text) - tail_chars :]}", True


def _assess_pressure(
    tokens: int,
    *,
    trigger_budget: int,
    input_budget: int,
) -> Literal["normal", "warning", "auto_compact", "blocking", "over_budget"]:
    if tokens > input_budget:
        return "over_budget"
    if tokens > trigger_budget:
        return "auto_compact"
    return "normal"


_TOOL_EVIDENCE_TRAILER = (
    "\n\nExact historical tool result fields (older observations):\n"
)


def _historical_tool_evidence(
    messages: Sequence[Message],
    previous: str,
    *,
    max_tokens: int,
    model_id: str,
    provider: str | None,
) -> tuple[str, int]:
    from app.services.context_checkpoint import compact_tool_result_preview

    # Keep a bounded head and tail: the first observations can include stable
    # identifiers, while the latest observations give them chronological context.
    rows = previous.splitlines()
    for message in messages:
        if message.role == MessageRole.TOOL and isinstance(message.content, str):
            preview = compact_tool_result_preview(message.content)
            if preview and (not rows or rows[-1] != preview):
                rows.append(preview)
    ordered = rows
    if not ordered:
        return "", 0
    # Give the oldest observation first claim, then prefer recent observations.
    # Emit in chronological order, and never splice or truncate a JSON row.
    selected = []
    evidence = ""
    used = 0
    for index in dict.fromkeys((0, len(ordered) - 1, len(ordered) - 2, 1)):
        if not 0 <= index < len(ordered):
            continue
        indexes = sorted([*selected, index])
        candidate = _TOOL_EVIDENCE_TRAILER + "\n".join(ordered[i] for i in indexes)
        tokens = count_tokens(candidate, model_id=model_id, provider=provider)
        if tokens < max_tokens:
            selected = indexes
            evidence, used = candidate, tokens
    return evidence, used


def _render_summary_transcript(
    messages: Sequence[Message], *, compact_tool_results: bool = False
) -> str:
    from app.services.context_checkpoint import compact_tool_result_preview

    lines: list[str] = []
    for message in messages:
        role = (
            message.role.value if hasattr(message.role, "value") else str(message.role)
        )
        text = _stringify_content(message.content)
        if role == "tool":
            if compact_tool_results:
                preview = compact_tool_result_preview(text)
                payload = _safe_json_loads(text) if preview else None
                if preview and (
                    not payload
                    or "result" not in payload
                    or "result" in json.loads(preview)
                ):
                    text = f"Retained fields (other fields omitted): {preview}"
            header = "TOOL result"
            tool_name = getattr(message, "tool_name", None) or getattr(
                message, "name", None
            )
            if tool_name:
                header += f" for {tool_name}"
            lines.append(f"{header}:\n{text or '(empty)'}")
            continue
        if message.tool_calls:
            calls = "; ".join(
                f"{tool_call.function.name}({tool_call.function.arguments})"
                for tool_call in message.tool_calls
                if tool_call.function
            )
            rendered = f"ASSISTANT tool calls: {calls}"
            if text:
                rendered += f"\n{text}"
            lines.append(rendered)
            continue
        lines.append(f"{role.upper()}:\n{text or '(empty)'}")
    return "\n\n".join(lines)


def _is_context_summary_message(message: Message) -> bool:
    return isinstance(message.content, str) and message.content.startswith(
        CONTEXT_SUMMARY_PREFIX
    )


SUMMARY_SYSTEM_INSTRUCTION = (
    "You compress an agent conversation history into a durable summary so the "
    "conversation can continue seamlessly with the summary replacing the older "
    "history. Always write the summary in concise English, regardless of the "
    "transcript language or the user's locale. Return ONLY the summary text. "
    "Include, in this order:\n"
    "1. Task: the user's overall goal and the latest substantive request in the "
    "covered transcript.\n"
    "2. Completed actions and results: what was already done, key outcomes, and "
    "exact identifiers, file paths, names, and numbers. Keep stable task-level "
    "identifiers from tool results verbatim, even if newer results only contain "
    "per-step receipts or continuation cursors.\n"
    "3. Pending work: confirmed outstanding work, including the immediate next "
    "step when known. Do not infer a new pending task merely because a background "
    "request had no explicit completion.\n"
    "4. Constraints and decisions: rules, preferences, and choices that bind "
    "later work.\n"
    "When merging an earlier summary with a new transcript, replace stale task "
    "status with newer explicit updates, and keep facts and constraints that were "
    "not superseded. Be concise and factual. Never invent information. Omit small "
    "talk and filler."
)


def _select_summary_cut_index(
    messages: Sequence[Message],
    meta: Sequence[dict[str, Any]] | None,
    current_user_index: int,
    tail_tokens: int,
    *,
    tokenizer_model_id: str | None,
    provider: str | None,
) -> int:
    """Pick the first index of the recent verbatim tail.

    History (indices ``[1, current_user_index)``) is grouped into consecutive
    round blocks via the parallel ``meta`` sidecar. Blocks are kept verbatim
    from the newest backward while they fit the tail budget; the first block
    that does not fit (and everything older) is eligible for summarization.
    Incomplete rounds (assistant tool calls without matching tool results) are
    never cut; the newest block is always retained even when oversized so a
    recent single turn is preserved intact. Returns the index where the
    retained tail starts; ``current_user_index`` means nothing old is kept raw
    (and nothing old is summarized by the caller).
    """
    if current_user_index <= 1:
        return current_user_index
    metas = list(meta or [])
    # consecutive round blocks over history only: [1, current_user_index)
    blocks: list[tuple[int, int]] = []
    block_start = 1
    for idx in range(2, current_user_index + 1):
        prev_rid = metas[idx - 1].get("round_id") if idx - 1 < len(metas) else None
        cur_rid = metas[idx].get("round_id") if idx < len(metas) else None
        if prev_rid is not None and cur_rid != prev_rid:
            blocks.append((block_start, idx))
            block_start = idx
    if block_start < current_user_index:
        blocks.append((block_start, current_user_index))
    if not blocks:
        return current_user_index

    retained_start = current_user_index
    budget = tail_tokens
    for start, end in reversed(blocks):
        block_tokens = _estimate_message_tokens(
            messages[start:end],
            model_id=tokenizer_model_id,
            provider=provider,
        )
        if not _round_is_complete(metas[start:end]):
            # active/incomplete protocol: never cut into it
            retained_start = start
            break
        if budget >= block_tokens:
            retained_start = start
            budget -= block_tokens
            continue
        # The newest block that does not fit is summarized (with everything
        # older); an oversized single completed turn is prefix-compacted by
        # the summarizer transcript bound rather than preserved whole.
        break
    return retained_start


def _round_is_complete(block_meta: Sequence[dict[str, Any]]) -> bool:
    """A retained round block is complete when every assistant tool call has a
    matching tool result inside the block, or the assistant made no calls."""
    assistant_call_ids: set[str] = set()
    tool_result_ids: set[str] = set()
    for entry in block_meta:
        role = entry.get("role") or entry.get("source_role")
        if role == "assistant":
            calls = entry.get("tool_calls") or ()
            for call in calls:
                call_id = (
                    call.get("id")
                    if isinstance(call, dict)
                    else getattr(call, "id", None)
                )
                if call_id:
                    assistant_call_ids.add(str(call_id))
        elif role == "tool":
            call_id = entry.get("tool_call_id")
            if call_id:
                tool_result_ids.add(str(call_id))
    if not assistant_call_ids:
        return True
    return bool(tool_result_ids) and assistant_call_ids.issubset(tool_result_ids)


async def _summarize_context(
    *,
    agent: Agent,
    conversation: Conversation,
    messages_to_summarize: Sequence[Message],
    model_id: str,
    tokenizer_model_id: str | None,
    provider: str | None,
    max_tokens: int,
    max_transcript_tokens: int,
    previous_summary: str | None = None,
    timeout_seconds: float = CONTEXT_SUMMARY_TIMEOUT_SECONDS,
    max_attempts: int = CONTEXT_SUMMARY_MAX_ATTEMPTS,
    retry_delay_seconds: float = CONTEXT_SUMMARY_RETRY_DELAY_SECONDS,
    compact_tool_results: bool = True,
) -> str | None:
    evidence = ""
    total_summary_budget = max_tokens
    if compact_tool_results:
        previous_summary, _, previous_evidence = (previous_summary or "").partition(
            _TOOL_EVIDENCE_TRAILER
        )
        evidence, evidence_tokens = _historical_tool_evidence(
            messages_to_summarize,
            previous_evidence,
            max_tokens=max_tokens,
            model_id=tokenizer_model_id or model_id,
            provider=provider,
        )
        max_tokens -= evidence_tokens
    transcript = _render_summary_transcript(
        messages_to_summarize,
        compact_tool_results=compact_tool_results,
    )
    transcript, _ = truncate_text_to_tokens(
        transcript,
        max_tokens=max(max_transcript_tokens, 1),
        model_id=tokenizer_model_id or model_id,
        provider=provider,
    )
    if not transcript.strip() and not previous_summary:
        return None
    if previous_summary or evidence:
        transcript = (
            "Previous summary:\n"
            f"{previous_summary or ''}{evidence}\n\n"
            "New conversation transcript:\n"
            f"{transcript}"
        )
    from app.services.context_checkpoint import format_compact_summary

    response = None
    cleaned_summary = ""
    last_error: Exception | None = None
    for attempt in range(1, max(max_attempts, 1) + 1):
        try:
            from app.llm import model_manager

            summary_messages = [
                Message(
                    role=MessageRole.SYSTEM,
                    content=SUMMARY_SYSTEM_INSTRUCTION,
                ),
                Message(
                    role=MessageRole.USER,
                    content=(
                        "Conversation transcript:\n\n"
                        f"{transcript}\n\nWrite the summary now."
                    ),
                ),
            ]
            summary_coro = (
                model_manager.chat(
                    model_id=model_id,
                    messages=summary_messages,
                )
                if agent.team_id is None
                else model_manager.team_chat(
                    team_id=str(agent.team_id),
                    model_id=model_id,
                    messages=summary_messages,
                )
            )
            response = await asyncio.wait_for(
                summary_coro,
                timeout=timeout_seconds,
            )
            cleaned_summary = format_compact_summary((response.content or "").strip())
            if cleaned_summary:
                break
            response = None
            last_error = ValueError("summarizer returned an empty response")
            logger.warning(
                "Context summarization attempt %d/%d returned empty content "
                "for conversation %s",
                attempt,
                max(max_attempts, 1),
                conversation.id,
            )
        except Exception as exc:
            response = None
            last_error = exc
            logger.warning(
                "Context summarization attempt %d/%d failed for conversation %s "
                "(%s: %r)",
                attempt,
                max(max_attempts, 1),
                conversation.id,
                type(exc).__name__,
                exc,
                exc_info=True,
            )
        if attempt < max(max_attempts, 1):
            await asyncio.sleep(max(retry_delay_seconds, 0.0))
    if response is None:
        logger.error(
            "Context summarization failed after %d attempts for conversation %s "
            "(%s: %r)",
            max(max_attempts, 1),
            conversation.id,
            type(last_error).__name__ if last_error else "unknown",
            last_error,
            exc_info=(
                type(last_error),
                last_error,
                last_error.__traceback__,
            )
            if last_error
            else None,
        )
        raise BusinessError(msg_key="context_summarization_failed")
    fitted, _ = truncate_text_to_tokens(
        cleaned_summary,
        max_tokens=max_tokens,
        model_id=tokenizer_model_id or "",
        provider=provider,
    )
    if evidence:
        count_model = tokenizer_model_id or model_id
        while (
            fitted
            and count_tokens(fitted + evidence, model_id=count_model, provider=provider)
            > total_summary_budget
        ):
            fitted = fitted[: len(fitted) // 2].rstrip()
        return fitted + evidence
    return fitted or None


async def _persist_context_summary(
    *,
    conversation: Conversation,
    summary_text: str,
    current_user_message_id: UUID | None,
    exclude_message_ids: Sequence[UUID] | None,
    history_before_message_created_at: datetime | None,
    watermark_message_id: UUID | None = None,
) -> None:
    """Persist a summary and advance the watermark to the last message it
    covers.

    With turn-aware compaction the summary covers only the newly summarized
    old turns; the recent verbatim tail stays raw, so the watermark must point
    at the last summarized message (not the last visible history message).
    """
    try:
        if watermark_message_id is not None:
            await Conversation.filter(id=conversation.id).update(
                context_summary_text=summary_text,
                context_summary_watermark_id=watermark_message_id,
            )
            conversation.context_summary_text = summary_text
            conversation.context_summary_watermark_id = watermark_message_id
            return
        excludes = [*(exclude_message_ids or [])]
        if current_user_message_id:
            excludes.append(current_user_message_id)
        history = await get_visible_conversation_messages(
            conversation.id,
            before_created_at=history_before_message_created_at,
            exclude_message_ids=excludes,
        )
        if not history:
            return
        await Conversation.filter(id=conversation.id).update(
            context_summary_text=summary_text,
            context_summary_watermark_id=history[-1].id,
        )
        # The next tool iteration reuses this loaded Conversation instance.
        # Keep it in sync with the persisted watermark so that the same
        # request does not rebuild and summarize the covered history again.
        conversation.context_summary_text = summary_text
        conversation.context_summary_watermark_id = history[-1].id
    except Exception:
        logger.warning(
            "Failed to persist context summary for conversation %s",
            conversation.id,
            exc_info=True,
        )


def _complete_tool_groups(
    messages: Sequence[Message],
    meta: Sequence[dict[str, Any]],
    *,
    current_user_index: int,
    active_round_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Collect provider-protocol-complete tool-call groups in scope.

    A group is one assistant message plus the contiguous tool results that
    answer *every* call id it declared.  Incomplete groups (pending approval /
    paused ``ask_user`` / a call without its result) are never returned, and
    groups containing a native ``view_asset`` result are excluded because their
    multimodal parts cannot be restored by text readback.  ``ask_user`` groups
    are excluded too: their tool result *is* the human's instruction and must
    stay verbatim.

    Scope: when the durable active round is known, every group in that round is
    eligible — including completed groups that precede a steering message, so
    the boundary is the round rather than the newest user message.  Without a
    durable round the conservative user-message boundary is kept.
    """
    if len(meta) != len(messages):
        return []
    groups: list[dict[str, Any]] = []
    for index, message in enumerate(messages):
        if message.role != MessageRole.ASSISTANT or not message.tool_calls:
            continue
        round_id = meta[index].get("round_id")
        if active_round_id is not None:
            if round_id is None or str(round_id) != str(active_round_id):
                continue
        elif index < current_user_index:
            continue
        if any(
            call.function is not None
            and call.function.name in {"view_asset", "ask_user"}
            for call in message.tool_calls
        ):
            continue
        ids = [call.id for call in message.tool_calls if call.id]
        if not ids:
            continue
        id_set = set(ids)
        result_indexes: list[int] = []
        for result_index in range(index + 1, len(messages)):
            result = messages[result_index]
            if result.role != MessageRole.TOOL:
                break
            if result.tool_call_id in id_set:
                result_indexes.append(result_index)
        if {messages[i].tool_call_id for i in result_indexes} != id_set:
            continue
        if any(str(meta[i].get("round_id")) != str(round_id) for i in result_indexes):
            # Every result must belong to the assistant's round.  Results from
            # another round (even a consistent one) cannot be referenced with
            # this round's assistant call.
            continue
        groups.append(
            {
                "assistant_index": index,
                "result_indexes": result_indexes,
                "call_ids": ids,
                "round_id": round_id,
            }
        )
    return groups


def _apply_assistant_arg_compaction(
    messages: list[Message],
    groups: Sequence[dict[str, Any]],
    covered_call_ids: set[str],
) -> tuple[list[Message], bool]:
    """Deterministically compact oversized write/edit args on covered groups."""
    if not covered_call_ids or not groups:
        return messages, False
    from app.services.context_checkpoint import compact_assistant_tool_calls

    result = list(messages)
    changed = False
    for group in groups:
        assistant_idx = group["assistant_index"]
        assistant = result[assistant_idx]
        if not assistant.tool_calls or assistant.provider_parts:
            continue
        updated_calls, compacted_ids = compact_assistant_tool_calls(
            assistant.tool_calls, covered_call_ids=covered_call_ids
        )
        if updated_calls is not None and compacted_ids:
            result[assistant_idx] = assistant.model_copy(
                update={"tool_calls": updated_calls}
            )
            changed = True
    return result, changed


def _apply_time_based_microcompact(
    messages: list[Message],
    meta: Sequence[dict[str, Any]],
    *,
    current_user_index: int,
    protected_round_id: UUID | str | None,
    gap_threshold_minutes: int,
    keep_recent: int,
    now_timestamp: datetime | None = None,
) -> tuple[list[Message], bool]:
    """L4 time-based microcompact: clear old tool outputs when prompt cache expired.

    Only runs when the idle gap since the latest prior historical message is
    at least ``gap_threshold_minutes`` (default 60 min), so warm prompt caches
    are never invalidated during active multi-turn execution.
    """
    from app.core.timezone import now_utc
    from app.services.context_checkpoint import (
        TIME_BASED_CLEARABLE_TOOLS,
        TIME_BASED_CLEARED_PLACEHOLDER,
        compact_assistant_tool_calls,
    )

    if gap_threshold_minutes <= 0 or current_user_index <= 1 or not meta:
        return messages, False

    prior_timestamps = [
        entry.get("created_at")
        for index, entry in enumerate(meta[:current_user_index])
        if isinstance(entry.get("created_at"), datetime)
        and not _matches_protected_round(entry.get("round_id"), protected_round_id)
    ]
    if not prior_timestamps:
        return messages, False

    latest_prior = max(prior_timestamps)
    reference_now = now_timestamp or now_utc()
    if latest_prior.tzinfo is None and reference_now.tzinfo is not None:
        reference_now = reference_now.replace(tzinfo=None)
    elif latest_prior.tzinfo is not None and reference_now.tzinfo is None:
        latest_prior = latest_prior.replace(tzinfo=None)
    gap_minutes = (reference_now - latest_prior).total_seconds() / 60.0
    if gap_minutes < gap_threshold_minutes:
        return messages, False

    clearable_tool_indexes = [
        index
        for index in range(1, current_user_index)
        if messages[index].role == MessageRole.TOOL
        and messages[index].name in TIME_BASED_CLEARABLE_TOOLS
        and isinstance(messages[index].content, str)
        and len(messages[index].content) > len(TIME_BASED_CLEARED_PLACEHOLDER)
        and (
            index >= len(meta)
            or not _matches_protected_round(
                meta[index].get("round_id"), protected_round_id
            )
        )
    ]
    keep_n = max(int(keep_recent), 0)
    to_clear_indexes = (
        clearable_tool_indexes[: max(len(clearable_tool_indexes) - keep_n, 0)]
        if keep_n > 0
        else clearable_tool_indexes
    )

    assistant_indexes = [
        index
        for index in range(1, current_user_index)
        if messages[index].role == MessageRole.ASSISTANT
        and messages[index].tool_calls
        and not messages[index].provider_parts
        and (
            index >= len(meta)
            or not _matches_protected_round(
                meta[index].get("round_id"), protected_round_id
            )
        )
    ]
    to_compact_assistants = (
        assistant_indexes[: max(len(assistant_indexes) - keep_n, 0)]
        if keep_n > 0
        else assistant_indexes
    )

    if not to_clear_indexes and not to_compact_assistants:
        return messages, False

    result = list(messages)
    changed = False
    for index in to_clear_indexes:
        result[index] = result[index].model_copy(
            update={"content": TIME_BASED_CLEARED_PLACEHOLDER}
        )
        changed = True
    for index in to_compact_assistants:
        updated_calls, compacted_ids = compact_assistant_tool_calls(
            result[index].tool_calls
        )
        if updated_calls is not None and compacted_ids:
            result[index] = result[index].model_copy(
                update={"tool_calls": updated_calls}
            )
            changed = True
    return result, changed


def _compact_tool_groups(
    messages: list[Message],
    meta: list[dict[str, Any]],
    *,
    budget: int,
    hard_budget: int,
    tool_definition_tokens: int,
    current_user_index: int,
    model_id: str | None,
    provider: str | None,
    replacements: dict[str, str] | None = None,
    active_round_id: UUID | str | None = None,
) -> tuple[list[Message], bool, list[int]]:
    """Compact complete groups' result contents only; never protocol fields.

    ``replacements`` maps a tool call id to the model-facing condensed text.
    Calls without a replacement fall back to the explicit omission marker when
    readback is addressable, so a result is either visible (raw), replaced by
    the caller's semantic checkpoint, or explicitly marked as omitted with a
    ref.  Returns the covered result indexes so callers can persist exactly
    what was applied.
    """
    from app.services.context_checkpoint import (
        compact_assistant_tool_calls,
        omission_marker,
        result_reference,
    )

    groups = _complete_tool_groups(
        messages,
        meta,
        current_user_index=current_user_index,
        active_round_id=active_round_id,
    )
    if not groups:
        return messages, False, []
    result = list(messages)
    changed = False
    covered: list[int] = []
    markers = replacements or {}
    # Protect the newest two complete groups unless they alone exceed the hard
    # budget; pending/incomplete groups are not in ``groups`` at all.
    for group_index, group in enumerate(groups):
        if group_index >= len(groups) - 2 and (
            _estimate_message_tokens(result, model_id=model_id, provider=provider)
            + max(tool_definition_tokens, 0)
            <= hard_budget
        ):
            break
        assistant_idx = group["assistant_index"]
        assistant_msg = result[assistant_idx]
        compacted_arg_ids: set[str] = set()
        if assistant_msg.tool_calls and not assistant_msg.provider_parts:
            updated_calls, compacted_ids = compact_assistant_tool_calls(
                assistant_msg.tool_calls
            )
            if updated_calls is not None and compacted_ids:
                result[assistant_idx] = assistant_msg.model_copy(
                    update={"tool_calls": updated_calls}
                )
                compacted_arg_ids.update(compacted_ids)
                changed = True
        for index in group["result_indexes"]:
            message = result[index]
            if not isinstance(message.content, str) or not message.tool_call_id:
                continue
            replacement = markers.get(message.tool_call_id)
            if replacement is None:
                ref = result_reference(
                    role=message.role,
                    tool_call_id=message.tool_call_id,
                    round_id=meta[index].get("round_id"),
                    tool_name=message.name,
                    content=message.content,
                )
                replacement = (
                    omission_marker(ref, content=message.content)
                    if ref is not None
                    else None
                )
            if replacement and len(message.content) > len(replacement):
                result[index] = message.model_copy(update={"content": replacement})
                covered.append(index)
                changed = True
            elif message.tool_call_id in compacted_arg_ids:
                covered.append(index)
        if (
            _estimate_message_tokens(result, model_id=model_id, provider=provider)
            + max(tool_definition_tokens, 0)
            <= budget
        ):
            break
    return result, changed, covered


@dataclass(slots=True)
class _ActiveRoundCompaction:
    """Result of checkpoint-aware active-round compaction."""

    messages: list[Message]
    changed: bool
    diagnostics: dict[str, Any] | None = None
    persistence: dict[str, Any] | None = None


def _apply_result_markers(
    messages: list[Message],
    indexes: list[int],
    markers: dict[str, str],
) -> tuple[list[Message], list[int]]:
    """Replace exactly the given result contents; protocol fields untouched."""
    result = list(messages)
    applied: list[int] = []
    for index in indexes:
        message = result[index]
        replacement = markers.get(message.tool_call_id or "")
        if not replacement or not isinstance(message.content, str):
            continue
        if len(message.content) <= len(replacement):
            continue
        result[index] = message.model_copy(update={"content": replacement})
        applied.append(index)
    return result, applied


def _checkpoint_transcript(messages, groups, current_user_index, entries, sources):
    covered = set(entries)
    synthetic = []
    if entries and 0 <= current_user_index < len(messages):
        synthetic.append(
            Message(
                role=MessageRole.USER,
                content=(
                    "Current user goal/instructions:\n"
                    f"{_stringify_content(messages[current_user_index].content)}"
                ),
            )
        )
    for group in groups:
        assistant = messages[group["assistant_index"]]
        call_ids = [
            call.id
            for call in assistant.tool_calls or ()
            if call.id in covered and call.id in sources
        ]
        if not call_ids:
            continue
        synthetic.append(
            Message(
                role=MessageRole.ASSISTANT,
                content=_stringify_content(assistant.content),
                tool_calls=[
                    call for call in assistant.tool_calls or () if call.id in call_ids
                ],
            )
        )
        for call_id in call_ids:
            entry = entries[call_id]
            synthetic.append(
                Message(
                    role=MessageRole.TOOL,
                    name=f"{entry.get('tool_name') or 'tool'} call={call_id} outcome={entry['status']} ref={entry['ref']}",
                    content=sources[call_id].content,
                    tool_call_id=call_id,
                )
            )
    return synthetic


async def _restore_round_checkpoint(
    messages, meta, conversation_id, round_id, current_user_index
):
    """Restore only complete, current-branch checkpoint entries without changing records."""
    from app.services import context_checkpoint as checkpoint

    if not conversation_id or not round_id:
        return messages
    groups = _complete_tool_groups(
        messages, meta, current_user_index=current_user_index, active_round_id=round_id
    )
    if not groups:
        return messages
    try:
        loaded = await checkpoint.load_round_checkpoint(
            conversation_id=conversation_id, round_id=UUID(str(round_id))
        )
        if not loaded or not loaded.entries:
            return messages
        indexes = [index for group in groups for index in group["result_indexes"]]
        versions = await checkpoint.active_branch_version_hashes(
            conversation_id=conversation_id,
            round_id=UUID(str(round_id)),
            tool_call_ids=list(loaded.entries),
        )
        sources = {}
        entries = {}
        for index in indexes:
            message = messages[index]
            entry = loaded.entries.get(message.tool_call_id)
            if not entry or not isinstance(message.content, str):
                continue
            digest = checkpoint.content_version_hash(message.content)
            if (
                digest != entry.get("content_sha256")
                or versions.get(message.tool_call_id) != digest
            ):
                continue
            entries[message.tool_call_id] = entry
            sources[message.tool_call_id] = checkpoint.ToolResultSource(
                tool_call_id=message.tool_call_id,
                tool_name=message.name,
                content=message.content,
                round_id=str(round_id),
            )
        markers = {
            call_id: checkpoint.omission_marker(
                entry["ref"], content=sources[call_id].content
            )
            for call_id, entry in entries.items()
        }
        if (
            loaded.mode == "semantic"
            and loaded.summary_text
            and len(entries) == len(loaded.entries)
        ):
            synthetic = _checkpoint_transcript(
                messages, groups, current_user_index, entries, sources
            )
            digest = checkpoint.content_version_hash(
                _render_summary_transcript(synthetic)
            )
            if digest == loaded.source_sha256:
                coverage = [entries[call_id] for call_id in loaded.entries]
                marker = checkpoint.semantic_marker(loaded.summary_text, coverage)
                hosts = [
                    i
                    for i in indexes
                    if messages[i].tool_call_id in entries
                    and len(messages[i].content) > len(marker)
                ]
                if hosts:
                    host = max(hosts, key=lambda i: len(messages[i].content))
                    markers[messages[host].tool_call_id] = marker
        if loaded.mode == "semantic" and not any(
            value.startswith("[Active-round semantic checkpoint")
            for value in markers.values()
        ):
            return messages
        restored = _apply_result_markers(messages, indexes, markers)[0]
        restored, _ = _apply_assistant_arg_compaction(restored, groups, set(entries))
        return restored
    except Exception:
        logger.warning(
            "Failed to restore active-round checkpoint for conversation %s",
            conversation_id,
            exc_info=True,
        )
        return messages


async def _compact_active_round(
    messages: list[Message],
    meta: list[dict[str, Any]],
    *,
    agent: Agent,
    conversation: Conversation,
    conversation_id: UUID | None,
    current_user_index: int,
    active_round_id: UUID | str | None,
    budget: int,
    hard_budget: int,
    tool_definition_tokens: int,
    model_id: str,
    tokenizer_model_id: str | None,
    provider: str | None,
) -> _ActiveRoundCompaction:
    """Condense completed active-round tool exchanges for the model view.

    Coverage is decided by the existing budget loop over complete groups using
    honest readback markers.  A real LLM summary is then generated for exactly
    that coverage via ``_summarize_context``; if the whole covered transcript
    does not fit the summarizer budget, summarization fails, or the semantic
    view does not fit, the result is the readback-only view — never a partial
    or prefix "summary".  Every covered result always has a readable ref.
    """
    from app.services import context_checkpoint as checkpoint

    groups = _complete_tool_groups(
        messages,
        meta,
        current_user_index=current_user_index,
        active_round_id=active_round_id,
    )
    if not groups:
        return _ActiveRoundCompaction(messages=messages, changed=False)
    durable_scope = active_round_id is not None
    round_id = str(active_round_id) if durable_scope else None
    sources: dict[str, checkpoint.ToolResultSource] = {}
    for group in groups:
        if group.get("round_id") is None:
            continue
        for index in group["result_indexes"]:
            message = messages[index]
            if not isinstance(message.content, str) or not message.tool_call_id:
                continue
            sources.setdefault(
                message.tool_call_id,
                checkpoint.ToolResultSource(
                    tool_call_id=message.tool_call_id,
                    tool_name=message.name,
                    content=message.content,
                    round_id=group["round_id"],
                ),
            )
    if not sources:
        return _ActiveRoundCompaction(messages=messages, changed=False)

    loaded = None
    version_hashes: dict[str, str | None] | None = None
    if durable_scope and conversation_id is not None and round_id is not None:
        try:
            loaded = await checkpoint.load_round_checkpoint(
                conversation_id=conversation_id,
                round_id=UUID(round_id),
            )
            if loaded is not None:
                version_hashes = await checkpoint.active_branch_version_hashes(
                    conversation_id=conversation_id,
                    round_id=UUID(round_id),
                    tool_call_ids=list(sources),
                )
        except Exception:
            logger.debug(
                "Active-round checkpoint load failed for conversation %s",
                conversation_id,
                exc_info=True,
            )
            loaded, version_hashes = None, None

    entries: dict[str, dict[str, Any]] = {}
    invalidated = 0
    for call_id, source in sources.items():
        existing = loaded.entries.get(call_id) if loaded is not None else None
        if existing is not None and existing.get(
            "content_sha256"
        ) == checkpoint.content_version_hash(source.content):
            entries[call_id] = existing
            continue
        if existing is not None:
            invalidated += 1
        fresh = checkpoint.build_entry(source)
        if fresh is not None:
            entries[call_id] = fresh
    readback_markers = {
        call_id: checkpoint.omission_marker(
            entry["ref"], content=sources[call_id].content
        )
        for call_id, entry in entries.items()
    }
    result, changed, covered_indexes = _compact_tool_groups(
        messages,
        meta,
        budget=budget,
        hard_budget=hard_budget,
        tool_definition_tokens=tool_definition_tokens,
        current_user_index=current_user_index,
        model_id=tokenizer_model_id or model_id,
        provider=provider,
        replacements=readback_markers,
        active_round_id=active_round_id,
    )
    if not changed or not covered_indexes:
        return _ActiveRoundCompaction(messages=messages, changed=False)

    covered_call_ids = list(
        dict.fromkeys(
            result[index].tool_call_id
            for index in covered_indexes
            if result[index].tool_call_id
        )
    )
    coverage = [entries[call_id] for call_id in covered_call_ids if call_id in entries]
    coverage_ids = [entry["tool_call_id"] for entry in coverage]
    summary_text: str | None = None
    summary_reused = False
    summary_failed = False
    reason: str | None = None
    # The summarizer needs the complete exchange, not just result text: the
    # current user goal, each covered assistant tool call (name and arguments),
    # and the paired result with its recorded outcome and ref.  Only messages
    # already present in this authorized model view are used.  The hash of this
    # whole ordered source — not just tool results — binds summary reuse, so a
    # changed goal/steering or changed call arguments invalidates it.
    synthetic = _checkpoint_transcript(
        messages,
        groups,
        current_user_index,
        {entry["tool_call_id"]: entry for entry in coverage},
        sources,
    )
    transcript = _render_summary_transcript(synthetic) if synthetic else ""
    source_sha256 = checkpoint.content_version_hash(transcript)
    same_source = (
        source_sha256 is not None
        and loaded is not None
        and loaded.source_sha256 == source_sha256
        and loaded.covers(coverage_ids)
        and all(
            loaded.entries[call_id].get("content_sha256")
            == entries[call_id].get("content_sha256")
            for call_id in coverage_ids
        )
    )
    if same_source and loaded.mode == "semantic" and loaded.summary_text:
        summary_text = loaded.summary_text
        summary_reused = True
    elif coverage:
        count_model = tokenizer_model_id or model_id
        # The semantic marker must replace a result whose original content is
        # long enough to host it.  Prefer any covered host (parallel calls may
        # have a short first result and a long later one); if no result can
        # even host the marker skeleton, do not call the summarizer at all.
        marker_skeleton = checkpoint.semantic_marker("", coverage)
        host_indexes = [
            index
            for index in covered_indexes
            if result[index].tool_call_id in entries
            and isinstance(messages[index].content, str)
            and len(messages[index].content) > len(marker_skeleton)
        ]
        marker_tokens = _estimate_message_tokens(
            [Message(role=MessageRole.USER, content=marker_skeleton)],
            model_id=tokenizer_model_id,
            provider=provider,
        )
        readback_tokens = _estimate_message_tokens(
            result,
            model_id=tokenizer_model_id,
            provider=provider,
        ) + max(tool_definition_tokens, 0)
        if not host_indexes:
            reason = "no_semantic_host"
        elif (
            readback_tokens + marker_tokens + ACTIVE_ROUND_SUMMARY_MAX_TOKENS
            > hard_budget
        ):
            # Even the shortest possible summary cannot fit next to the
            # mandatory markers.  Skip the LLM call and state the reason.
            reason = "semantic_view_over_budget"
        else:
            transcript_tokens = count_tokens(
                transcript, model_id=count_model, provider=provider
            )
            prompt_overhead = count_tokens(
                SUMMARY_SYSTEM_INSTRUCTION
                + "\nConversation transcript:\n\n\n\nWrite the summary now.",
                model_id=count_model,
                provider=provider,
            )
            # The pre-check covers the *entire* summarizer request: system
            # prompt, prompt wrapper, transcript, and reserved output tokens.
            transcript_budget = min(
                ACTIVE_ROUND_SUMMARY_TRANSCRIPT_TOKENS,
                max(
                    hard_budget - prompt_overhead - ACTIVE_ROUND_SUMMARY_MAX_TOKENS,
                    1,
                ),
            )
            if transcript_tokens > transcript_budget:
                # Never mark calls as covered when their content did not fit
                # the summarizer input.  Use explicit readback markers.
                reason = "summary_transcript_too_large"
            else:
                try:
                    summary_text = await _summarize_context(
                        agent=agent,
                        conversation=conversation,
                        messages_to_summarize=synthetic,
                        model_id=model_id,
                        tokenizer_model_id=tokenizer_model_id,
                        provider=provider,
                        max_tokens=ACTIVE_ROUND_SUMMARY_MAX_TOKENS,
                        max_transcript_tokens=transcript_budget,
                        timeout_seconds=ACTIVE_ROUND_SUMMARY_TIMEOUT_SECONDS,
                        max_attempts=1,
                        compact_tool_results=False,
                    )
                except Exception:
                    # Any summarizer failure must degrade to explicit readback
                    # markers rather than block the live tool loop.
                    logger.warning(
                        "Active-round summary failed for conversation %s",
                        conversation_id,
                        exc_info=True,
                    )
                    summary_text = None
                    summary_failed = True
                    reason = "summary_failed"
                if not summary_text:
                    summary_failed = True
                    reason = reason or "summary_failed"

    if summary_text and coverage:
        marker = checkpoint.semantic_marker(summary_text, coverage)
        # Any covered result long enough may host the marker; pick the longest
        # so a short first parallel result cannot force a readback downgrade.
        hosts = [
            index
            for index in covered_indexes
            if result[index].tool_call_id in entries
            and isinstance(messages[index].content, str)
            and len(messages[index].content) > len(marker)
        ]
        if hosts:
            # Prefer a newly covered result: previously applied markers then stay
            # byte-identical, keeping the provider request prefix cacheable.
            fresh_hosts = [
                index
                for index in hosts
                if loaded is None
                or entries.get(result[index].tool_call_id)
                is not loaded.entries.get(result[index].tool_call_id)
            ]
            host_index = max(
                fresh_hosts or hosts,
                key=lambda index: len(messages[index].content),
            )
            semantic_markers = dict(readback_markers)
            semantic_markers[result[host_index].tool_call_id] = marker
            semantic_messages, applied = _apply_result_markers(
                messages, covered_indexes, semantic_markers
            )
            semantic_messages, _ = _apply_assistant_arg_compaction(
                semantic_messages, groups, set(covered_call_ids)
            )
            if host_index in applied and (
                _estimate_message_tokens(
                    semantic_messages,
                    model_id=tokenizer_model_id,
                    provider=provider,
                )
                + max(tool_definition_tokens, 0)
                <= hard_budget
            ):
                result = semantic_messages
                mode = "semantic"
            else:
                summary_text, mode = None, "readback_only"
                reason = "semantic_view_over_budget"
        else:
            summary_text, mode = None, "readback_only"
            reason = "no_semantic_host"
    else:
        mode = "readback_only"

    diagnostics: dict[str, Any] = {
        "round_id": round_id,
        "mode": mode,
        "covered_tool_calls": len(coverage),
        "summary_reused": summary_reused,
        "summary_failed": summary_failed,
        "invalidated_entries": invalidated,
    }
    if reason:
        diagnostics["reason"] = reason
    if not durable_scope:
        diagnostics["persisted"] = "not_persisted"
        diagnostics["reason"] = "no_durable_run"
    persistence = None
    if coverage and durable_scope and round_id is not None:
        persistence = {
            "round_id": round_id,
            "conversation_id": conversation_id,
            "entries": coverage,
            "summary_text": summary_text,
            "mode": mode,
            "source_sha256": source_sha256 if mode == "semantic" else None,
            "summary_reused": summary_reused,
            "summary_failed": summary_failed,
            "loaded": loaded,
            "version_hashes": version_hashes,
        }
    return _ActiveRoundCompaction(
        messages=result,
        changed=True,
        diagnostics=diagnostics,
        persistence=persistence,
    )


def _markers_present(
    messages: Sequence[Message],
    entries: list[dict[str, Any]],
    *,
    summary_text: str | None,
    mode: str,
) -> tuple[list[dict[str, Any]], bool]:
    """Entries whose markers are in the final view, plus semantic presence."""
    from app.services.context_checkpoint import is_omission_marker, semantic_marker

    view = {
        message.tool_call_id: message.content
        for message in messages
        if message.role == MessageRole.TOOL
    }
    semantic = (
        semantic_marker(summary_text, entries)
        if mode == "semantic" and summary_text
        else None
    )
    if semantic is not None and semantic in view.values():
        return list(entries), True
    applied = []
    for entry in entries:
        content = view.get(entry["tool_call_id"])
        if is_omission_marker(content, entry["ref"]):
            applied.append(entry)
    return applied, False


async def _persist_active_round_checkpoint(
    persistence: dict[str, Any] | None,
    *,
    messages: Sequence[Message],
    compression: CompressionMeta,
) -> None:
    """Persist the applied checkpoint after the model view fits.

    Never raises into context preparation and never touches message rows or the
    conversation summary watermark.  A semantic summary is written only when
    its marker survived and every covered result still matches the current
    active-branch version; otherwise the checkpoint is stored in honest
    readback-only mode (or not at all).
    """
    if not persistence:
        return
    from app.services import context_checkpoint as checkpoint

    diagnostics = compression.active_round_checkpoint
    if diagnostics is None:
        diagnostics = {}
        compression.active_round_checkpoint = diagnostics
    entries: list[dict[str, Any]] = list(persistence.get("entries") or [])
    mode = persistence.get("mode") or "readback_only"
    summary_text = persistence.get("summary_text")
    applied, semantic_present = _markers_present(
        messages, entries, summary_text=summary_text, mode=mode
    )
    diagnostics["covered_tool_calls"] = len(applied)
    if mode == "semantic" and not semantic_present:
        mode, summary_text = "readback_only", None
        diagnostics["mode"] = mode
    if not applied:
        diagnostics["persisted"] = "not_applied"
        return
    version_hashes = persistence.get("version_hashes")
    loaded = persistence.get("loaded")
    if version_hashes is None:
        diagnostics["persisted"] = "unverified"
        diagnostics["reason"] = "active_branch_version_unknown"
        compression.actions = list(
            dict.fromkeys(
                [*(compression.actions or []), "round_checkpoint_not_persisted"]
            )
        )
        return
    verified = [
        entry
        for entry in applied
        if version_hashes.get(entry["tool_call_id"]) == entry.get("content_sha256")
    ]
    persist_mode, persist_summary = mode, summary_text
    if mode == "semantic" and len(verified) != len(entries):
        # The live view may keep its honestly generated summary, but it must not
        # be persisted as semantic coverage that includes unverified versions.
        persist_mode, persist_summary = "readback_only", None
        diagnostics["persisted_mode"] = persist_mode
        diagnostics.setdefault("reason", "semantic_coverage_unverified")
    if not verified:
        diagnostics["persisted"] = "not_persisted"
        diagnostics.setdefault("reason", "active_branch_version_mismatch")
        compression.actions = list(
            dict.fromkeys(
                [*(compression.actions or []), "round_checkpoint_version_mismatch"]
            )
        )
        return
    conversation_id = persistence.get("conversation_id")
    if conversation_id is None:
        diagnostics["persisted"] = "no_run"
        return
    try:
        status = await checkpoint.save_round_checkpoint(
            conversation_id=conversation_id,
            round_id=UUID(str(persistence["round_id"])),
            entries=verified,
            summary_text=persist_summary,
            mode=persist_mode,
            source_sha256=(
                persistence.get("source_sha256") if persist_mode == "semantic" else None
            ),
            previous=(loaded.persisted if loaded is not None else None),
        )
    except Exception:
        logger.warning(
            "Failed to persist active-round context checkpoint for conversation %s",
            conversation_id,
            exc_info=True,
        )
        status = "failed"
    diagnostics["persisted"] = status
    actions = [*(compression.actions or [])]
    if mode == "semantic":
        actions.append(
            "round_checkpoint_reused"
            if persistence.get("summary_reused")
            else "round_checkpoint_summary"
        )
    else:
        actions.append("round_checkpoint_readback_only")
        if persistence.get("summary_failed"):
            actions.append("round_checkpoint_summary_failed")
    if status == "failed":
        actions.append("round_checkpoint_persist_failed")
    elif status not in {"updated", "unchanged"}:
        actions.append("round_checkpoint_not_persisted")
    compression.actions = list(dict.fromkeys(actions))


@dataclass(slots=True)
class ContextPlan:
    """Built context plus the single preflight summary decision."""

    agent: Agent
    conversation: Conversation
    messages: list[Message]
    protected_indexes: set[int]
    token_budget: TokenBudget
    compression: CompressionMeta
    compression_config: dict[str, Any]
    trigger_budget: int
    current_user_index: int
    tail_start_index: int
    summarized: list[Message]
    previous_summary_text: str | None
    meta: list[dict[str, Any]]
    will_summarize: bool
    model_id: str
    tokenizer_model_id: str | None
    provider: str | None
    tool_definition_tokens: int
    history_override_is_none: bool
    current_user_message_id: UUID | None
    exclude_message_ids: Sequence[UUID] | None
    history_before_message_created_at: datetime | None
    protected_round_id: UUID | str | None = None
    raw_messages: list[Message] | None = None

    @property
    def _new_watermark_id(self) -> UUID | None:
        """Last newly covered source message id (advances the watermark past
        only the summarized old turns; the retained tail stays raw)."""
        if not self.summarized:
            return None
        for entry in reversed(self.meta[: self.tail_start_index]):
            source_id = entry.get("source_message_id")
            if source_id is not None:
                return source_id
        return None

    async def finalize(self) -> PreparedModelContext:
        """Summarize old history when needed and return the provider context."""
        messages = self.messages
        protected_indexes = self.protected_indexes
        compression = self.compression
        token_budget = self.token_budget
        checkpoint_persistence: dict[str, Any] | None = None
        if self.meta and self.compression.before_tokens > self.trigger_budget:
            compaction = await _compact_active_round(
                self.raw_messages or self.messages,
                self.meta,
                agent=self.agent,
                conversation=self.conversation,
                conversation_id=getattr(self.conversation, "id", None),
                current_user_index=self.current_user_index,
                active_round_id=self.protected_round_id,
                budget=self.trigger_budget,
                hard_budget=token_budget.input_budget,
                tool_definition_tokens=self.tool_definition_tokens,
                model_id=self.model_id,
                tokenizer_model_id=self.tokenizer_model_id,
                provider=self.provider,
            )
            messages = compaction.messages
            compression.active_round_checkpoint = compaction.diagnostics
            checkpoint_persistence = compaction.persistence
            if compaction.changed:
                compression.stage = "micro"
                compression.actions = list(
                    dict.fromkeys(
                        [*(compression.actions or []), "tool_result_compacted"]
                    )
                )
        preserved_suffix = (
            messages[self.tail_start_index :]
            if self.tail_start_index > 0
            else messages[self.current_user_index :]
        )
        protected_payload_tokens = _estimate_message_tokens(
            [messages[0], *preserved_suffix],
            model_id=self.tokenizer_model_id,
            provider=self.provider,
        ) + max(self.tool_definition_tokens, 0)
        if protected_payload_tokens > token_budget.input_budget:
            # The protected content alone (system + retained tail + current
            # turn + tool definitions) cannot fit; no summary can help.
            raise ContextLengthError(
                message="Context length exceeded: protected payload over budget",
                max_tokens=token_budget.input_budget,
                actual_tokens=protected_payload_tokens,
                provider=self.provider,
                model=self.model_id,
                details={
                    "retryable": False,
                    "reason": "protected_payload_over_budget",
                    "context_limit": token_budget.context_limit,
                    "system_tokens": compression.system_tokens,
                    "tool_definition_tokens": compression.tool_definition_tokens,
                    "current_turn_tokens": compression.current_turn_tokens,
                    "context_limit_source": compression.context_limit_source,
                },
            )
        fixed_messages = [self.messages[0], *preserved_suffix]
        fixed_context_tokens = _estimate_message_tokens(
            fixed_messages,
            model_id=self.tokenizer_model_id,
            provider=self.provider,
        )
        configured_summary_tokens = max(
            int(
                self.compression_config.get(
                    "summary_max_tokens", DEFAULT_SUMMARY_MAX_TOKENS
                )
            ),
            1,
        )
        summary_message_overhead = _estimate_message_tokens(
            [
                Message(
                    role=MessageRole.USER,
                    content=f"{_HISTORICAL_SUMMARY_CONTEXT}\n\n",
                )
            ],
            model_id=self.tokenizer_model_id,
            provider=self.provider,
        )
        summary_max_tokens = min(
            configured_summary_tokens,
            max(
                token_budget.input_budget
                - self.tool_definition_tokens
                - fixed_context_tokens
                - summary_message_overhead,
                1,
            ),
        )

        summary_prompt_overhead = _estimate_message_tokens(
            [
                Message(
                    role=MessageRole.SYSTEM,
                    content=SUMMARY_SYSTEM_INSTRUCTION,
                ),
                Message(
                    role=MessageRole.USER,
                    content="Conversation transcript:\n\n\n\nWrite the summary now.",
                ),
            ],
            model_id=self.tokenizer_model_id,
            provider=self.provider,
        )
        max_transcript_tokens = max(
            token_budget.input_budget - summary_prompt_overhead - summary_max_tokens,
            1,
        )

        summary_to_persist = None
        if self.will_summarize:
            try:
                summary_text = await _summarize_context(
                    agent=self.agent,
                    conversation=self.conversation,
                    messages_to_summarize=self.summarized,
                    model_id=self.model_id,
                    tokenizer_model_id=self.tokenizer_model_id,
                    provider=self.provider,
                    max_tokens=summary_max_tokens,
                    max_transcript_tokens=max_transcript_tokens,
                    previous_summary=self.previous_summary_text,
                )
            except BusinessError as exc:
                if getattr(exc, "msg_key", None) != "context_summarization_failed":
                    raise
                # Never advance the watermark for an unsuccessful summary. Keep
                # the original user instructions and disclose omitted history.
                notice = Message(
                    role=MessageRole.USER,
                    content="Earlier assistant and tool history was omitted because context summarization failed. Do not assume its contents.",
                )
                user_history = [
                    message
                    for message in self.summarized
                    if message.role == MessageRole.USER
                ]
                previous = [
                    message
                    for message in self.messages[1 : self.tail_start_index]
                    if _is_context_summary_message(message)
                ]
                messages = [
                    self.messages[0],
                    *previous,
                    *user_history,
                    notice,
                    *preserved_suffix,
                ]
                protected_indexes = set(range(len(messages)))
                compression.stage = "fallback"
                compression.actions = list(
                    dict.fromkeys([*(compression.actions or []), "summary_fallback"])
                )
                summary_text = None
            if summary_text:
                summary_message = Message(
                    role=MessageRole.USER,
                    content=f"{_HISTORICAL_SUMMARY_CONTEXT}\n\n{summary_text}",
                )
                source_tokens = _estimate_message_tokens(
                    self.summarized,
                    model_id=self.tokenizer_model_id,
                    provider=self.provider,
                )
                result_tokens = _estimate_message_tokens(
                    [summary_message],
                    model_id=self.tokenizer_model_id,
                    provider=self.provider,
                )
                compression.summary_source_tokens = source_tokens
                compression.summary_result_tokens = result_tokens
                compression.summary_saved_tokens = max(source_tokens - result_tokens, 0)
                messages = [self.messages[0], summary_message, *preserved_suffix]
                protected_indexes = set(range(len(messages)))
                compression.stage = "macro"
                compression.summary_turns = sum(
                    1
                    for message in self.summarized
                    if message.role == MessageRole.USER
                    and not _is_context_summary_message(message)
                )
                compression.actions = list(
                    dict.fromkeys([*(compression.actions or []), "context_summary"])
                )
                if self.history_override_is_none:
                    summary_to_persist = summary_text

        if len(messages) > 1 and _is_context_summary_message(messages[1]):
            payload_tokens = _estimate_message_tokens(
                messages, model_id=self.tokenizer_model_id, provider=self.provider
            ) + max(self.tool_definition_tokens, 0)
            if payload_tokens > token_budget.input_budget:
                _, _, body = messages[1].content.partition("\n\n")
                prose, separator, evidence = body.partition(_TOOL_EVIDENCE_TRAILER)
                if prose:
                    messages = list(messages)
                    while prose and payload_tokens > token_budget.input_budget:
                        limit = count_tokens(
                            prose,
                            model_id=self.tokenizer_model_id,
                            provider=self.provider,
                        ) - (payload_tokens - token_budget.input_budget)
                        fitted, _ = truncate_text_to_tokens(
                            prose,
                            max_tokens=max(limit, 1),
                            model_id=self.tokenizer_model_id,
                            provider=self.provider,
                        )
                        prose = fitted if len(fitted) < len(prose) else ""
                        messages[1] = messages[1].model_copy(
                            update={
                                "content": f"{_HISTORICAL_SUMMARY_CONTEXT}\n\n{prose}{separator}{evidence}"
                            }
                        )
                        payload_tokens = _estimate_message_tokens(
                            messages,
                            model_id=self.tokenizer_model_id,
                            provider=self.provider,
                        ) + max(self.tool_definition_tokens, 0)
                    compression.actions = [
                        *(compression.actions or []),
                        "historical_summary_prose_trimmed",
                    ]
                    if summary_to_persist is not None:
                        summary_to_persist = prose + separator + evidence
                    if compression.stage == "macro":
                        compression.summary_result_tokens = _estimate_message_tokens(
                            messages[1:2],
                            model_id=self.tokenizer_model_id,
                            provider=self.provider,
                        )
                        compression.summary_saved_tokens = max(
                            compression.summary_source_tokens
                            - compression.summary_result_tokens,
                            0,
                        )
        compression.after_tokens = _estimate_message_tokens(
            messages,
            model_id=self.tokenizer_model_id,
            provider=self.provider,
        ) + max(self.tool_definition_tokens, 0)
        compression.pressure_level = _assess_pressure(
            compression.after_tokens,
            trigger_budget=self.trigger_budget,
            input_budget=token_budget.input_budget,
        )
        compression.utilization_after = (
            compression.after_tokens / token_budget.context_limit
            if token_budget.context_limit
            else 0.0
        )

        if compression.after_tokens > token_budget.input_budget:
            raise ContextLengthError(
                message="Context length exceeded after context summary",
                max_tokens=token_budget.input_budget,
                actual_tokens=compression.after_tokens,
                provider=self.provider,
                model=self.model_id,
                details={
                    "retryable": False,
                    "reason": "context_summary_did_not_fit",
                    "context_limit": token_budget.context_limit,
                },
            )

        if summary_to_persist:
            await _persist_context_summary(
                conversation=self.conversation,
                summary_text=summary_to_persist,
                current_user_message_id=self.current_user_message_id,
                exclude_message_ids=self.exclude_message_ids,
                history_before_message_created_at=self.history_before_message_created_at,
                watermark_message_id=self._new_watermark_id,
            )
        if checkpoint_persistence is not None:
            await _persist_active_round_checkpoint(
                checkpoint_persistence,
                messages=messages,
                compression=compression,
            )

        return PreparedModelContext(
            messages=messages,
            token_budget=token_budget,
            compression=compression,
            protected_indexes=protected_indexes,
        )


async def build_context_plan(
    *,
    agent: Agent,
    conversation: Conversation,
    user_message: str,
    model_id: str,
    tokenizer_model_id: str | None = None,
    model_context_limit: int | None,
    model_max_output_tokens: int | None,
    provider: str | None = None,
    file_content: str | None = None,
    user_locale: str | None = None,
    history_override: Sequence[Any] | None = None,
    current_images: Sequence[Any] | None = None,
    input_capabilities: Any = None,
    model_config: Any = None,
    current_user_message_id: UUID | None = None,
    include_current_user_message: bool = False,
    exclude_message_ids: Sequence[UUID] | None = None,
    history_before_message_created_at: datetime | None = None,
    tool_timeouts: dict[str, Any] | None = None,
    user: Any = None,
    protected_round_id: UUID | str | None = None,
    tool_definition_tokens: int = 0,
) -> ContextPlan:
    """Build the request and decide whether the full history needs a summary."""
    compression_config = get_context_compression_config(agent)
    token_budget = build_token_budget(
        context_limit=model_context_limit,
        model_max_output_tokens=model_max_output_tokens,
        output_token_reserve=DEFAULT_OUTPUT_TOKEN_RESERVE,
        safety_margin_tokens=DEFAULT_SAFETY_MARGIN_TOKENS,
    )
    trigger_ratio = DEFAULT_SUMMARY_TRIGGER_RATIO
    # Reserve-aware trigger: compress before the payload reaches
    # context - max(15% of context, model output reserve) so a summary + recent
    # tail + current turn can always fit above the false-90% boundary.
    # For very large context models (e.g. 1M), cap the proactive trigger at a
    # configurable soft ceiling so long-running sessions do not drag hundreds
    # of thousands of tokens on every turn.
    effective_reserve = max(
        int(token_budget.context_limit * DEFAULT_SUMMARY_RESERVE_RATIO),
        token_budget.output_reserve,
    )
    ratio_trigger_budget = min(
        max(token_budget.context_limit - effective_reserve, 1),
        token_budget.input_budget,
    )
    raw_soft_trigger = compression_config.get(
        "soft_trigger_tokens", DEFAULT_SUMMARY_SOFT_TRIGGER_TOKENS
    )
    soft_trigger_tokens = (
        max(int(raw_soft_trigger), 1) if raw_soft_trigger is not None else None
    )
    trigger_budget = (
        min(ratio_trigger_budget, soft_trigger_tokens)
        if soft_trigger_tokens is not None
        else ratio_trigger_budget
    )

    context_summary_text: str | None = None
    history_after_message_id: UUID | None = None
    if history_override is None or _history_override_is_active_delta(
        history_override, protected_round_id
    ):
        stored_summary = getattr(conversation, "context_summary_text", None)
        watermark_id = getattr(conversation, "context_summary_watermark_id", None)
        if stored_summary and watermark_id:
            try:
                watermark_active = await is_message_on_active_branch(
                    conversation.id,
                    watermark_id,
                    before_created_at=history_before_message_created_at,
                )
            except Exception:
                logger.warning(
                    "Failed to validate context summary watermark for %s",
                    conversation.id,
                    exc_info=True,
                )
                watermark_active = False
            if watermark_active:
                context_summary_text = stored_summary
                history_after_message_id = watermark_id

    messages, protected_indexes, _meta = await _build_messages_with_file_content(
        agent=agent,
        conversation=conversation,
        user_message=user_message,
        file_content=file_content,
        user_locale=user_locale,
        history_override=history_override,
        current_images=current_images,
        current_user_message_id=current_user_message_id,
        input_capabilities=input_capabilities,
        model_config=model_config,
        include_current_user_message=include_current_user_message,
        exclude_message_ids=exclude_message_ids,
        history_before_message_created_at=history_before_message_created_at,
        tool_timeouts=tool_timeouts,
        user=user,
        protected_round_id=protected_round_id,
        context_summary_text=context_summary_text,
        history_after_message_id=history_after_message_id,
    )
    _meta = list(_meta or [])
    current_user_index = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if messages[index].role == MessageRole.USER
            and not _is_context_summary_message(messages[index])
            and (index >= len(_meta) or _meta[index].get("source_role") != "asset_view")
        ),
        -1,
    )
    raw_messages = messages
    microcompact_actions: list[str] = []
    if _meta and current_user_index > 1:
        from app.services.context_checkpoint import (
            DEFAULT_TIME_BASED_MICROCOMPACT_GAP_MINUTES,
            DEFAULT_TIME_BASED_MICROCOMPACT_KEEP_RECENT,
        )

        gap_threshold = int(
            compression_config.get(
                "time_based_microcompact_gap_minutes",
                DEFAULT_TIME_BASED_MICROCOMPACT_GAP_MINUTES,
            )
        )
        keep_recent = int(
            compression_config.get(
                "time_based_microcompact_keep_recent",
                DEFAULT_TIME_BASED_MICROCOMPACT_KEEP_RECENT,
            )
        )
        messages, time_compacted = _apply_time_based_microcompact(
            messages,
            _meta,
            current_user_index=current_user_index,
            protected_round_id=protected_round_id,
            gap_threshold_minutes=gap_threshold,
            keep_recent=keep_recent,
        )
        if time_compacted:
            raw_messages = messages
            microcompact_actions.append("time_based_microcompact")
    if protected_round_id and _meta:
        messages = await _restore_round_checkpoint(
            messages,
            _meta,
            getattr(conversation, "id", None),
            protected_round_id,
            current_user_index,
        )
    before_tokens = _estimate_message_tokens(
        messages, model_id=tokenizer_model_id, provider=provider
    ) + max(tool_definition_tokens, 0)
    compression = CompressionMeta(
        stage="micro" if microcompact_actions else "none",
        before_tokens=before_tokens,
        after_tokens=before_tokens,
        input_budget=token_budget.input_budget,
        pressure_level=_assess_pressure(
            before_tokens,
            trigger_budget=trigger_budget,
            input_budget=token_budget.input_budget,
        ),
        trigger_ratio=trigger_ratio,
        utilization_before=(
            before_tokens / token_budget.context_limit
            if token_budget.context_limit
            else 0.0
        ),
        actions=list(microcompact_actions),
        context_limit=token_budget.context_limit,
        output_reserve=token_budget.output_reserve,
        safety_margin=token_budget.safety_margin,
    )

    # Recent verbatim tail: retain a bounded raw-history target,
    # clamped so system + summary + current/active turn + output reserve fit.
    system_tokens = _estimate_message_tokens(
        messages[:1], model_id=tokenizer_model_id, provider=provider
    )
    protected_round_start_index = next(
        (
            index
            for index, entry in enumerate(_meta)
            if protected_round_id is not None
            and entry.get("round_id") is not None
            and str(entry.get("round_id")) == str(protected_round_id)
        ),
        current_user_index,
    )
    current_tokens = _estimate_message_tokens(
        messages[protected_round_start_index:],
        model_id=tokenizer_model_id,
        provider=provider,
    )
    compression.system_tokens = system_tokens
    compression.tool_definition_tokens = max(tool_definition_tokens, 0)
    compression.current_turn_tokens = current_tokens
    compression.context_limit_source = (
        "configured" if model_context_limit else "default"
    )
    configured_summary_tokens = max(
        int(compression_config.get("summary_max_tokens", DEFAULT_SUMMARY_MAX_TOKENS)),
        1,
    )
    summary_overhead = _estimate_message_tokens(
        [
            Message(
                role=MessageRole.USER,
                content=f"{_HISTORICAL_SUMMARY_CONTEXT}\n\n",
            )
        ],
        model_id=tokenizer_model_id,
        provider=provider,
    )
    tail_tokens = min(
        DEFAULT_RECENT_TAIL_TOKENS,
        max(
            token_budget.input_budget
            - system_tokens
            - current_tokens
            - max(tool_definition_tokens, 0)
            - configured_summary_tokens
            - summary_overhead,
            MIN_RECENT_TAIL_TOKENS,
        ),
    )

    previous_summary_text: str | None = context_summary_text
    # Summarizable range starts right after the previous summary (index 1).
    summarize_from = 2 if previous_summary_text else 1
    if not _meta:
        # No round metadata (e.g. mocked builds): fall back to summarizing all
        # old turns between the previous summary and the current user.
        tail_start_index = current_user_index
        summarized = (
            [
                message
                for index, message in enumerate(messages)
                if summarize_from <= index < current_user_index
                and not _is_context_summary_message(message)
            ]
            if before_tokens > trigger_budget and current_user_index > summarize_from
            else []
        )
    else:
        tail_start_index = _select_summary_cut_index(
            messages,
            _meta,
            current_user_index,
            tail_tokens,
            tokenizer_model_id=tokenizer_model_id,
            provider=provider,
        )
        # The live active round is never summarized into historical context:
        # its complete exchanges are condensed by the active-round checkpoint
        # instead, and covering them here could advance the summary watermark
        # past results the run still needs verbatim.  This also protects a
        # steering message: everything from the round's first entry onward
        # stays in the retained suffix.
        if protected_round_id is not None:
            active_round_start_index = next(
                (
                    index
                    for index, entry in enumerate(_meta)
                    if entry.get("round_id") is not None
                    and str(entry.get("round_id")) == str(protected_round_id)
                ),
                None,
            )
            if (
                active_round_start_index is not None
                and tail_start_index > active_round_start_index
            ):
                tail_start_index = active_round_start_index
        summarized = (
            [
                message
                for index, message in enumerate(messages)
                if summarize_from <= index < tail_start_index
                and not _is_context_summary_message(message)
            ]
            if before_tokens > trigger_budget and tail_start_index > summarize_from
            else []
        )

    return ContextPlan(
        agent=agent,
        conversation=conversation,
        messages=messages,
        protected_indexes=protected_indexes,
        meta=_meta,
        token_budget=token_budget,
        compression=compression,
        compression_config=compression_config,
        trigger_budget=trigger_budget,
        current_user_index=current_user_index,
        tail_start_index=tail_start_index,
        summarized=summarized,
        previous_summary_text=previous_summary_text,
        will_summarize=bool(summarized),
        model_id=model_id,
        tokenizer_model_id=tokenizer_model_id,
        provider=provider,
        tool_definition_tokens=tool_definition_tokens,
        history_override_is_none=history_override is None,
        current_user_message_id=current_user_message_id,
        exclude_message_ids=exclude_message_ids,
        history_before_message_created_at=history_before_message_created_at,
        protected_round_id=protected_round_id,
        raw_messages=raw_messages,
    )


async def prepare_model_context(
    *,
    agent: Agent,
    conversation: Conversation,
    user_message: str,
    model_id: str,
    tokenizer_model_id: str | None = None,
    model_context_limit: int | None,
    model_max_output_tokens: int | None,
    provider: str | None = None,
    file_content: str | None = None,
    user_locale: str | None = None,
    history_override: Sequence[Any] | None = None,
    current_images: Sequence[Any] | None = None,
    model_config: Any = None,
    input_capabilities: Any = None,
    current_user_message_id: UUID | None = None,
    include_current_user_message: bool = False,
    exclude_message_ids: Sequence[UUID] | None = None,
    history_before_message_created_at: datetime | None = None,
    tool_timeouts: dict[str, Any] | None = None,
    user: Any = None,
    protected_round_id: UUID | str | None = None,
    tool_definition_tokens: int = 0,
) -> PreparedModelContext:
    """Build, summarize, and bound the model request context."""
    plan = await build_context_plan(
        agent=agent,
        conversation=conversation,
        user_message=user_message,
        model_id=model_id,
        tokenizer_model_id=tokenizer_model_id,
        model_context_limit=model_context_limit,
        model_max_output_tokens=model_max_output_tokens,
        provider=provider,
        file_content=file_content,
        user_locale=user_locale,
        history_override=history_override,
        current_images=current_images,
        current_user_message_id=current_user_message_id,
        input_capabilities=input_capabilities,
        model_config=model_config,
        include_current_user_message=include_current_user_message,
        exclude_message_ids=exclude_message_ids,
        history_before_message_created_at=history_before_message_created_at,
        tool_timeouts=tool_timeouts,
        user=user,
        protected_round_id=protected_round_id,
        tool_definition_tokens=tool_definition_tokens,
    )
    return await plan.finalize()
