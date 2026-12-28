"""
OpenAI Chat 适配器

支持 OpenAI 官方 API，包括 o1/o3 系列的 reasoning 功能。
"""

import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

from app.llm.client_headers import get_llm_client_headers
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    Message,
    ChatResponse,
    ChatStreamChunk,
    ToolDefinition,
    FinishReason,
    Usage,
)

from .base import BaseChatAdapter, extract_cached_tokens, usage_from_openai_usage
from .thinking import ThinkingExtractor
from .tool_call_accumulator import ToolCallAccumulator


def openai_sampling_supported(model_id: str, effort: str | None) -> bool:
    model = model_id.lower()
    if re.match(r"^(?:o[134](?:-|$)|gpt-5(?:$|-)|gpt-6(?:[.-]|$))", model):
        return False
    if model.startswith("gpt-5."):
        return effort == "none" or (
            effort is None and model.startswith(("gpt-5.1", "gpt-5.2", "gpt-5.4"))
        )
    return True


class OpenAIAdapter(BaseChatAdapter):
    """
    OpenAI Chat 适配器

    特点：
    - 使用 OpenAI SDK 直接调用
    - 支持 o1/o3 模型的 reasoning_content
    - 标准工具调用格式
    """

    def _reasoning_effort(self, kwargs: dict[str, Any]) -> str | None:
        thinking = self.get_effective_thinking(**kwargs)
        model = self.model_id.lower()
        can_disable = model.startswith(
            ("gpt-5.1", "gpt-5.2", "gpt-5.4", "gpt-5.5", "gpt-6-luna", "gpt-6.1-terra")
        ) and not any(word in model for word in ("-codex", "-pro"))
        disabled = thinking is False or (
            isinstance(thinking, dict)
            and (thinking.get("enabled") is False or thinking.get("type") == "disabled")
        )
        if disabled:
            return "none" if can_disable else None
        nested_effort = (
            thinking.get("effort") or thinking.get("reasoning_effort")
            if isinstance(thinking, dict)
            else None
        )
        effort = (
            kwargs.get("reasoning_effort")
            or nested_effort
            or self.get_effective_param("reasoning_effort")
            or self.extra_body.get("reasoning_effort")
        )
        if effort is None and can_disable and thinking:
            return "medium"
        return str(effort).strip().lower() if effort is not None else None

    def _sampling_params(self, effort: str | None) -> dict[str, Any]:
        if not openai_sampling_supported(self.model_id, effort):
            return {}
        return {
            name: value
            for name, value in (
                ("temperature", self.temperature),
                ("top_p", self.top_p),
            )
            if value is not None
        }

    def _chat_request_params(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        effort = self._reasoning_effort(kwargs)
        params = {
            "model": self.model_id,
            "messages": self._convert_messages(messages),
            **self._sampling_params(effort),
        }
        if self.max_tokens is not None:
            params["max_completion_tokens"] = self.max_tokens
        converted_tools = self.convert_tools(tools)
        if converted_tools:
            params["tools"] = converted_tools
            if kwargs.get("tool_choice") is not None:
                params["tool_choice"] = kwargs["tool_choice"]
        if effort is not None:
            params["reasoning_effort"] = effort
        if kwargs.get("response_format") is not None:
            params["response_format"] = kwargs["response_format"]
        return params

    def _chat_extra_body(self) -> dict[str, Any] | None:
        extra = self.get_passthrough_body()
        extra.pop("reasoning_effort", None)
        return extra or None

    async def _client(self) -> Any:
        from openai import AsyncOpenAI

        return AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

    def _convert_messages(self, messages: list[Message]) -> list[dict[str, Any]]:
        """转换消息格式为 OpenAI 格式"""
        openai_messages: list[dict[str, Any]] = []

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
                            if (
                                img is None
                                or getattr(img, "asset_ref", None)
                                or not (
                                    getattr(img, "base64", None)
                                    or getattr(img, "url", None)
                                )
                            ):
                                raise InvalidRequestError(
                                    message="Image payload is missing or unresolved"
                                )
                            mime = (
                                getattr(img, "mime_type", None)
                                or f"image/{getattr(img, 'format', 'png')}"
                            )
                            if mime not in {
                                "image/png",
                                "image/jpeg",
                                "image/gif",
                                "image/webp",
                            }:
                                raise InvalidRequestError(
                                    message=f"Unsupported image MIME type: {mime}"
                                )
                            image_url = getattr(img, "url", None)
                            image_base64 = getattr(img, "base64", None)
                            if image_base64:
                                url = f"data:{mime};base64,{image_base64}"
                            elif image_url:
                                from urllib.parse import urlsplit

                                if image_url.startswith("data:"):
                                    header, separator, _encoded = image_url.partition(
                                        ","
                                    )
                                    if not separator or ";base64" not in header.lower():
                                        raise InvalidRequestError(
                                            message="Image data URL must use base64 encoding"
                                        )
                                    data_mime = header[5:].split(";", 1)[0].lower()
                                    if data_mime != mime:
                                        raise InvalidRequestError(
                                            message="Image data URL MIME does not match declared image MIME"
                                        )
                                    url = image_url
                                else:
                                    parsed_url = urlsplit(image_url)
                                    if (
                                        parsed_url.scheme not in {"http", "https"}
                                        or not parsed_url.hostname
                                    ):
                                        raise InvalidRequestError(
                                            message="Image URL must be absolute HTTP(S) or a base64 data URL"
                                        )
                                    url = image_url
                            else:
                                raise InvalidRequestError(
                                    message="Image payload is missing or unresolved"
                                )
                            processed_content.append(
                                {"type": "image_url", "image_url": {"url": url}}
                            )
                        elif part_type == "image_url" and hasattr(part, "image_url"):
                            processed_content.append(
                                {"type": "image_url", "image_url": part.image_url}
                            )
                        elif part_type == "file" and hasattr(part, "file"):
                            raise InvalidRequestError(
                                message="File input is unsupported by OpenAI chat adapter"
                            )
                        elif part_type in {"audio", "video"}:
                            raise InvalidRequestError(
                                message=f"{part_type.title()} input is unsupported by OpenAI chat adapter"
                            )
                        else:
                            raise InvalidRequestError(
                                message=f"Unsupported content part: {part_type}"
                            )
                    elif isinstance(part, dict):
                        processed_content.append(part)
                    else:
                        raise InvalidRequestError(
                            message="Invalid multimodal content part"
                        )
                content = processed_content if processed_content else ""

            role_value = msg.role.value if hasattr(msg.role, "value") else msg.role
            msg_dict: dict[str, Any] = {
                "role": role_value,
                "content": content if content else "",
            }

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

            openai_messages.append(msg_dict)

        return openai_messages

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """非流式调用"""
        client = await self._client()
        try:
            response = await client.chat.completions.create(
                **self._chat_request_params(messages, tools, kwargs),
                extra_body=self._chat_extra_body(),
            )

            choice = response.choices[0]
            message = choice.message

            # 提取内容
            content = message.content

            # 提取 reasoning (o1/o3 模型)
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
        client = await self._client()
        try:
            stream = await client.chat.completions.create(
                **self._chat_request_params(messages, tools, kwargs),
                stream=True,
                stream_options={"include_usage": True},
                extra_body=self._chat_extra_body(),
            )

            response_id = str(uuid.uuid4())
            tool_accumulator = ToolCallAccumulator()

            async for chunk in stream:
                if not chunk.choices:
                    # OpenAI 流式的 usage 在最后一个 chunk 返回（choices 为空）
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

                # 提取 reasoning (o1/o3 模型)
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
