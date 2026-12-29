"""
OpenAI 兼容接口适配器

用于支持 OpenRouter、Together、Moonshot、智谱、通义千问等 OpenAI 兼容服务商。
也支持通过 OpenAI 兼容层转发的 Claude/Gemini API。
"""

import uuid
from collections.abc import AsyncIterator
from typing import Any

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
    ContentType,
    MediaContent,
    AudioContent,
    FileContent,
    VideoContent,
)

from .base import BaseChatAdapter, usage_from_openai_usage
from .mistral_content import append_mistral_chunks, split_mistral_content
from .thinking import ThinkingExtractor
from .tool_call_accumulator import ToolCallAccumulator


class OpenAICompatibleAdapter(BaseChatAdapter):
    """
    OpenAI 兼容接口适配器

    特点：
    - 支持各种 OpenAI 兼容服务商
    - 支持通过 OpenRouter 等转发的 Claude/Gemini API
    - 自动检测实际模型类型，应用对应的解析逻辑
    """

    # 各服务商的默认 base_url
    PROVIDER_BASE_URLS: dict[str, str] = {
        "moonshot": "https://api.moonshot.cn/v1",
        "zhipu": "https://open.bigmodel.cn/api/paas/v4",
        "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "baichuan": "https://api.baichuan-ai.com/v1",
        "minimax": "https://api.minimax.cn/v1",
        "volcengine": "https://ark.cn-beijing.volces.com/api/v3",
        "mistral": "https://api.mistral.ai/v1",
        "ollama": "http://localhost:11434/v1",
    }

    def __init__(self, model_config: Any, provider_hint: str | None = None):
        """
        初始化适配器

        Args:
            model_config: 模型配置
            provider_hint: 服务商提示，用于确定默认 base_url
        """
        super().__init__(model_config)
        self._provider_hint = provider_hint
        self._actual_provider = self._detect_actual_provider()

    def _detect_actual_provider(self) -> str:
        """
        检测实际的模型提供商

        用于处理通过 OpenRouter 等转发的 Claude/Gemini API
        """
        model_id = self.model_id.lower()

        # 检测是否是转发的 Claude
        if "claude" in model_id or "anthropic" in model_id:
            return "anthropic"

        # 检测是否是转发的 Gemini
        if "gemini" in model_id or "google" in model_id:
            return "google"

        # 检测是否是 DeepSeek
        if "deepseek" in model_id:
            return "deepseek"

        return "openai"

    def _get_base_url(self) -> str | None:
        """获取 base_url"""
        if self.base_url:
            return self.base_url

        if self._provider_hint:
            return self.PROVIDER_BASE_URLS.get(self._provider_hint.lower())

        return None

    def _is_openrouter(self) -> bool:
        from app.llm.capabilities import is_openrouter_url

        return self._provider_hint == "custom" and is_openrouter_url(self.base_url)

    @staticmethod
    def _payload_data_uri(content: MediaContent) -> str:
        if content.asset_ref:
            raise InvalidRequestError(
                message="Unresolved asset reference cannot be serialized"
            )
        if not content.mime_type:
            raise InvalidRequestError(message="Media MIME type is required")
        if content.base64:
            return f"data:{content.mime_type};base64,{content.base64}"
        if content.url:
            return content.url
        raise InvalidRequestError(message="Media payload is missing")

    def _openrouter_audio_part(self, audio: AudioContent | None) -> dict[str, Any]:
        if audio is None:
            raise InvalidRequestError(message="Audio content is missing")
        mime = audio.mime_type or f"audio/{audio.format}"
        formats = {
            "audio/wav": "wav",
            "audio/mp3": "mp3",
            "audio/mpeg": "mp3",
            "audio/aiff": "aiff",
            "audio/aac": "aac",
            "audio/ogg": "ogg",
            "audio/flac": "flac",
            "audio/mp4": "m4a",
            "audio/x-m4a": "m4a",
        }
        if mime not in formats or not audio.base64 or audio.asset_ref:
            raise InvalidRequestError(
                message=f"Unsupported or missing OpenRouter audio payload: {mime}"
            )
        return {
            "type": "input_audio",
            "input_audio": {"data": audio.base64, "format": formats[mime]},
        }

    def _openrouter_video_part(self, video: VideoContent | None) -> dict[str, Any]:
        if video is None:
            raise InvalidRequestError(message="Video content is missing")
        mime = video.mime_type or f"video/{video.format}"
        if mime not in {"video/mp4", "video/mpeg", "video/mov", "video/webm"}:
            raise InvalidRequestError(
                message=f"Unsupported OpenRouter video MIME type: {mime}"
            )
        return {
            "type": "video_url",
            "video_url": {"url": self._payload_data_uri(video)},
        }

    def _openrouter_file_part(self, file: FileContent | None) -> dict[str, Any]:
        if file is None:
            raise InvalidRequestError(message="File content is missing")
        if file.extracted_text:
            return {
                "type": "text",
                "text": f"{file.filename or 'Document'}:\n{file.extracted_text}",
            }
        if file.mime_type != "application/pdf":
            raise InvalidRequestError(
                message=f"Unsupported OpenRouter file MIME type: {file.mime_type}"
            )
        return {
            "type": "file",
            "file": {
                "filename": file.filename or "document.pdf",
                "file_data": self._payload_data_uri(file),
            },
        }

    def _format_video_part(self, video: VideoContent | None) -> dict[str, Any]:
        if self._is_openrouter():
            return self._openrouter_video_part(video)
        raise InvalidRequestError(
            message="Video input is unsupported by this OpenAI-compatible adapter"
        )

    def _format_file_part(self, file: FileContent | None) -> dict[str, Any]:
        if self._is_openrouter():
            return self._openrouter_file_part(file)
        raise InvalidRequestError(
            message="File input is unsupported by this OpenAI-compatible adapter"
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
                            if img is None:
                                raise InvalidRequestError(
                                    message="Image content is missing"
                                )
                            mime = img.mime_type or f"image/{img.format}"
                            if mime not in {
                                "image/png",
                                "image/jpeg",
                                "image/gif",
                                "image/webp",
                            }:
                                raise InvalidRequestError(
                                    message=f"Unsupported image MIME type: {mime}"
                                )
                            if img.base64:
                                url = f"data:{mime};base64,{img.base64}"
                            elif img.url:
                                url = img.url
                            else:
                                raise InvalidRequestError(
                                    message="Image payload is missing"
                                )
                            processed_content.append(
                                {"type": "image_url", "image_url": {"url": url}}
                            )
                        elif part_type == "audio" and hasattr(part, "audio"):
                            if not self._is_openrouter():
                                raise InvalidRequestError(
                                    message="Audio input is unsupported by this OpenAI-compatible adapter"
                                )
                            processed_content.append(
                                self._openrouter_audio_part(part.audio)
                            )
                        elif part_type == "video" and hasattr(part, "video"):
                            processed_content.append(
                                self._format_video_part(part.video)
                            )
                        elif part_type == "file" and hasattr(part, "file"):
                            processed_content.append(self._format_file_part(part.file))
                    elif isinstance(part, dict):
                        processed_content.append(part)
                    else:
                        raise InvalidRequestError(
                            message="Invalid multimodal content part"
                        )
                content = processed_content if processed_content else ""

            role_value = msg.role.value if hasattr(msg.role, "value") else msg.role
            if (
                role_value == MessageRole.TOOL.value
                and isinstance(msg.content, list)
                and any(
                    getattr(part, "type", None) != ContentType.TEXT
                    and getattr(getattr(part, "type", None), "value", None)
                    != ContentType.TEXT.value
                    for part in msg.content
                )
            ):
                raise InvalidRequestError(
                    message="Tool result messages may contain text only; append asset content in a user message"
                )
            msg_dict: dict[str, Any] = {
                "role": role_value,
                "content": content if content else "",
            }

            if role_value == MessageRole.ASSISTANT.value:
                if self._provider_hint == "mistral":
                    parts = self._read_native_history(msg, "mistral_chat_content")
                    if parts:
                        msg_dict["content"] = parts
                elif self._is_openrouter():
                    parts = self._read_native_history(
                        msg, "openrouter_reasoning_details"
                    )
                    if parts:
                        msg_dict["reasoning_details"] = parts

            if role_value == MessageRole.ASSISTANT.value and self._replays_reasoning():
                if msg.tool_calls or msg.reasoning_content is not None:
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

            openai_messages.append(msg_dict)

        return openai_messages

    def _replays_reasoning(self) -> bool:
        return (
            self._actual_provider == "deepseek"
            or self._provider_hint == "minimax"
            or (self._provider_hint == "qwen" and self._preserves_qwen_thinking())
        )

    def _preserves_qwen_thinking(self) -> bool:
        configured = self.get_effective_param("preserve_thinking")
        if configured is None:
            configured = self.extra_body.get("preserve_thinking")
        return configured is True or (
            configured is None
            and self.model_id.lower().startswith(("qwen3.8-max", "qwen3.7", "qwen3.6"))
        )

    def _provider_request_options(
        self, *, stream: bool, tools: list[dict] | None, **kwargs: Any
    ) -> dict[str, Any]:
        provider = self._provider_hint
        thinking = self.get_effective_thinking(**kwargs)
        effort = kwargs.get("reasoning_effort") or self.reasoning_effort
        enabled = (
            thinking.get("type") != "disabled" and thinking.get("enabled", True)
            if isinstance(thinking, dict)
            else thinking
        )
        options: dict[str, Any] = {}

        if self._is_openrouter():
            if enabled is not None or effort:
                reasoning = self.extra_body.get("reasoning")
                reasoning = dict(reasoning) if isinstance(reasoning, dict) else {}
                if enabled is not None:
                    reasoning["enabled"] = bool(enabled)
                if effort and enabled is not False:
                    reasoning["effort"] = effort
                options["reasoning"] = reasoning
        elif provider in {"qwen", "siliconflow"}:
            if enabled is not None:
                options["enable_thinking"] = bool(enabled)
            qwen_omni_effort = provider == "qwen" and self.model_id.lower().startswith(
                "qwen3.8-omni-flash"
            )
            if qwen_omni_effort and effort and enabled is not False:
                options["reasoning_effort"] = effort
            elif enabled and self.thinking_budget is not None:
                options["thinking_budget"] = self.thinking_budget
            if provider == "qwen":
                if self._preserves_qwen_thinking():
                    options["preserve_thinking"] = True
                enable_search = self.get_effective_param("enable_search", **kwargs)
                if isinstance(enable_search, bool):
                    options["enable_search"] = enable_search
            elif (
                effort
                and enabled is not False
                and (
                    "deepseek-v4" in self.model_id.lower()
                    or "glm-5.2" in self.model_id.lower()
                )
            ):
                options["reasoning_effort"] = effort
        elif provider == "volcengine":
            if enabled is not None:
                options["thinking"] = {"type": "enabled" if enabled else "disabled"}
            if effort and enabled is not False:
                options["reasoning_effort"] = effort
        elif provider == "minimax":
            model = self.model_id.lower()
            if (
                effort
                and enabled is not False
                and model.startswith(("minimax-m4", "minimax-m3.1", "deepseek-flash"))
            ):
                if effort != "none" or model.startswith("deepseek-flash"):
                    options["reasoning_effort"] = effort
        elif provider == "mistral":
            if effort and enabled is not False:
                if effort == "none" and self.model_id.lower().startswith(
                    "mistral-large-4"
                ):
                    effort = "low"
                options["reasoning_effort"] = effort
        elif enabled and effort:
            options["reasoning_effort"] = effort
        return options

    def _build_request(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        *,
        stream: bool,
        **kwargs: Any,
    ) -> dict[str, Any]:
        openai_tools = self.convert_tools(tools)
        params: dict[str, Any] = {
            "model": self.model_id,
            "messages": self._convert_messages(messages),
        }
        if stream:
            params["stream"] = True
        for key, value in (
            ("temperature", self.temperature),
            ("top_p", self.top_p),
            ("max_tokens", self.max_tokens),
            ("tools", openai_tools),
            ("response_format", kwargs.get("response_format")),
        ):
            if value is not None:
                params[key] = value
        provider_options = self._provider_request_options(
            stream=stream, tools=openai_tools, **kwargs
        )
        extra_body = self.get_passthrough_body()
        if "reasoning_effort" in provider_options:
            extra_body.pop("reasoning_effort", None)
            params["reasoning_effort"] = provider_options.pop("reasoning_effort")
        params["extra_body"] = (extra_body | provider_options) or None
        return params

    def _native_history_scope(self) -> list[str | None]:
        config_id = getattr(self.model_config, "id", None)
        return [
            str(config_id) if config_id else None,
            self.model_id,
            self._get_base_url(),
        ]

    def _read_native_history(
        self, message: Message, kind: str
    ) -> list[dict[str, Any]] | None:
        for part in message.provider_parts or []:
            if (
                part.get("type") == kind
                and part.get("scope") == self._native_history_scope()
                and isinstance(part.get("content"), list)
            ):
                return part["content"]
        return None

    def _native_history(
        self, kind: str, content: list[dict[str, Any]]
    ) -> list[dict[str, Any]] | None:
        if not content:
            return None
        return [
            {"type": kind, "scope": self._native_history_scope(), "content": content}
        ]

    @staticmethod
    def _openrouter_details(message: Any) -> list[dict[str, Any]]:
        details = getattr(message, "reasoning_details", None)
        if details is None:
            details = (getattr(message, "model_extra", None) or {}).get(
                "reasoning_details"
            )
        return (
            [part for part in details if isinstance(part, dict)]
            if isinstance(details, list)
            else []
        )

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """非流式调用"""
        from openai import AsyncOpenAI

        base_url = self._get_base_url()
        api_key = self.api_key

        # Ollama 不需要 API key
        if self._provider_hint == "ollama" and not api_key:
            api_key = "ollama"

        client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            response = await client.chat.completions.create(
                **self._build_request(messages, tools, stream=False, **kwargs)
            )

            choice = response.choices[0]
            message = choice.message

            # 提取内容
            content = message.content

            # 提取 reasoning（支持转发的模型）
            reasoning_content = ThinkingExtractor.extract(
                message,
                getattr(message, "model_extra", None),
            )
            provider_parts = None
            if self._provider_hint == "mistral" and isinstance(content, list):
                content, reasoning_content = split_mistral_content(message.content)
                if any(
                    part.get("type") == "thinking"
                    for part in message.content
                    if isinstance(part, dict)
                ):
                    provider_parts = self._native_history(
                        "mistral_chat_content", message.content
                    )
            elif self._is_openrouter():
                provider_parts = self._native_history(
                    "openrouter_reasoning_details", self._openrouter_details(message)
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
                usage = usage_from_openai_usage(response.usage)

            return self.create_response(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                provider_parts=provider_parts,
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

        base_url = self._get_base_url()
        api_key = self.api_key

        # Ollama 不需要 API key
        if self._provider_hint == "ollama" and not api_key:
            api_key = "ollama"

        client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=self.http_timeout,
            default_headers=await get_llm_client_headers(),
        )

        try:
            stream = await client.chat.completions.create(
                **self._build_request(messages, tools, stream=True, **kwargs)
            )

            response_id = str(uuid.uuid4())
            tool_accumulator = ToolCallAccumulator()
            mistral_content: list[dict[str, Any]] = []
            openrouter_details: list[dict[str, Any]] = []

            async for chunk in stream:
                if not chunk.choices:
                    # 兼容端点在流式最后 chunk 返回 usage（choices 为空）。
                    # 不主动请求 include_usage：部分端点不支持该参数。
                    if getattr(chunk, "usage", None):
                        yield self.create_stream_chunk(
                            response_id=response_id,
                            usage=usage_from_openai_usage(chunk.usage),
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

                # 提取 reasoning（支持转发的模型）
                reasoning_content = ThinkingExtractor.extract(
                    delta,
                    getattr(delta, "model_extra", None),
                )
                if self._provider_hint == "mistral":
                    content, mistral_reasoning = split_mistral_content(delta.content)
                    reasoning_content = mistral_reasoning or reasoning_content
                    append_mistral_chunks(mistral_content, delta.content)
                elif self._is_openrouter():
                    openrouter_details.extend(self._openrouter_details(delta))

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
                provider_parts = None
                if finish_reason and openrouter_details:
                    provider_parts = self._native_history(
                        "openrouter_reasoning_details", openrouter_details
                    )
                elif finish_reason and any(
                    part.get("type") == "thinking" for part in mistral_content
                ):
                    provider_parts = self._native_history(
                        "mistral_chat_content", mistral_content
                    )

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
                        provider_parts=provider_parts,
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
