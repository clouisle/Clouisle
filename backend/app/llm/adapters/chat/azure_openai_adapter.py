"""Azure OpenAI Chat Completions for v1 and existing dated deployments."""

from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

from app.llm.client_headers import get_llm_client_headers
from app.llm.errors import InvalidRequestError
from app.llm.types import Message, ToolDefinition

from .openai_adapter import OpenAIAdapter


class AzureOpenAIAdapter(OpenAIAdapter):
    def _chat_request_params(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        params = super()._chat_request_params(messages, tools, kwargs)
        deployment = self.get_effective_param("deployment_name")
        if deployment:
            params["model"] = deployment
        return params

    async def _client(self) -> Any:
        from openai import AsyncAzureOpenAI, AsyncOpenAI

        if not self.base_url:
            raise InvalidRequestError(message="Azure OpenAI requires an endpoint")

        endpoint = urlsplit(self.base_url)
        path = endpoint.path.rstrip("/")
        query = parse_qs(endpoint.query)
        version = (
            self.get_effective_param("api_version")
            or query.get("api-version", [None])[0]
        )
        client_options = {
            "api_key": self.api_key,
            "timeout": self.http_timeout,
            "default_headers": await get_llm_client_headers(),
        }
        if path.endswith("/v1"):
            return AsyncOpenAI(base_url=self.base_url, **client_options)
        if (
            version and version not in {"v1", "preview"}
        ) or "/openai/deployments/" in path:
            legacy_path = path if "/openai" in path else f"{path}/openai"
            legacy_url = urlunsplit(endpoint._replace(path=legacy_path, query=""))
            return AsyncAzureOpenAI(
                base_url=legacy_url,
                api_version=version or "2024-10-21",
                **client_options,
            )

        # Preserve configured path prefixes such as a third-party /v1 proxy.
        if not path or path == "/openai":
            endpoint = endpoint._replace(path="/openai/v1/")
        return AsyncOpenAI(base_url=urlunsplit(endpoint), **client_options)

    def _sampling_params(self, effort: str | None) -> dict[str, Any]:
        # Azure deployment names can be arbitrary. An explicit reasoning effort
        # is also a reliable indication that reasoning sampling limits apply.
        if effort and effort != "none":
            return {}
        return super()._sampling_params(effort)
