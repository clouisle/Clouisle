from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.llm.adapters.chat.anthropic_adapter import (
    AnthropicAdapter,
    _append_system_text,
    _block_dict,
    _content_text,
    _image_media_type,
    _replayable_provider_parts,
)
from app.llm.errors import InvalidRequestError
from app.llm.types import (
    AudioContent,
    ContentPart,
    ContentType,
    FileContent,
    FinishReason,
    FunctionCall,
    ImageContent,
    Message,
    MessageRole,
    StopReason,
    ToolCall,
)


def _adapter(
    model_id: str = "claude-sonnet-4-6",
    *,
    api_version: str | None = None,
    max_tokens: int | None = 4096,
    temperature: float | None = None,
    top_p: float | None = None,
    thinking: object = None,
    reasoning_effort: str | None = None,
    config: dict | None = None,
) -> AnthropicAdapter:
    cfg = dict(config or {})
    if api_version:
        cfg["anthropic_version"] = api_version
    if thinking is not None:
        cfg["thinking"] = thinking
    if reasoning_effort is not None:
        cfg["reasoning_effort"] = reasoning_effort
    default_params: dict = {}
    if max_tokens is not None:
        default_params["max_tokens"] = max_tokens
    if temperature is not None:
        default_params["temperature"] = temperature
    if top_p is not None:
        default_params["top_p"] = top_p
    if thinking is not None:
        default_params["thinking"] = thinking
    if reasoning_effort is not None:
        default_params["reasoning_effort"] = reasoning_effort
    return AnthropicAdapter(
        SimpleNamespace(
            id="cfg-1",
            provider="anthropic",
            model_id=model_id,
            api_key="sk-fake",
            base_url=None,
            config=cfg,
            default_params=default_params,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            presence_penalty=None,
            frequency_penalty=None,
            thinking=thinking,
            reasoning_effort=reasoning_effort,
            extra_body={},
        )
    )


def test_anthropic_helper_edge_cases():
    class DumpTypeErr:
        def model_dump(self, **_kwargs):
            if _kwargs:
                raise TypeError("unexpected kw")
            return {"type": "text", "text": "hi"}

    class PlainObj:
        type = "text"
        text = "plain"

    assert _block_dict({"type": "text", "text": "a"}) == {"type": "text", "text": "a"}
    assert _block_dict(DumpTypeErr()) == {"type": "text", "text": "hi"}
    assert _block_dict(PlainObj()) == {"type": "text", "text": "plain"}
    assert _block_dict(SimpleNamespace()) is None

    assert _content_text("raw") == "raw"
    assert _content_text(123) == ""
    assert (
        _content_text(["s1", {"text": "s2"}, SimpleNamespace(text="s3"), {"text": ""}])
        == "s1\ns2\ns3"
    )

    assert _image_media_type("image/jpg") == "image/jpeg"
    with pytest.raises(InvalidRequestError):
        _image_media_type("image/bmp")

    assert _replayable_provider_parts([]) is None
    assert _replayable_provider_parts(["bad"]) is None
    assert _replayable_provider_parts([{"type": "unknown"}]) is None
    assert _replayable_provider_parts([{"type": "text", "text": 123}]) is None
    assert _replayable_provider_parts([{"type": "thinking"}]) is None
    assert _replayable_provider_parts([{"type": "redacted_thinking"}]) is None
    assert _replayable_provider_parts([{"type": "tool_use", "id": "1"}]) is None
    assert (
        _replayable_provider_parts(
            [{"type": "tool_use", "id": "1", "name": "f", "input": "bad"}]
        )
        is None
    )
    assert _replayable_provider_parts(
        [{"type": "text", "text": "ok"}, {"type": "redacted_thinking", "data": "x"}]
    )

    assert _append_system_text(None, "inst") == "inst"
    assert _append_system_text("sys", "inst") == "sys\n\ninst"
    assert _append_system_text([{"type": "text", "text": "s"}], "inst") == [
        {"type": "text", "text": "s"},
        {"type": "text", "text": "inst"},
    ]
    assert _append_system_text(42, "inst") == 42


