"""
Embedding 适配器基础类与原生实现
"""

import logging
from abc import ABC, abstractmethod
from typing import Any

import httpx2

from app.llm.client_headers import get_llm_client_headers
from app.llm.types import EmbeddingResponse, Usage
from app.models.model import ModelProvider

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_REQUEST_TIMEOUT = 60.0
DEFAULT_EMBEDDING_MAX_RETRIES = 2

OPENAI_COMPATIBLE_EMBEDDING_PROVIDERS: set[ModelProvider] = {
    ModelProvider.OPENAI_RESPONSES,
    ModelProvider.DEEPSEEK,
    ModelProvider.MOONSHOT,
    ModelProvider.ZHIPU,
    ModelProvider.QWEN,
    ModelProvider.BAICHUAN,
    ModelProvider.MINIMAX,
    ModelProvider.VOLCENGINE,
    ModelProvider.SILICONFLOW,
    ModelProvider.XAI,
    ModelProvider.OLLAMA,
    ModelProvider.CUSTOM,
}

OPENAI_COMPATIBLE_PROVIDER_BASE_URLS: dict[ModelProvider, str] = {
    ModelProvider.DEEPSEEK: "https://api.deepseek.com/v1",
    ModelProvider.MOONSHOT: "https://api.moonshot.cn/v1",
    ModelProvider.ZHIPU: "https://open.bigmodel.cn/api/paas/v4",
    ModelProvider.QWEN: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    ModelProvider.BAICHUAN: "https://api.baichuan-ai.com/v1",
    ModelProvider.MINIMAX: "https://api.minimax.chat/v1",
    ModelProvider.VOLCENGINE: "https://ark.cn-beijing.volces.com/api/v3",
    ModelProvider.SILICONFLOW: "https://api.siliconflow.cn/v1",
    ModelProvider.XAI: "https://api.x.ai/v1",
    ModelProvider.OLLAMA: "http://localhost:11434/v1",
}


class BaseEmbeddingAdapter(ABC):
    """Embedding 适配器基类"""

    def __init__(self, model_config: Any):
        self.model_config = model_config
        self.provider = model_config.provider
        self.model_id = model_config.model_id
        self.api_key = model_config.api_key
        self.base_url = model_config.base_url
        self.config = model_config.config or {}

    @abstractmethod
    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        """生成文本嵌入向量并返回使用统计"""
        pass


class OpenAICompatibleEmbeddingAdapter(BaseEmbeddingAdapter):
    """OpenAI 及兼容协议的 Embedding 适配器（捕获上游 usage.total_tokens）"""

    def _get_base_url(self) -> str:
        if self.base_url and self.base_url.strip():
            return self.base_url.strip()

        try:
            provider_enum = (
                ModelProvider(self.provider)
                if isinstance(self.provider, str)
                else self.provider
            )
        except ValueError:
            provider_enum = None

        if provider_enum and provider_enum in OPENAI_COMPATIBLE_PROVIDER_BASE_URLS:
            return OPENAI_COMPATIBLE_PROVIDER_BASE_URLS[provider_enum]

        return "https://api.openai.com/v1"

    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        if not texts:
            return EmbeddingResponse(model=self.model_id, embeddings=[], usage=Usage())

        base_url = self._get_base_url()
        endpoint = f"{base_url.rstrip('/')}/embeddings"
        api_key = self.api_key or "ollama"

        client_headers = await get_llm_client_headers()
        headers = {
            **client_headers,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }

        payload: dict[str, Any] = {
            "model": self.model_id,
            "input": texts,
        }

        async with httpx2.AsyncClient(
            timeout=DEFAULT_EMBEDDING_REQUEST_TIMEOUT
        ) as client:
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()

        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError("Incompatible embedding response payload")

        raw_items = data["data"]
        sorted_items = sorted(raw_items, key=lambda item: item.get("index", 0))
        expected_indexes = list(range(len(texts)))
        actual_indexes = [item.get("index") for item in sorted_items]
        if actual_indexes != expected_indexes:
            raise ValueError("Embedding response does not match the input cardinality")
        embeddings = [item["embedding"] for item in sorted_items]

        raw_usage = data.get("usage") or {}
        prompt_tokens = raw_usage.get("prompt_tokens") or raw_usage.get(
            "total_tokens", 0
        )
        total_tokens = raw_usage.get("total_tokens") or prompt_tokens

        usage = Usage(
            prompt_tokens=prompt_tokens,
            total_tokens=total_tokens,
        )
        return EmbeddingResponse(
            model=self.model_id,
            embeddings=embeddings,
            usage=usage,
        )


