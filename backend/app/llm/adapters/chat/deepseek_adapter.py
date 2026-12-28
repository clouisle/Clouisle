"""
DeepSeek Chat 适配器

支持 DeepSeek Chat Completions 的思考模式、工具调用和视觉输入。
"""

import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

from app.llm.client_headers import get_llm_client_headers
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
)

from .base import (
    BaseChatAdapter,
    extract_cached_tokens,
    extract_total_input_tokens,
    usage_from_openai_usage,
)
from .tool_call_accumulator import ToolCallAccumulator


class DeepSeekAdapter(BaseChatAdapter):
    """Adapt DeepSeek Chat Completions to the product chat types."""

    DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
    _LEGACY_THINKING = {"deepseek-chat": "disabled", "deepseek-reasoner": "enabled"}
    _EFFORT_ALIASES = {
        "minimal": "low",
        "medium": "high",
        "xhigh": "high",
        "ultra": "max",
    }
    _FINISH_REASONS = {
        "stop": FinishReason.STOP,
        "tool_calls": FinishReason.TOOL_CALLS,
        "length": FinishReason.LENGTH,
        "content_filter": FinishReason.CONTENT_FILTER,
        "insufficient_system_resource": FinishReason.ERROR,
        "aborted": FinishReason.ERROR,
    }

    @property
    def _uses_official_api(self) -> bool:
        return urlsplit(self.base_url or self.DEFAULT_BASE_URL).hostname == (
            "api.deepseek.com"
        )

    def _thinking_options(self, **kwargs: Any) -> tuple[str | None, str | None]:
        thinking = self.get_effective_thinking(**kwargs)
        if thinking is None:
            thinking = self.extra_body.get("thinking")

        mode = None
        if isinstance(thinking, dict):
            if thinking.get("type") in ("enabled", "disabled"):
                mode = thinking["type"]
            elif "enabled" in thinking:
                mode = "enabled" if thinking["enabled"] else "disabled"
        elif isinstance(thinking, bool):
            mode = "enabled" if thinking else "disabled"

        effort = kwargs.get("reasoning_effort")
        if effort is None and isinstance(thinking, dict):
            effort = thinking.get("effort") or thinking.get("reasoning_effort")
        if effort is None:
            effort = self.get_effective_param("reasoning_effort")
        if effort is None:
            effort = self.extra_body.get("reasoning_effort")
        if isinstance(effort, str):
            effort = effort.lower().strip()
            effort = self._EFFORT_ALIASES.get(effort, effort)

        if mode is None and effort is None:
            mode = (
                self._LEGACY_THINKING.get(self.model_id)
                if self._uses_official_api
                else "disabled"
            )
        if mode == "disabled" or (mode == "enabled" and effort == "none"):
            effort = None
        return mode, effort

    @property
    def thinking_enabled(self) -> bool:
        mode, effort = self._thinking_options()
        return mode != "disabled" and effort != "none"

    @property
    def model_uses_reasoning_timeout(self) -> bool:
        return self.thinking_enabled

    def get_passthrough_body(self, **kwargs: Any) -> dict[str, Any]:
        body = super().get_passthrough_body()
        body.pop("thinking", None)
        body.pop("reasoning_effort", None)

        mode, _ = self._thinking_options(**kwargs)
        if mode is not None:
            body["thinking"] = {"type": mode}
        return body

    def _convert_messages(
        self, messages: list[Message], *, include_empty_reasoning: bool = False
    ) -> list[dict[str, Any]]:
        """
        转换消息格式为 DeepSeek 格式

        启用思考和工具时，需传回所有历史 assistant 消息的 reasoning_content。
        """
        deepseek_messages: list[dict[str, Any]] = []

        for msg in messages:
            content: Any = msg.content

            # 处理多模态内容
            if isinstance(content, list):
                processed_content: list[dict[str, Any]] = []
                for part in content:
                    if hasattr(part, "type"):
                        part_type = (
                            part.type.value
                            if hasattr(part.type, "value")
                            else part.type
                        )
                        if part_type == "text" and hasattr(part, "text"):
                            processed_content.append(
                                {"type": "text", "text": part.text}
                            )
                        elif part_type == "image" and hasattr(part, "image"):
                            img = part.image
                            if img is not None and img.base64:
                                img_format = (
                                    img.format
                                    if hasattr(img, "format") and img.format
                                    else "png"
                                )
                                data_url = (
                                    f"data:image/{img_format};base64,{img.base64}"
                                )
                                processed_content.append(
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": data_url},
                                    }
                                )
                            elif img is not None and img.url:
                                processed_content.append(
                                    {"type": "image_url", "image_url": {"url": img.url}}
                                )
                    elif isinstance(part, dict):
                        processed_content.append(part)
                content = processed_content if processed_content else ""

            role_value = msg.role.value if hasattr(msg.role, "value") else msg.role
            msg_dict: dict[str, Any] = {
                "role": role_value,
                "content": content if content else "",
            }

            if role_value == MessageRole.ASSISTANT.value:
                if (
                    include_empty_reasoning
                    or msg.tool_calls
                    or msg.reasoning_content is not None
                ):
                    msg_dict["reasoning_content"] = msg.reasoning_content or ""

            # 处理工具调用
            if msg.tool_calls:
                msg_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": tc.type,
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ]

            # 处理 tool_call_id
            if msg.tool_call_id:
                msg_dict["tool_call_id"] = msg.tool_call_id

            deepseek_messages.append(msg_dict)

        return deepseek_messages

    def _request_params(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        mode, effort = self._thinking_options(**kwargs)
        model_id = self.model_id
        if self._uses_official_api and model_id in self._LEGACY_THINKING:
            # The retired API IDs map to Flash's respective thinking modes.
            model_id = "deepseek-flash"

        openai_tools = self.convert_tools(tools)
        params: dict[str, Any] = {
            "model": model_id,
            "messages": self._convert_messages(
                messages,
                include_empty_reasoning=bool(openai_tools)
                and mode != "disabled"
                and effort != "none",
            ),
            "extra_body": self.get_passthrough_body(**kwargs) or None,
        }
        for key in ("temperature", "top_p"):
            value = self.get_effective_param(key, **kwargs)
            if value is not None:
                params[key] = float(value)
        max_tokens = kwargs.get("max_tokens", self.max_tokens)
        if max_tokens is not None:
            params["max_tokens"] = max_tokens
        if openai_tools:
            params["tools"] = openai_tools
        if effort:
            params["reasoning_effort"] = effort
        if kwargs.get("response_format") is not None:
            params["response_format"] = kwargs["response_format"]
        return params

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """非流式调用"""
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url or self.DEFAULT_BASE_URL,
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            response = await client.chat.completions.create(
                **self._request_params(messages, tools, **kwargs)
            )

            choice = response.choices[0]
            message = choice.message
            finish_reason = self._FINISH_REASONS.get(
                choice.finish_reason, FinishReason.STOP
            )

            # 提取内容
            content = message.content

            # 提取 reasoning_content (DeepSeek v4/R1)
            reasoning_content = getattr(message, "reasoning_content", None)

            # 提取工具调用
            tool_calls = None
            if message.tool_calls and finish_reason != FinishReason.ERROR:
                tool_calls = [
                    self.create_tool_call(
                        tc.id,
                        tc.function.name,
                        tc.function.arguments,
                    )
                    for tc in message.tool_calls
                ]

            # 解析 usage
            usage = Usage()
            if response.usage:
                usage = Usage(
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                    cache_read_tokens=extract_cached_tokens(response.usage),
                    total_input_tokens=extract_total_input_tokens(response.usage),
                )

            return self.create_response(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
                stop_details=StopDetails(
                    reason=StopReason.OTHER, raw=choice.finish_reason
                )
                if finish_reason == FinishReason.ERROR
                else None,
                usage=usage,
                response_id=response.id,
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
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url or self.DEFAULT_BASE_URL,
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            stream = await client.chat.completions.create(
                **self._request_params(messages, tools, **kwargs),
                stream=True,
                stream_options={"include_usage": True},
            )

            response_id = str(uuid.uuid4())
            tool_accumulator = ToolCallAccumulator()

            async for chunk in stream:
                if not chunk.choices:
                    # Some compatible endpoints emit a separate usage-only chunk.
                    if getattr(chunk, "usage", None):
                        yield self.create_stream_chunk(
                            response_id=response_id,
                            usage=Usage(
                                prompt_tokens=chunk.usage.prompt_tokens,
                                completion_tokens=chunk.usage.completion_tokens,
                                total_tokens=chunk.usage.total_tokens,
                                cache_read_tokens=extract_cached_tokens(chunk.usage),
                                total_input_tokens=extract_total_input_tokens(
                                    chunk.usage
                                ),
                            ),
                        )
                    else:
                        yield self.create_stream_chunk(
                            response_id=response_id,
                            stream_activity=True,
                        )
                    continue

                delta = chunk.choices[0].delta
                finish_reason_str = chunk.choices[0].finish_reason

                # 提取内容
                content = delta.content if delta.content else None

                # 提取 reasoning_content (DeepSeek v4/R1)
                # DeepSeek 在流式响应中通过 delta.reasoning_content 返回
                reasoning_content = getattr(delta, "reasoning_content", None)

                raw_tool_calls = getattr(delta, "tool_calls", None)

                # 累加工具调用
                tool_call_starts = tool_accumulator.accumulate(delta)

                # 处理完成
                finish_reason = self._FINISH_REASONS.get(finish_reason_str or "")
                tool_calls_delta = (
                    tool_accumulator.finalize()
                    if finish_reason == FinishReason.TOOL_CALLS
                    and tool_accumulator.has_tool_calls()
                    else None
                )

                raw_usage = getattr(chunk, "usage", None)
                chunk_usage = usage_from_openai_usage(raw_usage) if raw_usage else None

                # 只有有内容时才 yield
                if (
                    content
                    or reasoning_content
                    or tool_calls_delta
                    or tool_call_starts
                    or finish_reason
                    or chunk_usage
                ):
                    yield self.create_stream_chunk(
                        content=content,
                        reasoning_content=reasoning_content,
                        tool_calls=tool_calls_delta,
                        tool_call_starts=tool_call_starts,
                        finish_reason=finish_reason,
                        stop_details=StopDetails(
                            reason=StopReason.OTHER, raw=finish_reason_str
                        )
                        if finish_reason == FinishReason.ERROR
                        else None,
                        usage=chunk_usage,
                        response_id=response_id,
                        tool_call_delta=bool(raw_tool_calls),
                        stream_activity=bool(
                            raw_tool_calls
                            and not (
                                content
                                or reasoning_content
                                or tool_calls_delta
                                or finish_reason
                            )
                        ),
                    )
                elif raw_tool_calls:
                    yield self.create_stream_chunk(
                        response_id=response_id,
                        tool_call_delta=True,
                        stream_activity=True,
                    )
        finally:
            await client.close()
