"""
OCR adapter base class and shared HTTP error mapping.
"""

from abc import ABC, abstractmethod
from typing import Any

import httpx2

from app.llm.errors import (
    AuthenticationError,
    InsufficientQuotaError,
    InvalidRequestError,
    LLMError,
    ProviderError,
    RateLimitError,
)
from app.llm.types import OCRRequest, OCRResponse


def provider_value(model_config: Any) -> str:
    """Read the provider identifier off a model config or ORM model."""
    provider = getattr(model_config, "provider", None)
    if provider is None:
        return ""
    if hasattr(provider, "value"):
        return str(provider.value)
    return str(provider)


def error_message(response: httpx2.Response, provider: str) -> str:
    """Extract a human-readable error message from a provider error body."""
    try:
        payload = response.json()
    except ValueError:
        return f"{provider} request failed with status {response.status_code}"

    if isinstance(payload, dict):
        detail = payload.get("detail") or payload.get("message") or payload.get("error")
        if isinstance(detail, str):
            if detail.strip():
                return detail.strip()
        elif detail is not None:
            return str(detail)
    return f"{provider} request failed with status {response.status_code}"


def map_http_error(
    exc: httpx2.HTTPStatusError, provider: str | None, model: str | None
) -> LLMError:
    """Map an HTTP status to the shared LLM error hierarchy."""
    status = exc.response.status_code
    label = provider or "OCR"
    message = error_message(exc.response, label)

    if status == 401:
        return AuthenticationError(message=message, provider=provider, model=model)
    if status == 402:
        return InsufficientQuotaError(message=message, provider=provider, model=model)
    if status == 429:
        return RateLimitError(message=message, provider=provider, model=model)
    if status in (400, 422):
        return InvalidRequestError(message=message, provider=provider, model=model)
    return ProviderError(
        message=message, status_code=status, provider=provider, model=model
    )


class BaseOCRAdapter(ABC):
    """文字识别模型适配器基类

    ``SUPPORTED_FEATURES`` names the optional ``OCRRequest`` fields this wire
    format can honour. ``recognize`` rejects anything outside it before any
    network work, so a provider that cannot select pages fails here instead of
    silently recognizing the whole document.
    """

    SUPPORTED_FEATURES: frozenset[str] = frozenset()

    def __init__(self, model_config: Any):
        self.model_config = model_config

    async def recognize(self, request: OCRRequest, **kwargs: Any) -> OCRResponse:
        """识别图像或文档中的文字，按页返回结果。"""
        self._reject_unsupported_features(request)
        return await self._recognize(request, **kwargs)

    def _reject_unsupported_features(self, request: OCRRequest) -> None:
        """Fail a request that asks for something this wire format cannot do."""
        unsupported = [
            name
            for name, requested in (
                ("pages", bool(request.pages)),
                ("include_blocks", request.include_blocks),
            )
            if requested and name not in self.SUPPORTED_FEATURES
        ]
        if not unsupported:
            return
        provider = provider_value(self.model_config) or None
        raise InvalidRequestError(
            message=(
                f"{provider or 'OCR'} OCR cannot honour these request fields: "
                f"{', '.join(unsupported)}"
            ),
            field=unsupported[0],
            provider=provider,
            model=request.model or getattr(self.model_config, "model_id", None),
        )

    def _parse_http_response(
        self, response: httpx2.Response, request: OCRRequest
    ) -> OCRResponse:
        """Map invalid successful responses without masking request errors."""
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("unexpected response body")
            return self._parse_response(data, request)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ProviderError(
                message="Invalid OCR provider response",
                provider=provider_value(self.model_config) or None,
                model=request.model or getattr(self.model_config, "model_id", None),
            ) from exc

    @abstractmethod
    def _parse_response(self, data: dict[str, Any], request: OCRRequest) -> OCRResponse:
        raise NotImplementedError

    @abstractmethod
    async def _recognize(self, request: OCRRequest, **kwargs: Any) -> OCRResponse:
        raise NotImplementedError
