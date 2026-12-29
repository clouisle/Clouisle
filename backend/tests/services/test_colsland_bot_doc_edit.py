from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from app.collab.bus import UPDATE_PREFIX, channel_for
from app.collab.mentions import DOCUMENT_FRAGMENT
from app.collab.schema import AGENT_MENTION_TAG
from app.schemas.response import BusinessError
from app.services.colsland_bot_doc_edit import (
    _apply_json_find_replace,
    _apply_yjs_attrs,
    _yjs_inline_text_chunks,
    apply_operations_to_json,
    apply_operations_to_yjs,
    broadcast_yjs_update,
    build_json_blocks,
    extract_block_metadata_from_json,
    extract_block_metadata_from_yjs,
    extract_referenced_asset_ids,
    normalize_block_inputs,
)
from app.services.document_agent import blocks_from_json, blocks_from_yjs


def test_normalize_and_build_json_blocks_all_types_and_errors():
    specs = normalize_block_inputs(
        blocks=[
            "plain string block",
            {"type": "heading", "level": 2, "text": "Title"},
            {"type": "bulletListItem", "text": "Bullet"},
            {"type": "numberedListItem", "text": "Numbered"},
            {"type": "checkListItem", "checked": True, "text": "Check"},
            {"type": "codeBlock", "language": "python", "text": "x = 1"},
            {"type": "quote", "text": None},
        ],
        paragraphs=["First paragraph"],
    )
    assert len(specs) == 8
    built = build_json_blocks(specs)
    assert built[0]["type"] == "paragraph"
    assert built[1]["type"] == "paragraph"
    assert built[2]["props"]["level"] == 2
    assert built[5]["props"]["checked"] is True
    assert built[6]["props"] == {"language": "python"}
    assert built[7]["content"] == []

    # Validation failures.
    for kwargs in (
        {"paragraphs": "not-a-list"},
        {"blocks": "not-a-list"},
        {"blocks": [123]},
        {"blocks": [{"type": "unknown", "text": "x"}]},
        {"blocks": [{"type": "paragraph", "text": 42}]},
        {"blocks": [{"type": "heading", "level": 4, "text": "x"}]},
        {"blocks": [{"type": "heading", "level": True, "text": "x"}]},
        {"blocks": [{"type": "checkListItem", "checked": "yes", "text": "x"}]},
        {"blocks": [{"type": "codeBlock", "language": 99, "text": "x"}]},
    ):
        with pytest.raises(BusinessError):
            normalize_block_inputs(**kwargs)

    # Codeblock None language normalizes to empty string.
    code_specs = normalize_block_inputs(
        blocks=[{"type": "codeBlock", "language": None, "text": "hi"}]
    )
    assert code_specs[0].language == ""


def test_apply_operations_to_json_full_lifecycle_and_nested_blocks():
    initial = [
        {
            "id": "b1",
            "type": "paragraph",
            "props": {},
            "content": [{"type": "text", "text": "Root 1", "styles": {}}],
            "children": [
                {
                    "id": "c1",
                    "type": "paragraph",
                    "props": {},
                    "content": "Child text",
                    "children": [],
                },
                {
                    "id": "c2",
                    "type": "paragraph",
                    "props": {},
                    "content": ["Plain string child"],
                    "children": [],
                },
                "non-dict-ignored",
            ],
        },
        {
            "id": "b2",
            "type": "heading",
            "props": {"level": 1},
            "content": [{"type": "text", "text": "Head", "styles": {}}],
            "children": [],
        },
    ]

    updated, applied = apply_operations_to_json(
        initial,
        [
            {
                "op": "insert_after",
                "target_block_id": "__start__",
                "paragraphs": ["Top"],
            },
            {
                "op": "insert_after",
                "target_block_id": "c1",
                "blocks": [{"type": "quote", "text": "After c1"}],
            },
            {"op": "update_block", "block_id": "c1", "text": "Child updated"},
            {
                "op": "update_block",
                "block_id": "c2",
                "type": "checkListItem",
                "checked": True,
            },
            {"op": "update_block", "block_id": "b2", "level": 3, "text": None},
            {
                "op": "append",
                "blocks": [
                    {"type": "codeBlock", "language": "ts", "text": "const a = 1"}
                ],
            },
            {"op": "delete_blocks", "block_ids": ["c2"]},
        ],
    )
    assert applied == 7
    assert updated[0]["content"][0]["text"] == "Top"
    assert updated[1]["children"][0]["content"][0]["text"] == "Child updated"
    assert updated[1]["children"][1]["type"] == "quote"
    assert updated[2]["props"]["level"] == 3
    assert updated[2]["content"] == []
    assert updated[-1]["type"] == "codeBlock"

    # Non-list content in existing block handled cleanly.
    weird, _ = apply_operations_to_json(
        [
            {
                "id": "w1",
                "type": "paragraph",
                "props": {},
                "content": None,
                "children": [],
            }
        ],
        [{"op": "update_block", "block_id": "w1", "type": "codeBlock"}],
    )
    assert weird[0]["type"] == "codeBlock"

    # replace_all works including clearing to empty.
    replaced, count = apply_operations_to_json(
        updated, [{"op": "replace_all", "paragraphs": ["Fresh"]}]
    )
    assert count == 1
    assert len(replaced) == 1
    assert replaced[0]["content"][0]["text"] == "Fresh"

    # Error branches.
    bad_cases = [
        [],
        "not-a-list",
        ["not-a-dict"],
        [{"op": "bogus"}],
        [{"op": "append", "blocks": []}],
        [{"op": "insert_after", "target_block_id": "", "paragraphs": ["x"]}],
        [{"op": "insert_after", "target_block_id": "missing", "paragraphs": ["x"]}],
        [{"op": "update_block", "block_id": "", "text": "x"}],
        [{"op": "update_block", "block_id": "missing", "text": "x"}],
        [{"op": "update_block", "block_id": "b1", "type": "invalid"}],
        [{"op": "update_block", "block_id": "b1", "text": 123}],
        [{"op": "delete_blocks", "block_ids": []}],
        [{"op": "delete_blocks", "block_ids": ["   "]}],
        [{"op": "delete_blocks", "block_ids": ["missing"]}],
    ]
    for ops in bad_cases:
        with pytest.raises(BusinessError):
            apply_operations_to_json(initial, ops)  # type: ignore[arg-type]


