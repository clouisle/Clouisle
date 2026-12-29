"""
Shared Kling API client for video adapters.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlencode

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


class KlingClient:
    """Thin async client for Kling AI video generation APIs."""

    def __init__(self, model_config: Any):
        self.model_config = model_config
        self.provider = "kling"
        self.model_id = model_config.model_id
        self.api_key = model_config.api_key
        self.config = getattr(model_config, "config", None) or {}
        base_url = get_effective_model_base_url(
            ModelProvider.KLING,
            ModelType.TEXT_TO_VIDEO,
            model_config.base_url,
            self.model_id,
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
                message=t("kling_request_timeout"),
                provider=self.provider,
                model=self.model_id,
            ) from exc
        except httpx2.RequestError as exc:
            raise ProviderError(
                message=f"Kling request failed: {exc}",
                provider=self.provider,
                model=self.model_id,
            ) from exc

        if response.status_code == 401:
            raise AuthenticationError(
                message=t("invalid_kling_api_key"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 404 and method.upper() == "GET":
            raise TaskNotFoundError(
                message=t("kling_task_not_found"),
                task_id=path.rsplit("/", 1)[-1],
                provider=self.provider,
            )
        if response.status_code == 404:
            raise InvalidRequestError(
                message=t("kling_endpoint_not_found"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 429:
            raise RateLimitError(
                message=t("kling_rate_limit_exceeded"),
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
                or t("kling_api_error")
            )
            raise ProviderError(
                message=message,
                status_code=response.status_code,
                provider=self.provider,
                model=self.model_id,
            )

        data = response.json()
        if data.get("code", 0) not in {0, "0"}:
            raise ProviderError(
                message=data.get("message") or t("kling_api_error"),
                provider=self.provider,
                model=self.model_id,
            )
        return data

    async def create_task(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", path, json=payload)

    async def get_task(
        self,
        task_id: str,
        *,
        task_type: str = "text2video",
    ) -> dict[str, Any]:
        return await self._request("GET", f"/v1/videos/{task_type}/{task_id}")

    async def get_media_task(self, task_id: str) -> dict[str, Any]:
        result = await self._request(
            "GET", f"/tasks?{urlencode({'task_ids': task_id})}"
        )
        tasks = result.get("data")
        if isinstance(tasks, list):
            for task in tasks:
                if isinstance(task, dict) and str(task.get("id")) == task_id:
                    return task
        raise TaskNotFoundError(
            message=t("kling_task_not_found"), task_id=task_id, provider=self.provider
        )

    async def wait_for_task(self, task_id: str) -> dict[str, Any]:
        elapsed = 0.0
        while elapsed <= self.task_timeout:
            task = await self.get_task(task_id)
            status = str(task.get("task_status", "")).lower()
            if status in {"succeed", "failed"}:
                return task

            await asyncio.sleep(self.poll_interval)
            elapsed += self.poll_interval

        raise ProviderError(
            message=t("kling_task_polling_timed_out"),
            provider=self.provider,
            model=self.model_id,
        )
