"""
Rerank 适配器工厂
"""

from typing import Any, Protocol
from urllib.parse import urlparse

from app.llm.adapters.chat import (
    AnthropicAdapter,
    AzureOpenAIAdapter,
    BaichuanAdapter,
    BaseChatAdapter,
    DeepSeekAdapter,
    GeminiAdapter,
    MoonshotAdapter,
    OllamaAdapter,
    OpenAIAdapter,
    OpenAIResponsesAdapter,
    OpenAICompatibleAdapter,
    ZhipuAdapter,
    create_xai_chat_adapter,
)
from app.models.model import Model, ModelProvider

from .base import BaseRerankAdapter
from .dashscope_adapter import DASHSCOPE_RERANK_MODELS, DashScopeRerankAdapter
from .llm_adapter import LLMRerankAdapter
from .openai_compatible_adapter import OpenAICompatibleRerankAdapter


class ModelConfig(Protocol):
    provider: str | ModelProvider
    model_id: str
    api_key: str | None
    base_url: str | None
    default_params: dict[str, Any] | None
    config: dict[str, Any] | None
    max_output_tokens: int | None


def _should_use_native_openai_compatible_rerank(
    model_config: Model | ModelConfig,
) -> bool:
    config = getattr(model_config, "config", None) or {}
    if config.get("native_rerank") is True or config.get("rerank_api") == "native":
        return True

    provider = getattr(model_config, "provider", None)
    if provider is not None and hasattr(provider, "value"):
        provider_value = provider.value
    else:
        provider_value = str(provider) if provider else ""
    if provider_value == ModelProvider.SILICONFLOW.value:
        return True

    base_url = getattr(model_config, "base_url", None) or ""
    hostname = (urlparse(base_url).hostname or "").lower()
    if hostname in {"api.siliconflow.cn", "api.siliconflow.com"}:
        return True

    return (
        provider_value == ModelProvider.ZHIPU.value
        and model_config.model_id == "rerank"
        and (not base_url or hostname in {"open.bigmodel.cn", "api.z.ai"})
    )


def _should_use_dashscope_rerank(model_config: Model | ModelConfig) -> bool:
    config = model_config.config or {}
    if config.get("rerank_api") == "dashscope":
        return True
    hostname = urlparse(model_config.base_url or "").hostname or ""
    return model_config.model_id in DASHSCOPE_RERANK_MODELS and (
        not model_config.base_url
        or hostname
        in {
            "dashscope.aliyuncs.com",
            "dashscope-intl.aliyuncs.com",
            "dashscope-us.aliyuncs.com",
        }
        or hostname.endswith(".maas.aliyuncs.com")
    )


def create_rerank_adapter(model_config: Model | ModelConfig) -> BaseRerankAdapter:
    """根据模型配置创建重排序适配器。"""
    provider = model_config.provider
    provider_value = provider.value if hasattr(provider, "value") else str(provider)

    if (model_config.config or {}).get("rerank_api") != "chat":
        if provider_value == ModelProvider.QWEN.value and _should_use_dashscope_rerank(
            model_config
        ):
            return DashScopeRerankAdapter(model_config)
        if _should_use_native_openai_compatible_rerank(model_config):
            return OpenAICompatibleRerankAdapter(model_config)

    chat_adapter: BaseChatAdapter

    if provider_value == ModelProvider.OPENAI.value:
        chat_adapter = OpenAIAdapter(model_config)
    elif provider_value == ModelProvider.OPENAI_RESPONSES.value:
        chat_adapter = OpenAIResponsesAdapter(model_config)
    elif provider_value == ModelProvider.ANTHROPIC.value:
        chat_adapter = AnthropicAdapter(model_config)
    elif provider_value == ModelProvider.GOOGLE.value:
        chat_adapter = GeminiAdapter(model_config)
    elif provider_value == ModelProvider.DEEPSEEK.value:
        chat_adapter = DeepSeekAdapter(model_config)
    elif provider_value == ModelProvider.XAI.value:
        chat_adapter = create_xai_chat_adapter(model_config)
    elif provider_value == ModelProvider.AZURE_OPENAI.value:
        chat_adapter = AzureOpenAIAdapter(model_config)
    elif provider_value == ModelProvider.MOONSHOT.value:
        chat_adapter = MoonshotAdapter(model_config)
    elif provider_value == ModelProvider.ZHIPU.value:
        chat_adapter = ZhipuAdapter(model_config)
    elif provider_value == ModelProvider.QWEN.value:
        chat_adapter = OpenAICompatibleAdapter(model_config, provider_hint="qwen")
    elif provider_value == ModelProvider.BAICHUAN.value:
        chat_adapter = BaichuanAdapter(model_config)
    elif provider_value == ModelProvider.MINIMAX.value:
        chat_adapter = OpenAICompatibleAdapter(model_config, provider_hint="minimax")
    elif provider_value == ModelProvider.VOLCENGINE.value:
        chat_adapter = OpenAICompatibleAdapter(model_config, provider_hint="volcengine")
    elif provider_value == ModelProvider.OLLAMA.value:
        chat_adapter = OllamaAdapter(model_config)
    elif provider_value == ModelProvider.CUSTOM.value:
        chat_adapter = OpenAICompatibleAdapter(model_config, provider_hint="custom")
    else:
        chat_adapter = OpenAICompatibleAdapter(
            model_config, provider_hint=provider_value
        )

    return LLMRerankAdapter(model_config, chat_adapter)