def test_apply_operations_to_yjs_full_lifecycle_and_errors():
    # Build initial Yjs state with a nested blockGroup and an empty container.
    delta_init, total_init, ops_init = apply_operations_to_yjs(
        b"",
        [
            {
                "op": "append",
                "blocks": [
                    {"type": "heading", "level": 2, "text": "H2"},
                    {"type": "paragraph", "text": "Body"},
                    {"type": "checkListItem", "checked": False, "text": "Todo"},
                    {"type": "codeBlock", "language": "sql", "text": "SELECT 1"},
                ],
            }
        ],
    )
    assert total_init == 4
    assert ops_init == 1
    parsed = blocks_from_yjs(delta_init)
    assert [b["type"] for b in parsed] == [
        "heading",
        "paragraph",
        "checkListItem",
        "codeBlock",
    ]
    h_id, p_id, chk_id, code_id = [b["id"] for b in parsed]

    # Add a nested child and an empty contentless container to verify recursion & fallback.
    doc = Doc()
    doc.apply_update(delta_init)
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    with doc.transaction():
        group = root.children[0]
        p_container = group.children[1]
        nested_group = XmlElement("blockGroup")
        p_container.children.append(nested_group)
        nested_block = XmlElement("blockContainer", attributes={"id": "nested-1"})
        nested_group.children.append(nested_block)
        nested_p = XmlElement("paragraph")
        nested_block.children.append(nested_p)
        empty_container = XmlElement("blockContainer", attributes={"id": "empty-1"})
        group.children.append(empty_container)
        bad_heading = XmlElement("blockContainer", attributes={"id": "bad-h"})
        group.children.append(bad_heading)
        bad_h_el = XmlElement("heading", attributes={"level": "NaN"})
        bad_heading.children.append(bad_h_el)
    seeded = doc.get_update()

    delta_edit, total_edit, ops_edit = apply_operations_to_yjs(
        seeded,
        [
            {
                "op": "insert_after",
                "target_block_id": "__start__",
                "paragraphs": ["Top"],
            },
            {
                "op": "insert_after",
                "target_block_id": "nested-1",
                "paragraphs": ["Nested 2"],
            },
            {"op": "update_block", "block_id": h_id, "text": "H2 edited"},
            {"op": "update_block", "block_id": chk_id, "checked": True},
            {"op": "update_block", "block_id": code_id, "text": "SELECT 2"},
            {"op": "update_block", "block_id": "empty-1", "text": "Filled"},
            {"op": "update_block", "block_id": "bad-h", "text": "Fixed level"},
            {"op": "update_block", "block_id": p_id, "text": None},
            {"op": "delete_blocks", "block_ids": ["nested-1"]},
        ],
    )
    assert ops_edit == 9
    doc.apply_update(delta_edit)
    after = blocks_from_yjs(doc.get_update())
    assert total_edit == len(after)
    by_id = {b["id"]: b for b in after}
    assert after[0]["text"] == "Top"
    assert by_id[h_id]["text"] == "H2 edited"
    assert by_id[h_id]["level"] == 2
    assert by_id[chk_id]["text"] == "[x] Todo"
    assert by_id[code_id]["text"] == "SELECT 2"
    assert by_id["empty-1"]["text"] == "Filled"
    assert by_id["bad-h"]["level"] == 1
    assert "nested-1" not in by_id

    # replace_all replaces all top-level blocks cleanly.
    delta_rep, total_rep, _ = apply_operations_to_yjs(
        doc.get_update(),
        [{"op": "replace_all", "blocks": [{"type": "quote", "text": "Only one"}]}],
    )
    assert total_rep == 1
    doc.apply_update(delta_rep)
    final = blocks_from_yjs(doc.get_update())
    assert len(final) == 1
    assert final[0]["text"] == "Only one"

    # Error branches.
    for ops in (
        [{"op": "insert_after", "target_block_id": "", "paragraphs": ["x"]}],
        [{"op": "insert_after", "target_block_id": "missing", "paragraphs": ["x"]}],
        [{"op": "update_block", "block_id": "", "text": "x"}],
        [{"op": "update_block", "block_id": "missing", "text": "x"}],
        [{"op": "update_block", "block_id": h_id, "type": "invalid"}],
        [{"op": "update_block", "block_id": h_id, "text": 123}],
        [{"op": "delete_blocks", "block_ids": ["missing"]}],
    ):
        with pytest.raises(BusinessError):
            apply_operations_to_yjs(seeded, ops)


@pytest.mark.anyio
async def test_broadcast_yjs_update_success_and_error_resilience():
    doc_id = uuid4()
    delta = b"\x01\x02\x03"

    fake_client = AsyncMock()
    with patch(
        "app.services.colsland_bot_doc_edit.redis.Redis",
        return_value=fake_client,
    ):
        assert await broadcast_yjs_update(doc_id, delta) is True
        fake_client.publish.assert_awaited_once()
        channel, payload = fake_client.publish.call_args.args
        assert channel == channel_for(doc_id)
        assert payload[16:17] == UPDATE_PREFIX
        assert payload[17:] == delta
        fake_client.aclose.assert_awaited_once()

    failing_client = AsyncMock()
    failing_client.publish.side_effect = ConnectionError("redis down")
    with patch(
        "app.services.colsland_bot_doc_edit.redis.Redis",
        return_value=failing_client,
    ):
        assert await broadcast_yjs_update(doc_id, delta) is False
        failing_client.aclose.assert_awaited_once()


