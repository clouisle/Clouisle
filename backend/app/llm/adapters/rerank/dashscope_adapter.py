"""Alibaba Model Studio native reranking for text inputs."""

from typing import Any
from urllib.parse import urlsplit

from app.llm.types import RerankResult

from .openai_compatible_adapter import OpenAICompatibleRerankAdapter

DASHSCOPE_RERANK_PATH = "/api/v1/services/rerank/text-rerank/text-rerank"
DASHSCOPE_RERANK_MODELS = frozenset(
    {
        "gte-rerank",
        "gte-rerank-v2",
        "qwen3-rerank",
        "qwen3-vl-rerank",
        "qwen3.7-text-rerank",
    }
)
DASHSCOPE_COMPATIBLE_RERANK_MODELS = frozenset(
    {"qwen3-rerank", "qwen3.7-text-rerank"}
)


class DashScopeRerankAdapter(OpenAICompatibleRerankAdapter):
    """Map the common text rerank request onto the selected DashScope wire format."""

    def _uses_compatible_endpoint(self) -> bool:
        base_url = self._base_url()
        return self.model_config.model_id in DASHSCOPE_COMPATIBLE_RERANK_MODELS and (
            base_url.endswith("/reranks") or base_url.endswith("/compatible-api/v1")
        )

    def _get_endpoint(self) -> str:
        base_url = self._base_url()
        if self._uses_compatible_endpoint():
            return (
                base_url
                if base_url.endswith("/reranks")
                else f"{base_url}/reranks"
            )
        url = urlsplit(base_url)
        return f"{url.scheme}://{url.netloc}{DASHSCOPE_RERANK_PATH}"

    def _build_payload(
        self, query: str, documents: list[str], top_n: int | None, **kwargs: Any
    ) -> dict[str, Any]:
        params = super()._build_payload(query, documents, top_n, **kwargs)
        instruct = params.get("instruction")
        options = {"return_documents": params["return_documents"]}
        if top_n is not None:
            options["top_n"] = top_n
        model = self.model_config.model_id
        if instruct and model != "gte-rerank" and model != "gte-rerank-v2":
            options["instruct"] = instruct
        if self._uses_compatible_endpoint():
            return {"model": model, "query": query, "documents": documents, **options}
        if model == "qwen3-vl-rerank":
            inputs = {
                "query": {"text": query},
                "documents": [{"text": document} for document in documents],
            }
        else:
            inputs = {"query": query, "documents": documents}
        return {"model": model, "input": inputs, "parameters": options}

    def _parse_results(self, data: dict[str, Any]) -> list[RerankResult]:
        return super()._parse_results(data.get("output") or data)
