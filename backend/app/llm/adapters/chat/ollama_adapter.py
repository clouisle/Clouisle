"""
Ollama Chat Completions 适配器。
"""

import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

from app.llm.client_headers import get_llm_client_headers
from app.llm.types import (
    Message,
    MessageRole,
    ChatResponse,
    ChatStreamChunk,
    ToolDefinition,
    FinishReason,
    Usage,
)

from .base import BaseChatAdapter, extract_cached_tokens, usage_from_openai_usage
from .thinking import ThinkingExtractor
from .tool_call_accumulator import ToolCallAccumulator

logger = logging.getLogger(__name__)


class OllamaAdapter(BaseChatAdapter):
    """
    Ollama Chat 适配器

    特点：
    - OpenAI 兼容接口
    - 支持 reasoning_effort 和思考内容回传
    - 本地部署，支持各种开源模型
    """

    DEFAULT_BASE_URL = "http://localhost:11434/v1"

    @property
    def thinking_enabled(self) -> bool:
        """Respect both ``enabled: false`` and ``type: 'disabled'``."""
        thinking = self.get_effective_thinking()
        if isinstance(thinking, dict):
            return thinking.get("type") != "disabled" and bool(
                thinking.get("enabled", True)
            )
        return super().thinking_enabled

    def get_passthrough_body(self) -> dict[str, Any]:
        """Translate the product thinking control to the OpenAI-compatible API."""
        body = super().get_passthrough_body()
        thinking = self.get_effective_thinking()
        if thinking is not None and not self.thinking_enabled:
            body.pop("reasoning", None)
            body["reasoning_effort"] = "none"
        elif self.reasoning_effort is not None:
            body.pop("reasoning", None)
            body["reasoning_effort"] = self.reasoning_effort
        elif thinking is not None and "reasoning" not in body:
            body.setdefault("reasoning_effort", "medium")
        return body

    def _get_base_url(self) -> str:
        """Return an Ollama OpenAI-compatible endpoint ending in ``/v1``."""
        base_url = (self.base_url or self.DEFAULT_BASE_URL).rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"
        return base_url

    def _convert_messages(self, messages: list[Message]) -> list[dict[str, Any]]:
        """转换消息格式为 Ollama 格式"""
        ollama_messages: list[dict[str, Any]] = []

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

            # Chat Completions calls the native thinking field `reasoning`.
            if role_value == MessageRole.ASSISTANT.value:
                if msg.reasoning_content is not None:
                    msg_dict["reasoning"] = msg.reasoning_content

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

            ollama_messages.append(msg_dict)

        return ollama_messages

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """非流式调用"""
        from openai import AsyncOpenAI

        client = AsyncOpenAI(
            api_key=self.api_key or "ollama",
            base_url=self._get_base_url(),
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            ollama_messages = self._convert_messages(messages)
            openai_tools = self.convert_tools(tools)

            request_params: dict[str, Any] = {
                "model": self.model_id,
                "messages": ollama_messages,
            }

            if self.temperature is not None:
                request_params["temperature"] = self.temperature
            if self.top_p is not None:
                request_params["top_p"] = self.top_p
            if self.max_tokens is not None:
                request_params["max_tokens"] = self.max_tokens
            if openai_tools:
                request_params["tools"] = openai_tools
            response = await client.chat.completions.create(
                **request_params,
                extra_body=self.get_passthrough_body() or None,
            )

            choice = response.choices[0]
            message = choice.message

            # 提取内容
            content = message.content

            # 提取 thinking 字段
            reasoning_content = ThinkingExtractor.extract(
                message,
                getattr(message, "model_extra", None),
            )

            # 提取工具调用
            tool_calls = None
            if message.tool_calls:
                tool_calls = [
                    self.create_tool_call(
                        tc.id,
                        tc.function.name,
                        tc.function.arguments,
                    )
                    for tc in message.tool_calls
                ]

            # 解析 finish_reason
            finish_reason = FinishReason.STOP
            if choice.finish_reason == "tool_calls":
                finish_reason = FinishReason.TOOL_CALLS
            elif choice.finish_reason == "length":
                finish_reason = FinishReason.LENGTH
            elif choice.finish_reason == "content_filter":
                finish_reason = FinishReason.CONTENT_FILTER

            # 解析 usage
            usage = Usage()
            if response.usage:
                usage = Usage(
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                    cache_read_tokens=extract_cached_tokens(response.usage),
                    total_input_tokens=response.usage.prompt_tokens,
                )

            return self.create_response(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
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
            api_key=self.api_key or "ollama",
            base_url=self._get_base_url(),
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            ollama_messages = self._convert_messages(messages)
            openai_tools = self.convert_tools(tools)

            request_params: dict[str, Any] = {
                "model": self.model_id,
                "messages": ollama_messages,
                "stream": True,
                "stream_options": {"include_usage": True},
            }

            if self.temperature is not None:
                request_params["temperature"] = self.temperature
            if self.top_p is not None:
                request_params["top_p"] = self.top_p
            if self.max_tokens is not None:
                request_params["max_tokens"] = self.max_tokens
            if openai_tools:
                request_params["tools"] = openai_tools
            stream = await client.chat.completions.create(
                **request_params,
                extra_body=self.get_passthrough_body() or None,
            )

            response_id = str(uuid.uuid4())
            tool_accumulator = ToolCallAccumulator()

            async for chunk in stream:
                if not chunk.choices:
                    # 兼容端点在流式最后 chunk 返回 usage（choices 为空）
                    if getattr(chunk, "usage", None):
                        yield self.create_stream_chunk(
                            response_id=response_id,
                            usage=Usage(
                                prompt_tokens=chunk.usage.prompt_tokens,
                                completion_tokens=chunk.usage.completion_tokens,
                                total_tokens=chunk.usage.total_tokens,
                                cache_read_tokens=extract_cached_tokens(chunk.usage),
                                total_input_tokens=chunk.usage.prompt_tokens,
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

                # 提取 thinking 字段
                reasoning_content = ThinkingExtractor.extract(
                    delta,
                    getattr(delta, "model_extra", None),
                )

                raw_tool_calls = getattr(delta, "tool_calls", None)

                # 累加工具调用
                tool_call_starts = tool_accumulator.accumulate(delta)

                # 处理完成
                tool_calls_delta = None
                finish_reason = None

                if finish_reason_str:
                    if (
                        finish_reason_str == "tool_calls"
                        and tool_accumulator.has_tool_calls()
                    ):
                        tool_calls_delta = tool_accumulator.finalize()
                        finish_reason = FinishReason.TOOL_CALLS
                    elif finish_reason_str == "stop":
                        finish_reason = FinishReason.STOP
                    elif finish_reason_str == "length":
                        finish_reason = FinishReason.LENGTH
                    elif finish_reason_str == "content_filter":
                        finish_reason = FinishReason.CONTENT_FILTER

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