def test_insert_before_unknown_fields_partial_replace_and_embed_blocks():
    # JSON: embed block, insert_before (block id & __end__), partial find/replace, strict unknown fields.
    base_specs = normalize_block_inputs(
        blocks=[
            {"type": "heading", "level": 1, "text": "《梅花引·荆溪阻雪》——宋代·蒋捷"},
            {"type": "paragraph", "text": "白鸥问我泊孤舟，是身留，是心留。"},
            {
                "type": "embed",
                "url": "https://baike.baidu.com/item/梅花引",
                "title": "百度百科",
            },
        ]
    )
    blocks = build_json_blocks(base_specs)
    assert blocks[2]["type"] == "embed"
    assert "content" not in blocks[2]
    assert blocks[2]["props"]["url"] == "https://baike.baidu.com/item/梅花引"
    h_id, p_id, e_id = [b["id"] for b in blocks]

    updated, count = apply_operations_to_json(
        blocks,
        [
            {
                "op": "insert_before",
                "target_block_id": p_id,
                "paragraphs": ["宋代·蒋捷"],
            },
            {
                "op": "insert_before",
                "target_block_id": "__end__",
                "paragraphs": ["注脚"],
            },
            {
                "op": "update_block",
                "block_id": h_id,
                "find": "——宋代·蒋捷",
                "replace": "",
            },
            {
                "op": "update_block",
                "block_id": p_id,
                "find": "留",
                "replace": "游",
                "replace_all_matches": True,
            },
            {"op": "update_block", "block_id": e_id, "title": "梅花引词条"},
        ],
    )
    assert count == 5
    # Existing block IDs preserved!
    assert updated[0]["id"] == h_id
    assert updated[0]["content"][0]["text"] == "《梅花引·荆溪阻雪》"
    assert updated[1]["content"][0]["text"] == "宋代·蒋捷"
    assert updated[2]["id"] == p_id
    assert updated[2]["content"][0]["text"] == "白鸥问我泊孤舟，是身游，是心游。"
    assert updated[3]["id"] == e_id
    assert updated[3]["props"]["title"] == "梅花引词条"
    assert updated[4]["content"][0]["text"] == "注脚"

    # Yjs: insert_before, find/replace, and embed round-trip.
    delta_init, total_init, _ = apply_operations_to_yjs(
        b"",
        [
            {
                "op": "append",
                "blocks": [
                    {"type": "heading", "level": 1, "text": "《梅花引》——宋代·蒋捷"},
                    {"type": "paragraph", "text": "正文"},
                    {
                        "type": "embed",
                        "url": "https://example.com/wiki",
                        "title": "百科",
                    },
                ],
            }
        ],
    )
    assert total_init == 3
    parsed = blocks_from_yjs(delta_init)
    yh_id, yp_id, ye_id = [b["id"] for b in parsed]
    delta_edit, total_edit, _ = apply_operations_to_yjs(
        delta_init,
        [
            {
                "op": "insert_before",
                "target_block_id": yp_id,
                "paragraphs": ["作者：蒋捷"],
            },
            {
                "op": "insert_before",
                "target_block_id": "__end__",
                "paragraphs": ["尾注"],
            },
            {
                "op": "update_block",
                "block_id": yh_id,
                "find": "——宋代·蒋捷",
                "replace": "",
            },
            {"op": "update_block", "block_id": ye_id, "title": "新标题"},
        ],
    )
    doc = Doc()
    doc.apply_update(delta_init)
    doc.apply_update(delta_edit)
    after = blocks_from_yjs(doc.get_update())
    assert total_edit == 5
    assert after[0]["id"] == yh_id
    assert after[0]["text"] == "《梅花引》"
    assert after[1]["text"] == "作者：蒋捷"
    assert after[2]["id"] == yp_id
    assert after[3]["id"] == ye_id
    assert after[3]["type"] == "embed"
    assert after[3]["text"] == "新标题 (https://example.com/wiki)"
    assert after[4]["text"] == "尾注"

    # Strict unknown fields & validation error details.
    with pytest.raises(BusinessError) as exc_info:
        apply_operations_to_json(
            blocks,
            [{"op": "append", "after_block_id": h_id, "paragraphs": ["wrong"]}],
        )
    assert exc_info.value.data["unknown_fields"] == ["after_block_id"]
    assert "allowed_fields" in exc_info.value.data

    for bad_op in (
        [{"op": "update_block", "block_id": h_id, "text": "x", "find": "y"}],
        [{"op": "update_block", "block_id": h_id, "replace": "y"}],
        [{"op": "update_block", "block_id": h_id, "replace_all_matches": True}],
        [{"op": "update_block", "block_id": h_id, "find": ""}],
        [{"op": "update_block", "block_id": h_id, "find": "《", "replace": 123}],
        [
            {
                "op": "update_block",
                "block_id": h_id,
                "find": "《",
                "replace_all_matches": "yes",
            }
        ],
        [{"op": "update_block", "block_id": h_id, "find": "不存在的词"}],
        [{"op": "insert_before", "target_block_id": "missing", "paragraphs": ["x"]}],
    ):
        with pytest.raises(BusinessError):
            apply_operations_to_json(blocks, bad_op)

    for bad_block in (
        {"type": "embed", "url": "javascript:alert(1)"},
        {"type": "embed", "url": ""},
        {"type": "embed", "url": "https://example.com", "title": 123},
        {"type": "paragraph", "text": "x", "extra_field": True},
    ):
        with pytest.raises(BusinessError):
            normalize_block_inputs(blocks=[bad_block])

    # Yjs insert_before missing target + embed None title.
    assert (
        normalize_block_inputs(
            blocks=[{"type": "embed", "url": "https://example.com", "title": None}]
        )[0].title
        == ""
    )
    with pytest.raises(BusinessError):
        apply_operations_to_yjs(
            delta_init,
            [
                {
                    "op": "insert_before",
                    "target_block_id": "missing",
                    "paragraphs": ["x"],
                }
            ],
        )


