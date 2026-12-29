"""
Google Gemini Chat 适配器

支持 Google Gemini API，包括 Gemini 2.0 Flash Thinking 的思考功能。
使用新的 google-genai SDK。
"""

import base64
import inspect
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from app.llm.client_headers import build_llm_client_headers, get_llm_client_headers
from app.llm.errors import InvalidRequestError, ProviderError
from app.llm.types import (
    Message,
    MessageRole,
    ChatResponse,
    ChatStreamChunk,
    ToolDefinition,
    FinishReason,
    StopDetails,
    StopReason,
    Usage,
    ToolCall,
    FunctionCall,
)

from .base import BaseChatAdapter

_THINKING_LEVELS = frozenset({"minimal", "low", "medium", "high", "xhigh"})
_MODEL_THINKING_LEVELS = (
    (("gemini-3-pro",), {"low", "high"}),
    (
        ("gemini-3.1-pro", "gemini-3.8-flash", "gemini-4-carbon"),
        {"low", "medium", "high"},
    ),
    (("gemini-4-neon", "gemini-4-hydrogen"), {"low", "medium", "high", "xhigh"}),
    (
        (
            "gemini-3-flash",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-3.6-flash",
        ),
        {"minimal", "low", "medium", "high"},
    ),
)


# Gemini 的 finish reason 是显式枚举，不能靠子串猜测：
# MALFORMED_FUNCTION_CALL / UNEXPECTED_TOOL_CALL 都包含 "FUNCTION"，旧实现
# 会把它们误判成可执行的工具调用。
_CONTENT_FILTER_REASONS = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
    }
)
_ERROR_REASONS = frozenset({"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"})
_UNSPECIFIED_REASONS = frozenset(
    {"", "NONE", "FINISH_REASON_UNSPECIFIED", "BLOCKED_REASON_UNSPECIFIED"}
)

_MEDIA_MIME_DEFAULTS = {
    "image": "image/png",
    "video": "video/mp4",
    "audio": "audio/mpeg",
}
_FORMAT_MIME_TYPES = {
    "image": {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "gif": "image/gif",
        "webp": "image/webp",
        "heic": "image/heic",
        "heif": "image/heif",
    },
    "video": {
        "mp4": "video/mp4",
        "m4v": "video/mp4",
        "mpeg": "video/mpeg",
        "mpg": "video/mpeg",
        "mov": "video/quicktime",
        "webm": "video/webm",
    },
    "audio": {
        "mp3": "audio/mpeg",
        "mpeg": "audio/mpeg",
        "wav": "audio/wav",
        "m4a": "audio/mp4",
        "aac": "audio/aac",
        "ogg": "audio/ogg",
        "opus": "audio/opus",
        "flac": "audio/flac",
        "webm": "audio/webm",
    },
}


def _reason_text(value: Any) -> str:
    """Return a provider enum/string as an upper-case protocol token."""
    raw = getattr(value, "value", value)
    if raw is None:
        return ""
    return str(raw).strip().upper()


def _thought_signature(part: Any) -> str | None:
    """Return the part's opaque signature as base64, never inventing one."""
    signature = getattr(part, "thought_signature", None)
    if isinstance(signature, (bytes, bytearray)):
        if not signature:
            return None
        return base64.b64encode(bytes(signature)).decode("ascii")
    if isinstance(signature, str):
        return signature or None
    return None


async def _aclose(resource: Any) -> None:
    """Close an SDK client/stream when the installed SDK exposes aclose()."""
    aclose = getattr(resource, "aclose", None)
    if aclose is None:
        return
    result = aclose()
    if inspect.isawaitable(result):
        await result


