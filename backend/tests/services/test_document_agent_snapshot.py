"""Snapshot freezing must reject oversize input instead of truncating it."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from app.collab.mentions import DOCUMENT_FRAGMENT
from app.services.document_agent import (
    DOCUMENT_AGENT_BLOCK_TYPE,
    MAX_BLOCK_CHARS,
    MAX_SNAPSHOT_BYTES,
    DocumentSnapshotTooLarge,
    blocks_from_json,
    blocks_from_yjs,
    build_snapshot,
)


def _block(block_id: str, text: str, block_type: str = "paragraph"):
    return {
        "id": block_id,
        "type": block_type,
        "content": [{"type": "text", "text": text}],
        "children": [],
    }


def test_oversized_snapshot_is_rejected_not_trimmed():
    content = [
        _block("a", "x" * MAX_SNAPSHOT_BYTES),
        _block("b", "still present would be silently dropped"),
    ]

    with pytest.raises(DocumentSnapshotTooLarge) as exc_info:
        build_snapshot(title="doc", content=content, state=None, update_id=None)

    error = exc_info.value
    assert error.blocks == 2
    assert error.size > MAX_SNAPSHOT_BYTES
    assert error.max_bytes == MAX_SNAPSHOT_BYTES


def test_single_block_text_is_not_silently_truncated():
    text = "y" * (MAX_BLOCK_CHARS + 500)
    content = [_block("long", text)]

    blocks, _ = build_snapshot(title="doc", content=content, state=None, update_id=None)

    assert len(blocks) == 1
    assert blocks[0]["text"] == text


def test_snapshot_excludes_agent_result_blocks():
    content = [
        _block("p", "body"),
        _block("r", "agent answer", block_type=DOCUMENT_AGENT_BLOCK_TYPE),
    ]

    blocks = blocks_from_json(content)

    assert [block["id"] for block in blocks] == ["p"]


def test_formula_source_is_preserved_in_json_and_yjs_snapshots():
    content = [
        {
            "id": "p",
            "type": "paragraph",
            "content": [
                {"type": "text", "text": "Value "},
                {"type": "mathInline", "props": {"latex": "x^2"}},
            ],
        },
        {"id": "m", "type": "mathBlock", "props": {"latex": "y=2"}},
    ]
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    paragraph = XmlElement("blockContainer", attributes={"id": "p"})
    root.children.append(paragraph)
    body = XmlElement("paragraph")
    paragraph.children.append(body)
    body.children.append(XmlText("Value "))
    body.children.append(XmlElement("mathInline", attributes={"latex": "x^2"}))
    block = XmlElement("blockContainer", attributes={"id": "m"})
    root.children.append(block)
    block.children.append(XmlElement("mathBlock", attributes={"latex": "y=2"}))

    assert [b["text"] for b in blocks_from_json(content)] == ["Value $x^2$", "$$y=2$$"]
    assert [b["text"] for b in blocks_from_yjs(doc.get_update())] == [
        "Value $x^2$",
        "$$y=2$$",
    ]


def test_snapshot_hash_is_stable_for_same_content():
    content = [_block("p", "body")]

    first = build_snapshot(title="doc", content=content, state=None, update_id=None)
    second = build_snapshot(title="doc", content=content, state=None, update_id=None)

    assert first == second


def test_json_media_blocks_freeze_identity_and_legacy_locator():
    asset_id = str(uuid4())
    blocks = blocks_from_json(
        [
            {
                "id": "img",
                "type": "image",
                "props": {
                    "url": (
                        "/api/v1/upload/files/projects/2026/11/a.png?exp=1&sig=legacy"
                    ),
                    "assetId": asset_id,
                    "caption": "diagram",
                },
            },
            {
                "id": "doc",
                "type": "file",
                "props": {
                    "url": "https://example.com/report.pdf",
                    "assetId": asset_id,
                    "name": "report.pdf",
                },
            },
            _block("p", "body"),
        ]
    )
    by_id = {block["id"]: block for block in blocks}

    assert by_id["img"]["media"] == [
        {
            "index": 0,
            "kind": "image",
            "asset_id": asset_id,
            "storage_key": "projects/2026/11/a.png",
            "url": ("/api/v1/upload/files/projects/2026/11/a.png?exp=1&sig=legacy"),
            "name": "a.png",
        }
    ]
    # An asset id still resolves a block whose legacy URL is external; the
    # external URL itself is never frozen as a locator.
    assert by_id["doc"]["media"] == [
        {
            "index": 0,
            "kind": "file",
            "asset_id": asset_id,
            "name": "report.pdf",
        }
    ]
    assert "media" not in by_id["p"]


def test_media_with_only_unsafe_url_is_not_attachable():
    blocks = blocks_from_json(
        [
            {"id": "img", "type": "image", "props": {"url": "https://x.test/a.png"}},
            {
                "id": "data",
                "type": "image",
                "props": {"url": "data:image/png;base64,AA"},
            },
        ]
    )

    assert all("media" not in block for block in blocks)


def test_media_row_items_are_flattened_and_filtered():
    blocks = blocks_from_json(
        [
            {
                "id": "row",
                "type": "mediaRow",
                "props": {
                    "items": json.dumps(
                        [
                            {
                                "url": "/api/v1/upload/files/projects/2026/11/a.png",
                                "assetId": "asset-1",
                                "name": "a.png",
                                "mime": "image/png",
                                "kind": "image",
                            },
                            {
                                "url": "/api/v1/upload/files/projects/2026/11/b.mp4",
                                "assetId": "asset-2",
                                "name": "b.mp4",
                                "mime": "video/mp4",
                                "kind": "video",
                            },
                            {
                                "url": "/api/v1/upload/files/projects/2026/11/c.pdf",
                                "name": "c.pdf",
                                "mime": "application/pdf",
                            },
                            {
                                "url": "https://x.test/d.pdf",
                                "name": "d.pdf",
                            },
                        ]
                    )
                },
            }
        ]
    )

    media = blocks[0]["media"]
    assert [item["index"] for item in media] == [0, 1]
    assert [item["kind"] for item in media] == ["image", "file"]
    assert media[0]["asset_id"] == "asset-1"
    assert media[0]["storage_key"] == "projects/2026/11/a.png"
    assert media[1]["storage_key"] == "projects/2026/11/c.pdf"
    assert "asset_id" not in media[1]
    assert media[1]["mime"] == "application/pdf"


def test_yjs_media_blocks_read_identity_attributes():
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    for block_id, block_type, attributes in (
        (
            "img",
            "image",
            {
                "url": "/api/v1/upload/files/projects/2026/11/a.png",
                "assetId": "asset-1",
                "caption": "diagram",
            },
        ),
        (
            "doc",
            "file",
            {
                "url": "/api/v1/upload/files/projects/2026/11/b.pdf",
                "name": "report.pdf",
            },
        ),
    ):
        container = XmlElement("blockContainer", attributes={"id": block_id})
        root.children.append(container)
        container.children.append(XmlElement(block_type, attributes=attributes))

    blocks = blocks_from_yjs(doc.get_update())

    assert blocks[0]["media"] == [
        {
            "index": 0,
            "kind": "image",
            "asset_id": "asset-1",
            "storage_key": "projects/2026/11/a.png",
            "url": "/api/v1/upload/files/projects/2026/11/a.png",
            "name": "a.png",
        }
    ]
    assert blocks[1]["media"] == [
        {
            "index": 0,
            "kind": "file",
            "storage_key": "projects/2026/11/b.pdf",
            "url": "/api/v1/upload/files/projects/2026/11/b.pdf",
            "name": "report.pdf",
        }
    ]


def test_yjs_media_row_reads_items_attribute():
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    container = XmlElement("blockContainer", attributes={"id": "row"})
    root.children.append(container)
    container.children.append(
        XmlElement(
            "mediaRow",
            attributes={
                "items": json.dumps(
                    [
                        {
                            "url": "/api/v1/upload/files/projects/2026/11/a.png",
                            "assetId": "asset-1",
                            "name": "a.png",
                            "mime": "image/png",
                            "kind": "image",
                        },
                        {
                            "url": "/api/v1/upload/files/projects/2026/11/b.pdf",
                            "mime": "application/pdf",
                        },
                    ]
                )
            },
        )
    )

    blocks = blocks_from_yjs(doc.get_update())

    assert [item["kind"] for item in blocks[0]["media"]] == ["image", "file"]
    assert [item["index"] for item in blocks[0]["media"]] == [0, 1]
    assert blocks[0]["media"][1]["storage_key"] == "projects/2026/11/b.pdf"


def test_snapshot_hash_includes_media_identity():
    def content(asset_id: str):
        return [
            {
                "id": "img",
                "type": "image",
                "props": {
                    "url": "/api/v1/upload/files/projects/2026/11/a.png",
                    "assetId": asset_id,
                },
            }
        ]

    first = build_snapshot(
        title="doc", content=content("asset-1"), state=None, update_id=None
    )
    second = build_snapshot(
        title="doc", content=content("asset-2"), state=None, update_id=None
    )

    assert first[1] != second[1]
