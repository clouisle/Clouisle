"""
Shared Pika API client for video adapters.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit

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
from app.models.model import ModelProvider, ModelType, get_effective_model_base_url


class PikaClient:
    """Thin async client for Pika video generation APIs."""

    def __init__(self, model_config: Any):
        self.model_config = model_config
        self.provider = "pika"
        self.model_id = model_config.model_id
        self.api_key = model_config.api_key
        self.config = getattr(model_config, "config", None) or {}
        base_url = get_effective_model_base_url(
            ModelProvider.PIKA,
            ModelType.TEXT_TO_VIDEO,
            model_config.base_url,
            self.model_id,
        )
        assert base_url is not None
        self.base_url = base_url.rstrip("/")
        self.media_jobs = self.config.get("api_format") == "media_jobs" or (
            urlsplit(self.base_url).hostname == "api.dev.pika.art"
        )
        self.timeout = float(self.config.get("timeout", 180))
        self.poll_interval = max(float(self.config.get("poll_interval_seconds", 5)), 1)
        self.task_timeout = max(float(self.config.get("task_timeout_seconds", 300)), 5)

    def _build_url(self, path: str) -> str:
        normalized = path if path.startswith("/") else f"/{path}"
        if self.base_url.endswith("/v1") and normalized.startswith("/v1/"):
            normalized = normalized[3:]
        return f"{self.base_url}{normalized}"

    def _headers(self) -> dict[str, str]:
        auth = (
            {"X-API-Key": str(self.api_key)}
            if self.media_jobs
            else {"Authorization": f"Bearer {self.api_key}"}
        )
        return build_llm_client_headers(
            {
                **auth,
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
                message=t("pika_request_timeout"),
                provider=self.provider,
                model=self.model_id,
            ) from exc
        except httpx2.RequestError as exc:
            raise ProviderError(
                message=f"Pika request failed: {exc}",
                provider=self.provider,
                model=self.model_id,
            ) from exc

        if response.status_code == 401:
            raise AuthenticationError(
                message=t("invalid_pika_api_key"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 404 and method.upper() == "GET":
            raise TaskNotFoundError(
                message=t("pika_generation_not_found"),
                task_id=path.rsplit("/", 1)[-1],
                provider=self.provider,
            )
        if response.status_code == 404:
            raise InvalidRequestError(
                message=t("pika_endpoint_not_found"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 429:
            raise RateLimitError(
                message=t("pika_rate_limit_exceeded"),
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
                or error_data.get("error")
                or response.text
                or t("pika_api_error")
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
        path = "/v1/media/jobs" if self.media_jobs else "/generate"
        return await self._request("GET", f"{path}/{generation_id}")

    async def wait_for_generation(self, generation_id: str) -> dict[str, Any]:
        elapsed = 0.0
        while elapsed <= self.task_timeout:
            generation = await self.get_generation(generation_id)
            status = str(generation.get("status", "")).lower()
            if status in {"finished", "completed", "failed", "cancelled"}:
                return generation

            await asyncio.sleep(self.poll_interval)
            elapsed += self.poll_interval

        raise ProviderError(
            message=t("pika_generation_polling_timed_out"),
            provider=self.provider,
            model=self.model_id,
        )