class GeminiAdapter(BaseChatAdapter):
    """
    Google Gemini Chat 适配器

    特点：
    - 使用 Google GenAI SDK (google-genai)
    - Gemini 2.0 Flash Thinking 返回 thought=True 的 parts
    - 工具调用通过 function_call part
    """

    def _convert_messages(
        self, messages: list[Message]
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """
        转换消息格式为 Gemini 格式

        Returns:
            (system_instruction, contents) 元组
        """
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        pending_function_responses: list[dict[str, Any]] = []

        # 工具结果只带内部 tool_call_id；从本轮 assistant 调用里找回函数名和
        # Gemini 原生 id（provider_id），并行调用也能一一对应。
        call_metadata: dict[str, tuple[str | None, str | None]] = {}
        for msg in messages:
            for call in getattr(msg, "tool_calls", None) or []:
                provider_id = getattr(call, "provider_id", None)
                function_name = getattr(getattr(call, "function", None), "name", None)
                entry = (function_name or None, provider_id or None)
                call_id = getattr(call, "id", None)
                if call_id:
                    call_metadata.setdefault(call_id, entry)
                if provider_id:
                    call_metadata.setdefault(provider_id, entry)

        def flush_function_responses() -> None:
            if pending_function_responses:
                contents.append(
                    {"role": "user", "parts": list(pending_function_responses)}
                )
                pending_function_responses.clear()

        for msg in messages:
            role_value = msg.role.value if hasattr(msg.role, "value") else msg.role

            # 系统消息单独处理；多条 system 指令按顺序拼接。
            if role_value == MessageRole.SYSTEM.value:
                text = self._content_text(msg.content)
                if text:
                    system_parts.append(text)
                continue

            # 映射角色
            gemini_role = "user" if role_value == MessageRole.USER.value else "model"

            # 处理 tool 消息 - Gemini 使用 function_response
            if role_value == MessageRole.TOOL.value:
                text = self._content_text(msg.content)
                response_data = self._function_response_payload(text)
                name, provider_id = self._resolve_tool_result(msg, call_metadata)
                function_response: dict[str, Any] = {
                    "name": name,
                    "response": response_data,
                }
                if provider_id:
                    function_response["id"] = provider_id
                # 并行调用应放在同一个 user content 的多个 parts 中。
                pending_function_responses.append(
                    {"function_response": function_response}
                )
                continue

            flush_function_responses()

            # A Gemini 2.5 turn may carry the thought signature on a text or
            # thought Part instead of a function_call Part. Replay those exact
            # ordered Parts verbatim; content/tool_calls remain for display
            # and execution but must not be reconstructed a second time.
            provider_parts = getattr(msg, "provider_parts", None)
            if (
                role_value == MessageRole.ASSISTANT.value
                and provider_parts
                and not any("type" in part for part in provider_parts)
            ):
                contents.append({"role": gemini_role, "parts": list(provider_parts)})
                continue

            # 构建 parts
            parts: list[dict[str, Any]] = []

            # 处理 assistant 消息的 thinking
            if role_value == MessageRole.ASSISTANT.value and msg.reasoning_content:
                parts.append(
                    {
                        "thought": True,
                        "text": msg.reasoning_content,
                    }
                )

            # 处理内容
            content = msg.content
            if isinstance(content, str):
                if content:
                    parts.append({"text": content})
            elif isinstance(content, list):
                for part in content:
                    if hasattr(part, "type"):
                        part_type = (
                            part.type.value
                            if hasattr(part.type, "value")
                            else part.type
                        )
                        if part_type == "text" and hasattr(part, "text") and part.text:
                            parts.append({"text": part.text})
                        elif part_type in {"image", "audio", "video"}:
                            media = getattr(part, part_type, None)
                            if media is None:
                                raise InvalidRequestError(
                                    message=f"{part_type.title()} content is missing"
                                )
                            if getattr(media, "asset_ref", None):
                                raise InvalidRequestError(
                                    message="Unresolved asset reference cannot be serialized"
                                )
                            if media.base64:
                                mime, data = self._inline_media(part_type, media)
                                parts.append(
                                    {
                                        "inline_data": {
                                            "mime_type": mime,
                                            "data": data,
                                        }
                                    }
                                )
                            elif media.url:
                                parts.append(
                                    {
                                        "file_data": {
                                            "mime_type": self._media_mime_type(
                                                part_type, media
                                            ),
                                            "file_uri": media.url,
                                        }
                                    }
                                )
                            else:
                                raise InvalidRequestError(
                                    message=f"{part_type.title()} payload is missing"
                                )
                        elif part_type == "file" and hasattr(part, "file"):
                            file = part.file
                            if file is None:
                                raise InvalidRequestError(
                                    message="File content is missing"
                                )
                            if file.extracted_text:
                                parts.append(
                                    {
                                        "text": f"{file.filename or 'Document'}:\n{file.extracted_text}"
                                    }
                                )
                            else:
                                mime = (
                                    (file.mime_type or "").split(";")[0].strip().lower()
                                )
                                if mime == "application/pdf" and file.base64:
                                    _, data = self._inline_media("file", file)
                                    parts.append(
                                        {
                                            "inline_data": {
                                                "mime_type": "application/pdf",
                                                "data": data,
                                            }
                                        }
                                    )
                                else:
                                    raise InvalidRequestError(
                                        message=f"Unsupported Gemini file MIME type: {file.mime_type}"
                                    )
                    elif isinstance(part, dict):
                        if part.get("text"):
                            parts.append({"text": part["text"]})

            # 处理工具调用
            for call in getattr(msg, "tool_calls", None) or []:
                function = getattr(call, "function", None)
                name = getattr(function, "name", None) or ""
                args: str | dict | list | None = getattr(function, "arguments", None)
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                if not isinstance(args, dict):
                    args = {}

                function_call: dict[str, Any] = {
                    "name": name,
                    "args": args,
                }
                provider_id = getattr(call, "provider_id", None)
                if provider_id:
                    # Gemini 用调用 id 匹配并行 function_response。
                    function_call["id"] = provider_id

                function_part: dict[str, Any] = {"function_call": function_call}
                signature = getattr(call, "thought_signature", None)
                if signature:
                    # 原样放回携带签名的 function_call part；SDK 会把 base64
                    # 解码回原始 bytes，不能挪到其它 part。
                    function_part["thought_signature"] = signature
                parts.append(function_part)

            if parts:
                contents.append(
                    {
                        "role": gemini_role,
                        "parts": parts,
                    }
                )

        flush_function_responses()
        system_instruction = "\n\n".join(system_parts) if system_parts else None
        return system_instruction, contents

    @staticmethod
    def _content_text(content: Any) -> str:
        """Flatten string / text content parts into the text Gemini accepts."""
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return ""
        texts: list[str] = []
        for part in content:
            if hasattr(part, "text") and part.text:
                texts.append(part.text)
            elif isinstance(part, dict) and part.get("text"):
                texts.append(part["text"])
        return "\n".join(texts)

    @staticmethod
    def _function_response_payload(text: str) -> dict[str, Any]:
        """Build a Gemini function_response dict from arbitrary tool JSON.

        Gemini requires ``response`` to be a JSON object. Tool results may be a
        scalar, array, null or plain text, so non-object values are wrapped
        instead of being dropped or sent with an invalid type.
        """
        if not text:
            return {}
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            return {"result": text}
        if isinstance(value, dict):
            return value
        return {"result": value}

    @staticmethod
    def _resolve_tool_result(
        msg: Message,
        call_metadata: dict[str, tuple[str | None, str | None]],
    ) -> tuple[str, str | None]:
        """Pair a tool result with its assistant call by id, then by name.

        Resumed runs may carry an internal id that no longer matches the
        provider id. Only the internal id is authoritative for provider-id
        pairing; a name match could belong to an earlier turn, so it is never
        used to guess a call id. A missing function name is a protocol error.
        """
        name = getattr(msg, "name", None) or None
        provider_id: str | None = None
        tool_call_id = getattr(msg, "tool_call_id", None)
        metadata = call_metadata.get(tool_call_id or "")
        if metadata is not None:
            # The call itself is authoritative when the id matches.
            name = metadata[0] or name
            provider_id = metadata[1]
        if not name:
            raise InvalidRequestError(message="Tool result is missing a function name")
        return name, provider_id

    @staticmethod
    def _media_mime_type(part_type: str, media: Any) -> str:
        """Resolve a real MIME type instead of emitting ``None``."""
        declared = getattr(media, "mime_type", None)
        if declared:
            mime = str(declared).split(";")[0].strip().lower()
            # ``image/jpg`` is a common but non-standard alias Gemini rejects.
            if part_type == "image" and mime == "image/jpg":
                return "image/jpeg"
            return mime

        # A URL suffix is more reliable than a caller's default format field.
        url = str(getattr(media, "url", None) or "")
        if url:
            suffix = url.split("?", 1)[0].split("#", 1)[0].rsplit(".", 1)[-1].lower()
            mapped = _FORMAT_MIME_TYPES.get(part_type, {}).get(suffix)
            if mapped:
                return mapped

            # A model's default ``format`` (png/mp3/mp4) is not evidence of the
            # URL payload type. Only an explicitly supplied format may resolve
            # an extension-less URL; otherwise guessing would mislabel media.
            fields_set = getattr(media, "model_fields_set", None)
            format_declared = (
                "format" in fields_set
                if fields_set is not None
                else getattr(media, "format", None) is not None
            )
            if format_declared:
                fmt = (
                    str(getattr(media, "format", None) or "")
                    .strip()
                    .lower()
                    .lstrip(".")
                )
                mapped = _FORMAT_MIME_TYPES.get(part_type, {}).get(fmt)
                if mapped:
                    return mapped
            raise InvalidRequestError(
                message=f"Unable to determine {part_type} MIME type for URL"
            )

        fmt = str(getattr(media, "format", None) or "").strip().lower().lstrip(".")
        if fmt:
            mapped = _FORMAT_MIME_TYPES.get(part_type, {}).get(fmt)
            if mapped:
                return mapped
            return f"{part_type}/{fmt}"
        return _MEDIA_MIME_DEFAULTS.get(part_type, "application/octet-stream")

    def _inline_media(self, part_type: str, media: Any) -> tuple[str, str]:
        """Return (mime_type, base64 payload) for inline data.

        A data URI carries its own MIME type and must not be sent verbatim as
        base64 payload.
        """
        mime = self._media_mime_type(part_type, media)
        data = media.base64 or ""
        if data.startswith("data:"):
            header, separator, payload = data.partition(",")
            if separator:
                data = payload
                if not getattr(media, "mime_type", None):
                    declared = header[5:].split(";")[0].strip().lower()
                    if declared:
                        mime = declared
        return mime, data

    def convert_tools(self, tools: list[ToolDefinition] | None) -> list[dict] | None:
        """转换工具定义为 Gemini 格式"""
        if not tools:
            return None

        function_declarations = []
        for tool in tools:
            func_decl: dict[str, Any] = {
                "name": tool.function.name,
                "description": tool.function.description or "",
            }
            # JSON Schema preserves unions such as oneOf, unlike the SDK's Schema model.
            if tool.function.parameters:
                func_decl["parameters_json_schema"] = tool.function.parameters
            function_declarations.append(func_decl)

        return [{"function_declarations": function_declarations}]

    def _tool_call_from_part(self, part: Any) -> ToolCall | None:
        """Extract one Gemini function_call part with opaque provider metadata."""
        function_call = getattr(part, "function_call", None)
        if not function_call:
            return None
        args = getattr(function_call, "args", None)
        arguments = dict(args) if isinstance(args, dict) else {}
        provider_id = getattr(function_call, "id", None)
        return ToolCall(
            id=str(uuid.uuid4()),
            type="function",
            function=FunctionCall(
                name=getattr(function_call, "name", None) or "",
                arguments=json.dumps(arguments, ensure_ascii=False),
            ),
            provider_id=str(provider_id) if provider_id else None,
            thought_signature=_thought_signature(part),
        )

    @staticmethod
    def _exact_part(part: Any) -> dict[str, Any]:
        """Serialize one model Part for verbatim replay, signature included."""
        payload: dict[str, Any] = {}
        if getattr(part, "thought", False):
            payload["thought"] = True
        text = getattr(part, "text", None)
        if text is not None:
            payload["text"] = text

        function_call = getattr(part, "function_call", None)
        if function_call:
            args = getattr(function_call, "args", None)
            function: dict[str, Any] = {
                "name": getattr(function_call, "name", None) or "",
                "args": dict(args) if isinstance(args, dict) else {},
            }
            provider_id = getattr(function_call, "id", None)
            if provider_id:
                function["id"] = str(provider_id)
            payload["function_call"] = function

        signature = _thought_signature(part)
        if signature:
            payload["thought_signature"] = signature
        return payload

    @classmethod
    def _exact_provider_parts(cls, parts: Any) -> list[dict[str, Any]] | None:
        """Return exact parts only when a non-function Part needs replaying.

        Function-call signatures already travel on ``ToolCall``. Gemini 2.5
        may instead put the signature on a text/thought Part; only then is the
        whole ordered Part list needed to satisfy the SDK's exact-Part rule.
        """
        parts = list(parts or [])
        carries_part_signature = any(
            not getattr(part, "function_call", None) and bool(_thought_signature(part))
            for part in parts
        )
        if not carries_part_signature:
            return None
        return [cls._exact_part(part) for part in parts]

    def _extract_response(
        self, response: Any
    ) -> tuple[str | None, str | None, list[ToolCall] | None]:
        """
        从 Gemini 响应中提取内容

        Returns:
            (content, reasoning_content, tool_calls) 元组
        """
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        tool_calls: list[ToolCall] = []

        # 新 SDK 的响应结构
        candidates = getattr(response, "candidates", None)
        if not candidates:
            return None, None, None

        candidate = candidates[0]
        content = getattr(candidate, "content", None)
        if not content:
            return None, None, None

        parts = getattr(content, "parts", None)
        if not parts:
            return None, None, None

        for part in parts:
            # 检查是否是 thinking part
            if getattr(part, "thought", False):
                text = getattr(part, "text", "")
                if text:
                    thinking_parts.append(text)
            # 检查是否是 function_call
            elif getattr(part, "function_call", None):
                tool_call = self._tool_call_from_part(part)
                if tool_call is not None:
                    tool_calls.append(tool_call)
            # 普通文本
            elif getattr(part, "text", None):
                content_parts.append(part.text)

        text_content = "".join(content_parts).strip() or None
        reasoning = "".join(thinking_parts).strip() or None

        return text_content, reasoning, tool_calls or None

    @staticmethod
    def _response_parts(response: Any) -> list[Any] | None:
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            return None
        content = getattr(candidates[0], "content", None)
        return getattr(content, "parts", None) or None

    @staticmethod
    def _map_finish_reason(finish_reason: Any) -> FinishReason:
        """显式映射 Gemini finish_reason 到 FinishReason"""
        if finish_reason is None:
            return FinishReason.STOP
        reason = _reason_text(finish_reason)
        if not reason or reason in _UNSPECIFIED_REASONS:
            # An explicitly unspecified/empty finish cannot be trusted.
            return FinishReason.ERROR
        if reason == "STOP":
            return FinishReason.STOP
        if reason in {"MAX_TOKENS", "LENGTH"}:
            return FinishReason.LENGTH
        if reason in _CONTENT_FILTER_REASONS:
            return FinishReason.CONTENT_FILTER
        if reason in _ERROR_REASONS or reason in {
            "OTHER",
            "LANGUAGE",
            "NO_IMAGE",
            "IMAGE_OTHER",
        }:
            return FinishReason.ERROR
        if reason in {"FUNCTION", "FUNCTION_CALL", "TOOL_CALLS"}:
            return FinishReason.TOOL_CALLS
        # Unknown provider reasons are never treated as a clean stop.
        return FinishReason.ERROR

    @staticmethod
    def _stop_details(
        finish_reason: Any, prompt_feedback: Any = None
    ) -> StopDetails | None:
        """Carry provider-native stop/block detail without inventing values."""
        raw_reason = _reason_text(finish_reason)
        block_reason = _reason_text(getattr(prompt_feedback, "block_reason", None))
        raw_parts = [
            value
            for value in (block_reason, raw_reason)
            if value and value not in _UNSPECIFIED_REASONS
        ]
        if not raw_parts:
            return None

        if block_reason and block_reason not in _UNSPECIFIED_REASONS:
            reason = StopReason.CONTENT_FILTER
        else:
            finish = GeminiAdapter._map_finish_reason(raw_reason)
            try:
                reason = StopReason(finish.value)
            except ValueError:
                reason = StopReason.OTHER
        return StopDetails(reason=reason, raw=",".join(dict.fromkeys(raw_parts)))

    @staticmethod
    def _prompt_block_reason(response: Any) -> str | None:
        feedback = getattr(response, "prompt_feedback", None)
        if not feedback:
            return None
        reason = _reason_text(getattr(feedback, "block_reason", None))
        if not reason or reason in _UNSPECIFIED_REASONS:
            return None
        return reason

    @staticmethod
    def _usage(metadata: Any) -> Usage:
        prompt = int(getattr(metadata, "prompt_token_count", None) or 0)
        candidates = int(getattr(metadata, "candidates_token_count", None) or 0)
        thoughts = int(getattr(metadata, "thoughts_token_count", None) or 0)
        tool_use_prompt = int(
            getattr(metadata, "tool_use_prompt_token_count", None) or 0
        )
        total = int(getattr(metadata, "total_token_count", None) or 0)
        completion = candidates + thoughts
        return Usage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=total or (prompt + completion + tool_use_prompt),
            cache_read_tokens=int(
                getattr(metadata, "cached_content_token_count", None) or 0
            ),
            total_input_tokens=prompt + tool_use_prompt,
        )

    def _client(self, headers: dict[str, str] | None = None) -> Any:
        from google import genai

        http_options: dict[str, Any] = {
            "headers": headers if headers is not None else build_llm_client_headers()
        }
        api_version = self.get_effective_param("api_version")
        if self.base_url:
            base_url = self.base_url.rstrip("/")
            if base_url.endswith(("/v1", "/v1beta", "/v1alpha")):
                base_url, endpoint_version = base_url.rsplit("/", 1)
                api_version = api_version or endpoint_version
            http_options["base_url"] = base_url
        if api_version:
            http_options["api_version"] = api_version
        client_kwargs: dict[str, Any] = {
            "api_key": self.api_key,
            "http_options": http_options,
        }
        return genai.Client(**client_kwargs)

    def _thinking_config(self, kwargs: dict[str, Any]) -> dict[str, Any] | None:
        thinking = self.get_effective_thinking(**kwargs)
        options = thinking if isinstance(thinking, dict) else {}
        level = (
            kwargs.get("thinking_level")
            or options.get("level")
            or options.get("thinking_level")
            or options.get("effort")
            or options.get("reasoning_effort")
            or self.get_effective_param("thinking_level")
            or self.get_effective_param("reasoning_effort", **kwargs)
        )
        if thinking is None and level is None:
            return None

        enabled = thinking is not False and options.get("enabled") is not False
        enabled = enabled and options.get("type") != "disabled"
        model = self.model_id.lower().removeprefix("models/")
        use_levels = model.startswith(
            (
                "gemini-3",
                "gemini-4",
                "gemini-helium",
                "gemini-nano-banana",
                "gemini-robotics",
            )
        )
        result: dict[str, Any]
        if use_levels:
            supported_levels = next(
                (
                    levels
                    for prefixes, levels in _MODEL_THINKING_LEVELS
                    if model.startswith(prefixes)
                ),
                _THINKING_LEVELS,
            )
            if not enabled:
                # Gemini 3 and later cannot switch thinking off. Pick the
                # lowest supported level and keep summaries out of the response.
                supports_minimal = model.startswith(
                    (
                        "gemini-3-flash",
                        "gemini-3.1-flash-lite",
                        "gemini-3.5-flash",
                        "gemini-3.6-flash",
                        "gemini-helium",
                        "gemini-nano-banana",
                        "gemini-robotics",
                    )
                )
                level = "minimal" if supports_minimal else "low"
            result = {
                "include_thoughts": enabled and options.get("include_thoughts", True)
            }
            if level is not None:
                level = str(level).strip().lower()
                if level not in supported_levels:
                    raise InvalidRequestError(
                        message=f"Unsupported Gemini thinking level for {self.model_id}: {level}"
                    )
                result["thinking_level"] = level.upper()
            return result

        budget = options.get("budget_tokens", options.get("budget"))
        if not enabled:
            budget = 128 if model.startswith("gemini-2.5-pro") else 0
        elif budget is None:
            budget = 8192
        result = {"thinking_budget": int(budget)}
        if "include_thoughts" in options:
            result["include_thoughts"] = enabled and bool(options["include_thoughts"])
        return result

    def _generation_config(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        generation_config: dict[str, Any] = {}
        if self.temperature is not None:
            generation_config["temperature"] = self.temperature
        if self.top_p is not None:
            generation_config["top_p"] = self.top_p
        if self.max_tokens is not None:
            generation_config["max_output_tokens"] = self.max_tokens
        thinking = self._thinking_config(kwargs)
        if thinking is not None:
            generation_config["thinking_config"] = thinking

        # Gemini uses response_json_schema for raw JSON Schema so unions such
        # as oneOf are passed through exactly as the caller declared them.
        response_format = kwargs.get("response_format")
        if isinstance(response_format, dict):
            if response_format.get("type") == "json_object":
                generation_config["response_mime_type"] = "application/json"
            elif response_format.get("type") == "json_schema":
                json_schema_config = response_format.get("json_schema")
                schema: Any = None
                if isinstance(json_schema_config, dict):
                    schema = json_schema_config.get("schema")
                    if schema is None and json_schema_config:
                        schema = json_schema_config
                if isinstance(schema, dict) and schema:
                    generation_config["response_json_schema"] = schema
                    generation_config["response_mime_type"] = "application/json"
        return generation_config

    def _request_kwargs(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        system_instruction, contents = self._convert_messages(messages)
        gemini_tools = self.convert_tools(tools)

        config = self._generation_config(kwargs)
        if system_instruction:
            config["system_instruction"] = system_instruction
        if gemini_tools:
            config["tools"] = gemini_tools

        request_kwargs: dict[str, Any] = {
            "model": self.model_id,
            "contents": contents,
        }
        if config:
            request_kwargs["config"] = config
        return request_kwargs

    def _response_finish(
        self, response: Any
    ) -> tuple[FinishReason, StopDetails | None]:
        """Map a non-streamed response finish, including blocked prompts."""
        candidates = getattr(response, "candidates", None) or []
        candidate = candidates[0] if candidates else None
        raw_reason = getattr(candidate, "finish_reason", None) if candidate else None
        prompt_feedback = getattr(response, "prompt_feedback", None)
        block_reason = self._prompt_block_reason(response)

        if block_reason and not _reason_text(raw_reason):
            finish_reason = FinishReason.CONTENT_FILTER
        else:
            finish_reason = self._map_finish_reason(raw_reason)
            if block_reason and finish_reason is FinishReason.STOP:
                finish_reason = FinishReason.CONTENT_FILTER
        return finish_reason, self._stop_details(raw_reason, prompt_feedback)

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """非流式调用"""
        client = self._client(await get_llm_client_headers())
        try:
            request_kwargs = self._request_kwargs(messages, tools, kwargs)
            response = await client.aio.models.generate_content(**request_kwargs)

            # 提取内容
            content, reasoning_content, tool_calls = self._extract_response(response)
            provider_parts = self._exact_provider_parts(self._response_parts(response))
            finish_reason, stop_details = self._response_finish(response)

            # 异常结束（截断/过滤/协议错误）绝不派发工具调用。
            if tool_calls:
                if finish_reason in (
                    FinishReason.STOP,
                    FinishReason.TOOL_CALLS,
                ):
                    finish_reason = FinishReason.TOOL_CALLS
                else:
                    tool_calls = None

            # 解析 usage
            usage = Usage()
            usage_metadata = getattr(response, "usage_metadata", None)
            if usage_metadata:
                usage = self._usage(usage_metadata)

            return self.create_response(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                provider_parts=provider_parts,
                finish_reason=finish_reason,
                stop_details=stop_details,
                usage=usage,
            )
        finally:
            await _aclose(getattr(client, "aio", None))

    async def chat_stream(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamChunk]:
        """流式调用"""
        client = self._client(await get_llm_client_headers())
        stream: Any = None
        try:
            request_kwargs = self._request_kwargs(messages, tools, kwargs)

            response_id = str(uuid.uuid4())
            accumulated_tool_calls: list[ToolCall] = []
            streamed_parts: list[dict[str, Any]] = []
            part_signature_seen = False
            terminal_emitted = False

            # 流式调用 - 需要先 await 获取流对象
            stream = await client.aio.models.generate_content_stream(**request_kwargs)
            async for chunk in stream:
                block_reason = self._prompt_block_reason(chunk)
                usage_metadata = getattr(chunk, "usage_metadata", None)
                usage = self._usage(usage_metadata) if usage_metadata else None

                candidates = getattr(chunk, "candidates", None) or []
                if not candidates:
                    # 被 prompt feedback 拦截：给出明确的终止原因。
                    if block_reason and not terminal_emitted:
                        yield self.create_stream_chunk(
                            finish_reason=FinishReason.CONTENT_FILTER,
                            stop_details=self._stop_details(
                                None, getattr(chunk, "prompt_feedback", None)
                            ),
                            usage=usage,
                            response_id=response_id,
                        )
                        terminal_emitted = True
                    elif usage is not None:
                        # Gemini 流式的 usage 在最后一个 chunk 返回（candidates 可能为空）
                        yield self.create_stream_chunk(
                            usage=usage,
                            response_id=response_id,
                        )
                    continue

                candidate = candidates[0]
                content = getattr(candidate, "content", None)
                parts = getattr(content, "parts", None) or []

                for part in parts:
                    exact_part = self._exact_part(part)
                    if exact_part:
                        streamed_parts.append(exact_part)
                        if (
                            exact_part.get("thought_signature")
                            and "function_call" not in exact_part
                        ):
                            part_signature_seen = True

                    # 检查是否是 thinking part
                    if getattr(part, "thought", False):
                        text = getattr(part, "text", "")
                        if text:
                            yield self.create_stream_chunk(
                                reasoning_content=text,
                                response_id=response_id,
                            )
                    # 检查是否是 function_call
                    elif getattr(part, "function_call", None):
                        tool_call = self._tool_call_from_part(part)
                        if tool_call is None:
                            continue
                        accumulated_tool_calls.append(tool_call)
                        yield self.create_stream_chunk(
                            response_id=response_id,
                            tool_call_starts=[tool_call]
                            if tool_call.function.name
                            else None,
                            stream_activity=True,
                        )
                    # 普通文本
                    elif getattr(part, "text", None):
                        yield self.create_stream_chunk(
                            content=part.text,
                            response_id=response_id,
                        )

                # 检查是否完成
                finish_reason_raw = getattr(candidate, "finish_reason", None)
                if finish_reason_raw is None or terminal_emitted:
                    continue

                finish_reason = self._map_finish_reason(finish_reason_raw)
                if block_reason and finish_reason is FinishReason.STOP:
                    finish_reason = FinishReason.CONTENT_FILTER
                # 只有正常 STOP 结束才把累积的调用交给执行层；截断、过滤、
                # MALFORMED/UNEXPECTED_FUNCTION_CALL 一律丢弃。
                if accumulated_tool_calls and finish_reason in (
                    FinishReason.STOP,
                    FinishReason.TOOL_CALLS,
                ):
                    finish_reason = FinishReason.TOOL_CALLS
                    dispatched_calls: list[ToolCall] | None = accumulated_tool_calls
                else:
                    dispatched_calls = None

                yield self.create_stream_chunk(
                    tool_calls=dispatched_calls,
                    provider_parts=(streamed_parts if part_signature_seen else None),
                    finish_reason=finish_reason,
                    stop_details=self._stop_details(
                        finish_reason_raw, getattr(chunk, "prompt_feedback", None)
                    ),
                    usage=usage,
                    response_id=response_id,
                )
                terminal_emitted = True

            if accumulated_tool_calls and not terminal_emitted:
                # The provider disclosed calls but never said how the turn
                # ended. Dispatching them would execute a half-finished turn.
                raise ProviderError(
                    message="Gemini stream ended without a finish reason",
                    provider="gemini",
                    model=self.model_id,
                )
        finally:
            if stream is not None:
                await _aclose(stream)
            await _aclose(getattr(client, "aio", None))
