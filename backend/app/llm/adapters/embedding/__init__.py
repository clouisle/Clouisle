"""
Embedding 适配器
"""

from .adapter import (
    AzureOpenAIEmbeddingAdapter,
    BaseEmbeddingAdapter,
    GoogleEmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
    create_embedding_adapter,
)

__all__ = [
    "create_embedding_adapter",
    "BaseEmbeddingAdapter",
    "OpenAICompatibleEmbeddingAdapter",
    "AzureOpenAIEmbeddingAdapter",
    "GoogleEmbeddingAdapter",
]