def test_media_and_table_blocks_json_and_yjs_round_trip():
    resolved = {
        "a-img": {
            "asset_id": "11111111-1111-1111-1111-111111111111",
            "url": "/api/v1/media/signed-img.png",
            "name": "diagram.png",
            "mime": "image/png",
        },
        "a-file": {
            "asset_id": "22222222-2222-2222-2222-222222222222",
            "url": "/api/v1/media/signed-doc.pdf",
            "name": "report.pdf",
            "mime": "application/pdf",
        },
    }
    raw_blocks = [
        {"type": "image", "asset_id": "a-img", "caption": "架构图"},
        {"type": "file", "asset_id": "a-file", "name": "季度报告.pdf"},
        {
            "type": "table",
            "rows": [["指标", "数值"], ["收入", "100"], ["成本"]],
            "header_row": True,
        },
    ]
    assert extract_referenced_asset_ids(
        blocks=raw_blocks,
        operations=[
            {"op": "update_block", "block_id": "b1", "asset_id": "a-img"},
            {"op": "append", "blocks": [{"type": "video", "asset_id": "a-vid"}]},
        ],
    ) == ["a-img", "a-file", "a-vid"]

    specs = normalize_block_inputs(blocks=raw_blocks, resolved_assets=resolved)
    json_blocks = build_json_blocks(specs)
    assert "content" not in json_blocks[0]
    assert json_blocks[0]["props"]["assetId"] == resolved["a-img"]["asset_id"]
    assert json_blocks[0]["props"]["caption"] == "架构图"
    assert json_blocks[1]["props"]["name"] == "季度报告.pdf"
    assert json_blocks[2]["content"]["type"] == "tableContent"
    assert json_blocks[2]["content"]["headerRows"] == 1
    # Ragged row padded to 2 columns.
    assert len(json_blocks[2]["content"]["rows"][2]["cells"]) == 2

    parsed_json = blocks_from_json(json_blocks)
    assert parsed_json[0]["text"] == "diagram.png — 架构图"
    assert parsed_json[2]["text"] == "| 指标 | 数值 |\n| 收入 | 100 |\n| 成本 |  |"

    # JSON update: caption-only on existing media, replace media asset, update table.
    img_id, file_id, tbl_id = [b["id"] for b in json_blocks]
    updated_json, _ = apply_operations_to_json(
        json_blocks,
        [
            {"op": "update_block", "block_id": img_id, "caption": "新图注"},
            {
                "op": "update_block",
                "block_id": file_id,
                "type": "image",
                "asset_id": "a-img",
            },
            {
                "op": "update_block",
                "block_id": tbl_id,
                "rows": [["A", "B"], ["1", "2"]],
                "header_row": False,
            },
        ],
        resolved_assets=resolved,
    )
    assert updated_json[0]["props"]["caption"] == "新图注"
    assert updated_json[1]["props"]["assetId"] == resolved["a-img"]["asset_id"]
    assert updated_json[2]["content"]["headerRows"] == 0

    # Yjs round-trip for image, file, and table.
    delta_init, total_init, _ = apply_operations_to_yjs(
        b"",
        [{"op": "append", "blocks": raw_blocks}],
        resolved_assets=resolved,
    )
    assert total_init == 3
    parsed_yjs = blocks_from_yjs(delta_init)
    assert parsed_yjs[0]["type"] == "image"
    assert parsed_yjs[0]["text"] == "diagram.png — 架构图"
    assert parsed_yjs[1]["text"] == "季度报告.pdf"
    assert parsed_yjs[2]["type"] == "table"
    assert parsed_yjs[2]["text"] == "| 指标 | 数值 |\n| 收入 | 100 |\n| 成本 |  |"

    # Verify Yjs table cell colspan/rowspan are numeric (never strings like "1").
    verify_doc = Doc()
    verify_doc.apply_update(delta_init)
    verify_root = verify_doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    verify_table = verify_root.children[0].children[2].children[0]
    for row_el in verify_table.children:
        for cell_el in row_el.children:
            attrs = dict(cell_el.attributes)
            assert isinstance(attrs["colspan"], (int, float)) and attrs["colspan"] == 1
            assert isinstance(attrs["rowspan"], (int, float)) and attrs["rowspan"] == 1
            assert attrs["backgroundColor"] == "default"
            assert attrs["textColor"] == "default"
            assert attrs["textAlignment"] == "left"

    yi, yf, yt = [b["id"] for b in parsed_yjs]
    delta_upd, _, _ = apply_operations_to_yjs(
        delta_init,
        [
            {"op": "update_block", "block_id": yi, "caption": "Yjs图注"},
            {
                "op": "update_block",
                "block_id": yf,
                "type": "image",
                "asset_id": "a-img",
            },
            {"op": "update_block", "block_id": yt, "rows": [["K", "V"], ["x", "y"]]},
        ],
        resolved_assets=resolved,
    )
    doc = Doc()
    doc.apply_update(delta_init)
    doc.apply_update(delta_upd)
    after_yjs = blocks_from_yjs(doc.get_update())
    assert after_yjs[0]["text"] == "diagram.png — Yjs图注"
    assert after_yjs[1]["type"] == "image"
    assert after_yjs[2]["text"] == "| K | V |\n| x | y |"

    # Validation errors.
    for bad in (
        {"type": "image"},
        {"type": "image", "asset_id": "missing"},
        {"type": "image", "asset_id": "a-img", "name": 123},
        {"type": "image", "asset_id": "a-img", "caption": 123},
        {"type": "table", "rows": []},
        {"type": "table", "rows": [[]]},
        {"type": "table", "rows": [["a"]], "header_row": "yes"},
    ):
        with pytest.raises(BusinessError):
            normalize_block_inputs(blocks=[bad], resolved_assets=resolved)

    with pytest.raises(BusinessError):
        normalize_block_inputs(blocks=[{"type": "table", "rows": [["a"]] * 201}])
    with pytest.raises(BusinessError):
        normalize_block_inputs(blocks=[{"type": "table", "rows": [["a"] * 51]}])

    # Turning a plain paragraph into image without asset_id fails cleanly.
    p_blocks = build_json_blocks(normalize_block_inputs(paragraphs=["hi"]))
    with pytest.raises(BusinessError):
        apply_operations_to_json(
            p_blocks,
            [{"op": "update_block", "block_id": p_blocks[0]["id"], "type": "image"}],
        )
    p_delta, _, _ = apply_operations_to_yjs(
        b"", [{"op": "append", "paragraphs": ["hi"]}]
    )
    p_yjs_id = blocks_from_yjs(p_delta)[0]["id"]
    with pytest.raises(BusinessError):
        apply_operations_to_yjs(
            p_delta,
            [{"op": "update_block", "block_id": p_yjs_id, "type": "image"}],
        )

    # Metadata extraction for JSON & Yjs (embed, checkListItem, codeBlock, media, table, empty state).
    assert extract_block_metadata_from_yjs(b"") == {}
    extra_blocks = [
        {"type": "embed", "url": "https://example.com", "title": "Ref"},
        {"type": "checkListItem", "checked": True, "text": "Done"},
        {"type": "codeBlock", "language": "python", "text": "x=1"},
        {"type": "image", "asset_id": "a-img", "caption": "Cap"},
        {"type": "table", "rows": [["A", "B"], ["1", "2"]], "header_row": False},
    ]
    e_json = build_json_blocks(
        normalize_block_inputs(blocks=extra_blocks, resolved_assets=resolved)
    )
    j_meta = extract_block_metadata_from_json(e_json)
    assert j_meta[e_json[0]["id"]] == {"url": "https://example.com", "title": "Ref"}
    assert j_meta[e_json[1]["id"]] == {"checked": True}
    assert j_meta[e_json[2]["id"]] == {"language": "python"}
    assert j_meta[e_json[3]["id"]]["caption"] == "Cap"
    assert j_meta[e_json[4]["id"]] == {"header_row": False}

    e_delta, _, _ = apply_operations_to_yjs(
        b"", [{"op": "append", "blocks": extra_blocks}], resolved_assets=resolved
    )
    e_ids = [b["id"] for b in blocks_from_yjs(e_delta)]
    y_meta = extract_block_metadata_from_yjs(e_delta)
    assert y_meta[e_ids[0]] == {"url": "https://example.com", "title": "Ref"}
    assert y_meta[e_ids[1]] == {"checked": True}
    assert y_meta[e_ids[2]] == {"language": "python"}
    assert y_meta[e_ids[3]]["caption"] == "Cap"
    assert y_meta[e_ids[4]] == {"header_row": False}


