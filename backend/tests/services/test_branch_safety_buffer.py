from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment

from app.llm.adapters.chat.gemini_adapter import GeminiAdapter
from app.llm.types import FinishReason, FunctionCall, Message, MessageRole, ToolCall
from app.schemas.response import BusinessError
from app.services import colsland_bot_doc_edit as doc_edit
from app.services import colsland_bot_extended_tools as ext_tools
from app.services import tool_discovery as td


def _gemini() -> GeminiAdapter:
    return GeminiAdapter(
        SimpleNamespace(
            id="g-buf",
            provider="google",
            model_id="gemini-2.5-flash",
            api_key="gk-fake",
            base_url=None,
            config={},
            default_params={},
            max_tokens=None,
            temperature=None,
            top_p=None,
            presence_penalty=None,
            frequency_penalty=None,
            thinking=None,
            reasoning_effort=None,
            extra_body={},
        )
    )


@pytest.mark.anyio
async def test_tool_discovery_buffer_branches():
    # _parameter_metadata: non-mapping property, list type, non-list required
    ordered, required, types = td._parameter_metadata(
        {
            "properties": {
                "bad": "not-a-dict",
                "union_field": {"type": ["string", "null"]},
                "num": {"type": "integer"},
            },
            "required": "not-a-list",
        }
    )
    assert ordered == ["bad", "union_field", "num"]
    assert required == []
    assert types == {"union_field": "string|null", "num": "integer"}
    assert td._parameter_metadata({"properties": "bad"}) == ([], [], {})

    # _expand_lazy: missing loader returns ([], None); skips core/discovery/empty names
    state = td.ToolDiscoveryState(
        catalog={},
        core_names=frozenset({"core_tool"}),
        meta_tools=[],
        lazy_loaders={
            "mcp_server_x": AsyncMock(
                return_value=[
                    {"type": "function", "function": {"name": ""}},
                    {"type": "function", "function": {"name": "core_tool"}},
                    {
                        "type": "function",
                        "function": {
                            "name": "mcp_server_x_echo",
                            "description": "Echo input",
                            "parameters": {
                                "type": "object",
                                "properties": {"msg": {"type": "string"}},
                                "required": ["msg"],
                            },
                        },
                    },
                ]
            )
        },
        lazy_prefix_loaders={"mcp_server_x_": "mcp_server_x"},
        entry_factory=lambda s: s,
    )
    assert await state._expand_lazy("missing_placeholder") == ([], None)
    added, err = await state._expand_lazy("mcp_server_x")
    assert err is None and added == ["mcp_server_x_echo"]

    # _load with an already-loaded expanded tool under lazy_auto_load_limit
    state.loaded.append("mcp_server_x_echo")
    res = json.loads(await state._load({"names": ["mcp_server_x"]}))
    assert "already visible" in res["note"]

    # _load with a lazy server exceeding auto_load_limit returns expanded_servers
    state.lazy_auto_load_limit = 0
    res2 = json.loads(await state._load({"names": ["mcp_server_x"]}))
    assert "mcp_server_x" in res2["expanded_servers"]

    # _load handles failing lazy loader gracefully
    state.lazy_loaders["mcp_server_fail"] = AsyncMock(
        side_effect=RuntimeError("mcp down")
    )
    res3 = json.loads(await state._load({"names": ["mcp_server_fail"]}))
    assert "mcp_server_fail" in res3["failed"]


