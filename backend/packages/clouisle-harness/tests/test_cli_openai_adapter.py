"""Official OpenAI adapter: streamed tool accumulation, usage and overflow."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import openai  # noqa: F401
except ImportError:  # pragma: no cover - bare core environment
    openai = None

from clouisle_harness.errors import ConfigurationError, ContextOverflowError
from clouisle_harness.types import (
    ContentPart,
    FinishReason,
    Message,
    ModelRequest,
    ToolCall,
    Usage,
)


def _delta(**kwargs):
    defaults = {"content": None, "reasoning_content": None, "tool_calls": None}
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _chunk(*, choices=None, usage=None):
    return SimpleNamespace(choices=list(choices or []), usage=usage)


def _choice(*, delta=None, finish_reason=None):
    return SimpleNamespace(delta=delta, finish_reason=finish_reason)


def _tool_delta(index, *, call_id=None, name=None, arguments=None):
    function = None
    if name is not None or arguments is not None:
        function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=call_id, function=function)


class _FakeCompletions:
    def __init__(self, *, stream_chunks=None, response=None, error=None):
        self.stream_chunks = stream_chunks or []
        self.response = response
        self.error = error
        self.requests: list[dict] = []

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.error is not None:
            raise self.error
        if kwargs.get("stream"):
            return _AsyncIter(self.stream_chunks)
        return self.response


class _AsyncIter:
    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)

    def close(self):
        self.closed = True


class _OverflowError(Exception):
    status_code = 400


def _adapter(completions: _FakeCompletions):
    from clouisle_harness.adapters.openai import OpenAIModelAdapter

    adapter = OpenAIModelAdapter(model="test-model", api_key="test")
    adapter.client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions),
        max_retries=0,
    )
    return adapter


@unittest.skipIf(openai is None, "openai extra is not installed")
class OpenAIStreamTests(unittest.IsolatedAsyncioTestCase):
    def _request(self, text="hello") -> ModelRequest:
        return ModelRequest(
            messages=[Message(role="user", content=text)],
            tools=(),
            max_output_tokens=128,
        )

    async def test_interleaved_tool_arguments_and_trailing_usage(self) -> None:
        chunks = [
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            tool_calls=[
                                _tool_delta(0, call_id="a", name="read_file"),
                                _tool_delta(1, call_id="b", name="write_file"),
                            ]
                        )
                    )
                ]
            ),
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            tool_calls=[
                                _tool_delta(0, arguments='{"pa'),
                                _tool_delta(1, arguments='{"path":'),
                            ]
                        )
                    )
                ]
            ),
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            tool_calls=[
                                _tool_delta(0, arguments='th": "a"}'),
                                _tool_delta(1, arguments=' "b"}'),
                            ]
                        )
                    )
                ]
            ),
            _chunk(
                choices=[_choice(delta=_delta(), finish_reason="tool_calls")],
            ),
            _chunk(
                usage=SimpleNamespace(
                    prompt_tokens=11, completion_tokens=4, total_tokens=15
                )
            ),
        ]
        completions = _FakeCompletions(stream_chunks=chunks)
        adapter = _adapter(completions)
        starts: list[ToolCall] = []
        completed: list[ToolCall] = []
        usage: Usage | None = None
        async for chunk in adapter.stream(self._request()):
            if chunk.tool_call_starts:
                starts.extend(chunk.tool_call_starts)
            if chunk.tool_calls:
                completed = list(chunk.tool_calls)
            if chunk.usage is not None:
                usage = chunk.usage
        self.assertEqual([call.name for call in starts], ["read_file", "write_file"])
        self.assertEqual([call.id for call in completed], ["a", "b"])
        self.assertEqual(
            [json.loads(call.arguments) for call in completed],
            [{"path": "a"}, {"path": "b"}],
        )
        self.assertEqual(usage.prompt_tokens, 11)
        self.assertEqual(usage.completion_tokens, 4)
        self.assertEqual(
            completions.requests[0]["stream_options"], {"include_usage": True}
        )

    async def test_length_finish_does_not_dispatch_incomplete_tool_calls(self) -> None:
        chunks = [
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            tool_calls=[
                                _tool_delta(0, call_id="c1", name="read_file"),
                            ]
                        )
                    )
                ]
            ),
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(tool_calls=[_tool_delta(0, arguments='{"pa')]),
                        finish_reason="length",
                    )
                ]
            ),
        ]
        adapter = _adapter(_FakeCompletions(stream_chunks=chunks))
        seen = [chunk async for chunk in adapter.stream(self._request())]
        self.assertEqual(seen[-1].finish_reason, FinishReason.LENGTH)
        self.assertIsNone(seen[-1].tool_calls)

    async def test_stream_ending_without_finish_reason_after_tool_start_fails(
        self,
    ) -> None:
        from clouisle_harness.errors import HarnessError

        chunks = [
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            content="partial ",
                            tool_calls=[_tool_delta(0, call_id="c1", name="read_file")],
                        )
                    )
                ]
            )
        ]
        adapter = _adapter(_FakeCompletions(stream_chunks=chunks))
        with self.assertRaises(HarnessError):
            async for _item in adapter.stream(self._request()):
                pass

    async def test_usage_absence_stays_unknown_and_length_is_mapped(self) -> None:
        chunks = [
            _chunk(
                choices=[
                    _choice(delta=_delta(content="partial"), finish_reason="length")
                ]
            )
        ]
        completions = _FakeCompletions(stream_chunks=chunks)
        adapter = _adapter(completions)
        seen = []
        async for chunk in adapter.stream(self._request()):
            seen.append(chunk)
        self.assertIsNone(seen[-1].usage)
        self.assertEqual(seen[-1].finish_reason, FinishReason.LENGTH)
        self.assertEqual(seen[-1].content, "partial")

    async def test_empty_stream_yields_nothing(self) -> None:
        adapter = _adapter(_FakeCompletions(stream_chunks=[]))
        chunks = [chunk async for chunk in adapter.stream(self._request())]
        self.assertEqual(chunks, [])

    async def test_input_window_rejection_maps_to_context_overflow(self) -> None:
        completions = _FakeCompletions(
            error=_OverflowError(
                "This model's maximum context length is 4096 tokens; "
                "your messages resulted in 8192"
            )
        )
        adapter = _adapter(completions)
        with self.assertRaises(ContextOverflowError) as caught:
            async for _chunk in adapter.stream(self._request()):
                pass
        self.assertTrue(caught.exception.retryable)

    async def test_media_request_fails_before_the_provider_call(self) -> None:
        completions = _FakeCompletions()
        adapter = _adapter(completions)
        request = ModelRequest(
            messages=[
                Message(
                    role="user",
                    content=[
                        ContentPart(
                            type="image", image={"url": "https://example.test/x.png"}
                        )
                    ],
                )
            ],
            tools=(),
        )
        with self.assertRaises(ConfigurationError):
            async for _chunk in adapter.stream(request):
                pass
        self.assertEqual(completions.requests, [])


@unittest.skipIf(openai is None, "openai extra is not installed")
class OpenAIGapTests(unittest.IsolatedAsyncioTestCase):
    def _request(self):
        return ModelRequest(messages=[Message(role="user", content="hi")], tools=())

    async def test_usage_only_chunk_and_null_delta(self) -> None:
        chunks = [
            _chunk(
                usage=SimpleNamespace(
                    prompt_tokens=2, completion_tokens=1, total_tokens=3
                )
            ),
            _chunk(choices=[_choice(delta=None, finish_reason=None)]),
            _chunk(choices=[_choice(delta=_delta(), finish_reason="length")]),
        ]
        adapter = _adapter(_FakeCompletions(stream_chunks=chunks))
        seen = [chunk async for chunk in adapter.stream(self._request())]
        self.assertEqual(seen[0].usage.prompt_tokens, 2)
        self.assertIsNone(seen[1].content)
        self.assertEqual(seen[2].finish_reason, FinishReason.LENGTH)

    async def test_tool_delta_without_id_gets_a_synthetic_final_id(self) -> None:
        chunks = [
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            tool_calls=[
                                _tool_delta(0, name="lookup"),
                                _tool_delta(1),
                            ]
                        )
                    )
                ]
            ),
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(tool_calls=[_tool_delta(0, arguments='{"q": 1}')]),
                        finish_reason="tool_calls",
                    )
                ]
            ),
        ]
        adapter = _adapter(_FakeCompletions(stream_chunks=chunks))
        starts = []
        completed = []
        async for chunk in adapter.stream(self._request()):
            if chunk.tool_call_starts:
                starts.extend(chunk.tool_call_starts)
            if chunk.tool_calls:
                completed = list(chunk.tool_calls)
        # Without a provider id the call is never announced early.
        self.assertEqual(starts, [])
        self.assertEqual(completed[0].name, "lookup")
        self.assertTrue(completed[0].id.startswith("call_local_"))
        self.assertEqual(completed[0].arguments, '{"q": 1}')

    async def test_stream_close_variants_do_not_mask_output(self) -> None:
        class CloseRaises:
            def __init__(self, chunks):
                self.chunks = list(chunks)

            def __aiter__(self):
                return self

            async def __anext__(self):
                if not self.chunks:
                    raise StopAsyncIteration
                return self.chunks.pop(0)

            def close(self):
                raise RuntimeError("close down")

        class AcloseRaises(CloseRaises):
            close = None

            async def aclose(self):
                raise RuntimeError("aclose down")

        for stream_type in (CloseRaises, AcloseRaises):
            completions = _FakeCompletions()
            completions.create = self._create_factory(
                stream_type(
                    [
                        _chunk(
                            choices=[
                                _choice(
                                    delta=_delta(content="ok"), finish_reason="stop"
                                )
                            ]
                        )
                    ]
                )
            )
            adapter = _adapter(completions)
            chunks = [chunk async for chunk in adapter.stream(self._request())]
            self.assertEqual(chunks[0].content, "ok")

    @staticmethod
    def _create_factory(stream):
        async def create(**kwargs):
            return stream

        return create

    async def test_non_overflow_errors_keep_their_type(self) -> None:
        class ServerError(Exception):
            status_code = 500

        adapter = _adapter(
            _FakeCompletions(error=ServerError("maximum context length"))
        )
        with self.assertRaises(ServerError):
            async for _chunk in adapter.stream(self._request()):
                pass
        with self.assertRaises(ServerError):
            await adapter.complete(self._request())

    async def test_bad_request_without_overflow_marker_propagates(self) -> None:
        import httpx2

        request = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
        response = httpx2.Response(400, request=request)
        bad_request = openai.BadRequestError(
            "invalid parameter: temperature",
            response=response,
            body={"error": {"message": "invalid parameter: temperature"}},
        )
        adapter = _adapter(_FakeCompletions(error=bad_request))
        with self.assertRaises(openai.BadRequestError):
            async for _chunk in adapter.stream(self._request()):
                pass
        with self.assertRaises(openai.BadRequestError):
            await adapter.complete(self._request())

        overflow = openai.BadRequestError(
            "This model's maximum context length is 4096 tokens",
            response=response,
            body={"error": {"message": "maximum context length"}},
        )
        overflow_adapter = _adapter(_FakeCompletions(error=overflow))
        with self.assertRaises(ContextOverflowError):
            await overflow_adapter.complete(self._request())

    async def test_default_timeout_is_finite_and_explicit_override_preserved(
        self,
    ) -> None:
        from clouisle_harness.adapters.openai import (
            DEFAULT_TIMEOUT_SECONDS,
            OpenAIModelAdapter,
        )

        default_adapter = OpenAIModelAdapter(model="m", api_key="test")
        self.assertEqual(default_adapter.client.timeout, DEFAULT_TIMEOUT_SECONDS)
        custom_adapter = OpenAIModelAdapter(model="m", api_key="test", timeout=15.0)
        self.assertEqual(custom_adapter.client.timeout, 15.0)

    async def test_stop_details_normalizes_function_call_and_unknown_reasons(
        self,
    ) -> None:
        from clouisle_harness.types import StopReason

        chunks = [
            _chunk(
                choices=[
                    _choice(
                        delta=_delta(
                            tool_calls=[_tool_delta(0, call_id="c1", name="echo")]
                        ),
                        finish_reason="function_call",
                    )
                ]
            )
        ]
        stream_seen = [
            chunk
            async for chunk in _adapter(_FakeCompletions(stream_chunks=chunks)).stream(
                self._request()
            )
        ]
        self.assertEqual(stream_seen[0].finish_reason, FinishReason.TOOL_CALLS)
        self.assertEqual(stream_seen[0].stop_details.reason, StopReason.TOOL_CALLS)
        self.assertEqual(stream_seen[0].stop_details.raw, "function_call")

        response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok", tool_calls=None),
                    finish_reason="vendor_custom",
                )
            ],
            usage=None,
        )
        reply = await _adapter(_FakeCompletions(response=response)).complete(
            self._request()
        )
        self.assertEqual(reply.stop_details.reason, StopReason.OTHER)
        self.assertEqual(reply.stop_details.raw, "vendor_custom")

    async def test_message_payload_variants(self) -> None:
        from clouisle_harness.adapters.openai import _to_openai_messages

        messages = [
            Message(role="tool", content=[], tool_call_id="c"),
            Message(
                role="tool",
                content=[ContentPart(type="text", text="ok")],
                tool_call_id="c2",
            ),
            Message(role="user", content=None, name="named"),
            Message(
                role="assistant",
                content=[ContentPart(type="text", text="answer")],
                name="ignored",
                tool_calls=[ToolCall(id="t", name="f", arguments="{}")],
            ),
            Message(
                role="user",
                content=[ContentPart(type="text", text="")],
            ),
        ]
        payload = _to_openai_messages(messages)
        self.assertEqual(payload[0]["content"], "")
        self.assertEqual(payload[1]["content"], "ok")
        self.assertEqual(payload[2]["name"], "named")
        self.assertNotIn("name", payload[3])
        self.assertEqual(payload[3]["content"], "answer")
        self.assertEqual(payload[3]["tool_calls"][0]["id"], "t")
        self.assertEqual(payload[4]["content"], [])
        with self.assertRaises(ConfigurationError):
            _to_openai_messages(
                [
                    Message(
                        role="tool",
                        content=[ContentPart(type="image", image={"url": "https://x"})],
                        tool_call_id="c3",
                    )
                ]
            )

    async def test_usage_details_and_zero_counts(self) -> None:
        from clouisle_harness.adapters.openai import _usage_from

        details = SimpleNamespace(cached_tokens=4)
        usage = SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=2,
            total_tokens=12,
            prompt_tokens_details=details,
        )
        mapped = _usage_from(usage)
        self.assertEqual(mapped.cache_read_tokens, 4)
        self.assertEqual(mapped.total_input_tokens, 10)
        zero = SimpleNamespace(prompt_tokens=0, completion_tokens=0, total_tokens=0)
        self.assertIsNone(_usage_from(zero))
        self.assertIsNone(_usage_from(None))

    async def test_complete_without_choices(self) -> None:
        response = SimpleNamespace(choices=[], usage=None)
        adapter = _adapter(_FakeCompletions(response=response))
        reply = await adapter.complete(self._request())
        self.assertIsNone(reply.content)


@unittest.skipIf(openai is None, "openai extra is not installed")
class OpenAICompleteTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_maps_tool_calls_and_content_filter(self) -> None:
        message = SimpleNamespace(
            content=None,
            reasoning_content="thinking",
            tool_calls=[
                SimpleNamespace(
                    id="t1",
                    function=SimpleNamespace(name="echo", arguments='{"text":"x"}'),
                )
            ],
        )
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="content_filter")],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=1, total_tokens=4),
        )
        completions = _FakeCompletions(response=response)
        adapter = _adapter(completions)
        reply = await adapter.complete(
            ModelRequest(messages=[Message(role="user", content="hi")], tools=())
        )
        self.assertEqual(reply.finish_reason, FinishReason.CONTENT_FILTER)
        self.assertEqual(reply.reasoning_content, "thinking")
        self.assertEqual(reply.tool_calls[0].id, "t1")
        self.assertEqual(reply.usage.prompt_tokens, 3)

    async def test_complete_overflow_error_is_classified(self) -> None:
        completions = _FakeCompletions(
            error=_OverflowError("prompt is too long: 9000 tokens")
        )
        adapter = _adapter(completions)
        with self.assertRaises(ContextOverflowError):
            await adapter.complete(
                ModelRequest(messages=[Message(role="user", content="hi")], tools=())
            )


if __name__ == "__main__":
    unittest.main()
