"""
Anthropic Claude Chat 适配器

支持 Anthropic Claude API，包括 extended thinking 功能。
"""

import json
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

from app.llm.client_headers import build_llm_client_headers, get_llm_client_headers
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    Message,
    MessageRole,
    ChatResponse,
    ChatStreamChunk,
    ToolDefinition,
    FinishReason,
    Usage,
    ToolCall,
    FunctionCall,
    StopDetails,
    StopReason,
)
from app.llm.token_counter import count_tokens

from .base import BaseChatAdapter

_CLAUDE_VERSION_RE = re.compile(
    r"claude(?:-[a-z]+)*-(\d+)(?:[-.](\d+))?", re.IGNORECASE
)
_IMAGE_MEDIA_TYPES = {
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
}
_THINKING_DISPLAY_VALUES = {"summarized", "omitted"}
_OUTPUT_EFFORTS = {"low", "medium", "high", "xhigh", "max"}
_ANTHROPIC_API_VERSION = "2026-10-21"
# Anthropic content blocks that may be replayed verbatim on an assistant turn.
# Foreign parts (for example Gemini ``function_call`` parts after a model
# switch) are not in this set and must be rebuilt from normalized fields.
_ANTHROPIC_REPLAY_BLOCK_TYPES = frozenset(
    {"text", "thinking", "redacted_thinking", "tool_use", "server_tool_use"}
)
_JSON_OBJECT_INSTRUCTION = "Respond with a single valid JSON object and no other text."


def _field(obj: Any, name: str, default: Any = None) -> Any:
    """Read a provider field from either an SDK model or a plain mapping."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _block_dict(block: Any) -> dict[str, Any] | None:
    """Return an SDK content block as the exact dict the API accepted."""
    if isinstance(block, dict):
        return dict(block)
    dump = getattr(block, "model_dump", None)
    if callable(dump):
        try:
            data = dump(exclude_none=True)
        except TypeError:
            data = dump()
        if isinstance(data, dict):
            return data
    block_type = _field(block, "type")
    if not block_type:
        return None
    data: dict[str, Any] = {"type": block_type}
    for name in (
        "text",
        "thinking",
        "signature",
        "data",
        "id",
        "name",
        "input",
        "tool_use_id",
        "content",
        "is_error",
        "citations",
        "source",
        "title",
        "url",
        "display",
    ):
        value = getattr(block, name, None)
        if value is not None:
            data[name] = value
    return data


def _content_text(content: Any) -> str:
    """Join text parts of a system/user content value without touching media."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts: list[str] = []
    for part in content:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str) and text:
                texts.append(text)
        else:
            text = getattr(part, "text", None)
            if isinstance(text, str) and text:
                texts.append(text)
    return "\n".join(texts)


def _image_media_type(image_format: Any) -> str:
    value = str(image_format or "png").strip().lower()
    if value.startswith("image/"):
        value = value.split("/", 1)[1]
    if value == "jpg":
        value = "jpeg"
    media_type = _IMAGE_MEDIA_TYPES.get(value)
    if media_type is None:
        raise InvalidRequestError(
            message=f"Unsupported Anthropic image format: {image_format}"
        )
    return media_type


def _replayable_provider_parts(parts: Any) -> list[dict[str, Any]] | None:
    """Return parts only when they are signed Anthropic-native blocks.

    ``provider_parts`` may have been produced by another provider before a
    model switch. Replaying such parts to Claude is invalid, so callers fall
    back to rebuilding the turn from normalized ``content``/``tool_calls``.
    """
    if not isinstance(parts, list) or not parts:
        return None
    replay: list[dict[str, Any]] = []
    for part in parts:
        if not isinstance(part, dict):
            return None
        block_type = part.get("type")
        if (
            not isinstance(block_type, str)
            or block_type not in _ANTHROPIC_REPLAY_BLOCK_TYPES
        ):
            return None
        if block_type == "text" and not isinstance(part.get("text"), str):
            return None
        if block_type == "thinking" and not part.get("signature"):
            return None
        if block_type == "redacted_thinking" and not part.get("data"):
            return None
        if block_type in {"tool_use", "server_tool_use"}:
            if not part.get("id") or not part.get("name"):
                return None
            tool_input = part.get("input", {})
            if not isinstance(tool_input, dict):
                return None
        replay.append(dict(part))
    return replay


def _append_system_text(system: Any, text: str) -> Any:
    """Append an instruction without disturbing existing cached system blocks."""
    if not system:
        return text
    if isinstance(system, str):
        return f"{system}\n\n{text}"
    if isinstance(system, list):
        return [*system, {"type": "text", "text": text}]
    return system


