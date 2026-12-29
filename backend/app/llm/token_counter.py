"""
Token counting utilities using tiktoken.

Provides accurate token counting for various model families.
"""

import json
import logging
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Any

import tiktoken

logger = logging.getLogger(__name__)

# Conservative multimodal input estimate. Providers count image patches/tokens
# differently, but omitting images makes the preflight budget unsafe.
IMAGE_TOKEN_ESTIMATE = 1024

# Conservative per-item budget for non-image media whose vendor token cost is
# not exposed by our adapters. Avoid tokenizing or counting Base64 payloads.
NON_IMAGE_MEDIA_TOKEN_ESTIMATE = 4096

# Provider-native replay parts (provider_parts) replace the normalized
# content/reasoning/tool_calls payload for assistant messages, so they must be
# counted instead of it and never in addition to it.
_REPLAY_SUPERSEDED_MESSAGE_KEYS = frozenset(
    {"content", "reasoning_content", "tool_calls"}
)
_IMAGE_PART_TYPES = frozenset({"image", "image_url", "input_image"})
_NON_IMAGE_MEDIA_PART_TYPES = frozenset(
    {
        "input_audio",
        "audio",
        "video",
        "file",
        "input_file",
        "document",
        "media",
    }
)
_INLINE_MEDIA_PART_KEYS = frozenset(
    {"inline_data", "inlineData", "file_data", "fileData"}
)
_MEDIA_PAYLOAD_KEYS = frozenset(
    {
        "data",
        "image_url",
        "inline_data",
        "inlineData",
        "file_data",
        "fileData",
        "source",
    }
)

# Shapes accepted by the replay gates in the native adapters. Historical
# provider_parts carry no provider tag, so the shape (not the old provider) is
# what decides whether the current adapter replays them.
_ANTHROPIC_REPLAY_BLOCK_TYPES = frozenset(
    {"text", "thinking", "redacted_thinking", "tool_use", "server_tool_use"}
)
_GEMINI_PART_PROVIDERS = frozenset({"google", "gemini"})
_RESPONSES_PART_PROVIDERS = frozenset({"openai_responses", "xai"})

# Mapping of model providers/families to tiktoken encodings
MODEL_ENCODING_MAP = {
    # OpenAI models
    "gpt-4": "cl100k_base",
    "gpt-4o": "o200k_base",
    "gpt-4o-mini": "o200k_base",
    "gpt-4-turbo": "cl100k_base",
    "gpt-3.5-turbo": "cl100k_base",
    "text-embedding-ada-002": "cl100k_base",
    "text-embedding-3-small": "cl100k_base",
    "text-embedding-3-large": "cl100k_base",
    # Default for unknown models
    "default": "cl100k_base",
}

MODEL_ENCODING_PREFIXES = tuple(
    sorted(MODEL_ENCODING_MAP.items(), key=lambda item: len(item[0]), reverse=True)
)

# Provider-level defaults
PROVIDER_ENCODING_MAP = {
    "openai": "cl100k_base",
    "azure": "cl100k_base",
    "anthropic": "cl100k_base",  # Claude uses similar tokenization
    "google": "cl100k_base",  # Approximate
    "deepseek": "cl100k_base",  # DeepSeek uses similar tokenization
    "qwen": "cl100k_base",  # Qwen uses similar tokenization
    "typesafe": "cl100k_base",  # TypeSafe does not publish a tokenizer
    "default": "cl100k_base",
}


@lru_cache(maxsize=10)
def get_encoding(encoding_name: str) -> tiktoken.Encoding:
    """Get tiktoken encoding by name (cached)."""
    return tiktoken.get_encoding(encoding_name)


def get_encoding_for_model(
    model_id: str | None, provider: str | None = None
) -> tiktoken.Encoding:
    """Get the appropriate token encoding without inventing a model ID."""
    if model_id:
        model_lower = model_id.lower()
        for model_prefix, encoding_name in MODEL_ENCODING_PREFIXES:
            if model_lower.startswith(model_prefix):
                return get_encoding(encoding_name)

    if provider:
        provider_lower = provider.lower()
        encoding_name = PROVIDER_ENCODING_MAP.get(
            provider_lower, PROVIDER_ENCODING_MAP["default"]
        )
        return get_encoding(encoding_name)

    return get_encoding(MODEL_ENCODING_MAP["default"])