def test_inline_nodes_and_attrs_preserved_on_yjs_and_json_updates():
    from pycrdt import XmlText

    from app.services.colsland_bot_doc_edit import (
        BlockSpec,
        _yjs_attrs_for_spec,
    )

    # _yjs_attrs_for_spec populates default styling attrs for text blocks.
    assert _yjs_attrs_for_spec(BlockSpec(type="paragraph", text="hi")) == {
        "textColor": "default",
        "backgroundColor": "default",
        "textAlignment": "left",
    }

    # --- JSON path: preserve inline nodes (link, mention, agentMention, mathInline) & props ---
    json_blocks = [
        {
            "id": "j1",
            "type": "paragraph",
            "props": {
                "textColor": "red",
                "backgroundColor": "yellow",
                "textAlignment": "center",
                "customProp": "keep",
            },
            "content": [
                {"type": "text", "text": "See ", "styles": {"bold": True}},
                {
                    "type": "link",
                    "href": "https://example.com/docs",
                    "content": [{"type": "text", "text": "old docs", "styles": {}}],
                },
                {"type": "text", "text": " with ", "styles": {}},
                {
                    "type": "mention",
                    "props": {"userId": "u1", "label": "Alice"},
                },
                {"type": "text", "text": " and ", "styles": {}},
                {
                    "type": "agentMention",
                    "props": {"agentName": "Bot"},
                },
                {"type": "text", "text": " for ", "styles": {}},
                {
                    "type": "mathInline",
                    "props": {"latex": "x^2"},
                },
                {"type": "text", "text": " (old)", "styles": {}},
            ],
            "children": [],
        },
        {
            "id": "j-embed",
            "type": "embed",
            "props": {
                "url": "https://example.com",
                "title": "Old",
                "previewWidth": 640,
                "previewHeight": 480,
                "previewCentered": True,
            },
            "children": [],
        },
    ]

    # Metadata/type-only update preserves content and merges props.
    j_meta_upd, _ = apply_operations_to_json(
        json_blocks,
        [
            {"op": "update_block", "block_id": "j1", "type": "heading", "level": 2},
            {"op": "update_block", "block_id": "j-embed", "title": "New"},
        ],
    )
    assert j_meta_upd[0]["type"] == "heading"
    assert j_meta_upd[0]["props"]["level"] == 2
    assert j_meta_upd[0]["props"]["textColor"] == "red"
    assert j_meta_upd[0]["props"]["backgroundColor"] == "yellow"
    assert j_meta_upd[0]["props"]["textAlignment"] == "center"
    assert j_meta_upd[0]["props"]["customProp"] == "keep"
    assert len(j_meta_upd[0]["content"]) == 9
    assert j_meta_upd[0]["content"][1]["href"] == "https://example.com/docs"
    assert j_meta_upd[0]["content"][3]["type"] == "mention"
    assert j_meta_upd[0]["content"][5]["type"] == "agentMention"
    assert j_meta_upd[0]["content"][7]["type"] == "mathInline"
    assert j_meta_upd[1]["props"]["previewWidth"] == 640
    assert j_meta_upd[1]["props"]["previewCentered"] is True
    assert j_meta_upd[1]["props"]["title"] == "New"

    # Partial find/replace edits inside link & text while preserving mention/math/styles.
    j_replaced, _ = apply_operations_to_json(
        json_blocks,
        [
            {
                "op": "update_block",
                "block_id": "j1",
                "find": "old",
                "replace": "new",
                "replace_all_matches": True,
            }
        ],
    )
    content = j_replaced[0]["content"]
    assert content[0]["styles"] == {"bold": True}
    assert content[1]["type"] == "link"
    assert content[1]["href"] == "https://example.com/docs"
    assert content[1]["content"][0]["text"] == "new docs"
    assert content[3]["type"] == "mention"
    assert content[5]["type"] == "agentMention"
    assert content[7]["type"] == "mathInline"
    assert content[8]["text"] == " (new)"

    # Mention/mathInline tokens are searchable in JSON find/replace.
    with pytest.raises(BusinessError):
        apply_operations_to_json(
            json_blocks,
            [
                {
                    "op": "update_block",
                    "block_id": "j1",
                    "find": "@Nobody",
                    "replace": "X",
                }
            ],
        )
    j_math_replaced, _ = apply_operations_to_json(
        json_blocks,
        [
            {
                "op": "update_block",
                "block_id": "j1",
                "find": "$x^2$",
                "replace": "y",
            }
        ],
    )
    assert any(item.get("type") == "mention" for item in j_math_replaced[0]["content"])
    assert any(item.get("type") == "link" for item in j_math_replaced[0]["content"])
    assert any(item.get("text") == "y" for item in j_math_replaced[0]["content"])

    # --- Yjs path: preserve inline nodes, marks, attrs, and UTF-8 emoji/CJK offsets ---
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    with doc.transaction():
        group = XmlElement("blockGroup")
        root.children.append(group)
        container = XmlElement("blockContainer", attributes={"id": "y1"})
        group.children.append(container)
        p_el = XmlElement(
            "paragraph",
            attributes={
                "textColor": "blue",
                "textAlignment": "right",
                "customAttr": "keep",
            },
        )
        container.children.append(p_el)
        t_lead = XmlText()
        p_el.children.append(t_lead)
        t_lead.insert(0, "你好 😀 old ", {"bold": True})
        link_el = XmlElement("link", attributes={"href": "https://example.com/y"})
        p_el.children.append(link_el)
        link_el.children.append(XmlText("guide"))
        p_el.children.append(XmlText(" "))
        mention_el = XmlElement(
            "mention",
            attributes={"mentionId": "m1", "label": "Alice", "userId": "u1"},
        )
        p_el.children.append(mention_el)
        p_el.children.append(XmlText(" "))
        math_el = XmlElement("mathInline", attributes={"latex": "a+b"})
        p_el.children.append(math_el)
        p_el.children.append(XmlText(" old"))
    seeded = doc.get_update()

    # 1. Metadata/type-only update (paragraph -> heading level 2) preserves all inline nodes & attrs.
    delta_meta, _, _ = apply_operations_to_yjs(
        seeded,
        [{"op": "update_block", "block_id": "y1", "type": "heading", "level": 2}],
    )
    d_meta = Doc()
    d_meta.apply_update(seeded)
    d_meta.apply_update(delta_meta)
    h_el = (
        d_meta.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        .children[0]
        .children[0]
        .children[0]
    )
    assert h_el.tag == "heading"
    assert h_el.attributes["level"] == "2"
    assert h_el.attributes["textColor"] == "blue"
    assert h_el.attributes["textAlignment"] == "right"
    assert h_el.attributes["customAttr"] == "keep"
    child_tags = [c.tag for c in h_el.children if isinstance(c, XmlElement)]
    assert child_tags == ["link", "mention", "mathInline"]
    assert h_el.children[0].diff() == [("你好 😀 old ", {"bold": True})]

    # 2. In-place find/replace with CJK + emoji preserves bold mark, link, mention, mathInline & attrs.
    delta_find, _, _ = apply_operations_to_yjs(
        seeded,
        [
            {
                "op": "update_block",
                "block_id": "y1",
                "find": "old",
                "replace": "new",
                "replace_all_matches": True,
            }
        ],
    )
    d_find = Doc()
    d_find.apply_update(seeded)
    d_find.apply_update(delta_find)
    p_after = (
        d_find.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        .children[0]
        .children[0]
        .children[0]
    )
    assert p_after.tag == "paragraph"
    assert p_after.attributes["textColor"] == "blue"
    assert p_after.attributes["textAlignment"] == "right"
    assert p_after.attributes["customAttr"] == "keep"
    assert p_after.children[0].diff() == [("你好 😀 new ", {"bold": True})]
    assert [c.tag for c in p_after.children if isinstance(c, XmlElement)] == [
        "link",
        "mention",
        "mathInline",
    ]
    assert str(p_after.children[1].children[0]) == "guide"
    assert p_after.children[1].attributes["href"] == "https://example.com/y"
    assert p_after.children[3].attributes["label"] == "Alice"
    assert p_after.children[5].attributes["latex"] == "a+b"
    assert str(p_after.children[6]) == " new"


