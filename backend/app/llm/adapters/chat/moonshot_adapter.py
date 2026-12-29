"""
Moonshot Chat 适配器

支持 Moonshot (Kimi) API，包括 thinking 功能和 preserved thinking。
"""

import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

from app.llm.client_headers import get_llm_client_headers
from app.llm.errors import InvalidRequestError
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


class MoonshotAdapter(BaseChatAdapter):
    """Adapt current Kimi K3 and legacy K2 Chat Completions requests."""

    DEFAULT_BASE_URL = "https://api.moonshot.cn/v1"
    _K3_EFFORTS = {
        "kimi-k3": {"low", "high", "max"},
        "kimi-k3.1-pro": {"low", "high", "max"},
        "kimi-k3.1-pro-highspeed": {"low", "high", "max"},
        "kimi-k3.2-flash": {"low", "medium", "high", "xhigh", "max"},
    }
    _K2_ALWAYS_THINKING = {"kimi-k2.7-code", "kimi-k2.7-code-highspeed"}
    _FIXED_EXTRA_PARAMS = {"n", "presence_penalty", "frequency_penalty"}

    @property
    def _uses_official_api(self) -> bool:
        return urlsplit(self.base_url or self.DEFAULT_BASE_URL).hostname in {
            "api.moonshot.cn",
            "api.moonshot.ai",
        }

    @property
    def thinking_enabled(self) -> bool:
        if (
            self.model_id in self._K3_EFFORTS
            or self.model_id in self._K2_ALWAYS_THINKING
        ):
            return True
        thinking = self._legacy_thinking()
        if thinking is not None:
            return thinking["type"] == "enabled"
        return self.model_id == "kimi-k2.6" and self._uses_official_api

    def _legacy_thinking(self, **kwargs: Any) -> dict[str, Any] | None:
        thinking = self.get_effective_thinking(**kwargs)
        if thinking is None:
            thinking = self.extra_body.get("thinking")
        if isinstance(thinking, dict):
            mode = thinking.get("type")
            if mode not in ("enabled", "disabled"):
                mode = "enabled" if thinking.get("enabled", True) else "disabled"
            result = {"type": mode}
            if mode == "enabled" and thinking.get("keep") == "all":
                result["keep"] = "all"
            return result
        if isinstance(thinking, bool):
            return {"type": "enabled" if thinking else "disabled"}
        if self._uses_official_api:
            return None
        return {"type": "disabled"}

    def _k2_6_fixed_params_locked(self, **kwargs: Any) -> bool:
        if self.model_id != "kimi-k2.6" or not self._uses_official_api:
            return False
        thinking = self._legacy_thinking(**kwargs)
        return thinking is None or thinking["type"] == "enabled"

    def _request_params(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model_id,
            "messages": self._convert_messages(messages),
        }
        body = self.get_passthrough_body()
        body.pop("thinking", None)
        body.pop("reasoning_effort", None)

        k3_efforts = self._K3_EFFORTS.get(self.model_id)
        k2_always_thinking = self.model_id in self._K2_ALWAYS_THINKING
        if k3_efforts or (
            self._uses_official_api
            and (k2_always_thinking or self._k2_6_fixed_params_locked(**kwargs))
        ):
            for key in self._FIXED_EXTRA_PARAMS:
                body.pop(key, None)
        else:
            for key in ("temperature", "top_p"):
                value = self.get_effective_param(key, **kwargs)
                if value is not None:
                    params[key] = float(value)

        if k3_efforts:
            effort = kwargs.get("reasoning_effort")
            thinking = kwargs.get("thinking")
            if effort is None and isinstance(thinking, dict):
                effort = thinking.get("effort") or thinking.get("reasoning_effort")
            if effort is None:
                effort = self.reasoning_effort or self.extra_body.get(
                    "reasoning_effort"
                )
            if isinstance(effort, str):
                effort = effort.lower().strip()
                if effort not in k3_efforts:
                    effort = {
                        "minimal": "low",
                        "medium": "high",
                        "xhigh": "max",
                        "ultra": "max",
                    }.get(effort)
                if effort is not None:
                    params["reasoning_effort"] = effort
        elif not k2_always_thinking:
            thinking = self._legacy_thinking(**kwargs)
            if thinking is not None:
                body["thinking"] = thinking

        max_tokens = kwargs.get("max_tokens", self.max_tokens)
        if max_tokens is not None:
            params["max_completion_tokens" if k3_efforts else "max_tokens"] = max_tokens
        if openai_tools := self.convert_tools(tools):
            params["tools"] = openai_tools
        if kwargs.get("response_format") is not None:
            params["response_format"] = kwargs["response_format"]
        return {**params, "extra_body": body or None}

    def _convert_messages(self, messages: list[Message]) -> list[dict[str, Any]]:
        """转换消息格式为 Moonshot 格式"""
        moonshot_messages: list[dict[str, Any]] = []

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
                                mime_type = getattr(img, "mime_type", None) or (
                                    f"image/{getattr(img, 'format', None) or 'png'}"
                                )
                                data_url = f"data:{mime_type};base64,{img.base64}"
                                processed_content.append(
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": data_url},
                                    }
                                )
                            elif img is not None and img.url:
                                if (
                                    self.model_id in self._K3_EFFORTS
                                    and self._uses_official_api
                                    and not img.url.startswith("ms://")
                                ):
                                    raise InvalidRequestError(
                                        message="Kimi K3 images require base64 content or a Moonshot file ID"
                                    )
                                processed_content.append(
                                    {"type": "image_url", "image_url": {"url": img.url}}
                                )
                        elif part_type == "video" and self.model_id in self._K3_EFFORTS:
                            video = part.video
                            if (
                                video is None
                                or video.asset_ref
                                or not (video.url or "").startswith("ms://")
                            ):
                                raise InvalidRequestError(
                                    message="Kimi K3 video input requires a Moonshot file ID"
                                )
                            processed_content.append(
                                {"type": "video_url", "video_url": {"url": video.url}}
                            )
                    elif isinstance(part, dict):
                        processed_content.append(part)
                content = processed_content if processed_content else ""

            role_value = msg.role.value if hasattr(msg.role, "value") else msg.role
            msg_dict: dict[str, Any] = {
                "role": role_value,
                "content": content if content else "",
            }

            # Moonshot 支持 reasoning_content
            if role_value == MessageRole.ASSISTANT.value:
                if msg.reasoning_content is not None:
                    msg_dict["reasoning_content"] = msg.reasoning_content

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

            moonshot_messages.append(msg_dict)

        return moonshot_messages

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

            # 提取内容
            content = message.content

            # 提取 reasoning_content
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
            api_key=self.api_key,
            base_url=self.base_url or self.DEFAULT_BASE_URL,
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            stream = await client.chat.completions.create(
                **self._request_params(messages, tools, **kwargs),
                stream=True,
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

                # 提取 reasoning_content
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