def test_doc_edit_buffer_branches():
    # extract_referenced_asset_ids: non-dict block, non-dict op, nested blocks, duplicates
    ids = doc_edit.extract_referenced_asset_ids(
        blocks=[
            "skip",
            {"asset_id": "  a1  "},
            {"asset_id": "a1"},
            {"asset_id": "   "},
        ],
        operations=[
            "skip-op",
            {"op": "update", "asset_id": "a2", "blocks": [{"asset_id": "a3"}, "x"]},
            {"op": "append", "blocks": "not-a-list"},
        ],
    )
    assert ids == ["a1", "a2", "a3"]

    # _resolve_updated_text validation & replace branches
    with pytest.raises(BusinessError):
        doc_edit._resolve_updated_text("hi", {"replace": "x"})
    with pytest.raises(BusinessError):
        doc_edit._resolve_updated_text("hi", {"replace_all_matches": True})
    with pytest.raises(BusinessError):
        doc_edit._resolve_updated_text("hi", {"find": ""})
    with pytest.raises(BusinessError):
        doc_edit._resolve_updated_text("hi", {"find": "hi", "replace": 123})
    with pytest.raises(BusinessError):
        doc_edit._resolve_updated_text(
            "hi", {"find": "hi", "replace": "yo", "replace_all_matches": "yes"}
        )
    with pytest.raises(BusinessError):
        doc_edit._resolve_updated_text("hi", {"find": "missing", "replace": "yo"})
    assert doc_edit._resolve_updated_text("hi hi", {"find": "hi", "replace": None}) == (
        True,
        " hi",
    )
    assert doc_edit._resolve_updated_text(
        "hi hi", {"find": "hi", "replace": "yo", "replace_all_matches": True}
    ) == (True, "yo yo")
    assert doc_edit._resolve_updated_text(
        "hi hi", {"find": "hi", "replace": "yo", "replace_all_matches": False}
    ) == (True, "yo hi")

    # _find_yjs_block skips non-blockContainer and finds nested block inside blockGroup
    ydoc = Doc()
    root = ydoc.get("document-store", type=XmlFragment)
    with ydoc.transaction():
        group = XmlElement("blockGroup")
        root.children.append(group)
        group.children.append(XmlElement("paragraph"))
        outer = XmlElement("blockContainer", attributes={"id": "outer"})
        group.children.append(outer)
        nested_group = XmlElement("blockGroup")
        outer.children.append(nested_group)
        target = XmlElement("blockContainer", attributes={"id": "inner"})
        nested_group.children.append(target)
    found = doc_edit._find_yjs_block(group, "inner")
    assert found is not None and found[2].attributes.get("id") == "inner"
    assert doc_edit._find_yjs_block(group, "nope") is None


def test_gemini_adapter_buffer_branches():
    g = _gemini()

    # _content_text non-list, str, object, dict, empty
    assert g._content_text("hello") == "hello"
    assert g._content_text(123) == ""
    assert (
        g._content_text(
            [SimpleNamespace(text="obj"), {"text": "dict"}, {"text": ""}, "skip"]
        )
        == "obj\ndict"
    )

    # _convert_messages: bad JSON tool args & non-dict JSON tool args + thought_signature
    _sys, contents = g._convert_messages(
        [
            Message(
                role=MessageRole.ASSISTANT,
                content=None,
                tool_calls=[
                    ToolCall(
                        id="c1",
                        function=FunctionCall(name="fn1", arguments="{bad"),
                    ),
                    ToolCall(
                        id="c2",
                        function=FunctionCall(name="fn2", arguments="[1,2]"),
                        thought_signature="sig-abc",
                    ),
                ],
            )
        ]
    )
    parts = contents[0]["parts"]
    assert parts[0]["function_call"]["args"] == {}
    assert parts[1]["function_call"]["args"] == {}
    assert parts[1]["thought_signature"] == "sig-abc"

    # _response_finish: block_reason with empty finish_reason or STOP -> CONTENT_FILTER
    fr1, _ = g._response_finish(
        SimpleNamespace(
            candidates=[],
            prompt_feedback=SimpleNamespace(block_reason="SAFETY"),
        )
    )
    assert fr1 is FinishReason.CONTENT_FILTER
    fr2, _ = g._response_finish(
        SimpleNamespace(
            candidates=[SimpleNamespace(finish_reason="STOP")],
            prompt_feedback=SimpleNamespace(block_reason="SAFETY"),
        )
    )
    assert fr2 is FinishReason.CONTENT_FILTER


@pytest.mark.anyio
async def test_extended_tools_owned_api_key_branches():
    ctx = SimpleNamespace(user=SimpleNamespace(id=uuid4()))
    other_key = SimpleNamespace(id=uuid4(), user_id=uuid4())
    with (
        patch.object(ext_tools.APIKey, "get_or_none", new=AsyncMock(return_value=None)),
        pytest.raises(BusinessError),
    ):
        await ext_tools._load_owned_api_key({"api_key_id": str(uuid4())}, ctx)
    with (
        patch.object(
            ext_tools.APIKey, "get_or_none", new=AsyncMock(return_value=other_key)
        ),
        pytest.raises(BusinessError),
    ):
        await ext_tools._load_owned_api_key({"api_key_id": str(other_key.id)}, ctx)
    own_key = SimpleNamespace(id=uuid4(), user_id=ctx.user.id)
    with patch.object(
        ext_tools.APIKey, "get_or_none", new=AsyncMock(return_value=own_key)
    ):
        assert (
            await ext_tools._load_owned_api_key({"api_key_id": str(own_key.id)}, ctx)
            is own_key
        )
