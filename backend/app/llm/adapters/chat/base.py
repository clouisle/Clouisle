"""
Chat 适配器基类

定义统一的 Chat 适配器接口，所有服务商适配器都需要实现这个接口。
"""

import logging
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

import httpx2

from app.core.config import settings
from app.llm.types import (
    Message,
    ChatResponse,
    ChatStreamChunk,
    ChatStreamDelta,
    ToolCall,
    FunctionCall,
    ToolDefinition,
    FinishReason,
    StopDetails,
    Usage,
)


logger = logging.getLogger(__name__)


def _read_usage_field(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def extract_cached_tokens(usage: Any) -> int:
    """
    从 OpenAI 兼容 usage 对象提取缓存命中 token 数。

    优先读取 prompt_tokens_details.cached_tokens（OpenAI/OpenAI 兼容/Moonshot），
    回退读取 prompt_cache_hit_tokens（DeepSeek）、cached_prompt_text_tokens（xAI 原生）、
    cache_read_input_tokens（Anthropic 兼容）。
    """
    details = _read_usage_field(usage, "prompt_tokens_details")
    if details:
        cached = int(_read_usage_field(details, "cached_tokens") or 0)
        if cached:
            return cached
    deepseek_hit = _read_usage_field(usage, "prompt_cache_hit_tokens")
    if deepseek_hit:
        return int(deepseek_hit)
    xai_hit = _read_usage_field(usage, "cached_prompt_text_tokens")
    if xai_hit:
        return int(xai_hit)
    return int(_read_usage_field(usage, "cache_read_input_tokens") or 0)


def extract_total_input_tokens(usage: Any) -> int:
    """返回供应商报告的完整输入 token 数，优先 DeepSeek hit + miss。"""
    cache_miss = _read_usage_field(usage, "prompt_cache_miss_tokens")
    if cache_miss is not None:
        return int(_read_usage_field(usage, "prompt_cache_hit_tokens") or 0) + int(
            cache_miss or 0
        )
    return int(_read_usage_field(usage, "prompt_tokens") or 0)


def usage_from_openai_usage(usage: Any) -> Usage:
    """Build Usage from an OpenAI-compatible object with missing fields tolerated."""
    prompt_tokens = int(_read_usage_field(usage, "prompt_tokens") or 0)
    completion_tokens = int(_read_usage_field(usage, "completion_tokens") or 0)
    total_tokens = int(_read_usage_field(usage, "total_tokens") or 0)
    details = _read_usage_field(usage, "prompt_tokens_details")
    cache_creation = int(
        _read_usage_field(usage, "cache_creation_tokens")
        or _read_usage_field(usage, "cache_creation_input_tokens")
        or (_read_usage_field(details, "cache_write_tokens") if details else 0)
        or 0
    )
    return Usage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens or (prompt_tokens + completion_tokens),
        cache_read_tokens=extract_cached_tokens(usage),
        cache_creation_tokens=cache_creation,
        total_input_tokens=extract_total_input_tokens(usage),
    )


