"""
Shared Luma API client for image/video adapters.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx2

from app.core.i18n import t
from app.llm.client_headers import build_llm_client_headers, get_llm_client_headers
from app.llm.errors import (
    AuthenticationError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
    TaskNotFoundError,
)
from app.llm.types import ImageContent
from app.models.model import ModelProvider, ModelType, get_effective_model_base_url

from .media_utils import image_content_to_data_uri, parse_image_data_url


def luma_output_url(generation: dict[str, Any]) -> str | None:
    outputs = generation.get("output")
    if isinstance(outputs, list):
        for output in outputs:
            if isinstance(output, dict) and isinstance(output.get("url"), str):
                return output["url"]
    return None


def luma_image_reference(image: ImageContent, model_id: str) -> dict[str, str]:
    value = image_content_to_data_uri(
        image, provider="luma", model=model_id, field_name="images"
    )
    parsed = parse_image_data_url(value)
    if parsed is not None:
        data, image_format = parsed
        mime_type = (
            "image/jpeg" if image_format == "jpg" else f"image/{image_format or 'png'}"
        )
        return {"data": data, "media_type": mime_type}
    return {"url": value}


class LumaClient:
    """Thin async client for Luma Dream Machine generation APIs."""

    def __init__(self, model_config: Any):
        self.model_config = model_config
        self.provider = "luma"
        self.model_id = model_config.model_id
        self.api_key = model_config.api_key
        self.config = getattr(model_config, "config", None) or {}
        self.agents_api = self.model_id.lower() in {"uni-1", "uni-1-max", "ray-3.2"}
        model_type = (
            ModelType.TEXT_TO_VIDEO
            if self.model_id.lower().startswith("ray-")
            else ModelType.TEXT_TO_IMAGE
        )
        base_url = get_effective_model_base_url(
            ModelProvider.LUMA, model_type, model_config.base_url, self.model_id
        )
        assert base_url is not None
        self.base_url = base_url.rstrip("/")
        self.timeout = float(self.config.get("timeout", 180))
        self.poll_interval = max(float(self.config.get("poll_interval_seconds", 5)), 1)
        self.task_timeout = max(float(self.config.get("task_timeout_seconds", 300)), 5)

    def _build_url(self, path: str) -> str:
        normalized = path if path.startswith("/") else f"/{path}"
        if self.base_url.endswith("/v1") and normalized.startswith("/v1/"):
            normalized = normalized[3:]
        return f"{self.base_url}{normalized}"

    def _headers(self) -> dict[str, str]:
        return build_llm_client_headers(
            {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with httpx2.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(
                    method,
                    self._build_url(path),
                    json=json,
                    headers=await get_llm_client_headers(self._headers()),
                )
        except httpx2.TimeoutException as exc:
            raise ProviderError(
                message=t("luma_request_timeout"),
                provider=self.provider,
                model=self.model_id,
            ) from exc
        except httpx2.RequestError as exc:
            raise ProviderError(
                message=f"Luma request failed: {exc}",
                provider=self.provider,
                model=self.model_id,
            ) from exc

        if response.status_code == 401:
            raise AuthenticationError(
                message=t("invalid_luma_api_key"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 404 and method.upper() == "GET":
            raise TaskNotFoundError(
                message=t("luma_generation_not_found"),
                task_id=path.rsplit("/", 1)[-1],
                provider=self.provider,
            )
        if response.status_code == 404:
            raise InvalidRequestError(
                message=t("luma_endpoint_not_found"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 429:
            raise RateLimitError(
                message=t("luma_rate_limit_exceeded"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code >= 400:
            try:
                error_data = response.json()
            except ValueError:
                error_data = {}
            message = (
                error_data.get("message")
                or error_data.get("detail")
                or error_data.get("error")
                or response.text
                or t("luma_api_error")
            )
            raise ProviderError(
                message=message,
                status_code=response.status_code,
                provider=self.provider,
                model=self.model_id,
            )

        return response.json()

    async def create_generation(
        self, path: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._request("POST", path, json=payload)

    async def get_generation(self, generation_id: str) -> dict[str, Any]:
        prefix = "/v1" if self.agents_api else ""
        return await self._request("GET", f"{prefix}/generations/{generation_id}")

    async def wait_for_generation(self, generation_id: str) -> dict[str, Any]:
        elapsed = 0.0
        while elapsed <= self.task_timeout:
            generation = await self.get_generation(generation_id)
            state = str(generation.get("state", "")).lower()
            if state in {"completed", "failed", "cancelled", "canceled"}:
                return generation

            await asyncio.sleep(self.poll_interval)
            elapsed += self.poll_interval

        raise ProviderError(
            message=t("luma_generation_polling_timed_out"),
            provider=self.provider,
            model=self.model_id,
        )
