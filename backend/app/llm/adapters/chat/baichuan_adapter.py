"""Baichuan's OpenAI-compatible Chat Completions extensions."""

from typing import Any

from app.llm.errors import InvalidRequestError

from .openai_compatible_adapter import OpenAICompatibleAdapter


class BaichuanAdapter(OpenAICompatibleAdapter):
    """Apply the budget-based thinking contract of Baichuan-M2 and M3."""

    _BUDGET_MODELS = {"baichuan-m2", "baichuan-m3"}

    def __init__(self, model_config: Any):
        super().__init__(model_config, provider_hint="baichuan")

    def get_passthrough_body(self) -> dict[str, Any]:
        body = super().get_passthrough_body()
        if self.model_id.lower() in self._BUDGET_MODELS:
            body.pop("thinking", None)
            body.pop("reasoning_effort", None)
        return body

    def _provider_request_options(
        self, *, stream: bool, tools: list[dict] | None, **kwargs: Any
    ) -> dict[str, Any]:
        if self.model_id.lower() not in self._BUDGET_MODELS:
            return super()._provider_request_options(
                stream=stream, tools=tools, **kwargs
            )

        thinking = self.get_effective_thinking(**kwargs)
        if thinking is None:
            thinking = self.extra_body.get("thinking")
        if (
            not isinstance(thinking, dict)
            or thinking.get("type") == "disabled"
            or thinking.get("enabled") is False
        ):
            return {}

        budget = thinking.get("budget_tokens", thinking.get("budget"))
        if budget is None:
            return {}
        if (
            not isinstance(budget, int)
            or budget < 1024
            or (self.max_tokens is not None and budget >= self.max_tokens)
        ):
            raise InvalidRequestError(
                message="Baichuan thinking budget must be at least 1024 and lower than max_tokens"
            )
        return {"thinking": {"budget_tokens": budget}}