class AnthropicAdapter(BaseChatAdapter):
    """
    Anthropic Claude Chat 适配器

    特点：
    - 使用 Anthropic SDK 直接调用
    - thinking 通过 content blocks 返回: [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": "..."}]
    - 流式时有 thinking_delta 事件
    - 工具调用通过 tool_use content block
    """

    def _convert_messages(
        self,
        messages: list[Message],
        *,
        thinking_active: bool | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """
        转换消息格式为 Anthropic 格式

        Args:
            messages: 待转换的消息列表
            thinking_active: 本次请求解析后的 thinking 是否启用。请求级覆盖
                （如 ``thinking={"type": "disabled"}``）与实例默认配置不同，
                因此调用方应在转换前解析出有效模式并传入；省略时回退到实例
                配置，供不需要请求上下文的直接调用使用。

        Returns:
            (system_prompt, messages) 元组
        """
        if thinking_active is None:
            thinking_active = self.thinking_enabled

        system_parts: list[str] = []
        anthropic_messages: list[dict[str, Any]] = []

        for msg in messages:
            role_value = msg.role.value if hasattr(msg.role, "value") else msg.role

            # 系统消息单独处理，按顺序合并（不丢弃多个 system 消息）
            if role_value == MessageRole.SYSTEM.value:
                text = _content_text(msg.content)
                if text:
                    system_parts.append(text)
                continue

            # 处理 assistant 消息
            if role_value == MessageRole.ASSISTANT.value:
                # provider_parts 是供应商原生 content 数组的有序副本，只有
                # Anthropic 自己产生的签名块才能原样回放。切换模型后遗留的
                # 其他供应商 Part（如 Gemini function_call）必须用 normalized
                # 的 content/tool_calls 重建，否则 Claude 会拒绝请求。
                provider_parts = _replayable_provider_parts(
                    getattr(msg, "provider_parts", None)
                )
                if provider_parts:
                    anthropic_messages.append(
                        {
                            "role": "assistant",
                            "content": provider_parts,
                        }
                    )
                    continue

                content_blocks: list[dict[str, Any]] = []

                # 旧历史没有签名，无法构造合法的 thinking block；tool-use 轮次
                # 又要求完整回放，因此给出明确错误而不是发送未签名内容。
                if thinking_active and msg.reasoning_content:
                    if msg.tool_calls:
                        raise InvalidRequestError(
                            message=(
                                "Anthropic tool-use history is missing signed "
                                "thinking provider_parts; start a new run to "
                                "replay the turn."
                            )
                        )

                # 添加文本内容
                if msg.content:
                    if isinstance(msg.content, str):
                        content_blocks.append(
                            {
                                "type": "text",
                                "text": msg.content,
                            }
                        )
                    elif isinstance(msg.content, list):
                        for part in msg.content:
                            if hasattr(part, "text") and part.text:
                                content_blocks.append(
                                    {
                                        "type": "text",
                                        "text": part.text,
                                    }
                                )
                            elif isinstance(part, dict) and part.get("text"):
                                content_blocks.append(
                                    {
                                        "type": "text",
                                        "text": part["text"],
                                    }
                                )

                # 添加工具调用
                if msg.tool_calls:
                    for tc in msg.tool_calls:
                        args: str | dict = tc.function.arguments
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        if not isinstance(args, dict):
                            args = {}
                        content_blocks.append(
                            {
                                "type": "tool_use",
                                "id": tc.id,
                                "name": tc.function.name,
                                "input": args,
                            }
                        )

                if content_blocks:
                    anthropic_messages.append(
                        {
                            "role": "assistant",
                            "content": content_blocks,
                        }
                    )
                continue

            # 处理 tool 消息
            if role_value == MessageRole.TOOL.value:
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg.tool_call_id,
                    "content": self._tool_result_content(msg),
                }
                if (
                    anthropic_messages
                    and anthropic_messages[-1].get("role") == "user"
                    and self._is_tool_result_content(
                        anthropic_messages[-1].get("content")
                    )
                ):
                    anthropic_messages[-1]["content"].append(block)
                else:
                    anthropic_messages.append({"role": "user", "content": [block]})
                continue

            # 处理 user 消息
            content = msg.content
            if isinstance(content, list):
                content_blocks = []
                for part in content:
                    if isinstance(part, dict):
                        content_blocks.append(dict(part))
                        continue
                    block = self._content_part_block(part)
                    if block is not None:
                        content_blocks.append(block)
                content = content_blocks if content_blocks else []  # type: ignore[assignment]

            anthropic_messages.append(
                {
                    "role": "user",
                    "content": content if content else "",
                }
            )

        system_prompt = "\n".join(system_parts) if system_parts else None
        return system_prompt, anthropic_messages

    def _content_part_block(self, part: Any) -> dict[str, Any] | None:
        """Convert one media/text part to an Anthropic content block."""
        part_type = getattr(part, "type", None)
        if hasattr(part_type, "value"):
            part_type = part_type.value

        if part_type == "text":
            text = getattr(part, "text", None)
            return {"type": "text", "text": text} if text else None

        if part_type == "image":
            image = getattr(part, "image", None)
            if image is None:
                return None
            if getattr(image, "base64", None):
                return {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": _image_media_type(getattr(image, "format", None)),
                        "data": image.base64,
                    },
                }
            if getattr(image, "url", None):
                return {
                    "type": "image",
                    "source": {"type": "url", "url": image.url},
                }
            return None

        if part_type == "file":
            return self._file_block(getattr(part, "file", None))

        if part_type in {"audio", "video"}:
            raise InvalidRequestError(
                message=f"Anthropic chat input does not support {part_type} in this adapter"
            )
        return None

    @staticmethod
    def _file_block(file: Any) -> dict[str, Any]:
        if file is None:
            raise InvalidRequestError(message="File content is missing")
        if getattr(file, "extracted_text", None):
            return {
                "type": "text",
                "text": f"{getattr(file, 'filename', None) or 'Document'}:\n{file.extracted_text}",
            }
        mime_type = str(getattr(file, "mime_type", None) or "").split(";", 1)[0]
        mime_type = mime_type.strip().lower()
        if mime_type == "application/pdf" and getattr(file, "base64", None):
            return {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": file.base64,
                },
            }
        raise InvalidRequestError(
            message=f"Unsupported Anthropic file MIME type: {mime_type or getattr(file, 'mime_type', None)}"
        )

    def _tool_result_content(self, msg: Message) -> str | list[dict[str, Any]]:
        """Preserve text and media blocks in a tool_result payload."""
        content = msg.content
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return ""

        texts: list[str] = []
        blocks: list[dict[str, Any]] = []
        for part in content:
            if isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    if text:
                        texts.append(text)
                elif part.get("type") in {"image", "document"}:
                    blocks.append(dict(part))
                continue
            text = getattr(part, "text", None)
            if isinstance(text, str) and text:
                texts.append(text)
                continue
            block = self._content_part_block(part)
            if block is not None:
                blocks.append(block)

        if not blocks:
            return "\n".join(texts)
        if texts:
            blocks.insert(0, {"type": "text", "text": "\n".join(texts)})
        return blocks

    @staticmethod
    def _is_tool_result_content(content: Any) -> bool:
        return (
            isinstance(content, list)
            and bool(content)
            and all(
                isinstance(block, dict) and block.get("type") == "tool_result"
                for block in content
            )
        )

    def convert_tools(self, tools: list[ToolDefinition] | None) -> list[dict] | None:
        """转换工具定义为 Anthropic 格式"""
        if not tools:
            return None

        return [
            {
                "name": tool.function.name,
                "description": tool.function.description or "",
                "input_schema": tool.function.parameters,
            }
            for tool in tools
        ]

    # Anthropic prompt caching requires 1024 tokens for most models and 2048
    # tokens for Claude 3 Haiku; leave 256 tokens of local estimation margin.
    _CACHE_TOKEN_MARGIN = 256
    _CACHE_CONTROL = {"type": "ephemeral"}

    def _min_cache_prefix_tokens(self) -> int:
        """Return the model-specific cache prefix floor with safety margin."""
        minimum = 2048 if "claude-3-haiku" in self.model_id.lower() else 1024
        return minimum + self._CACHE_TOKEN_MARGIN

    @property
    def cache_control_enabled(self) -> bool:
        """是否启用 prompt caching（默认开启，可通过模型 config 的 cache_control 关闭）"""
        return bool(self.config.get("cache_control", True))

    def _count_tokens(self, text: str) -> int:
        """按模型/provider 估算文本 token 数"""
        if not text:
            return 0
        return count_tokens(
            text,
            model_id=self.model_id,
            provider=getattr(self.model_config, "provider", None),
        )

    def _message_text(self, msg: dict[str, Any]) -> str:
        """提取 Anthropic 消息的可计数文本"""
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts: list[str] = []
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "text":
                        texts.append(block.get("text", ""))
                    elif block.get("type") == "tool_result":
                        result_content = block.get("content", "")
                        if not isinstance(result_content, str):
                            result_content = json.dumps(
                                result_content, ensure_ascii=False, default=str
                            )
                        texts.append(result_content)
            return "\n".join(texts)
        return ""

    def _is_real_user_message(self, msg: dict[str, Any]) -> bool:
        """真用户消息：role=user 且不是 tool_result 包裹，且非空"""
        if msg.get("role") != "user":
            return False
        content = msg.get("content")
        if isinstance(content, list) and content and isinstance(content[0], dict):
            if content[0].get("type") == "tool_result":
                return False
        return bool(content)

    def _mark_message_cache_breakpoint(self, msg: dict[str, Any]) -> None:
        """在消息第一个文本块上打缓存断点"""
        content = msg.get("content")
        if isinstance(content, str):
            msg["content"] = [
                {
                    "type": "text",
                    "text": content,
                    "cache_control": self._CACHE_CONTROL,
                }
            ]
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    block["cache_control"] = self._CACHE_CONTROL
                    break

    def _apply_cache_breakpoints(
        self,
        system_prompt: str | None,
        anthropic_messages: list[dict[str, Any]],
        anthropic_tools: list[dict] | None,
    ) -> tuple[
        str | list[dict[str, Any]] | None,
        list[dict[str, Any]],
        list[dict] | None,
    ]:
        """
        为 system / tools / 历史消息添加 Anthropic prompt caching 断点。

        策略（Anthropic 官方多轮对话模式）：
        - system prompt：整个缓存（稳定前缀）
        - tools：最后一个工具打点（system+tools 前缀）
        - 第一条真 user 消息：工具循环期间前缀稳定，可复用
        - 倒数第二条真 user 消息：缓存几乎全部历史，跨轮次命中

        每个断点前缀估算 token 不足最小要求时跳过（避免 API 400）。
        """
        if not self.cache_control_enabled:
            return system_prompt, anthropic_messages, anthropic_tools

        system_tokens = self._count_tokens(system_prompt or "")

        # tools 断点：缓存 system + tools 前缀
        tools_tokens = 0
        if anthropic_tools:
            tools_tokens = self._count_tokens(
                json.dumps(anthropic_tools, ensure_ascii=False)
            )
            if system_tokens + tools_tokens >= self._min_cache_prefix_tokens():
                anthropic_tools[-1] = {
                    **anthropic_tools[-1],
                    "cache_control": self._CACHE_CONTROL,
                }

        # system 断点
        new_system: str | list[dict[str, Any]] | None = system_prompt
        if system_prompt and system_tokens >= self._min_cache_prefix_tokens():
            new_system = [
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": self._CACHE_CONTROL,
                }
            ]

        # 消息断点：第一条 + 倒数第二条真 user 消息
        cumulative = system_tokens + tools_tokens
        user_breakpoints: list[tuple[int, int]] = []
        for index, msg in enumerate(anthropic_messages):
            cumulative += self._count_tokens(self._message_text(msg))
            if self._is_real_user_message(msg):
                user_breakpoints.append((index, cumulative))

        targets: list[tuple[int, int]] = []
        if user_breakpoints:
            targets.append(user_breakpoints[0])
            if (
                len(user_breakpoints) >= 2
                and user_breakpoints[-2][0] != user_breakpoints[0][0]
            ):
                targets.append(user_breakpoints[-2])

        for index, prefix_tokens in targets:
            if prefix_tokens >= self._min_cache_prefix_tokens():
                self._mark_message_cache_breakpoint(anthropic_messages[index])

        return new_system, anthropic_messages, anthropic_tools

    def _client(self, headers: dict[str, str] | None = None) -> Any:
        from anthropic import AsyncAnthropic

        client_headers = headers if headers is not None else build_llm_client_headers()
        return AsyncAnthropic(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.http_timeout,
            default_headers={**client_headers, "anthropic-version": self._api_version},
        )

    @property
    def _api_version(self) -> str:
        return str(
            self.get_effective_param("anthropic_version") or _ANTHROPIC_API_VERSION
        )

    @staticmethod
    def _model_version(model_id: str | None) -> tuple[int, int] | None:
        match = _CLAUDE_VERSION_RE.search(model_id or "")
        if match is None:
            return None
        return int(match.group(1)), int(match.group(2) or 0)

    @staticmethod
    def _validate_effort(effort: Any) -> str | None:
        if effort is None:
            return None
        value = str(effort).strip().lower()
        if value not in _OUTPUT_EFFORTS:
            raise InvalidRequestError(
                message=f"Unsupported Anthropic output effort: {effort}"
            )
        return value

    @staticmethod
    def _validate_display(display: Any) -> str | None:
        if display is None:
            return None
        value = str(display).strip().lower()
        if value not in _THINKING_DISPLAY_VALUES:
            raise InvalidRequestError(
                message=f"Unsupported Anthropic thinking display: {display}"
            )
        return value

    @staticmethod
    def _thinking_budget(budget: Any, max_tokens: int, interleaved: bool) -> int:
        if budget is None:
            budget = min(2048, max_tokens - 1)
        elif isinstance(budget, bool):
            raise InvalidRequestError(
                message="Anthropic thinking budget_tokens must be an integer"
            )
        else:
            try:
                budget = int(budget)
            except (TypeError, ValueError) as exc:
                raise InvalidRequestError(
                    message="Anthropic thinking budget_tokens must be an integer"
                ) from exc

        if budget < 1024:
            raise InvalidRequestError(
                message="Anthropic thinking budget_tokens must be at least 1024"
            )
        if not interleaved and budget >= max_tokens:
            raise InvalidRequestError(
                message=(
                    "Anthropic thinking budget_tokens must be less than "
                    f"max_tokens ({max_tokens})"
                )
            )
        return budget

    def _thinking_request_config(
        self, kwargs: dict[str, Any], max_tokens: int
    ) -> tuple[dict[str, Any] | None, str | None]:
        thinking = self.get_effective_thinking(**kwargs)
        version = self._model_version(self.model_id)
        model = self.model_id.lower()
        adaptive_only = version is not None and version >= (4, 7)
        adaptive_required = (
            (
                model.startswith(("claude-fable-", "claude-mythos-"))
                and version is not None
                and version >= (5, 0)
            )
            or (
                model.startswith("claude-opus-")
                and version is not None
                and version >= (5, 5)
            )
            or (
                model.startswith("claude-sonnet-")
                and version is not None
                and version >= (5, 6)
            )
        )
        if thinking is None:
            effort = kwargs.get("reasoning_effort")
            if effort is None:
                effort = self.get_effective_param("reasoning_effort")
            return None, self._validate_effort(effort)

        budget: Any = None
        display: Any = None
        effort: Any = None
        interleaved = bool(kwargs.get("interleaved_thinking"))

        if isinstance(thinking, bool):
            mode = "enabled" if thinking else "disabled"
        elif isinstance(thinking, str):
            mode = thinking.strip().lower()
        elif isinstance(thinking, dict):
            raw_type = thinking.get("type")
            if raw_type is not None:
                mode = str(raw_type).strip().lower()
            elif thinking.get("enabled") is False:
                mode = "disabled"
            else:
                mode = "enabled"
            budget = thinking.get("budget_tokens", thinking.get("budget"))
            display = thinking.get("display")
            effort = thinking.get("effort") or thinking.get("reasoning_effort")
            interleaved = interleaved or bool(
                thinking.get("interleaved") or thinking.get("interleaved_thinking")
            )
        else:
            raise InvalidRequestError(
                message=f"Unsupported Anthropic thinking configuration: {thinking!r}"
            )

        if effort is None:
            effort = kwargs.get("reasoning_effort")
            if effort is None:
                effort = self.get_effective_param("reasoning_effort")
        effort = self._validate_effort(effort)

        if mode == "disabled":
            if model.startswith("claude-sonnet-5-5") or model.startswith(
                "claude-sonnet-5.5"
            ):
                return {"type": "between_tools"}, None
            if adaptive_required:
                return {"type": "adaptive", "display": "omitted"}, "low"
            return {"type": "disabled"}, None

        # Saved legacy toggles used enabled/budget_tokens for all models. Keep
        # those configurations usable on releases that require adaptive mode.
        if mode == "enabled" and adaptive_only and "thinking" not in kwargs:
            mode = "adaptive"
            budget = None
        if mode == "enabled":
            if adaptive_only:
                raise InvalidRequestError(
                    message=(
                        "Claude 4.7 and later reject manual extended thinking "
                        "(thinking.type='enabled'); use "
                        "thinking={'type': 'adaptive'}"
                    )
                )
            config: dict[str, Any] = {
                "type": "enabled",
                "budget_tokens": self._thinking_budget(budget, max_tokens, interleaved),
            }
        elif mode == "adaptive":
            if version is not None and version < (4, 6):
                raise InvalidRequestError(
                    message=(
                        "Adaptive thinking requires Claude 4.6 or later; use "
                        "thinking={'type': 'enabled', 'budget_tokens': ...}"
                    )
                )
            if budget is not None:
                raise InvalidRequestError(
                    message=(
                        "Adaptive thinking does not accept budget_tokens; "
                        "use output_config effort instead"
                    )
                )
            config = {"type": "adaptive"}
        elif mode == "between_tools":
            if effort in {"xhigh", "max"}:
                raise InvalidRequestError(
                    message="Claude between_tools thinking requires low, medium, or high effort"
                )
            config = {"type": "between_tools"}
        else:
            raise InvalidRequestError(
                message=f"Unsupported Anthropic thinking type: {mode}"
            )

        display_value = self._validate_display(display)
        if display_value is not None and mode != "between_tools":
            config["display"] = display_value
        return config, effort

    @staticmethod
    def _structured_output_config(response_format: Any) -> dict[str, Any] | None:
        if response_format is None:
            return None
        if not isinstance(response_format, dict):
            raise InvalidRequestError(
                message="Anthropic response_format must be a mapping"
            )

        format_type = response_format.get("type")
        if format_type != "json_schema":
            raise InvalidRequestError(
                message=f"Unsupported Anthropic response_format type: {format_type!r}"
            )

        json_schema_config = response_format.get("json_schema")
        schema = None
        if isinstance(json_schema_config, dict):
            schema = json_schema_config.get("schema")
            if schema is None and "schema" not in json_schema_config:
                schema = json_schema_config
        if schema is None:
            schema = response_format.get("schema")
        if not isinstance(schema, dict):
            raise InvalidRequestError(
                message=(
                    "Anthropic json_schema response_format requires a JSON "
                    "schema object"
                )
            )

        try:
            from anthropic import transform_schema
        except ImportError as exc:
            raise InvalidRequestError(
                message="Anthropic SDK does not support structured outputs"
            ) from exc
        try:
            strict_schema = transform_schema(schema)
        except Exception as exc:
            raise InvalidRequestError(
                message=f"Invalid Anthropic JSON schema: {exc}"
            ) from exc
        return {"format": {"type": "json_schema", "schema": strict_schema}}

    def _request_params(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        max_tokens = self.max_tokens or 4096
        # 先解析本次请求的有效 thinking 模式，历史校验与请求构造必须使用
        # 同一个结果，否则请求级 disabled 覆盖会被实例配置误判为启用。
        thinking_config, effort = self._thinking_request_config(kwargs, max_tokens)
        thinking_type = (
            thinking_config.get("type") if thinking_config is not None else None
        )
        version = self._model_version(self.model_id)
        thinking_active = thinking_type in {"enabled", "adaptive", "between_tools"}
        if thinking_type is None and version is not None and version >= (5, 0):
            thinking_active = True
        system_prompt, anthropic_messages = self._convert_messages(
            messages,
            thinking_active=thinking_active,
        )
        anthropic_tools = self.convert_tools(tools)
        system_prompt, anthropic_messages, anthropic_tools = (
            self._apply_cache_breakpoints(
                system_prompt, anthropic_messages, anthropic_tools
            )
        )

        request_params: dict[str, Any] = {
            "model": self.model_id,
            "messages": anthropic_messages,
            "max_tokens": max_tokens,
        }
        if system_prompt:
            request_params["system"] = system_prompt
        if anthropic_tools:
            request_params["tools"] = anthropic_tools

        # Only the legacy API accepts sampling. Claude rejects requests with
        # both temperature and top_p, even when their values are defaults.
        sampling_supported = self._api_version < _ANTHROPIC_API_VERSION and (
            version is None or version < (4, 7)
        )
        if sampling_supported:
            if not thinking_active:
                if self.temperature is not None:
                    request_params["temperature"] = self.temperature
                elif self.top_p is not None:
                    request_params["top_p"] = self.top_p
            elif (
                thinking_type == "enabled"
                and self.top_p is not None
                and version is not None
                and version < (4, 6)
            ):
                request_params["top_p"] = min(1.0, max(0.95, self.top_p))
        if thinking_config is not None:
            request_params["thinking"] = thinking_config

        response_format = kwargs.get("response_format")
        # Anthropic structured outputs cannot express an unrestricted object:
        # the closest schema ({"type": "object"}) is transformed into
        # ``{"properties": {}, "additionalProperties": false}`` and only
        # admits ``{}``. Keep json_object mode usable for saved workflows by
        # instructing the model instead of sending a misleading schema.
        json_object_mode = (
            isinstance(response_format, dict)
            and response_format.get("type") == "json_object"
        )
        if json_object_mode:
            request_params["system"] = _append_system_text(
                request_params.get("system"), _JSON_OBJECT_INSTRUCTION
            )
            output_config = None
        else:
            output_config = self._structured_output_config(response_format)
        if effort is not None:
            if output_config is None:
                output_config = {"effort": effort}
            else:
                output_config = {**output_config, "effort": effort}
        if output_config is not None:
            request_params["output_config"] = output_config

        extra_body = self.get_passthrough_body()
        if not sampling_supported:
            extra_body.pop("top_k", None)
        request_params["extra_body"] = extra_body or None
        return request_params

    @staticmethod
    def _tool_arguments(value: Any) -> str | None:
        if value is None:
            return "{}"
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (TypeError, json.JSONDecodeError):
                return None
            return value if isinstance(parsed, dict) else None
        return None

    @classmethod
    def _response_provider_parts(cls, response: Any) -> list[dict[str, Any]] | None:
        parts: list[dict[str, Any]] = []
        for block in getattr(response, "content", None) or []:
            data = _block_dict(block)
            if data is None:
                continue
            block_type = data.get("type")
            if block_type == "thinking" and not data.get("signature"):
                continue
            if block_type == "redacted_thinking" and not data.get("data"):
                continue
            if block_type in {"tool_use", "server_tool_use"}:
                tool_input = data.get("input")
                if isinstance(tool_input, str):
                    try:
                        tool_input = json.loads(tool_input)
                    except json.JSONDecodeError:
                        continue
                if tool_input is None:
                    tool_input = {}
                if not isinstance(tool_input, dict):
                    continue
                data["input"] = tool_input
            parts.append(data)
        return parts or None

    def _extract_response_details(
        self, response: Any
    ) -> tuple[
        str | None,
        str | None,
        list[ToolCall] | None,
        list[dict[str, Any]] | None,
        bool,
    ]:
        """Extract normalized fields plus exact replayable provider parts."""
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        invalid_tool_call = False

        for block in getattr(response, "content", None) or []:
            block_type = _field(block, "type")
            if block_type == "text":
                text = _field(block, "text")
                if text:
                    content_parts.append(text)
            elif block_type == "thinking":
                thinking = _field(block, "thinking")
                if thinking:
                    thinking_parts.append(thinking)
            elif block_type == "tool_use":
                tool_id = _field(block, "id")
                name = _field(block, "name") or ""
                arguments = self._tool_arguments(_field(block, "input"))
                if not tool_id or not name or arguments is None:
                    invalid_tool_call = True
                    continue
                tool_calls.append(
                    ToolCall(
                        id=str(tool_id),
                        type="function",
                        function=FunctionCall(name=name, arguments=arguments),
                    )
                )

        content = "".join(content_parts).strip() or None
        reasoning = "".join(thinking_parts).strip() or None
        return (
            content,
            reasoning,
            tool_calls or None,
            self._response_provider_parts(response),
            invalid_tool_call,
        )

    def _extract_response(
        self, response: Any
    ) -> tuple[str | None, str | None, list[ToolCall] | None]:
        """
        从 Anthropic 响应中提取内容

        Returns:
            (content, reasoning_content, tool_calls) 元组
        """
        content, reasoning, tool_calls, _, _ = self._extract_response_details(response)
        return content, reasoning, tool_calls

    def _map_finish_reason(self, stop_reason: str | None) -> FinishReason:
        """映射 Anthropic stop_reason 到 FinishReason"""
        if stop_reason == "tool_use":
            return FinishReason.TOOL_CALLS
        elif stop_reason == "max_tokens":
            return FinishReason.LENGTH
        elif stop_reason in ("end_turn", "stop_sequence"):
            return FinishReason.STOP
        return FinishReason.STOP

    @staticmethod
    def _refusal_raw(stop_details: Any) -> str:
        category = _field(stop_details, "category")
        return f"refusal:{category}" if category else "refusal"

    def _stop_outcome(
        self, stop_reason: Any, stop_details: Any = None
    ) -> tuple[FinishReason, StopDetails | None]:
        """Map Anthropic's terminal stop reason without inventing success."""
        if stop_reason == "tool_use":
            return FinishReason.TOOL_CALLS, StopDetails(
                reason=StopReason.TOOL_CALLS, raw="tool_use"
            )
        if stop_reason == "max_tokens":
            return FinishReason.LENGTH, StopDetails(
                reason=StopReason.LENGTH, raw="max_tokens"
            )
        if stop_reason == "model_context_window_exceeded":
            return FinishReason.LENGTH, StopDetails(
                reason=StopReason.LENGTH, raw="model_context_window_exceeded"
            )
        if stop_reason == "pause_turn":
            return FinishReason.STOP, StopDetails(
                reason=StopReason.PAUSE_TURN, raw="pause_turn"
            )
        if stop_reason == "refusal":
            return FinishReason.CONTENT_FILTER, StopDetails(
                reason=StopReason.CONTENT_FILTER,
                raw=self._refusal_raw(stop_details),
            )
        if stop_reason == "end_turn":
            return FinishReason.STOP, None
        if stop_reason == "stop_sequence":
            return FinishReason.STOP, StopDetails(
                reason=StopReason.STOP, raw="stop_sequence"
            )
        if stop_reason is None:
            return FinishReason.ERROR, StopDetails(reason=StopReason.OTHER)
        return FinishReason.ERROR, StopDetails(
            reason=StopReason.OTHER, raw=str(stop_reason)
        )

    @staticmethod
    def _usage_from_anthropic(usage: Any) -> Usage:
        if not usage:
            return Usage()
        input_tokens = int(_field(usage, "input_tokens", 0) or 0)
        output_tokens = int(_field(usage, "output_tokens", 0) or 0)
        cache_read_tokens = int(_field(usage, "cache_read_input_tokens", 0) or 0)
        cache_creation_tokens = int(
            _field(usage, "cache_creation_input_tokens", 0) or 0
        )
        if not cache_creation_tokens:
            cache_creation = _field(usage, "cache_creation")
            if cache_creation:
                cache_creation_tokens = sum(
                    int(_field(cache_creation, name, 0) or 0)
                    for name in (
                        "ephemeral_5m_input_tokens",
                        "ephemeral_1h_input_tokens",
                    )
                )
        total_input_tokens = input_tokens + cache_read_tokens + cache_creation_tokens
        return Usage(
            prompt_tokens=input_tokens,
            completion_tokens=output_tokens,
            total_tokens=total_input_tokens + output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_creation_tokens=cache_creation_tokens,
            total_input_tokens=total_input_tokens,
        )

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """非流式调用"""
        client = self._client(await get_llm_client_headers())

        try:
            request_params = self._request_params(messages, tools, kwargs)
            response = await client.messages.create(**request_params)

            (
                content,
                reasoning_content,
                tool_calls,
                provider_parts,
                invalid_tool_call,
            ) = self._extract_response_details(response)
            finish_reason, stop_details = self._stop_outcome(
                _field(response, "stop_reason"),
                _field(response, "stop_details"),
            )

            if invalid_tool_call:
                finish_reason = FinishReason.ERROR
                stop_details = StopDetails(
                    reason=StopReason.OTHER, raw="invalid_tool_input"
                )
            elif (
                stop_details is not None
                and stop_details.reason is StopReason.PAUSE_TURN
            ):
                # pause_turn continues the server-tool turn; never dispatch
                # partial client tool calls from a paused assistant turn.
                tool_calls = None
            elif finish_reason in (
                FinishReason.LENGTH,
                FinishReason.CONTENT_FILTER,
                FinishReason.ERROR,
            ):
                tool_calls = None
            elif tool_calls:
                finish_reason = FinishReason.TOOL_CALLS

            if (
                finish_reason == FinishReason.TOOL_CALLS and not tool_calls
            ) or finish_reason in (
                FinishReason.LENGTH,
                FinishReason.CONTENT_FILTER,
                FinishReason.ERROR,
            ):
                tool_calls = None
                provider_parts = None
                if finish_reason == FinishReason.TOOL_CALLS:
                    finish_reason = FinishReason.ERROR
                    stop_details = StopDetails(
                        reason=StopReason.OTHER, raw="incomplete_tool_call"
                    )

            usage = self._usage_from_anthropic(_field(response, "usage"))

            return self.create_response(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                provider_parts=provider_parts,
                finish_reason=finish_reason,
                stop_details=stop_details,
                usage=usage,
                response_id=_field(response, "id"),
            )
        finally:
            await client.close()

    async def chat_stream(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamChunk]:
        """流式调用"""
        client = self._client(await get_llm_client_headers())

        try:
            request_params = self._request_params(messages, tools, kwargs)
            response_id = str(uuid.uuid4())

            provider_parts: list[dict[str, Any]] = []
            current_block: dict[str, Any] | None = None
            current_input = ""
            tool_calls: list[ToolCall] = []
            invalid_tool_input = False
            incomplete_stream = False
            stop_reason: Any = None
            stop_details_raw: Any = None
            terminal_sent = False
            stream_usage_values: dict[str, int] = {}
            stream_usage_seen = False

            def merge_stream_usage(usage_data: Any) -> None:
                nonlocal stream_usage_seen
                if not usage_data:
                    return
                stream_usage_seen = True
                for name in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_input_tokens",
                    "cache_creation_input_tokens",
                ):
                    value = _field(usage_data, name)
                    if value is not None:
                        stream_usage_values[name] = max(
                            stream_usage_values.get(name, 0), int(value or 0)
                        )

            def stream_usage() -> Usage | None:
                if not stream_usage_seen:
                    return None
                return self._usage_from_anthropic(stream_usage_values)

            def finalize(
                reason: Any, details_raw: Any, *, incomplete: bool = False
            ) -> tuple[
                FinishReason,
                StopDetails | None,
                list[ToolCall] | None,
                list[dict[str, Any]] | None,
            ]:
                if (
                    incomplete
                    or reason is None
                    or current_block is not None
                    or incomplete_stream
                ):
                    return (
                        FinishReason.ERROR,
                        StopDetails(reason=StopReason.OTHER, raw="incomplete_stream"),
                        None,
                        None,
                    )
                if invalid_tool_input:
                    return (
                        FinishReason.ERROR,
                        StopDetails(reason=StopReason.OTHER, raw="invalid_tool_input"),
                        None,
                        None,
                    )

                finish_reason, stop_details = self._stop_outcome(reason, details_raw)
                if (
                    stop_details is not None
                    and stop_details.reason is StopReason.PAUSE_TURN
                ):
                    return (
                        finish_reason,
                        stop_details,
                        None,
                        list(provider_parts) or None,
                    )
                if finish_reason in (
                    FinishReason.LENGTH,
                    FinishReason.CONTENT_FILTER,
                    FinishReason.ERROR,
                ):
                    return finish_reason, stop_details, None, None
                if tool_calls:
                    finish_reason = FinishReason.TOOL_CALLS
                if finish_reason == FinishReason.TOOL_CALLS and not tool_calls:
                    return (
                        FinishReason.ERROR,
                        StopDetails(
                            reason=StopReason.OTHER, raw="incomplete_tool_call"
                        ),
                        None,
                        None,
                    )
                return (
                    finish_reason,
                    stop_details,
                    tool_calls or None,
                    list(provider_parts) or None,
                )

            async with client.messages.stream(**request_params) as stream:
                async for event in stream:
                    event_type = _field(event, "type")

                    if event_type == "message_start":
                        message = _field(event, "message")
                        merge_stream_usage(_field(message, "usage"))
                        continue

                    if event_type == "content_block_start":
                        if current_block is not None:
                            incomplete_stream = True
                        block = _block_dict(_field(event, "content_block"))
                        if block is None:
                            incomplete_stream = True
                            continue
                        current_block = block
                        current_input = ""
                        if block.get("type") == "tool_use":
                            tool_call_id = _field(block, "id") or str(uuid.uuid4())
                            tool_call_name = _field(block, "name") or ""
                            block["id"] = tool_call_id
                            tool_call_starts = None
                            if tool_call_name:
                                tool_call_starts = [
                                    ToolCall(
                                        id=tool_call_id,
                                        type="function",
                                        function=FunctionCall(
                                            name=tool_call_name,
                                            arguments="{}",
                                        ),
                                    )
                                ]
                            yield self.create_stream_chunk(
                                response_id=response_id,
                                tool_call_starts=tool_call_starts,
                                tool_call_delta=True,
                                stream_activity=True,
                            )
                        continue

                    if event_type == "content_block_delta":
                        delta = _field(event, "delta")
                        if not delta:
                            continue
                        if current_block is None:
                            incomplete_stream = True
                            continue

                        delta_type = _field(delta, "type")
                        if delta_type == "text_delta":
                            text = _field(delta, "text")
                            if text:
                                current_block["text"] = (
                                    str(current_block.get("text") or "") + text
                                )
                                yield self.create_stream_chunk(
                                    content=text,
                                    response_id=response_id,
                                )
                        elif delta_type == "thinking_delta":
                            thinking = _field(delta, "thinking")
                            if thinking:
                                current_block["thinking"] = (
                                    str(current_block.get("thinking") or "") + thinking
                                )
                                yield self.create_stream_chunk(
                                    reasoning_content=thinking,
                                    response_id=response_id,
                                )
                        elif delta_type == "signature_delta":
                            signature = _field(delta, "signature")
                            if signature:
                                current_block["signature"] = signature
                        elif delta_type == "input_json_delta":
                            current_input += str(_field(delta, "partial_json") or "")
                            yield self.create_stream_chunk(
                                response_id=response_id,
                                tool_call_delta=True,
                                stream_activity=True,
                            )
                        continue

                    if event_type == "content_block_stop":
                        if current_block is None:
                            incomplete_stream = True
                            continue

                        block_type = current_block.get("type")
                        if block_type in {"tool_use", "server_tool_use"}:
                            arguments, parsed_input = self._parse_tool_input(
                                current_input
                            )
                            if parsed_input is None:
                                invalid_tool_input = True
                            else:
                                current_block["input"] = parsed_input
                                if block_type == "tool_use":
                                    name = _field(current_block, "name") or ""
                                    tool_id = _field(current_block, "id")
                                    if not name or not tool_id:
                                        invalid_tool_input = True
                                    else:
                                        tool_calls.append(
                                            ToolCall(
                                                id=str(tool_id),
                                                type="function",
                                                function=FunctionCall(
                                                    name=name,
                                                    arguments=arguments or "{}",
                                                ),
                                            )
                                        )
                        elif block_type == "thinking":
                            if not current_block.get("signature"):
                                incomplete_stream = True
                        elif block_type == "redacted_thinking":
                            if not current_block.get("data"):
                                incomplete_stream = True

                        provider_parts.append(current_block)
                        current_block = None
                        current_input = ""
                        continue

                    if event_type == "message_delta":
                        delta = _field(event, "delta")
                        merge_stream_usage(_field(event, "usage"))
                        if delta:
                            raw_stop_reason = _field(delta, "stop_reason")
                            if raw_stop_reason is not None:
                                stop_reason = raw_stop_reason
                                stop_details_raw = _field(delta, "stop_details")
                        continue

                    if event_type == "message_stop":
                        if not terminal_sent:
                            (
                                finish_reason,
                                stop_details,
                                final_tool_calls,
                                final_provider_parts,
                            ) = finalize(stop_reason, stop_details_raw)
                            terminal_sent = True
                            yield self.create_stream_chunk(
                                tool_calls=final_tool_calls,
                                provider_parts=final_provider_parts,
                                finish_reason=finish_reason,
                                stop_details=stop_details,
                                usage=stream_usage(),
                                response_id=response_id,
                            )
                        continue

            # A stream that ends without ``message_stop`` never delivered a
            # complete response: keep it an error even if a stop reason was
            # already seen, so callers cannot dispatch a truncated tool call.
            if not terminal_sent:
                (
                    finish_reason,
                    stop_details,
                    final_tool_calls,
                    final_provider_parts,
                ) = finalize(None, None, incomplete=True)
                yield self.create_stream_chunk(
                    tool_calls=final_tool_calls,
                    provider_parts=final_provider_parts,
                    finish_reason=finish_reason,
                    stop_details=stop_details,
                    usage=stream_usage(),
                    response_id=response_id,
                )
        finally:
            await client.close()

    @staticmethod
    def _parse_tool_input(raw: str) -> tuple[str | None, dict[str, Any] | None]:
        text = raw.strip() if raw else ""
        if not text:
            text = "{}"
        try:
            parsed = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return None, None
        if not isinstance(parsed, dict):
            return None, None
        return text, parsed