def test_json_find_replace_inline_variants_and_cross_family_props():
    initial = [
        {
            "id": "s1",
            "type": "paragraph",
            "props": {},
            "content": "foo bar foo baz",
            "children": [],
        },
        {
            "id": "m1",
            "type": "paragraph",
            "props": {},
            "content": [
                {"type": "text", "text": "drop", "styles": {}},
                "keep_me",
                "erase",
                {"type": "link", "href": "https://example.com", "content": "old_link"},
                {"type": "mention", "props": {"label": "Bob"}},
            ],
            "children": [],
        },
        {
            "id": "e1",
            "type": "embed",
            "props": {"url": "https://example.com/embed", "title": "Deck"},
            "content": None,
            "children": [],
        },
    ]

    updated, count = apply_operations_to_json(
        initial,
        [
            {"op": "update_block", "block_id": "s1", "find": "foo", "replace": "qux"},
            {
                "op": "update_block",
                "block_id": "s1",
                "find": "o",
                "replace": "O",
                "replace_all_matches": True,
            },
            {
                "op": "update_block",
                "block_id": "m1",
                "find": "drop",
                "replace": None,
            },
            {
                "op": "update_block",
                "block_id": "m1",
                "find": "keep_me",
                "replace": "kept",
            },
            {
                "op": "update_block",
                "block_id": "m1",
                "find": "erase",
                "replace": "",
            },
            {
                "op": "update_block",
                "block_id": "m1",
                "find": "old_link",
                "replace": "new_link",
            },
            {
                "op": "update_block",
                "block_id": "m1",
                "find": "@Bob",
                "replace": None,
            },
            {
                "op": "update_block",
                "block_id": "e1",
                "type": "paragraph",
                "text": "Converted from embed",
            },
        ],
    )
    assert count == 8

    by_id = {b["id"]: b for b in updated}
    assert by_id["s1"]["content"] == "qux bar fOO baz"
    assert by_id["m1"]["content"] == [
        "kept",
        {"type": "link", "href": "https://example.com", "content": "new_link"},
    ]
    assert by_id["e1"]["type"] == "paragraph"
    assert by_id["e1"]["props"] == {
        "textColor": "default",
        "backgroundColor": "default",
        "textAlignment": "left",
    }
    assert by_id["e1"]["content"] == [
        {"type": "text", "text": "Converted from embed", "styles": {}}
    ]

    # Non-list content falls back to a text node (or empty list when replacement is empty).
    assert _apply_json_find_replace(None, "x", "filled", replace_all=False) == [
        {"type": "text", "text": "filled", "styles": {}}
    ]
    assert _apply_json_find_replace(None, "x", "", replace_all=False) == []