class BaseChatAdapter(ABC):
    """
    Chat 适配器基类

    所有服务商适配器都需要继承此类并实现抽象方法。
    适配器负责：
    1. 消息格式转换（输入）
    2. 响应解析（输出）
    3. 思考内容提取
    4. 工具调用处理
    """

    def __init__(self, model_config: Any):
        """
        初始化适配器

        Args:
            model_config: 模型配置对象，包含 provider, model_id, api_key, base_url 等
        """
        self.model_config = model_config

    @property
    def model_id(self) -> str:
        """模型 ID"""
        return self.model_config.model_id

    @property
    def api_key(self) -> str | None:
        """API Key"""
        return self.model_config.api_key

    @property
    def base_url(self) -> str | None:
        """Base URL"""
        return self.model_config.base_url

    @property
    def default_params(self) -> dict[str, Any]:
        """默认参数"""
        return self.model_config.default_params or {}

    @property
    def config(self) -> dict[str, Any]:
        """额外配置"""
        return self.model_config.config or {}

    RESERVED_PASSTHROUGH_KEYS = {
        "model",
        "messages",
        "stream",
        "tools",
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "response_format",
    }

    def get_effective_param(self, key: str, **kwargs: Any) -> Any:
        """获取运行时生效参数，优先级：kwargs > default_params > config"""
        value = kwargs.get(key)
        if value is not None:
            return value

        value = self.default_params.get(key)
        if value is not None:
            return value

        return self.config.get(key)

    @property
    def temperature(self) -> float | None:
        """温度参数"""
        value = self.get_effective_param("temperature")
        return float(value) if value is not None else None

    @property
    def top_p(self) -> float | None:
        """Top P 参数"""
        value = self.get_effective_param("top_p")
        return float(value) if value is not None else None

    @property
    def max_tokens(self) -> int | None:
        """最大输出 token"""
        max_output = getattr(self.model_config, "max_output_tokens", None)
        if max_output is not None:
            return int(max_output)

        max_tokens = self.get_effective_param("max_tokens")
        if max_tokens is not None:
            return int(max_tokens)
        return None

    @property
    def timeout(self) -> int:
        """超时时间"""
        timeout = self.get_effective_param("timeout")
        return (
            int(timeout) if timeout is not None else settings.STREAM_HTTP_READ_TIMEOUT
        )

    @property
    def model_uses_reasoning_timeout(self) -> bool:
        model_id = self.model_id.lower()
        return bool(
            self.thinking_enabled
            or self.reasoning_effort
            or model_id.startswith(("o1", "o3", "o4"))
            or "reasoning" in model_id
        )

    @property
    def http_read_timeout(self) -> float:
        read_timeout = self.get_effective_param("read_timeout")
        legacy_timeout = self.get_effective_param("timeout")
        if read_timeout is not None:
            return float(read_timeout)
        if legacy_timeout is not None:
            return float(legacy_timeout)
        if self.model_uses_reasoning_timeout:
            return float(settings.STREAM_HTTP_REASONING_READ_TIMEOUT)
        return float(settings.STREAM_HTTP_READ_TIMEOUT)

    @property
    def http_timeout(self) -> httpx2.Timeout:
        """HTTP 客户端超时配置"""
        connect_timeout = self.get_effective_param("connect_timeout")
        write_timeout = self.get_effective_param("write_timeout")
        return httpx2.Timeout(
            connect=float(connect_timeout)
            if connect_timeout is not None
            else settings.STREAM_HTTP_CONNECT_TIMEOUT,
            read=self.http_read_timeout,
            write=float(write_timeout)
            if write_timeout is not None
            else settings.STREAM_HTTP_WRITE_TIMEOUT,
            pool=None,
        )

    def get_effective_thinking(self, **kwargs: Any) -> bool | dict[str, Any] | None:
        """获取 thinking 配置，优先 default_params，再回退 config"""
        thinking = kwargs.get("thinking")
        if thinking is not None:
            return thinking

        thinking = self.default_params.get("thinking")
        if thinking is not None:
            return thinking

        return self.config.get("thinking")

    @property
    def thinking_enabled(self) -> bool:
        """是否启用 thinking/reasoning"""
        thinking = self.get_effective_thinking()
        if thinking is None:
            return False
        if isinstance(thinking, bool):
            return thinking
        if isinstance(thinking, dict):
            return thinking.get("enabled", True)
        return bool(thinking)

    @property
    def thinking_budget(self) -> int | None:
        """thinking token 预算"""
        thinking = self.get_effective_thinking()
        if isinstance(thinking, dict):
            budget = thinking.get("budget_tokens") or thinking.get("budget")
            return int(budget) if budget is not None else None
        return None

    @property
    def reasoning_effort(self) -> str | None:
        """推理强度参数"""
        thinking = self.get_effective_thinking()
        if isinstance(thinking, dict):
            effort = thinking.get("effort") or thinking.get("reasoning_effort")
            if effort:
                return str(effort)

        effort = self.get_effective_param("reasoning_effort")
        if effort is not None:
            return str(effort)
        return None

    @property
    def extra_body(self) -> dict[str, Any]:
        """额外请求体参数"""
        extra_body = self.get_effective_param("extra_body")
        if isinstance(extra_body, dict):
            return extra_body
        return {}

    def get_passthrough_body(self) -> dict[str, Any]:
        """获取过滤后的额外请求体参数"""
        return {
            key: value
            for key, value in self.extra_body.items()
            if key not in self.RESERVED_PASSTHROUGH_KEYS
        }

    @abstractmethod
    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """
        非流式调用

        Args:
            messages: 消息列表
            tools: 工具定义列表
            **kwargs: 额外参数

        Returns:
            ChatResponse: 响应对象
        """
        pass

    @abstractmethod
    def chat_stream(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamChunk]:
        """
        流式调用

        Args:
            messages: 消息列表
            tools: 工具定义列表
            **kwargs: 额外参数

        Yields:
            ChatStreamChunk: 流式响应块
        """
        pass

    def convert_tools(self, tools: list[ToolDefinition] | None) -> list[dict] | None:
        """
        转换工具定义为服务商格式

        默认实现为 OpenAI 格式，子类可覆盖

        Args:
            tools: 工具定义列表

        Returns:
            转换后的工具列表
        """
        if not tools:
            return None

        return [
            {
                "type": tool.type,
                "function": {
                    "name": tool.function.name,
                    "description": tool.function.description or "",
                    "parameters": tool.function.parameters,
                },
            }
            for tool in tools
        ]

    def create_tool_call(
        self,
        tool_id: str | None,
        name: str,
        arguments: str | dict,
    ) -> ToolCall:
        """
        创建工具调用对象

        Args:
            tool_id: 工具调用 ID
            name: 函数名
            arguments: 函数参数

        Returns:
            ToolCall 对象
        """
        import json

        if isinstance(arguments, dict):
            arguments = json.dumps(arguments)

        return ToolCall(
            id=tool_id or str(uuid.uuid4()),
            type="function",
            function=FunctionCall(
                name=name,
                arguments=arguments,
            ),
        )

    def create_response(
        self,
        content: str | None = None,
        reasoning_content: str | None = None,
        tool_calls: list[ToolCall] | None = None,
        provider_parts: list[dict[str, Any]] | None = None,
        finish_reason: FinishReason = FinishReason.STOP,
        stop_details: StopDetails | None = None,
        usage: Usage | None = None,
        response_id: str | None = None,
    ) -> ChatResponse:
        """
        创建响应对象

        Args:
            content: 响应内容
            reasoning_content: 思考内容
            tool_calls: 工具调用列表
            provider_parts: 需要原样回放的供应商原生 Part 列表
            finish_reason: 完成原因
            stop_details: 供应商原生停止/拦截详情
            usage: 使用统计
            response_id: 响应 ID

        Returns:
            ChatResponse 对象
        """
        if tool_calls:
            finish_reason = FinishReason.TOOL_CALLS

        return ChatResponse(
            id=response_id or str(uuid.uuid4()),
            model=self.model_id,
            content=content,
            reasoning_content=reasoning_content,
            tool_calls=tool_calls,
            provider_parts=provider_parts,
            finish_reason=finish_reason,
            stop_details=stop_details,
            usage=usage or Usage(),
        )

    def create_stream_chunk(
        self,
        content: str | None = None,
        reasoning_content: str | None = None,
        tool_calls: list[ToolCall] | None = None,
        tool_call_starts: list[ToolCall] | None = None,
        provider_parts: list[dict[str, Any]] | None = None,
        finish_reason: FinishReason | None = None,
        stop_details: StopDetails | None = None,
        usage: Usage | None = None,
        response_id: str | None = None,
        stream_activity: bool = False,
        tool_call_delta: bool = False,
    ) -> ChatStreamChunk:
        """
        创建流式响应块

        Args:
            content: 增量内容
            reasoning_content: 思考内容增量
            tool_calls: 工具调用
            tool_call_starts: 已识别、尚未完成参数流的工具调用
            provider_parts: 需要原样回放的供应商原生 Part 列表
            finish_reason: 完成原因
            stop_details: 供应商原生停止/拦截详情
            usage: 使用统计
            response_id: 响应 ID

        Returns:
            ChatStreamChunk 对象
        """
        return ChatStreamChunk(
            id=response_id or str(uuid.uuid4()),
            model=self.model_id,
            delta=ChatStreamDelta(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                tool_call_starts=tool_call_starts,
                tool_call_delta=tool_call_delta,
                stream_activity=stream_activity,
            ),
            provider_parts=provider_parts,
            finish_reason=finish_reason,
            stop_details=stop_details,
            usage=usage,
        )