def count_tokens(
    text: str, model_id: str | None = None, provider: str | None = None
) -> int:
    """Count tokens using the supplied model/provider, if available.

    Falls back to the provider or generic token encoding when neither maps to
    a known model family.
    """

    if not text:
        return 0

    try:
        encoding = get_encoding_for_model(model_id, provider)
        return len(encoding.encode(text))
    except Exception as e:
        logger.warning(f"Token counting failed, using fallback: {e}")
        # Fallback to character-based estimation
        return max(len(text) // 4, 1)


def _serialize_token_payload(values: Iterable[Any]) -> str:
    def to_jsonable(value: Any) -> Any:
        if hasattr(value, "model_dump"):
            return to_jsonable(value.model_dump(mode="json"))
        if isinstance(value, Mapping):
            return {str(key): to_jsonable(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [to_jsonable(item) for item in value]
        return value

    return json.dumps(
        [to_jsonable(value) for value in values],
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )


def serialize_tool_calls(tool_calls: Iterable[Any]) -> str:
    """Serialize provider or model tool-call objects for token counting."""
    return _serialize_token_payload(tool_calls)


def count_tool_definition_tokens(
    tools: list[Any] | None,
    model_id: str | None = None,
    provider: str | None = None,
) -> int:
    """Estimate tokens consumed by the tool schemas sent with a request."""
    if not tools:
        return 0
    return count_tokens(_serialize_token_payload(tools), model_id, provider)


def _looks_like_anthropic_parts(parts: list[Any]) -> bool:
    """Mirror AnthropicAdapter's replay validation for signed native blocks."""
    for part in parts:
        if not isinstance(part, Mapping):
            return False
        block_type = part.get("type")
        if block_type not in _ANTHROPIC_REPLAY_BLOCK_TYPES:
            return False
        if block_type == "text" and not isinstance(part.get("text"), str):
            return False
        if block_type == "thinking" and not part.get("signature"):
            return False
        if block_type == "redacted_thinking" and not part.get("data"):
            return False
        if block_type in {"tool_use", "server_tool_use"}:
            if not part.get("id") or not part.get("name"):
                return False
            tool_input = part.get("input", {})
            if tool_input is not None and not isinstance(tool_input, Mapping):
                return False
    return True


def _looks_like_gemini_parts(parts: list[Any]) -> bool:
    """GeminiAdapter replays only typeless Parts (Anthropic blocks carry type)."""
    return all(isinstance(part, Mapping) and "type" not in part for part in parts)


def _provider_parts_mode(message: dict, provider: str | None) -> str | None:
    """Decide how provider_parts take part in this message's token budget.

    Returns ``None`` when no provider gate applies (legacy counting),
    ``"native"`` when the selected provider replays the parts,
    ``"normalized"`` when it rebuilds from content/tool_calls instead, and
    ``"conservative"`` when the provider is unknown.
    """
    parts = message.get("provider_parts")
    if not isinstance(parts, list) or not parts:
        return None
    role = message.get("role")
    if getattr(role, "value", role) != "assistant":
        return None
    provider_value = provider.value if hasattr(provider, "value") else provider
    provider_value = str(provider_value).strip().lower() if provider_value else ""
    if not provider_value:
        # Unknown provider: neither branch may be assumed, so the caller uses
        # the larger of the native and normalized estimates.
        return "conservative"
    if provider_value == "anthropic":
        return "native" if _looks_like_anthropic_parts(parts) else "normalized"
    if provider_value in _GEMINI_PART_PROVIDERS:
        return "native" if _looks_like_gemini_parts(parts) else "normalized"
    if provider_value in _RESPONSES_PART_PROVIDERS:
        # Responses replay rules depend on saved scope/items; never undercount
        # native responses_output (including encrypted reasoning) vs normalized.
        return "conservative"
    # OpenAI, Azure, DeepSeek, ... adapters never replay provider_parts.
    return "normalized"


def _provider_part_payload(part: Any) -> tuple[str | None, int]:
    """Serialize a native part, replacing opaque media payloads with an estimate."""
    if not isinstance(part, Mapping):
        return None, 0
    part_type = part.get("type")
    if part_type in _IMAGE_PART_TYPES or "image_url" in part:
        media_tokens = IMAGE_TOKEN_ESTIMATE
    elif part_type in _NON_IMAGE_MEDIA_PART_TYPES or any(
        key in part for key in _INLINE_MEDIA_PART_KEYS
    ):
        media_tokens = NON_IMAGE_MEDIA_TOKEN_ESTIMATE
    else:
        media_tokens = 0
    if media_tokens:
        part = {
            key: value for key, value in part.items() if key not in _MEDIA_PAYLOAD_KEYS
        }
    payload = _serialize_token_payload([part]) if part else None
    return payload, media_tokens


def _count_provider_part_tokens(parts: list[Any], encoding: tiktoken.Encoding) -> int:
    total = 0
    for part in parts:
        payload, media_tokens = _provider_part_payload(part)
        total += media_tokens
        if payload:
            total += len(encoding.encode(payload))
    return total


def _count_message_payload_tokens(
    message: dict,
    encoding: tiktoken.Encoding,
    include_tool_calls: bool,
    *,
    provider_parts_mode: str = "legacy",
    skip_normalized: bool = False,
) -> int:
    total = 0
    for key, value in message.items():
        if value is None:
            continue
        if skip_normalized and key in _REPLAY_SUPERSEDED_MESSAGE_KEYS:
            continue
        if key == "provider_parts" and provider_parts_mode != "legacy":
            if provider_parts_mode == "native":
                total += _count_provider_part_tokens(value, encoding)
            # Replaying adapters ignore provider_parts in normalized mode.
            continue
        if isinstance(value, str):
            total += len(encoding.encode(value))
        elif key == "tool_calls" and include_tool_calls and isinstance(value, list):
            total += len(encoding.encode(_serialize_token_payload(value)))
        elif isinstance(value, list):
            # Handle content arrays (for vision). Image URLs/data URIs
            # are not text tokens, but they still consume provider
            # context budget and must not be silently omitted.
            for item in value:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type in {"image", "image_url", "input_image"}:
                    total += IMAGE_TOKEN_ESTIMATE
                elif item_type == "text":
                    total += len(encoding.encode(item.get("text", "")))
                elif item_type in {
                    "input_audio",
                    "audio",
                    "video",
                    "file",
                    "input_file",
                }:
                    total += NON_IMAGE_MEDIA_TOKEN_ESTIMATE
        if key == "name":
            total += 1
    return total


def _fallback_message_text(
    message: dict,
    include_tool_calls: bool,
    *,
    provider_parts_mode: str = "legacy",
) -> str:
    """Character estimate for the payload the adapter actually sends."""
    if provider_parts_mode == "native":
        pieces: list[str] = []
        for part in message.get("provider_parts") or ():
            payload, media_tokens = _provider_part_payload(part)
            if media_tokens:
                pieces.append(" " * (media_tokens * 4))
            if payload:
                pieces.append(payload)
        return "".join(pieces)

    content = message.get("content", "")
    if isinstance(content, str):
        text = content
    else:
        pieces = []
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type == "text":
                    pieces.append(item.get("text", ""))
                elif item_type in {"image", "image_url", "input_image"}:
                    pieces.append(" " * (IMAGE_TOKEN_ESTIMATE * 4))
                elif item_type in {
                    "input_audio",
                    "audio",
                    "video",
                    "file",
                    "input_file",
                }:
                    pieces.append(" " * (NON_IMAGE_MEDIA_TOKEN_ESTIMATE * 4))
        text = "".join(pieces)
    if include_tool_calls and isinstance(message.get("tool_calls"), list):
        text += _serialize_token_payload(message["tool_calls"])
    return text


def count_message_tokens(
    messages: list[dict],
    model_id: str | None = None,
    provider: str | None = None,
    *,
    include_tool_calls: bool = False,
) -> int:
    """Count chat-message tokens without fabricating a model identifier.

    A provider or generic encoding is used when no model identifier exists.
    Assistant provider_parts only replace content/reasoning/tool_calls when the
    selected provider's adapter replays them: Anthropic signed blocks and
    typeless Gemini Parts. Other providers count the normalized payload. With
    no provider, the larger of the two estimates is used.
    """

    try:
        encoding = get_encoding_for_model(model_id, provider)

        # Approximate overhead for a generic chat-message envelope.
        tokens_per_message = 3  # <|start|>{role/name}\n{content}<|end|>\n

        total_tokens = 0
        for message in messages:
            total_tokens += tokens_per_message
            mode = _provider_parts_mode(message, provider)
            if mode == "native":
                total_tokens += _count_message_payload_tokens(
                    message,
                    encoding,
                    include_tool_calls,
                    provider_parts_mode="native",
                    skip_normalized=True,
                )
            elif mode == "normalized":
                total_tokens += _count_message_payload_tokens(
                    message,
                    encoding,
                    include_tool_calls,
                    provider_parts_mode="skip",
                )
            elif mode == "conservative":
                total_tokens += max(
                    _count_message_payload_tokens(
                        message,
                        encoding,
                        include_tool_calls,
                        provider_parts_mode="native",
                        skip_normalized=True,
                    ),
                    _count_message_payload_tokens(
                        message,
                        encoding,
                        include_tool_calls,
                        provider_parts_mode="skip",
                    ),
                )
            else:
                total_tokens += _count_message_payload_tokens(
                    message, encoding, include_tool_calls
                )

        # Every reply is primed with <|start|>assistant<|message|>
        total_tokens += 3

        return total_tokens
    except Exception as e:
        logger.warning(f"Message token counting failed, using fallback: {e}")
        # Fallback: estimate from total content length
        total_content = ""
        for msg in messages:
            mode = _provider_parts_mode(msg, provider)
            if mode == "native":
                total_content += _fallback_message_text(
                    msg, include_tool_calls, provider_parts_mode="native"
                )
            elif mode == "conservative":
                native_text = _fallback_message_text(
                    msg, include_tool_calls, provider_parts_mode="native"
                )
                normalized_text = _fallback_message_text(msg, include_tool_calls)
                total_content += (
                    native_text
                    if len(native_text) >= len(normalized_text)
                    else normalized_text
                )
            else:
                total_content += _fallback_message_text(msg, include_tool_calls)
        return max(len(total_content) // 4, 1)


def estimate_tokens_from_chars(char_count: int) -> int:
    """
    Quick estimation of tokens from character count.

    This is a fallback when tiktoken is not available.
    Rule of thumb: ~4 characters per token for English,
    ~2-3 for Chinese/Japanese.

    Args:
        char_count: Number of characters

    Returns:
        int: Estimated token count
    """
    return max(char_count // 4, 1)