def test_yjs_inline_agent_mention_embed_atomic_replace_and_metadata_walk():
    doc = Doc()
    with doc.transaction():
        root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        group = XmlElement("blockGroup")
        root.children.append(group)
        # Stray non-element node inside blockGroup should be ignored by metadata walker.
        group.children.append(XmlText("stray"))

        # Block 1: rich inline content (embedded object, agent mention, unknown tag, link, mention).
        c1 = XmlElement("blockContainer", attributes={"id": "rich"})
        group.children.append(c1)
        p1 = XmlElement("paragraph", attributes={"textColor": "default"})
        c1.children.append(p1)
        t_embed = XmlText()
        p1.children.append(t_embed)
        t_embed.insert(0, "pre ")
        t_embed.insert_embed(4, {"custom": 1}, {"mark": True})
        t_embed.insert(5, " post ")
        p1.children.append(
            XmlElement(
                AGENT_MENTION_TAG,
                attributes={"agentId": "a1", "label": "HelperBot"},
            )
        )
        p1.children.append(XmlText(" "))
        p1.children.append(XmlElement("customInlineTag"))
        link_el = XmlElement("link", attributes={"href": "https://example.com"})
        p1.children.append(link_el)
        link_el.children.append(XmlText("gone"))
        p1.children.append(XmlText(" "))
        p1.children.append(
            XmlElement(
                AGENT_MENTION_TAG,
                attributes={"agentId": "a2", "agentName": "SecondBot"},
            )
        )

        # Nested child block inside c1 to exercise nested blockGroup traversal.
        nested_group = XmlElement("blockGroup")
        c1.children.append(nested_group)
        c_nested = XmlElement("blockContainer", attributes={"id": "nested_check"})
        nested_group.children.append(c_nested)
        c_nested.children.append(
            XmlElement("checkListItem", attributes={"checked": "true"})
        )
        c_nested.children[0].children.append(XmlText("Done task"))

        # Block 2: embed block for cross-family conversion to paragraph.
        c2 = XmlElement("blockContainer", attributes={"id": "emb"})
        group.children.append(c2)
        c2.children.append(
            XmlElement("embed", attributes={"url": "https://example.com", "title": "T"})
        )

        # Verify _apply_yjs_attrs removes stale keys not in merged mapping.
        p1.attributes["staleKey"] = "remove-me"
        _apply_yjs_attrs(p1, {"textColor": "default"})
        assert "staleKey" not in p1.attributes

    seeded = doc.get_update()

    # Metadata extraction ignores stray XmlText and finds nested checkListItem.
    meta = extract_block_metadata_from_yjs(seeded)
    assert meta["nested_check"] == {"checked": True}
    assert meta["emb"] == {"url": "https://example.com", "title": "T"}

    # Fallback in _yjs_inline_text_chunks for text-like objects without callable diff.
    class _PlainText:
        diff = None

        def __str__(self) -> str:
            return "fallback"

    assert _yjs_inline_text_chunks(_PlainText()) == [("fallback", None)]  # type: ignore[arg-type]

    # Apply:
    # 1. Replace @HelperBot with plain text (atomic replace with insert_text).
    # 2. Delete "gone" inside link with replace=None (emptied link removed).
    # 3. Delete @SecondBot with empty replacement (atomic delete without insert).
    # 4. Change "rich" paragraph -> heading level 3 (restores embed chunk inside XmlText).
    # 5. Update nested checkListItem text without specifying checked (keeps checked=true).
    # 6. Convert embed -> paragraph (cross-family _merge_yjs_attrs returns defaults).
    delta, _, applied = apply_operations_to_yjs(
        seeded,
        [
            {
                "op": "update_block",
                "block_id": "rich",
                "find": "@HelperBot",
                "replace": "ReplacedBot",
            },
            {
                "op": "update_block",
                "block_id": "rich",
                "find": "gone",
                "replace": None,
            },
            {
                "op": "update_block",
                "block_id": "rich",
                "find": "@SecondBot",
                "replace": "",
            },
            {
                "op": "update_block",
                "block_id": "rich",
                "type": "heading",
                "level": 3,
            },
            {
                "op": "update_block",
                "block_id": "nested_check",
                "text": "Still done",
            },
            {
                "op": "update_block",
                "block_id": "emb",
                "type": "paragraph",
                "text": "Plain now",
            },
        ],
    )
    assert applied == 6

    after = Doc()
    after.apply_update(seeded)
    after.apply_update(delta)
    after_state = after.get_update()

    after_meta = extract_block_metadata_from_yjs(after_state)
    assert after_meta["nested_check"] == {"checked": True}
    assert "emb" not in after_meta

    root_after = after.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    rich_container = root_after.children[0].children[1]
    rich_el = rich_container.children[0]
    assert rich_el.tag == "heading"
    assert rich_el.attributes["level"] == "3"
    # Link wrapper was emptied and removed; embedded dict object survived restore.
    rich_tags = [c.tag for c in rich_el.children if isinstance(c, XmlElement)]
    assert "link" not in rich_tags
    assert AGENT_MENTION_TAG not in rich_tags
    assert "customInlineTag" in rich_tags
    assert any(
        chunk == {"custom": 1}
        for c in rich_el.children
        if isinstance(c, XmlText)
        for chunk, _ in c.diff()
    )
    assert any(
        isinstance(chunk, str) and "ReplacedBot" in chunk
        for c in rich_el.children
        if isinstance(c, XmlText)
        for chunk, _ in c.diff()
    )
    emb_el = root_after.children[0].children[2].children[0]
    assert emb_el.tag == "paragraph"
    assert "url" not in emb_el.attributes
    assert str(emb_el.children[0]) == "Plain now"


def test_table_text_conversion_and_header_row_preservation():
    json_blocks = build_json_blocks(
        normalize_block_inputs(
            blocks=[
                {
                    "type": "table",
                    "rows": [["H1", "H2"], ["a", "b"]],
                    "header_row": False,
                }
            ]
        )
    )
    table_id = json_blocks[0]["id"]
    assert json_blocks[0]["content"]["headerRows"] == 0

    # Updating rows without header_row preserves the existing header setting.
    preserved_false, _ = apply_operations_to_json(
        json_blocks,
        [
            {
                "op": "update_block",
                "block_id": table_id,
                "rows": [["X", "Y"], ["1", "2"]],
            }
        ],
    )
    assert preserved_false[0]["content"]["headerRows"] == 0

    # Explicit header_row overrides; subsequent omitted updates preserve True.
    header_true, _ = apply_operations_to_json(
        preserved_false,
        [
            {
                "op": "update_block",
                "block_id": table_id,
                "rows": [["A", "B"], ["1", "2"]],
                "header_row": True,
            }
        ],
    )
    assert header_true[0]["content"]["headerRows"] == 1
    preserved_true, _ = apply_operations_to_json(
        header_true,
        [{"op": "update_block", "block_id": table_id, "rows": [["C", "D"]]}],
    )
    assert preserved_true[0]["content"]["headerRows"] == 1

    # Converting a table to a text type without text resets structured content.
    converted, _ = apply_operations_to_json(
        preserved_true,
        [{"op": "update_block", "block_id": table_id, "type": "paragraph"}],
    )
    assert converted[0]["type"] == "paragraph"
    assert converted[0]["content"] == []
    assert converted[0]["props"]["textAlignment"] == "left"

    # Yjs parity: preserve existing headerRows when omitted, then reset content.
    delta_init, _, _ = apply_operations_to_yjs(
        b"",
        [
            {
                "op": "append",
                "blocks": [
                    {
                        "type": "table",
                        "rows": [["H1", "H2"], ["a", "b"]],
                        "header_row": False,
                    }
                ],
            }
        ],
    )
    doc = Doc()
    doc.apply_update(delta_init)
    y_table_id = blocks_from_yjs(delta_init)[0]["id"]
    delta_rows, _, _ = apply_operations_to_yjs(
        doc.get_update(),
        [
            {
                "op": "update_block",
                "block_id": y_table_id,
                "rows": [["X", "Y"], ["1", "2"]],
            }
        ],
    )
    doc.apply_update(delta_rows)
    assert extract_block_metadata_from_yjs(doc.get_update())[y_table_id] == {
        "header_row": False
    }

    delta_text, _, _ = apply_operations_to_yjs(
        doc.get_update(),
        [{"op": "update_block", "block_id": y_table_id, "type": "paragraph"}],
    )
    doc.apply_update(delta_text)
    after = blocks_from_yjs(doc.get_update())
    assert after[0]["id"] == y_table_id
    assert after[0]["type"] == "paragraph"
    assert after[0]["text"] == ""