def test_anthropic_convert_messages_and_media_parts():
    adapter = _adapter()

    # Unsupported audio/video raise InvalidRequestError
    with pytest.raises(InvalidRequestError):
        adapter._content_part_block(
            ContentPart(
                type=ContentType.AUDIO, audio=AudioContent(url="https://x/a.mp3")
            )
        )
    assert (
        adapter._content_part_block(
            ContentPart(
                type=ContentType.IMAGE, image=ImageContent(url="https://x/i.png")
            )
        )["source"]["type"]
        == "url"
    )
    assert adapter._content_part_block(SimpleNamespace(type="other")) is None
    assert (
        adapter._content_part_block(ContentPart(type=ContentType.IMAGE, image=None))
        is None
    )
    assert (
        adapter._content_part_block(
            ContentPart(type=ContentType.IMAGE, image=ImageContent())
        )
        is None
    )

    # _file_block error & pdf branches
    with pytest.raises(InvalidRequestError):
        adapter._file_block(None)
    assert (
        adapter._file_block(
            FileContent(extracted_text="body", filename="a.txt", mime_type="text/plain")
        )["type"]
        == "text"
    )
    assert (
        adapter._file_block(
            FileContent(base64="JVBERg==", mime_type="application/pdf; charset=utf-8")
        )["type"]
        == "document"
    )
    with pytest.raises(InvalidRequestError):
        adapter._file_block(FileContent(mime_type="application/zip"))

    # _convert_messages: dict user parts, list assistant content, bad json tool args,
    # non-dict json tool args, tool_result with dict & object parts
    system, msgs = adapter._convert_messages(
        [
            Message(role=MessageRole.SYSTEM, content="sys"),
            Message(
                role=MessageRole.ASSISTANT,
                content=[ContentPart(type=ContentType.TEXT, text="part1")],
                tool_calls=[
                    ToolCall(
                        id="t1", function=FunctionCall(name="f1", arguments="{bad")
                    ),
                    ToolCall(id="t2", function=FunctionCall(name="f2", arguments="[]")),
                ],
            ),
            Message(
                role=MessageRole.TOOL,
                tool_call_id="t1",
                content=[
                    ContentPart(type=ContentType.TEXT, text="res1"),
                    ContentPart(
                        type=ContentType.IMAGE,
                        image=ImageContent(url="https://x/img.png"),
                    ),
                ],
            ),
            SimpleNamespace(
                role=MessageRole.TOOL,
                tool_call_id="t2",
                content=[
                    {"text": "res2"},
                    {
                        "type": "image",
                        "source": {"type": "url", "url": "https://x/2.png"},
                    },
                ],
            ),
            SimpleNamespace(
                role=MessageRole.USER,
                content=[{"type": "text", "text": "follow"}],
            ),
        ],
        thinking_active=False,
    )
    assert system == "sys"
    assert len(msgs) == 3
    assert msgs[0]["content"][1]["input"] == {}
    assert msgs[0]["content"][2]["input"] == {}
    assert len(msgs[1]["content"]) == 2
    assert msgs[2]["content"] == [{"type": "text", "text": "follow"}]

    assert adapter._tool_result_content(SimpleNamespace(content=123)) == ""