class AzureOpenAIEmbeddingAdapter(BaseEmbeddingAdapter):
    """Azure OpenAI 原生 Embedding 适配器"""

    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        if not texts:
            return EmbeddingResponse(model=self.model_id, embeddings=[], usage=Usage())

        import openai

        azure_config = (self.config or {}).get("azure") or {}
        headers = await get_llm_client_headers()
        client = openai.AsyncAzureOpenAI(
            azure_deployment=self.model_id,
            api_key=self.api_key or "",
            azure_endpoint=self.base_url or "",
            api_version=azure_config.get("api_version", "2024-02-01"),
            timeout=DEFAULT_EMBEDDING_REQUEST_TIMEOUT,
            max_retries=DEFAULT_EMBEDDING_MAX_RETRIES,
            default_headers=headers,
        )
        response = await client.embeddings.create(model=self.model_id, input=texts)
        sorted_items = sorted(response.data, key=lambda item: item.index)
        expected_indexes = list(range(len(texts)))
        actual_indexes = [item.index for item in sorted_items]
        if actual_indexes != expected_indexes:
            raise ValueError("Embedding response does not match the input cardinality")
        embeddings = [list(item.embedding) for item in sorted_items]

        raw_usage = getattr(response, "usage", None)
        if raw_usage is not None:
            prompt_tokens = (
                getattr(raw_usage, "prompt_tokens", None)
                or getattr(raw_usage, "total_tokens", 0)
                or 0
            )
            total_tokens = getattr(raw_usage, "total_tokens", None) or prompt_tokens
            usage = Usage(prompt_tokens=prompt_tokens, total_tokens=total_tokens)
        else:
            usage = Usage()

        return EmbeddingResponse(
            model=self.model_id,
            embeddings=embeddings,
            usage=usage,
        )


class GoogleEmbeddingAdapter(BaseEmbeddingAdapter):
    """Google Gemini 原生 Embedding 适配器"""

    def __init__(self, model_config: Any):
        super().__init__(model_config)
        if not self.api_key:
            raise ValueError("Google requires api_key")

    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        if not texts:
            return EmbeddingResponse(model=self.model_id, embeddings=[], usage=Usage())

        from google import genai
        from google.genai import types

        headers = await get_llm_client_headers()
        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                base_url=self.base_url or None,
                headers=headers,
            ),
        )
        response = await client.aio.models.embed_content(
            model=self.model_id,
            contents=texts,
        )
        raw_embeddings = list(response.embeddings or [])
        if len(raw_embeddings) != len(texts):
            raise ValueError("Embedding response does not match the input cardinality")
        embeddings = [list(item.values or []) for item in raw_embeddings]
        return EmbeddingResponse(
            model=self.model_id,
            embeddings=embeddings,
            usage=Usage(),
        )


def create_embedding_adapter(model_config: Any) -> BaseEmbeddingAdapter:
    """根据模型配置创建原生 Embedding 适配器"""
    provider = model_config.provider
    try:
        provider_enum = (
            ModelProvider(provider) if isinstance(provider, str) else provider
        )
    except ValueError:
        provider_enum = None

    if (
        provider_enum == ModelProvider.OPENAI
        or provider_enum in OPENAI_COMPATIBLE_EMBEDDING_PROVIDERS
    ):
        return OpenAICompatibleEmbeddingAdapter(model_config)

    if provider_enum == ModelProvider.AZURE_OPENAI:
        return AzureOpenAIEmbeddingAdapter(model_config)

    if provider_enum == ModelProvider.GOOGLE:
        return GoogleEmbeddingAdapter(model_config)

    raise ValueError(f"Unsupported provider for embedding: {provider}")
