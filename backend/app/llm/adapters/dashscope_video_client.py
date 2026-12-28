"""
Shared DashScope API client for video adapters (Wan/Qwen).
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


class DashScopeVideoClient:
    """Thin async client for DashScope video generation APIs."""

    def __init__(self, model_config: Any):
        self.model_config = model_config
        self.provider = "qwen"
        self.model_id = model_config.model_id
        self.api_key = model_config.api_key
        self.config = getattr(model_config, "config", None) or {}
        self.base_url = (
            get_effective_model_base_url(
                ModelProvider.QWEN, ModelType.TEXT_TO_VIDEO, model_config.base_url
            )
            or ""
        ).rstrip("/")
        endpoint = urlsplit(self.base_url)
        if (
            endpoint.hostname
            in {
                "dashscope.aliyuncs.com",
                "dashscope-intl.aliyuncs.com",
                "dashscope-us.aliyuncs.com",
            }
            and endpoint.path == "/compatible-mode/v1"
        ):
            self.base_url = endpoint._replace(path="/api/v1").geturl()
        self.timeout = float(self.config.get("timeout", 180))
        self.poll_interval = max(float(self.config.get("poll_interval_seconds", 5)), 1)
        self.task_timeout = max(float(self.config.get("task_timeout_seconds", 300)), 5)

    def _build_url(self, path: str) -> str:
        normalized = path if path.startswith("/") else f"/{path}"
        return f"{self.base_url}{normalized}"

    def _headers(self, *, async_mode: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if async_mode:
            headers["X-DashScope-Async"] = "enable"
        return build_llm_client_headers(headers)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        async_mode: bool = False,
    ) -> dict[str, Any]:
        try:
            async with httpx2.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(
                    method,
                    self._build_url(path),
                    json=json,
                    headers=await get_llm_client_headers(
                        self._headers(async_mode=async_mode)
                    ),
                )
        except httpx2.TimeoutException as exc:
            raise ProviderError(
                message=t("dashscope_request_timeout"),
                provider=self.provider,
                model=self.model_id,
            ) from exc
        except httpx2.RequestError as exc:
            raise ProviderError(
                message=f"DashScope request failed: {exc}",
                provider=self.provider,
                model=self.model_id,
            ) from exc

        if response.status_code == 401:
            raise AuthenticationError(
                message=t("invalid_dashscope_api_key"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 404 and method.upper() == "GET":
            raise TaskNotFoundError(
                message=t("dashscope_task_not_found"),
                task_id=path.rsplit("/", 1)[-1],
                provider=self.provider,
            )
        if response.status_code == 404:
            raise InvalidRequestError(
                message=t("dashscope_endpoint_not_found"),
                provider=self.provider,
                model=self.model_id,
            )
        if response.status_code == 429:
            raise RateLimitError(
                message=t("dashscope_rate_limit_exceeded"),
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
                or t("dashscope_api_error")
            )
            raise ProviderError(
                message=message,
                status_code=response.status_code,
                provider=self.provider,
                model=self.model_id,
            )

        return response.json()

    async def create_task(
        self,
        payload: dict[str, Any],
        *,
        path: str = "/services/aigc/video-generation/video-synthesis",
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            path,
            json=payload,
            async_mode=True,
        )

    async def get_task(self, task_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/tasks/{task_id}")

    async def wait_for_task(self, task_id: str) -> dict[str, Any]:
        elapsed = 0.0
        while elapsed <= self.task_timeout:
            task = await self.get_task(task_id)
            output = task.get("output", {})
            status = str(output.get("task_status", "")).upper()
            if status in {"SUCCEEDED", "FAILED", "CANCELED", "CANCELLED"}:
                return task

            await asyncio.sleep(self.poll_interval)
            elapsed += self.poll_interval

        raise ProviderError(
            message=t("dashscope_task_polling_timed_out"),
            provider=self.provider,
            model=self.model_id,
        )