def test_anthropic_thinking_and_structured_output_validation():
    a = _adapter("claude-sonnet-4-6")
    assert a._validate_effort(None) is None
    with pytest.raises(InvalidRequestError):
        a._validate_effort("ultra")
    assert a._validate_display(None) is None
    with pytest.raises(InvalidRequestError):
        a._validate_display("verbose")

    # _thinking_budget errors
    assert a._thinking_budget(None, 2000, False) == 1999
    with pytest.raises(InvalidRequestError):
        a._thinking_budget(True, 4096, False)
    with pytest.raises(InvalidRequestError):
        a._thinking_budget("not-int", 4096, False)
    with pytest.raises(InvalidRequestError):
        a._thinking_budget(512, 4096, False)
    with pytest.raises(InvalidRequestError):
        a._thinking_budget(4096, 4096, False)

    # Thinking modes across model versions
    with pytest.raises(InvalidRequestError):
        a._thinking_request_config({"thinking": 123}, 4096)
    with pytest.raises(InvalidRequestError):
        a._thinking_request_config({"thinking": "unknown_mode"}, 4096)
    assert a._thinking_request_config({"thinking": "disabled"}, 4096) == (
        {"type": "disabled"},
        None,
    )
    assert a._thinking_request_config({"thinking": {"enabled": False}}, 4096) == (
        {"type": "disabled"},
        None,
    )
    assert _adapter("claude-sonnet-5-5")._thinking_request_config(
        {"thinking": False}, 4096
    ) == ({"type": "between_tools"}, None)
    assert _adapter("claude-opus-5-5")._thinking_request_config(
        {"thinking": False}, 4096
    ) == ({"type": "adaptive", "display": "omitted"}, "low")
    with pytest.raises(InvalidRequestError):
        _adapter("claude-sonnet-4-7")._thinking_request_config(
            {"thinking": {"type": "enabled"}}, 4096
        )
    with pytest.raises(InvalidRequestError):
        _adapter("claude-sonnet-4-5")._thinking_request_config(
            {"thinking": {"type": "adaptive"}}, 4096
        )
    with pytest.raises(InvalidRequestError):
        _adapter("claude-sonnet-4-6")._thinking_request_config(
            {"thinking": {"type": "adaptive", "budget_tokens": 2048}}, 4096
        )
    with pytest.raises(InvalidRequestError):
        _adapter("claude-sonnet-4-6")._thinking_request_config(
            {"thinking": {"type": "between_tools"}, "reasoning_effort": "max"}, 4096
        )
    cfg, eff = _adapter("claude-sonnet-4-6")._thinking_request_config(
        {
            "thinking": {"type": "adaptive", "display": "omitted"},
            "reasoning_effort": "high",
        },
        4096,
    )
    assert cfg == {"type": "adaptive", "display": "omitted"} and eff == "high"

    # Legacy enabled auto-maps to adaptive on 4.7+ when not passed via kwargs
    cfg_auto, _ = _adapter("claude-sonnet-4-7", thinking=True)._thinking_request_config(
        {}, 4096
    )
    assert cfg_auto == {"type": "adaptive"}

    # Structured output validation errors
    with pytest.raises(InvalidRequestError):
        a._structured_output_config("bad")
    with pytest.raises(InvalidRequestError):
        a._structured_output_config({"type": "text"})
    with pytest.raises(InvalidRequestError):
        a._structured_output_config(
            {"type": "json_schema", "json_schema": {"schema": "bad"}}
        )

    # _request_params: legacy sampling with top_p + json_object + effort
    legacy = _adapter(
        "claude-sonnet-4-5",
        api_version="2023-06-01",
        top_p=0.5,
    )
    params = legacy._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        {"response_format": {"type": "json_object"}, "reasoning_effort": "low"},
    )
    assert params["top_p"] == 0.5
    assert params["output_config"] == {"effort": "low"}

    # _request_params: legacy thinking top_p clamp
    params_th = legacy._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        {"thinking": {"type": "enabled", "budget_tokens": 1024}},
    )
    assert params_th["top_p"] == 0.95


