"""
Embedding 适配器基础类与原生实现
"""

import asyncio
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlsplit

import httpx2

from app.llm.client_headers import get_llm_client_headers
from app.llm.types import EmbeddingResponse, Usage
from app.models.model import ModelProvider, ModelType, get_effective_model_base_url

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
    ModelProvider.MISTRAL,
    ModelProvider.OLLAMA,
    ModelProvider.CUSTOM,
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
        self.default_params = getattr(model_config, "default_params", None) or {}

    @property
    def dimensions(self) -> int | None:
        return self.default_params.get("dimensions", self.config.get("dimensions"))

    @abstractmethod
    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        """生成文本嵌入向量并返回使用统计"""
        pass


class OpenAICompatibleEmbeddingAdapter(BaseEmbeddingAdapter):
    """OpenAI 及兼容协议的 Embedding 适配器（捕获上游 usage.total_tokens）"""

    def _get_base_url(self) -> str:
        base_url = get_effective_model_base_url(
            self.provider, ModelType.EMBEDDING, self.base_url
        )
        if not base_url:
            if self.provider == ModelProvider.CUSTOM:
                raise ValueError("Custom embedding requires base_url to be configured")
            return "https://api.openai.com/v1"
        base_url = base_url.rstrip("/")
        if self.provider == ModelProvider.DEEPSEEK and not self.base_url:
            return f"{base_url}/v1"
        if self.provider == ModelProvider.OLLAMA and not urlsplit(base_url).path:
            return f"{base_url}/v1"
        return base_url

    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        if not texts:
            return EmbeddingResponse(model=self.model_id, embeddings=[], usage=Usage())

        base_url = self._get_base_url()
        endpoint = (
            base_url if base_url.endswith("/embeddings") else f"{base_url}/embeddings"
        )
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
        if self.dimensions is not None:
            dimension_key = (
                "output_dimension"
                if self.provider == ModelProvider.MISTRAL
                else "dimensions"
            )
            payload[dimension_key] = self.dimensions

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
        deployment = (
            self.config.get("deployment_name")
            or azure_config.get("deployment_name")
            or self.model_id
        )
        headers = await get_llm_client_headers()
        base_url = (self.base_url or "").rstrip("/")
        options = {
            "api_key": self.api_key or "",
            "timeout": DEFAULT_EMBEDDING_REQUEST_TIMEOUT,
            "max_retries": DEFAULT_EMBEDDING_MAX_RETRIES,
            "default_headers": headers,
        }
        if base_url.endswith("/openai/v1"):
            client = openai.AsyncOpenAI(base_url=base_url, **options)
        else:
            client = openai.AsyncAzureOpenAI(
                azure_deployment=deployment,
                azure_endpoint=base_url,
                api_version=self.config.get("api_version")
                or azure_config.get("api_version", "2024-02-01"),
                **options,
            )
        request_params: dict[str, Any] = {"model": deployment, "input": texts}
        if self.dimensions is not None:
            request_params["dimensions"] = self.dimensions
        async with client:
            response = await client.embeddings.create(**request_params)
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
        base_url = (self.base_url or "").strip().rstrip("/")
        api_version = None
        if base_url.endswith(("/v1", "/v1beta", "/v1alpha")):
            base_url, api_version = base_url.rsplit("/", 1)
        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                base_url=base_url or None,
                api_version=api_version,
                headers=headers,
                timeout=int(DEFAULT_EMBEDDING_REQUEST_TIMEOUT * 1000),
            ),
        )
        contents: list[str] | list[types.Content] = texts
        if self.model_id.removeprefix("models/").startswith("gemini-embedding-2"):
            contents = [
                types.Content(parts=[types.Part.from_text(text=text)]) for text in texts
            ]
        config = types.EmbedContentConfig(output_dimensionality=self.dimensions)
        async with client.aio as aio:
            response = await aio.models.embed_content(
                model=self.model_id,
                contents=contents,
                config=config,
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


class VolcengineMultimodalEmbeddingAdapter(OpenAICompatibleEmbeddingAdapter):
    """Generate one independent text vector per input on Ark's multimodal API."""

    PATH = "/embeddings/multimodal"

    async def embed(self, texts: list[str]) -> EmbeddingResponse:
        if not texts:
            return EmbeddingResponse(model=self.model_id, embeddings=[], usage=Usage())

        base_url = self._get_base_url()
        endpoint = base_url if base_url.endswith(self.PATH) else base_url + self.PATH
        headers = await get_llm_client_headers(
            {"Authorization": f"Bearer {self.api_key}"} if self.api_key else None
        )

        async def embed_one(
            client: httpx2.AsyncClient, text: str
        ) -> tuple[list[float], int]:
            payload: dict[str, Any] = {
                "model": self.model_id,
                "input": [{"type": "text", "text": text}],
            }
            if self.dimensions is not None:
                payload["dimensions"] = self.dimensions
            if instructions := self.config.get("instructions"):
                payload["instructions"] = instructions
            response = await client.post(endpoint, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            embedding = data["data"]["embedding"]
            usage = data.get("usage") or {}
            return embedding, usage.get("total_tokens") or usage.get("prompt_tokens", 0)

        embeddings = []
        tokens = 0
        async with httpx2.AsyncClient(
            timeout=DEFAULT_EMBEDDING_REQUEST_TIMEOUT
        ) as client:
            for offset in range(0, len(texts), 5):
                batch = await asyncio.gather(
                    *(embed_one(client, text) for text in texts[offset : offset + 5]),
                    return_exceptions=True,
                )
                for result in batch:
                    if isinstance(result, BaseException):
                        raise result
                    embedding, total_tokens = result
                    embeddings.append(embedding)
                    tokens += total_tokens
        return EmbeddingResponse(
            model=self.model_id,
            embeddings=embeddings,
            usage=Usage(prompt_tokens=tokens, total_tokens=tokens),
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

    if provider_enum == ModelProvider.VOLCENGINE:
        base_url = (model_config.base_url or "").strip().rstrip("/")
        config = model_config.config or {}
        default_url = get_effective_model_base_url(
            provider_enum, ModelType.EMBEDDING, None
        )
        if (
            config.get("embedding_api") == "multimodal"
            or base_url.endswith(VolcengineMultimodalEmbeddingAdapter.PATH)
            or (
                model_config.model_id.startswith("doubao-embedding-vision")
                and config.get("embedding_api") != "openai"
                and (not base_url or base_url == default_url)
            )
        ):
            return VolcengineMultimodalEmbeddingAdapter(model_config)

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
