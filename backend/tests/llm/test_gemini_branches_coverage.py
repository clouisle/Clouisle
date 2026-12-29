from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm.adapters.chat.gemini_adapter import (
    GeminiAdapter,
    _aclose,
    _thought_signature,
)
from app.llm.errors import InvalidRequestError
from app.llm.types import ImageContent


def _gemini(model_id: str = "gemini-2.5-flash") -> GeminiAdapter:
    return GeminiAdapter(
        SimpleNamespace(
            id="cfg-1",
            provider="google",
            model_id=model_id,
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
async def test_gemini_helper_and_media_mime_branches():
    assert _thought_signature(SimpleNamespace(thought_signature=b"")) is None
    assert _thought_signature(SimpleNamespace(thought_signature="")) is None
    assert _thought_signature(SimpleNamespace(thought_signature="sig")) == "sig"
    assert _thought_signature(SimpleNamespace(thought_signature=123)) is None

    # _aclose handles missing aclose and sync aclose
    await _aclose(SimpleNamespace())
    closed = {"called": False}
    await _aclose(SimpleNamespace(aclose=lambda: closed.__setitem__("called", True)))
    assert closed["called"] is True

    # _media_mime_type branches: image/jpg alias, url suffix, url explicit format, url unknown format error, unknown fmt
    assert (
        GeminiAdapter._media_mime_type(
            "image", SimpleNamespace(mime_type="image/jpg; charset=utf-8")
        )
        == "image/jpeg"
    )
    assert (
        GeminiAdapter._media_mime_type(
            "image", ImageContent(url="https://example.com/pic.webp")
        )
        == "image/webp"
    )
    assert (
        GeminiAdapter._media_mime_type(
            "image",
            ImageContent(url="https://example.com/blob", format="png"),
        )
        == "image/png"
    )
    with pytest.raises(InvalidRequestError, match="MIME type"):
        GeminiAdapter._media_mime_type(
            "image", ImageContent(url="https://example.com/blob")
        )
    assert (
        GeminiAdapter._media_mime_type(
            "image", SimpleNamespace(mime_type=None, url=None, format="tiff")
        )
        == "image/tiff"
    )
    assert (
        GeminiAdapter._media_mime_type(
            "audio", SimpleNamespace(mime_type=None, url=None, format=None)
        )
        == "audio/mpeg"
    )

    # _inline_media strips data URI header and infers mime_type
    adapter = _gemini()
    mime, data = adapter._inline_media(
        "image",
        SimpleNamespace(
            mime_type=None,
            url=None,
            format="png",
            base64="data:image/webp;base64,YWJj",
        ),
    )
    assert mime == "image/webp" and data == "YWJj"

    assert adapter.convert_tools([]) is None
    assert adapter._tool_call_from_part(SimpleNamespace()) is None