def test_find_replace_link_rendering_and_atomic_partial_matches():
    json_block = {
        "id": "j-link",
        "type": "paragraph",
        "props": {},
        "content": [
            {"type": "text", "text": "See ", "styles": {}},
            {
                "type": "link",
                "href": "https://example.com/docs",
                "content": [{"type": "text", "text": "old docs", "styles": {}}],
            },
            {"type": "text", "text": " after", "styles": {}},
        ],
        "children": [],
    }
    assert (
        blocks_from_json([json_block])[0]["text"]
        == "See old docs (https://example.com/docs) after"
    )

    # Full rendered link token (including URL) can be replaced as a unit.
    replaced_link, _ = apply_operations_to_json(
        [json_block],
        [
            {
                "op": "update_block",
                "block_id": "j-link",
                "find": "old docs (https://example.com/docs)",
                "replace": "new link",
            }
        ],
    )
    assert blocks_from_json(replaced_link)[0]["text"] == "See new link after"
    assert all(item.get("type") != "link" for item in replaced_link[0]["content"])

    # Label-only replacement preserves the link href; partial URL replacement rejects.
    label_replaced, _ = apply_operations_to_json(
        [json_block],
        [{"op": "update_block", "block_id": "j-link", "find": "old", "replace": "new"}],
    )
    assert (
        blocks_from_json(label_replaced)[0]["text"]
        == "See new docs (https://example.com/docs) after"
    )
    link_item = next(
        item for item in label_replaced[0]["content"] if item.get("type") == "link"
    )
    assert link_item["href"] == "https://example.com/docs"
    with pytest.raises(BusinessError):
        apply_operations_to_json(
            [json_block],
            [
                {
                    "op": "update_block",
                    "block_id": "j-link",
                    "find": "example.com",
                    "replace": "blocked",
                }
            ],
        )

    # Atomic mention/mathInline nodes reject partial matches instead of deleting
    # unmatched characters; exact token replacement still works.
    atomic_block = {
        "id": "j-atomic",
        "type": "paragraph",
        "props": {},
        "content": [
            {"type": "text", "text": "hi ", "styles": {}},
            {"type": "mention", "props": {"label": "Alice", "userId": "u1"}},
            {"type": "text", "text": " ", "styles": {}},
            {"type": "mathInline", "props": {"latex": "x^2"}},
        ],
        "children": [],
    }
    assert blocks_from_json([atomic_block])[0]["text"] == "hi @Alice $x^2$"
    for needle in ("Ali", "x^2"):
        with pytest.raises(BusinessError):
            apply_operations_to_json(
                [atomic_block],
                [
                    {
                        "op": "update_block",
                        "block_id": "j-atomic",
                        "find": needle,
                        "replace": "X",
                    }
                ],
            )
    exact_mention, _ = apply_operations_to_json(
        [atomic_block],
        [
            {
                "op": "update_block",
                "block_id": "j-atomic",
                "find": "@Alice",
                "replace": "Bob",
            }
        ],
    )
    assert blocks_from_json(exact_mention)[0]["text"] == "hi Bob $x^2$"

    # Yjs parity for link rendering, full-link replacement, and atomic rejection.
    doc = Doc()
    with doc.transaction():
        root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        group = XmlElement("blockGroup")
        root.children.append(group)
        container = XmlElement("blockContainer", attributes={"id": "y-link"})
        group.children.append(container)
        paragraph = XmlElement("paragraph", attributes={"textColor": "default"})
        container.children.append(paragraph)
        paragraph.children.append(XmlText("See "))
        link_el = XmlElement("link", attributes={"href": "https://example.com/docs"})
        paragraph.children.append(link_el)
        link_el.children.append(XmlText("old docs"))
        paragraph.children.append(XmlText(" after"))
    seeded = doc.get_update()
    assert (
        blocks_from_yjs(seeded)[0]["text"]
        == "See old docs (https://example.com/docs) after"
    )

    delta_full, _, _ = apply_operations_to_yjs(
        seeded,
        [
            {
                "op": "update_block",
                "block_id": "y-link",
                "find": "old docs (https://example.com/docs)",
                "replace": "new link",
            }
        ],
    )
    d_full = Doc()
    d_full.apply_update(seeded)
    d_full.apply_update(delta_full)
    assert blocks_from_yjs(d_full.get_update())[0]["text"] == "See new link after"
    p_full = (
        d_full.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        .children[0]
        .children[0]
        .children[0]
    )
    assert not any(
        isinstance(c, XmlElement) and c.tag == "link" for c in p_full.children
    )

    delta_label, _, _ = apply_operations_to_yjs(
        seeded,
        [{"op": "update_block", "block_id": "y-link", "find": "old", "replace": "new"}],
    )
    d_label = Doc()
    d_label.apply_update(seeded)
    d_label.apply_update(delta_label)
    assert (
        blocks_from_yjs(d_label.get_update())[0]["text"]
        == "See new docs (https://example.com/docs) after"
    )
    p_label = (
        d_label.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        .children[0]
        .children[0]
        .children[0]
    )
    link_after = next(
        c for c in p_label.children if isinstance(c, XmlElement) and c.tag == "link"
    )
    assert link_after.attributes["href"] == "https://example.com/docs"
    with pytest.raises(BusinessError):
        apply_operations_to_yjs(
            seeded,
            [
                {
                    "op": "update_block",
                    "block_id": "y-link",
                    "find": "example.com",
                    "replace": "blocked",
                }
            ],
        )

    atomic_doc = Doc()
    with atomic_doc.transaction():
        root = atomic_doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
        group = XmlElement("blockGroup")
        root.children.append(group)
        container = XmlElement("blockContainer", attributes={"id": "y-atomic"})
        group.children.append(container)
        paragraph = XmlElement("paragraph")
        container.children.append(paragraph)
        paragraph.children.append(XmlText("hi "))
        paragraph.children.append(
            XmlElement("mention", attributes={"label": "Alice", "userId": "u1"})
        )
        paragraph.children.append(XmlText(" "))
        paragraph.children.append(
            XmlElement("mathInline", attributes={"latex": "x^2"})
        )
    atomic_state = atomic_doc.get_update()
    for needle in ("Ali", "x^2"):
        with pytest.raises(BusinessError):
            apply_operations_to_yjs(
                atomic_state,
                [
                    {
                        "op": "update_block",
                        "block_id": "y-atomic",
                        "find": needle,
                        "replace": "X",
                    }
                ],
            )


def test_operation_and_block_caps_enforced():
    initial = build_json_blocks(normalize_block_inputs(paragraphs=["seed"]))
    with pytest.raises(BusinessError):
        apply_operations_to_json(
            initial,
            [{"op": "append", "paragraphs": ["x"]} for _ in range(101)],
        )
    with pytest.raises(BusinessError):
        apply_operations_to_json(
            initial,
            [{"op": "append", "paragraphs": ["x"] * 101}],
        )
    with pytest.raises(BusinessError):
        apply_operations_to_yjs(
            b"",
            [{"op": "append", "paragraphs": ["x"]} for _ in range(101)],
        )
    with pytest.raises(BusinessError):
        apply_operations_to_yjs(
            b"",
            [{"op": "append", "paragraphs": ["x"] * 101}],
        )
