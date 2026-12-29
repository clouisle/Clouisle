from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.llm.adapters.video.kling import KlingVideoAdapter
from app.llm.errors import ProviderError
from app.llm.types import ImageContent, TaskStatus, VideoGenerationRequest
from app.schemas.response import BusinessError
from app.services import colsland_bot_doc_edit as doc_edit
from app.services import colsland_bot_extended_tools as ext_tools
from app.services import colsland_bot_workspace_tools as ws_tools


def _kling_adapter(model_id: str = "kling-v2", default_params: dict | None = None):
    return KlingVideoAdapter(
        SimpleNamespace(
            model_id=model_id,
            api_key="kling-key",
            base_url="https://api.klingai.com/v1",
            config={"timeout": 5},
            default_params=default_params or {},
        )
    )


@pytest.mark.anyio
async def test_kling_video_adapter_remaining_branches():
    legacy = _kling_adapter("kling-v2")
    with patch.object(
        legacy.client, "create_task", new=AsyncMock(return_value={"data": {}})
    ):
        with pytest.raises(ProviderError):
            await legacy.generate(VideoGenerationRequest(prompt="test"))

    payload = legacy._build_payload(
        VideoGenerationRequest(
            prompt="cat",
            style="anime",
            camera_motion="pan",
            seed=42,
            extra_params={"cfg_scale": 0.5},
        )
    )
    assert payload["seed"] == 42 and payload["cfg_scale"] == 0.5

    assert legacy._decode_task_id("plain-id") == ("text2video", "plain-id")
    assert legacy._decode_task_id("unknown:abc") == ("text2video", "unknown:abc")
    assert legacy._decode_task_id("media:123") == ("media", "123")
    assert legacy._map_status("cancelled") == TaskStatus.CANCELLED
    assert legacy._map_status("submitted") == TaskStatus.PENDING
    assert legacy._map_status("running") == TaskStatus.PROCESSING
    assert legacy._extract_video_url({"task_result": "bad"}) is None
    assert legacy._extract_video_url({"task_result": {"videos": ["bad"]}}) is None
    assert (
        legacy._extract_video_url({"outputs": [{"type": "image", "url": "x"}]}) is None
    )
    assert (
        legacy._extract_video_url(
            {"outputs": [{"type": "video", "url": "https://v.mp4"}]}
        )
        == "https://v.mp4"
    )
    assert legacy._extract_error({"message": "bad"}) == "bad"
    assert legacy._extract_error({}) is None

    media = _kling_adapter("kling-4.0", default_params={"resolution": "1080p"})
    mp = media._build_media_payload(
        VideoGenerationRequest(
            prompt="dog",
            start_image=ImageContent(base64="YWJj", format="png"),
            extra_params={"options": {"watermark": False}, "settings": {"sound": "on"}},
        ),
        "dog",
    )
    assert mp["options"] == {"watermark": False}
    assert mp["settings"]["sound"] == "on"
    assert mp["settings"]["resolution"] == "1080p"
    assert any(c["type"] == "first_frame" for c in mp["contents"])

    with (
        patch.object(
            media.client,
            "create_task",
            new=AsyncMock(return_value={"data": {"id": "m1"}}),
        ),
        patch.object(
            media.client,
            "get_media_task",
            new=AsyncMock(
                return_value={"id": "m1", "status": "failed", "message": "oops"}
            ),
        ),
    ):
        res = await media.generate(VideoGenerationRequest(prompt="dog"))
        assert res.status == TaskStatus.FAILED and res.error == "oops"


def test_colsland_bot_doc_edit_helper_branches():
    with pytest.raises(BusinessError):
        doc_edit._validate_table_rows(
            [["a"]] * (doc_edit._MAX_TABLE_ROWS + 1), field_name="rows"
        )
    with pytest.raises(BusinessError):
        doc_edit._validate_table_rows(
            [["a"] * (doc_edit._MAX_TABLE_COLS + 1)], field_name="rows"
        )
    with pytest.raises(BusinessError):
        doc_edit._normalize_media_block(
            "image",
            {"asset_id": "missing"},
            field_name="blocks",
            resolved_assets={},
        )
    with pytest.raises(BusinessError):
        doc_edit._normalize_media_block(
            "image",
            {"asset_id": "a1", "name": 123},
            field_name="blocks",
            resolved_assets={"a1": {"url": "/x", "name": "n"}},
        )
    with pytest.raises(BusinessError):
        doc_edit._normalize_media_block(
            "image",
            {"asset_id": "a1", "caption": 123},
            field_name="blocks",
            resolved_assets={"a1": {"url": "/x", "name": "n"}},
        )
    ok_media = doc_edit._normalize_media_block(
        "image",
        {"asset_id": "a1", "name": None, "caption": None},
        field_name="blocks",
        resolved_assets={"a1": {"url": "/x", "name": "pic.png"}},
    )
    assert ok_media.name == "pic.png" and ok_media.caption == ""

    assert doc_edit.extract_block_metadata_from_json("not-a-list") == {}  # type: ignore[arg-type]
    meta = doc_edit.extract_block_metadata_from_json(
        [
            "ignore",  # type: ignore[list-item]
            {
                "id": "t1",
                "type": "table",
                "props": {},
                "content": {"headerRows": 1},
                "children": [],
            },
            {
                "id": "c1",
                "type": "codeBlock",
                "props": {"language": "python"},
            },
        ]
    )
    assert meta["t1"]["header_row"] is True
    assert meta["c1"]["language"] == "python"
    assert doc_edit.extract_block_metadata_from_yjs(b"") == {}


def test_colsland_bot_extended_and_workspace_helper_branches():
    # extended helpers
    assert ext_tools._iso_or_none(None) is None
    assert ext_tools._iso_or_none("2026-01-01") == "2026-01-01"
    with pytest.raises(BusinessError):
        ext_tools._parse_uuid("", field_name="id")
    with pytest.raises(BusinessError):
        ext_tools._parse_uuid("bad-uuid", field_name="id")
    assert ext_tools._clamp_int(True, default=5, minimum=1, maximum=10) == 5
    assert ext_tools._clamp_int("bad", default=5, minimum=1, maximum=10) == 5
    assert ext_tools._clamp_int(99, default=5, minimum=1, maximum=10) == 10
    assert ext_tools._clean_optional_str(123) is None
    assert ext_tools._clean_optional_str("  hi  ") == "hi"

    # workspace helpers
    with pytest.raises(BusinessError):
        ws_tools._parse_uuid(None, field_name="id")
    with pytest.raises(BusinessError):
        ws_tools._parse_uuid("not-a-uuid", field_name="id")
    assert ws_tools._clamp_int(True, default=7, minimum=1, maximum=10) == 7
    assert ws_tools._clamp_int("bad", default=7, minimum=1, maximum=10) == 7
    assert ws_tools._truncate_text(None, 10) is None
    assert ws_tools._truncate_text("short", 10) == "short"
    assert ws_tools._snippet_around("hello world", "missing").startswith("hello")
    assert ws_tools._snippet_around("a " * 300, "missing").endswith("…")
    assert ws_tools._iso_or_none(None) is None
    with pytest.raises(BusinessError):
        ws_tools._validate_title("", field_name="title")
    assert ws_tools._validate_title("  Ok  ") == "Ok"
    snap = ws_tools._todo_snapshot(
        SimpleNamespace(
            status=TaskStatus.PENDING,
            priority="high",
            due_date=SimpleNamespace(isoformat=lambda: "2026-12-30"),
            project_id=None,
            assignee_id=None,
        )
    )
    assert snap["due_date"] == "2026-12-30"
