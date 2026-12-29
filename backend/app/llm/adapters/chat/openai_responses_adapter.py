"""Stateless Responses API adapter used by the product Harness."""

import uuid
from collections.abc import AsyncIterator
from hashlib import sha256
from typing import Any

from app.llm.errors import InvalidRequestError
from app.llm.types import (
    ChatResponse,
    ChatStreamChunk,
    ContentPart,
    ContentType,
    FinishReason,
    Message,
    MessageRole,
    StopDetails,
    StopReason,
    ToolCall,
    ToolDefinition,
    Usage,
)

from .openai_adapter import OpenAIAdapter


def _field(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else getattr(value, key, None)


def _item_data(item: Any) -> dict[str, Any]:
    return (
        dict(item)
        if isinstance(item, dict)
        else item.model_dump(mode="json", exclude_none=True)
    )


class OpenAIResponsesAdapter(OpenAIAdapter):
    """Preserve ordered native output, including opaque reasoning and phase."""

    DEFAULT_BASE_URL = "https://api.openai.com/v1"
    _PART_TYPE = "responses_output"
    _REPLAYABLE_ITEMS = {"reasoning", "message", "function_call"}

    @property
    def _replay_scope(self) -> list[str]:
        endpoint = (self.base_url or self.DEFAULT_BASE_URL).rstrip("/")
        return [
            str(getattr(self.model_config, "provider", "openai_responses")),
            str(getattr(self.model_config, "id", "")),
            self.model_id,
            sha256(endpoint.encode()).hexdigest(),
        ]

    @staticmethod
    def _file_input(part: ContentPart) -> dict[str, Any]:
        file = part.file
        if file is None or file.asset_ref:
            raise InvalidRequestError(message="File payload is missing or unresolved")
        if file.extracted_text is not None and not (file.base64 or file.url):
            return {"type": "input_text", "text": file.extracted_text}
        if file.base64 and file.mime_type == "application/pdf":
            return {
                "type": "input_file",
                "filename": file.filename or "document.pdf",
                "file_data": f"data:application/pdf;base64,{file.base64}",
            }
        raise InvalidRequestError(
            message="Responses file input requires a resolved PDF"
        )

    def _input_content(self, message: Message) -> str | list[dict[str, Any]]:
        if not isinstance(message.content, list):
            return message.content or ""
        parts = []
        for part in message.content:
            if part.type == ContentType.FILE:
                parts.append(self._file_input(part))
            elif part.type == ContentType.TEXT:
                parts.append({"type": "input_text", "text": part.text or ""})
            else:
                # Use the same resolved image URL/MIME validation as Chat Completions.
                chat_part = self._convert_messages(
                    [message.model_copy(update={"content": [part]})]
                )[0]["content"][0]
                parts.append(
                    {
                        "type": "input_image",
                        "image_url": chat_part["image_url"]["url"],
                        "detail": "auto",
                    }
                )
        return parts

    def _replay(self, message: Message) -> list[dict[str, Any]]:
        items = [
            part["item"]
            for part in message.provider_parts or ()
            if part.get("type") == self._PART_TYPE
            and part.get("scope") == self._replay_scope
            and isinstance(part.get("item"), dict)
            and part["item"].get("type") in self._REPLAYABLE_ITEMS
        ]
        # A saved or trimmed turn may have only a subset of its tool calls.
        # In that case replay the normalized history so there are no orphan calls.
        recorded = {
            item["call_id"] for item in items if item["type"] == "function_call"
        }
        if recorded != {call.id for call in message.tool_calls or ()}:
            return []
        return items

    def _response_input(self, messages: list[Message]) -> list[dict[str, Any]]:
        items = []
        for message in messages:
            if message.role == MessageRole.ASSISTANT:
                replay = self._replay(message)
                if replay:
                    items.extend(replay)
                    continue
            content = self._input_content(message)
            if message.role == MessageRole.TOOL:
                if not message.tool_call_id:
                    raise InvalidRequestError(
                        message="Responses tool output requires a call ID"
                    )
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.tool_call_id,
                        "output": content,
                    }
                )
                continue
            if content or not message.tool_calls:
                items.append({"role": message.role.value, "content": content})
            items.extend(
                {
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                }
                for call in message.tool_calls or ()
            )
        return items

    def _response_reasoning(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        effort = self._reasoning_effort(kwargs)
        default = {"effort": effort} if effort is not None else {}
        configured = self.extra_body.get("reasoning")
        reasoning = (
            {**configured, **default} if isinstance(configured, dict) else default
        )
        thinking = self.get_effective_thinking(**kwargs)
        disabled = thinking is False or (
            isinstance(thinking, dict)
            and (thinking.get("enabled") is False or thinking.get("type") == "disabled")
        )
        effort = reasoning.get("effort")
        if effort is not None and effort != "none" and not disabled:
            reasoning.setdefault("summary", "auto")
        return reasoning

    def _response_params(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None,
        kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        reasoning = self._response_reasoning(kwargs)
        params: dict[str, Any] = {
            "model": self.model_id,
            "input": self._response_input(messages),
            "store": False,
            **self._sampling_params(reasoning.get("effort")),
        }
        configured_include = self.extra_body.get("include")
        include = configured_include if isinstance(configured_include, list) else []
        params["include"] = list(
            dict.fromkeys(
                [
                    *(item for item in include if isinstance(item, str)),
                    "reasoning.encrypted_content",
                ]
            )
        )
        if reasoning:
            params["reasoning"] = reasoning
        if self.max_tokens is not None:
            params["max_output_tokens"] = self.max_tokens
        if tools:
            params["tools"] = [
                {
                    "type": "function",
                    "name": tool.function.name,
                    "description": tool.function.description or "",
                    "parameters": tool.function.parameters,
                    "strict": bool(tool.function.strict),
                }
                for tool in tools
            ]
            choice = kwargs.get("tool_choice")
            if choice is not None:
                if isinstance(choice, dict) and choice.get("type") == "function":
                    choice = {"type": "function", "name": choice["function"]["name"]}
                params["tool_choice"] = choice
        response_format = kwargs.get("response_format")
        if response_format:
            if response_format.get("type") == "json_schema":
                response_format = {
                    **response_format["json_schema"],
                    "type": "json_schema",
                }
            params["text"] = {"format": response_format}

        reserved = {
            "input",
            "store",
            "previous_response_id",
            "conversation",
            "reasoning",
            "reasoning_effort",
        }
        extra = {
            key: value
            for key, value in self.get_passthrough_body().items()
            if key not in reserved and key not in params
        }
        params["extra_body"] = extra or None
        return params

    def _function_call(self, item: Any) -> ToolCall:
        call_id = _field(item, "call_id")
        name = _field(item, "name")
        if not call_id or not name:
            raise InvalidRequestError(
                message="Responses function call is missing its call ID or name"
            )
        return self.create_tool_call(call_id, name, _field(item, "arguments") or "")

    @staticmethod
    def _response_usage(response: Any) -> Usage | None:
        usage = _field(response, "usage")
        if usage is None:
            return None
        prompt = _field(usage, "input_tokens") or 0
        completion = _field(usage, "output_tokens") or 0
        details = _field(usage, "input_tokens_details")
        return Usage(
            prompt_tokens=prompt,
            completion_tokens=completion,
            total_tokens=_field(usage, "total_tokens") or prompt + completion,
            cache_read_tokens=_field(details, "cached_tokens") or 0,
            total_input_tokens=prompt,
        )

    def _result(self, response: Any) -> dict[str, Any]:
        status = _field(response, "status")
        parts = []
        text = []
        reasoning = []
        calls = []
        refused = False
        for item in _field(response, "output") or ():
            item_type = _field(item, "type")
            if status == "completed" and item_type in self._REPLAYABLE_ITEMS:
                parts.append(
                    {
                        "type": self._PART_TYPE,
                        "scope": self._replay_scope,
                        "item": _item_data(item),
                    }
                )
            if item_type == "function_call" and status == "completed":
                calls.append(self._function_call(item))
            elif item_type == "message":
                for part in _field(item, "content") or ():
                    if _field(part, "type") == "refusal":
                        refused = True
                        text.append(_field(part, "refusal") or "")
                    elif _field(part, "type") == "output_text":
                        text.append(_field(part, "text") or "")
            elif item_type == "reasoning":
                reasoning.extend(
                    _field(part, "text") or "" for part in _field(item, "summary") or ()
                )

        if status == "completed":
            finish = (
                FinishReason.TOOL_CALLS
                if calls
                else (FinishReason.CONTENT_FILTER if refused else FinishReason.STOP)
            )
            raw_reason = status
        elif status == "incomplete":
            raw_reason = (
                _field(_field(response, "incomplete_details"), "reason") or status
            )
            finish = {
                "max_output_tokens": FinishReason.LENGTH,
                "content_filter": FinishReason.CONTENT_FILTER,
            }.get(raw_reason, FinishReason.ERROR)
        else:
            raw_reason = (
                _field(_field(response, "error"), "code") or status or "unknown"
            )
            finish = FinishReason.ERROR

        reason = (
            StopReason.OTHER
            if finish == FinishReason.ERROR
            else StopReason(finish.value)
        )
        return {
            "content": "".join(text) or None,
            "reasoning_content": "\n".join(reasoning) or None,
            "tool_calls": calls or None,
            "provider_parts": parts or None,
            "finish_reason": finish,
            "stop_details": StopDetails(reason=reason, raw=raw_reason),
            "response_id": _field(response, "id"),
            "usage": self._response_usage(response),
        }

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        params = self._response_params(messages, tools, kwargs)
        client = await self._client()
        try:
            response = await client.responses.create(**params)
            return self.create_response(**self._result(response))
        finally:
            await client.close()

    async def chat_stream(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamChunk]:
        params = self._response_params(messages, tools, kwargs)
        client = await self._client()
        response_id = str(uuid.uuid4())
        try:
            stream = await client.responses.create(**params, stream=True)
            async for event in stream:
                event_type = event.type
                if event_type == "error":
                    yield self.create_stream_chunk(
                        response_id=response_id,
                        finish_reason=FinishReason.ERROR,
                        stop_details=StopDetails(
                            reason=StopReason.OTHER,
                            raw=_field(event, "code") or "provider_error",
                        ),
                    )
                    return
                if event_type in {
                    "response.completed",
                    "response.incomplete",
                    "response.failed",
                }:
                    result = self._result(event.response)
                    # Text and reasoning were emitted in their respective deltas.
                    result.pop("content")
                    result.pop("reasoning_content")
                    yield self.create_stream_chunk(**result)
                    return
                if event_type == "response.created":
                    response_id = event.response.id
                elif event_type in {
                    "response.output_text.delta",
                    "response.refusal.delta",
                }:
                    yield self.create_stream_chunk(
                        content=event.delta, response_id=response_id
                    )
                    continue
                elif event_type == "response.reasoning_summary_text.delta":
                    yield self.create_stream_chunk(
                        reasoning_content=event.delta, response_id=response_id
                    )
                    continue
                if (
                    event_type == "response.output_item.added"
                    and event.item.type == "function_call"
                ):
                    yield self.create_stream_chunk(
                        tool_call_starts=[self._function_call(event.item)],
                        tool_call_delta=True,
                        response_id=response_id,
                    )
                else:
                    yield self.create_stream_chunk(
                        response_id=response_id,
                        stream_activity=True,
                        tool_call_delta=event_type
                        == "response.function_call_arguments.delta",
                    )
            yield self.create_stream_chunk(
                response_id=response_id,
                finish_reason=FinishReason.ERROR,
                stop_details=StopDetails(
                    reason=StopReason.OTHER, raw="incomplete_stream"
                ),
            )
        finally:
            await client.close()