def test_anthropic_response_parsing_and_stream_edge_cases():
    a = _adapter()
    assert a._tool_arguments(None) == "{}"
    assert a._tool_arguments("[]") is None
    assert a._tool_arguments("{bad") is None
    assert a._tool_arguments(123) is None

    parts = a._response_provider_parts(
        SimpleNamespace(
            content=[
                SimpleNamespace(),
                {"type": "thinking", "thinking": "no sig"},
                {"type": "redacted_thinking"},
                {"type": "tool_use", "id": "1", "name": "f", "input": "{bad"},
                {"type": "tool_use", "id": "2", "name": "f", "input": None},
                {"type": "tool_use", "id": "3", "name": "f", "input": "[]"},
            ]
        )
    )
    assert parts == [{"type": "tool_use", "id": "2", "name": "f", "input": {}}]

    assert a._map_finish_reason("max_tokens") == FinishReason.LENGTH
    assert a._map_finish_reason("end_turn") == FinishReason.STOP
    assert a._map_finish_reason("other") == FinishReason.STOP
    assert a._refusal_raw({"category": "safety"}) == "refusal:safety"

    assert a._parse_tool_input("") == ("{}", {})
    assert a._parse_tool_input("bad") == (None, None)
    assert a._parse_tool_input("[]") == (None, None)

    c, r, tcs = a._extract_response(
        SimpleNamespace(
            content=[
                {"type": "text", "text": "hello"},
                {"type": "thinking", "thinking": "hmm", "signature": "s"},
                {"type": "tool_use", "id": "", "name": "f", "input": {}},
            ]
        )
    )
    assert c == "hello" and r == "hmm" and tcs is None


@pytest.mark.anyio
async def test_anthropic_stream_error_and_incomplete_paths():
    a = _adapter()

    class FakeStreamCtx:
        def __init__(self, events):
            self._events = events

        async def __aenter__(self):
            async def _gen():
                for e in self._events:
                    yield e

            return _gen()

        async def __aexit__(self, *_args):
            return False

    def _mock_client(events):
        return SimpleNamespace(
            messages=SimpleNamespace(stream=lambda **_kwargs: FakeStreamCtx(events)),
            close=AsyncMock(),
        )

    # Stream ends without message_stop -> incomplete error
    a._client = lambda _headers=None: _mock_client(  # type: ignore[method-assign]
        [
            {"type": "content_block_start", "content_block": {"type": "thinking"}},
            {
                "type": "content_block_delta",
                "delta": {"type": "thinking_delta", "thinking": "t"},
            },
            {"type": "content_block_stop"},
        ]
    )
    chunks = [
        c async for c in a.chat_stream([Message(role=MessageRole.USER, content="hi")])
    ]
    assert chunks[-1].finish_reason == FinishReason.ERROR

    # Stream with invalid tool input & duplicate block start
    a._client = lambda _headers=None: _mock_client(  # type: ignore[method-assign]
        [
            {
                "type": "content_block_start",
                "content_block": {"type": "tool_use", "id": "t1", "name": "fn"},
            },
            {
                "type": "content_block_delta",
                "delta": {"type": "input_json_delta", "partial_json": "{bad"},
            },
            {"type": "content_block_stop"},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
            {"type": "message_stop"},
        ]
    )
    chunks2 = [
        c async for c in a.chat_stream([Message(role=MessageRole.USER, content="hi")])
    ]
    assert chunks2[-1].finish_reason == FinishReason.ERROR
    assert chunks2[-1].stop_details.raw == "invalid_tool_input"

    # Stream with pause_turn preserves provider_parts
    a._client = lambda _headers=None: _mock_client(  # type: ignore[method-assign]
        [
            {
                "type": "content_block_start",
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "part"},
            },
            {"type": "content_block_stop"},
            {"type": "message_delta", "delta": {"stop_reason": "pause_turn"}},
            {"type": "message_stop"},
        ]
    )
    chunks3 = [
        c async for c in a.chat_stream([Message(role=MessageRole.USER, content="hi")])
    ]
    assert chunks3[-1].stop_details.reason == StopReason.PAUSE_TURN
    assert chunks3[-1].provider_parts is not None
