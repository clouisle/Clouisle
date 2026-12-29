"""Rich BlockNote JSON and live Yjs CRDT editing helpers for Colsland Bot."""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

import redis.asyncio as redis
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from app.collab.bus import UPDATE_PREFIX, channel_for
from app.collab.mentions import DOCUMENT_FRAGMENT
from app.collab.schema import AGENT_MENTION_TAG, MENTION_TAG
from app.core.config import settings
from app.schemas.response import BusinessError, ResponseCode
from app.services.document_agent import blocks_from_yjs

logger = logging.getLogger(__name__)

MEDIA_BLOCK_TYPES = frozenset({"image", "file", "video", "audio"})
SUPPORTED_BLOCK_TYPES = frozenset(
    {
        "paragraph",
        "heading",
        "bulletListItem",
        "numberedListItem",
        "checkListItem",
        "codeBlock",
        "quote",
        "embed",
        "table",
        *MEDIA_BLOCK_TYPES,
    }
)
SUPPORTED_OPERATIONS = frozenset(
    {
        "append",
        "insert_after",
        "insert_before",
        "update_block",
        "delete_blocks",
        "replace_all",
    }
)
_OP_ALLOWED_FIELDS: dict[str, frozenset[str]] = {
    "append": frozenset({"op", "blocks", "paragraphs"}),
    "insert_after": frozenset({"op", "target_block_id", "blocks", "paragraphs"}),
    "insert_before": frozenset({"op", "target_block_id", "blocks", "paragraphs"}),
    "update_block": frozenset(
        {
            "op",
            "block_id",
            "text",
            "find",
            "replace",
            "replace_all_matches",
            "type",
            "level",
            "checked",
            "language",
            "url",
            "title",
            "asset_id",
            "name",
            "caption",
            "mime",
            "rows",
            "header_row",
        }
    ),
    "delete_blocks": frozenset({"op", "block_ids"}),
    "replace_all": frozenset({"op", "blocks", "paragraphs"}),
}
_BLOCK_ALLOWED_FIELDS = frozenset(
    {
        "type",
        "text",
        "level",
        "checked",
        "language",
        "url",
        "title",
        "asset_id",
        "name",
        "caption",
        "mime",
        "rows",
        "header_row",
    }
)
_DEFAULT_TEXT_PROPS: dict[str, Any] = {
    "textColor": "default",
    "backgroundColor": "default",
    "textAlignment": "left",
}
_INSERT_START_SENTINEL = "__start__"
_INSERT_END_SENTINEL = "__end__"
_MAX_TABLE_ROWS = 200
_MAX_TABLE_COLS = 50
_MAX_OPERATIONS = 100
_MAX_BLOCKS_PER_OPERATION = 100
_MAX_DOCUMENT_BLOCKS = 2000


@dataclass(frozen=True, slots=True)
class BlockSpec:
    """Validated, format-agnostic representation of a single BlockNote block."""

    type: str
    text: str
    level: int | None = None
    checked: bool | None = None
    language: str | None = None
    url: str | None = None
    title: str | None = None
    asset_id: str | None = None
    name: str | None = None
    caption: str | None = None
    mime: str | None = None
    rows: tuple[tuple[str, ...], ...] | None = None
    header_row: bool | None = None


def _validation_error(
    field: str, detail: str | None = None, **extra: Any
) -> BusinessError:
    data: dict[str, Any] = {"field": field}
    if detail:
        data["detail"] = detail
    data.update(extra)
    return BusinessError(
        code=ResponseCode.VALIDATION_ERROR,
        msg_key="validation_error",
        data=data,
    )


def _validate_embed_url(raw_url: Any, *, field_name: str) -> str:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise _validation_error(
            field_name, "embed url must be a non-empty http/https URL"
        )
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise _validation_error(
            field_name, "embed url must start with http:// or https://"
        )
    return url


def _validate_table_rows(
    raw_rows: Any, *, field_name: str
) -> tuple[tuple[str, ...], ...]:
    if not isinstance(raw_rows, list) or not raw_rows:
        raise _validation_error(
            field_name, "table rows must be a non-empty array of row arrays"
        )
    if len(raw_rows) > _MAX_TABLE_ROWS:
        raise _validation_error(
            field_name, f"table rows exceed maximum of {_MAX_TABLE_ROWS}"
        )
    normalized: list[tuple[str, ...]] = []
    max_cols = 0
    for row in raw_rows:
        if not isinstance(row, list) or not row:
            raise _validation_error(
                field_name, "each table row must be a non-empty array of cell values"
            )
        if len(row) > _MAX_TABLE_COLS:
            raise _validation_error(
                field_name, f"table columns exceed maximum of {_MAX_TABLE_COLS}"
            )
        cells = tuple("" if cell is None else str(cell) for cell in row)
        max_cols = max(max_cols, len(cells))
        normalized.append(cells)
    # Pad ragged rows so every row renders the same column count cleanly.
    return tuple(
        row + ("",) * (max_cols - len(row)) if len(row) < max_cols else row
        for row in normalized
    )


def _normalize_media_block(
    raw_type: str,
    raw: dict[str, Any],
    *,
    field_name: str,
    resolved_assets: dict[str, dict[str, Any]] | None,
) -> BlockSpec:
    raw_asset_id = raw.get("asset_id")
    if not isinstance(raw_asset_id, str) or not raw_asset_id.strip():
        raise _validation_error(
            field_name,
            f"{raw_type} block requires 'asset_id' from colsland_add_project_asset or colsland_list_project_tree",
        )
    key = raw_asset_id.strip()
    meta = (resolved_assets or {}).get(key)
    if meta is None:
        raise _validation_error(
            field_name,
            f"asset_id '{key}' is not resolved in this project",
        )
    raw_name = raw.get("name")
    if raw_name is None:
        name = str(meta.get("name") or "")
    elif isinstance(raw_name, str):
        name = raw_name.strip() or str(meta.get("name") or "")
    else:
        raise _validation_error(field_name, "media name must be a string")

    raw_caption = raw.get("caption", "")
    if raw_caption is None:
        caption = ""
    elif isinstance(raw_caption, str):
        caption = raw_caption
    else:
        raise _validation_error(field_name, "media caption must be a string")

    return BlockSpec(
        type=raw_type,
        text="",
        url=str(meta.get("url") or ""),
        asset_id=str(meta.get("asset_id") or key),
        name=name,
        caption=caption,
        mime=str(meta.get("mime") or raw.get("mime") or ""),
    )


def _normalize_single_block(
    raw: Any,
    *,
    field_name: str = "blocks",
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> BlockSpec:
    if isinstance(raw, str):
        return BlockSpec(type="paragraph", text=raw)
    if not isinstance(raw, dict):
        raise _validation_error(field_name, "each block must be an object or string")
    unknown = sorted(set(raw.keys()) - _BLOCK_ALLOWED_FIELDS)
    if unknown:
        raise _validation_error(
            field_name,
            f"unknown block fields: {unknown}",
            unknown_fields=unknown,
            allowed_fields=sorted(_BLOCK_ALLOWED_FIELDS),
        )
    raw_type = raw.get("type", "paragraph")
    if not isinstance(raw_type, str) or raw_type not in SUPPORTED_BLOCK_TYPES:
        raise _validation_error(
            field_name,
            f"unsupported block type: {raw_type!r}",
            allowed_types=sorted(SUPPORTED_BLOCK_TYPES),
        )

    if raw_type == "embed":
        url = _validate_embed_url(raw.get("url"), field_name=field_name)
        raw_title = raw.get("title", "")
        if raw_title is None:
            title = ""
        elif isinstance(raw_title, str):
            title = raw_title
        else:
            raise _validation_error(field_name, "embed title must be a string")
        return BlockSpec(type="embed", text="", url=url, title=title)

    if raw_type in MEDIA_BLOCK_TYPES:
        return _normalize_media_block(
            raw_type, raw, field_name=field_name, resolved_assets=resolved_assets
        )

    if raw_type == "table":
        rows = _validate_table_rows(raw.get("rows"), field_name=field_name)
        raw_header = raw.get("header_row", True)
        if not isinstance(raw_header, bool):
            raise _validation_error(field_name, "header_row must be boolean")
        return BlockSpec(type="table", text="", rows=rows, header_row=raw_header)

    raw_text = raw.get("text", "")
    if raw_text is None:
        text = ""
    elif isinstance(raw_text, str):
        text = raw_text
    else:
        raise _validation_error(field_name, "block text must be a string")

    level: int | None = None
    checked: bool | None = None
    language: str | None = None

    if raw_type == "heading":
        raw_level = raw.get("level", 1)
        if isinstance(raw_level, bool) or raw_level not in (1, 2, 3):
            raise _validation_error(field_name, "heading level must be 1, 2, or 3")
        level = int(raw_level)
    elif raw_type == "checkListItem":
        raw_checked = raw.get("checked", False)
        if not isinstance(raw_checked, bool):
            raise _validation_error(field_name, "checkListItem checked must be boolean")
        checked = raw_checked
    elif raw_type == "codeBlock":
        raw_language = raw.get("language", "")
        if raw_language is None:
            language = ""
        elif isinstance(raw_language, str):
            language = raw_language
        else:
            raise _validation_error(field_name, "codeBlock language must be a string")

    return BlockSpec(
        type=raw_type,
        text=text,
        level=level,
        checked=checked,
        language=language,
    )


def extract_referenced_asset_ids(
    *,
    blocks: Any = None,
    operations: Any = None,
) -> list[str]:
    """Collect distinct ``asset_id`` strings referenced by blocks or edit operations."""
    seen: list[str] = []

    def _visit_block(item: Any) -> None:
        if not isinstance(item, dict):
            return
        raw_id = item.get("asset_id")
        if isinstance(raw_id, str) and raw_id.strip():
            value = raw_id.strip()
            if value not in seen:
                seen.append(value)

    if isinstance(blocks, list):
        for item in blocks:
            _visit_block(item)
    if isinstance(operations, list):
        for op_item in operations:
            if not isinstance(op_item, dict):
                continue
            _visit_block(op_item)
            nested_blocks = op_item.get("blocks")
            if isinstance(nested_blocks, list):
                for item in nested_blocks:
                    _visit_block(item)
    return seen


def normalize_block_inputs(
    blocks: Any = None,
    paragraphs: Any = None,
    *,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> list[BlockSpec]:
    """Validate and merge structured ``blocks`` and plain-text ``paragraphs``."""
    specs: list[BlockSpec] = []
    if paragraphs is not None:
        if not isinstance(paragraphs, list):
            raise _validation_error("paragraphs", "must be an array of strings")
        for item in paragraphs:
            specs.append(BlockSpec(type="paragraph", text=str(item)))
    if blocks is not None:
        if not isinstance(blocks, list):
            raise _validation_error("blocks", "must be an array of block objects")
        for item in blocks:
            specs.append(_normalize_single_block(item, resolved_assets=resolved_assets))
    return specs


def _json_props_for_spec(spec: BlockSpec) -> dict[str, Any]:
    if spec.type == "embed":
        return {
            "url": spec.url or "",
            "title": spec.title or "",
            "previewWidth": 0,
            "previewHeight": 0,
            "previewCentered": False,
            "previewAlign": "",
            "customTextColor": "",
            "customBackgroundColor": "",
        }
    if spec.type in MEDIA_BLOCK_TYPES:
        return {
            "backgroundColor": "default",
            "name": spec.name or "",
            "url": spec.url or "",
            "caption": spec.caption or "",
            "assetId": spec.asset_id or "",
            "mime": spec.mime or "",
            "textAlignment": "left",
        }
    if spec.type == "table":
        return {
            "textColor": "default",
            "backgroundColor": "default",
        }
    if spec.type == "codeBlock":
        return {"language": spec.language or ""}
    props = dict(_DEFAULT_TEXT_PROPS)
    if spec.type == "heading":
        props["level"] = spec.level if spec.level is not None else 1
    elif spec.type == "checkListItem":
        props["checked"] = bool(spec.checked)
    return props


def _build_json_table_content(spec: BlockSpec) -> dict[str, Any]:
    rows = spec.rows or ()
    col_count = len(rows[0]) if rows else 0
    return {
        "type": "tableContent",
        "columnWidths": [None] * col_count,
        "headerRows": 1 if spec.header_row else 0,
        "rows": [
            {
                "cells": [
                    {
                        "type": "tableCell",
                        "content": (
                            [{"type": "text", "text": cell, "styles": {}}]
                            if cell
                            else []
                        ),
                        "props": {
                            "colspan": 1,
                            "rowspan": 1,
                            "backgroundColor": "default",
                            "textColor": "default",
                            "textAlignment": "left",
                        },
                    }
                    for cell in row
                ]
            }
            for row in rows
        ],
    }


def build_json_blocks(specs: list[BlockSpec]) -> list[dict[str, Any]]:
    """Convert validated block specs into BlockNote JSON block dicts."""
    result: list[dict[str, Any]] = []
    for spec in specs:
        block: dict[str, Any] = {
            "id": str(uuid4()),
            "type": spec.type,
            "props": _json_props_for_spec(spec),
            "children": [],
        }
        if spec.type == "table":
            block["content"] = _build_json_table_content(spec)
        elif spec.type != "embed" and spec.type not in MEDIA_BLOCK_TYPES:
            block["content"] = (
                [{"type": "text", "text": spec.text, "styles": {}}] if spec.text else []
            )
        result.append(block)
    return result


def _resolve_updated_text(
    existing_text: str, op_item: dict[str, Any]
) -> tuple[bool, str]:
    """Resolve full replacement (``text``) or partial substitution (``find``/``replace``)."""
    has_text = "text" in op_item
    has_find = "find" in op_item
    has_replace = "replace" in op_item
    has_all = "replace_all_matches" in op_item

    if has_text and (has_find or has_replace or has_all):
        raise _validation_error(
            "operations",
            "cannot combine 'text' with 'find'/'replace'; use one mode",
        )
    if has_replace and not has_find:
        raise _validation_error("find", "'find' is required when using 'replace'")
    if has_all and not has_find:
        raise _validation_error(
            "find", "'find' is required when using 'replace_all_matches'"
        )
    if has_find:
        needle = op_item["find"]
        if not isinstance(needle, str) or not needle:
            raise _validation_error("find", "'find' must be a non-empty string")
        replacement = op_item.get("replace", "")
        if replacement is None:
            replacement = ""
        elif not isinstance(replacement, str):
            raise _validation_error("replace", "'replace' must be a string")
        replace_all_matches = op_item.get("replace_all_matches", False)
        if not isinstance(replace_all_matches, bool):
            raise _validation_error("replace_all_matches", "must be a boolean")
        if needle not in existing_text:
            raise _validation_error(
                "find",
                f"text {needle!r} not found in target block",
            )
        if replace_all_matches:
            return True, existing_text.replace(needle, replacement)
        return True, existing_text.replace(needle, replacement, 1)

    if has_text:
        raw = op_item["text"]
        if raw is None:
            return True, ""
        if isinstance(raw, str):
            return True, raw
        raise _validation_error("text", "must be a string")
    return False, existing_text


def _format_link_text(text: str, href: Any) -> str:
    """Mirror ``document_agent._format_link`` so edit text matches read output."""
    url = str(href or "").strip()
    if not url:
        return text
    if not text:
        return url
    return f"{text} ({url})"


def _extract_json_inline_text(items: Any) -> str:
    if isinstance(items, str):
        return items
    if not isinstance(items, list):
        return ""
    parts: list[str] = []
    for item in items:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            item_type = item.get("type")
            if item_type == "text" or (
                item_type is None and isinstance(item.get("text"), str)
            ):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
            elif item_type == "link":
                inner = _extract_json_inline_text(item.get("content"))
                parts.append(_format_link_text(inner, item.get("href")))
            elif item_type == MENTION_TAG:
                props = item.get("props") if isinstance(item.get("props"), dict) else {}
                label = props.get("label") or props.get("userId") or ""
                parts.append(f"@{label}" if label else "@")
            elif item_type == AGENT_MENTION_TAG:
                props = item.get("props") if isinstance(item.get("props"), dict) else {}
                label = props.get("label") or props.get("agentName") or ""
                parts.append(f"@{label}" if label else "@")
            elif item_type == "mathInline":
                props = item.get("props") if isinstance(item.get("props"), dict) else {}
                parts.append(f"${props.get('latex') or ''}$")
    return "".join(parts)


def _extract_json_block_text(block: dict[str, Any]) -> str:
    return _extract_json_inline_text(block.get("content"))


def _json_inline_segments(items: list[Any]) -> list[dict[str, Any]]:
    """Flatten BlockNote JSON inline content into editable/synthetic text segments.

    Link nodes render as ``label (https://...)`` just like ``colsland_read_document``;
    the URL suffix is a synthetic, non-editable segment so find/replace can see
    the same text without corrupting link attributes.
    """
    segments: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if isinstance(item, str):
            segments.append(
                {"parent": items, "index": idx, "kind": "str", "text": item}
            )
        elif isinstance(item, dict):
            item_type = item.get("type")
            if item_type == "text" or (
                item_type is None and isinstance(item.get("text"), str)
            ):
                text = item.get("text") if isinstance(item.get("text"), str) else ""
                segments.append(
                    {
                        "parent": items,
                        "index": idx,
                        "kind": "text_dict",
                        "text": text,
                    }
                )
            elif item_type == "link":
                group = {"parent": items, "index": idx}
                inner = item.get("content")
                if isinstance(inner, list):
                    inner_segments = _json_inline_segments(inner)
                    for seg in inner_segments:
                        seg["link_group"] = group
                    segments.extend(inner_segments)
                    inner_text = "".join(s["text"] for s in inner_segments)
                elif isinstance(inner, str):
                    segments.append(
                        {
                            "parent": items,
                            "index": idx,
                            "kind": "link_str",
                            "text": inner,
                            "link_group": group,
                        }
                    )
                    inner_text = inner
                else:
                    inner_text = ""
                href = str(item.get("href") or "").strip()
                if href:
                    segments.append(
                        {
                            "parent": items,
                            "index": idx,
                            "kind": "link_href",
                            "text": f" ({href})" if inner_text else href,
                            "link_group": group,
                        }
                    )
            else:
                segments.append(
                    {
                        "parent": items,
                        "index": idx,
                        "kind": "atomic",
                        "text": _extract_json_inline_text([item]),
                    }
                )
    return segments


def _apply_json_find_replace(
    content: Any,
    needle: str,
    replacement: str,
    *,
    replace_all: bool,
) -> Any:
    """Apply ``find``/``replace`` while preserving non-text inline nodes and styles."""
    if isinstance(content, str):
        if replace_all:
            return content.replace(needle, replacement)
        return content.replace(needle, replacement, 1)
    if not isinstance(content, list):
        return (
            [{"type": "text", "text": replacement, "styles": {}}] if replacement else []
        )

    search_from = 0
    while True:
        segments = _json_inline_segments(content)
        spans: list[dict[str, Any]] = []
        groups: dict[int, dict[str, Any]] = {}
        cursor = 0
        for seg in segments:
            seg_end = cursor + len(seg["text"])
            spans.append({"start": cursor, "end": seg_end, "seg": seg})
            group = seg.get("link_group")
            if group is not None:
                group_id = id(group)
                info = groups.get(group_id)
                if info is None:
                    groups[group_id] = {
                        "group": group,
                        "start": cursor,
                        "end": seg_end,
                    }
                else:
                    info["start"] = min(info["start"], cursor)
                    info["end"] = max(info["end"], seg_end)
            cursor = seg_end
        full_text = "".join(seg["text"] for seg in segments)
        match_start = full_text.find(needle, search_from)
        if match_start < 0:
            break
        match_end = match_start + len(needle)
        overlapping = [
            span
            for span in spans
            if span["end"] > match_start and span["start"] < match_end
        ]
        if not overlapping:
            break

        for span in overlapping:
            seg = span["seg"]
            if seg["kind"] == "atomic" and not (
                match_start <= span["start"] and match_end >= span["end"]
            ):
                raise _validation_error(
                    "find",
                    "match partially overlaps an atomic inline node; "
                    "replace the entire token instead",
                )

        full_groups: dict[int, dict[str, Any]] = {}
        for span in overlapping:
            seg = span["seg"]
            group = seg.get("link_group")
            if group is None:
                continue
            group_id = id(group)
            info = groups[group_id]
            if match_start <= info["start"] and match_end >= info["end"]:
                full_groups[group_id] = info
            elif seg["kind"] == "link_href":
                raise _validation_error(
                    "find",
                    "match partially overlaps a link URL; "
                    "replace the entire link text instead",
                )

        first_span = overlapping[0]
        first_group = first_span["seg"].get("link_group")
        handled_groups: set[int] = set()
        # Mutate in reverse document order so list indices remain valid on deletions.
        for span in reversed(overlapping):
            seg = span["seg"]
            group = seg.get("link_group")
            if group is not None and id(group) in full_groups:
                group_id = id(group)
                if group_id in handled_groups:
                    continue
                handled_groups.add(group_id)
                parent_list = group["parent"]
                idx = group["index"]
                is_first = first_group is group
                if is_first and replacement:
                    parent_list[idx] = {
                        "type": "text",
                        "text": replacement,
                        "styles": {},
                    }
                else:
                    del parent_list[idx]
                continue

            seg_start = span["start"]
            seg_text = seg["text"]
            is_first = span is first_span
            local_start = max(0, match_start - seg_start)
            local_end = min(len(seg_text), match_end - seg_start)
            insert_text = replacement if is_first else ""
            kind = seg["kind"]
            parent_list = seg["parent"]
            idx = seg["index"]
            if kind in ("text_dict", "str", "link_str"):
                new_text = seg_text[:local_start] + insert_text + seg_text[local_end:]
                if kind == "text_dict":
                    if new_text:
                        parent_list[idx]["text"] = new_text
                    else:
                        del parent_list[idx]
                elif kind == "str":
                    if new_text:
                        parent_list[idx] = new_text
                    else:
                        del parent_list[idx]
                else:  # link_str
                    if new_text:
                        parent_list[idx]["content"] = new_text
                    else:
                        del parent_list[idx]
            else:  # atomic inline node
                if is_first and replacement:
                    parent_list[idx] = {
                        "type": "text",
                        "text": replacement,
                        "styles": {},
                    }
                else:
                    del parent_list[idx]

        # Drop any link wrapper whose inline list was completely emptied.
        content[:] = [
            item
            for item in content
            if not (
                isinstance(item, dict)
                and item.get("type") == "link"
                and (
                    (isinstance(item.get("content"), list) and not item["content"])
                    or item.get("content") == ""
                )
            )
        ]

        if not replace_all:
            break
        search_from = match_start + len(replacement)

    return content


def _block_family(block_type: str) -> str:
    if block_type == "embed":
        return "embed"
    if block_type in MEDIA_BLOCK_TYPES:
        return "media"
    if block_type == "table":
        return "table"
    return "text"


def _merge_json_props(
    existing_props: dict[str, Any],
    spec: BlockSpec,
    *,
    current_type: str,
) -> dict[str, Any]:
    defaults = _json_props_for_spec(spec)
    if _block_family(current_type) != _block_family(spec.type):
        return defaults
    merged = dict(existing_props)
    for key, val in defaults.items():
        if key not in merged:
            merged[key] = val
    if current_type != spec.type:
        if spec.type != "heading":
            merged.pop("level", None)
        if spec.type != "checkListItem":
            merged.pop("checked", None)
        if spec.type != "codeBlock":
            merged.pop("language", None)
    if spec.type == "embed":
        merged["url"] = spec.url or ""
        merged["title"] = spec.title or ""
    elif spec.type in MEDIA_BLOCK_TYPES:
        merged["url"] = spec.url or ""
        merged["name"] = spec.name or ""
        merged["caption"] = spec.caption or ""
        merged["assetId"] = spec.asset_id or ""
        merged["mime"] = spec.mime or ""
    elif spec.type == "heading":
        merged["level"] = spec.level if spec.level is not None else 1
    elif spec.type == "checkListItem":
        merged["checked"] = bool(spec.checked)
    elif spec.type == "codeBlock":
        merged["language"] = spec.language or ""
    return merged


def _find_json_block_location(
    blocks: list[dict[str, Any]], target_id: str
) -> tuple[list[dict[str, Any]], int] | None:
    for idx, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        if str(block.get("id") or "") == target_id:
            return blocks, idx
        children = block.get("children")
        if isinstance(children, list):
            found = _find_json_block_location(children, target_id)
            if found is not None:
                return found
    return None


def _parse_block_id_list(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise _validation_error("block_ids", "must be a non-empty array of block IDs")
    if len(raw) > _MAX_BLOCKS_PER_OPERATION:
        raise _validation_error(
            "block_ids",
            f"at most {_MAX_BLOCKS_PER_OPERATION} blocks may be targeted per operation",
        )
    ids: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise _validation_error(
                "block_ids", "each block ID must be a non-empty string"
            )
        ids.append(item.strip())
    return ids


def _validate_operations(operations: Any) -> list[dict[str, Any]]:
    if not isinstance(operations, list) or not operations:
        raise _validation_error(
            "operations",
            "must be a non-empty array of operations",
            allowed_ops=sorted(SUPPORTED_OPERATIONS),
        )
    if len(operations) > _MAX_OPERATIONS:
        raise _validation_error(
            "operations",
            f"at most {_MAX_OPERATIONS} operations are allowed per edit",
        )
    validated: list[dict[str, Any]] = []
    for op_item in operations:
        if not isinstance(op_item, dict):
            raise _validation_error("operations", "each operation must be an object")
        op_name = op_item.get("op")
        if not isinstance(op_name, str) or op_name not in SUPPORTED_OPERATIONS:
            raise _validation_error(
                "op",
                f"unsupported op: {op_name!r}",
                allowed_ops=sorted(SUPPORTED_OPERATIONS),
            )
        allowed = _OP_ALLOWED_FIELDS[op_name]
        unknown = sorted(set(op_item.keys()) - allowed)
        if unknown:
            raise _validation_error(
                "operations",
                f"unknown fields for op '{op_name}': {unknown}",
                op=op_name,
                unknown_fields=unknown,
                allowed_fields=sorted(allowed),
            )
        validated.append(op_item)
    return validated


def _validate_operation_block_count(specs: list[BlockSpec], field_name: str) -> None:
    if len(specs) > _MAX_BLOCKS_PER_OPERATION:
        raise _validation_error(
            field_name,
            f"at most {_MAX_BLOCKS_PER_OPERATION} blocks are allowed per operation",
        )


def _validate_document_block_count(count: int) -> None:
    if count > _MAX_DOCUMENT_BLOCKS:
        raise _validation_error(
            "blocks",
            f"document block count exceeds maximum of {_MAX_DOCUMENT_BLOCKS}",
            max_blocks=_MAX_DOCUMENT_BLOCKS,
            blocks=count,
        )


def _require_non_empty_specs(
    op_item: dict[str, Any],
    field_name: str,
    *,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> list[BlockSpec]:
    specs = normalize_block_inputs(
        op_item.get("blocks"),
        op_item.get("paragraphs"),
        resolved_assets=resolved_assets,
    )
    if not specs:
        raise _validation_error(field_name, "at least one block is required")
    _validate_operation_block_count(specs, field_name)
    return specs


def _apply_json_update(
    block: dict[str, Any],
    op_item: dict[str, Any],
    *,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> None:
    current_type = str(block.get("type") or "paragraph")
    new_type = op_item.get("type", current_type)
    if not isinstance(new_type, str) or new_type not in SUPPORTED_BLOCK_TYPES:
        raise _validation_error(
            "type",
            f"unsupported block type: {new_type!r}",
            allowed_types=sorted(SUPPORTED_BLOCK_TYPES),
        )

    existing_props = block.get("props") if isinstance(block.get("props"), dict) else {}
    if new_type == "embed":
        spec = _normalize_single_block(
            {
                "type": "embed",
                "url": op_item.get("url", existing_props.get("url", "")),
                "title": op_item.get("title", existing_props.get("title", "")),
            },
            field_name="operations",
        )
        block["type"] = "embed"
        block["props"] = _merge_json_props(
            existing_props, spec, current_type=current_type
        )
        block.pop("content", None)
        return

    if new_type in MEDIA_BLOCK_TYPES:
        if "asset_id" in op_item:
            spec = _normalize_single_block(
                {
                    "type": new_type,
                    "asset_id": op_item["asset_id"],
                    "name": op_item.get("name"),
                    "caption": op_item.get(
                        "caption", existing_props.get("caption", "")
                    ),
                    "mime": op_item.get("mime", existing_props.get("mime", "")),
                },
                field_name="operations",
                resolved_assets=resolved_assets,
            )
            block["type"] = spec.type
            block["props"] = _merge_json_props(
                existing_props, spec, current_type=current_type
            )
            block.pop("content", None)
            return
        # Update caption/name metadata on an existing media block without changing asset.
        existing_asset_id = str(existing_props.get("assetId") or "")
        existing_url = str(existing_props.get("url") or "")
        if not existing_url and not existing_asset_id:
            raise _validation_error(
                "asset_id",
                f"{new_type} block requires 'asset_id'",
            )
        spec = BlockSpec(
            type=new_type,
            text="",
            url=existing_url,
            asset_id=existing_asset_id,
            name=(
                str(op_item["name"])
                if op_item.get("name") is not None
                else str(existing_props.get("name") or "")
            ),
            caption=(
                str(op_item["caption"])
                if op_item.get("caption") is not None
                else str(existing_props.get("caption") or "")
            ),
            mime=str(op_item.get("mime", existing_props.get("mime") or "")),
        )
        block["type"] = spec.type
        block["props"] = _merge_json_props(
            existing_props, spec, current_type=current_type
        )
        block.pop("content", None)
        return

    if new_type == "table":
        existing_header_row: bool | None = None
        if current_type == "table":
            body = block.get("content")
            if isinstance(body, dict) and isinstance(body.get("headerRows"), int):
                existing_header_row = body["headerRows"] > 0
        header_row_value = (
            op_item["header_row"]
            if "header_row" in op_item
            else (existing_header_row if existing_header_row is not None else True)
        )
        spec = _normalize_single_block(
            {
                "type": "table",
                "rows": op_item.get("rows"),
                "header_row": header_row_value,
            },
            field_name="operations",
        )
        block["type"] = "table"
        block["props"] = _merge_json_props(
            existing_props, spec, current_type=current_type
        )
        block["content"] = _build_json_table_content(spec)
        return

    text_changed, effective_text = _resolve_updated_text(
        _extract_json_block_text(block), op_item
    )
    spec_payload: dict[str, Any] = {"type": new_type, "text": effective_text}
    if new_type == "heading":
        spec_payload["level"] = op_item.get("level", existing_props.get("level", 1))
    elif new_type == "checkListItem":
        spec_payload["checked"] = op_item.get(
            "checked", existing_props.get("checked", False)
        )
    elif new_type == "codeBlock":
        spec_payload["language"] = op_item.get(
            "language", existing_props.get("language", "")
        )
    spec = _normalize_single_block(spec_payload, field_name="operations")

    block["type"] = spec.type
    block["props"] = _merge_json_props(existing_props, spec, current_type=current_type)
    if text_changed:
        if "find" in op_item:
            needle = op_item["find"]
            replacement = op_item.get("replace", "")
            if replacement is None:
                replacement = ""
            block["content"] = _apply_json_find_replace(
                block.get("content"),
                needle,
                replacement,
                replace_all=bool(op_item.get("replace_all_matches", False)),
            )
        else:
            block["content"] = (
                [{"type": "text", "text": spec.text, "styles": {}}] if spec.text else []
            )
    elif _block_family(current_type) != "text":
        # Converting a table/embed/media block to a text block without explicit
        # text must clear its structured content instead of leaving stale
        # tableContent/embed payloads attached to the new text block.
        block["content"] = []


def apply_operations_to_json(
    existing_blocks: list[dict[str, Any]] | None,
    operations: list[dict[str, Any]],
    *,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Apply structured edit operations to a BlockNote JSON block list."""
    ops = _validate_operations(operations)
    blocks: list[dict[str, Any]] = copy.deepcopy(existing_blocks or [])

    for op_item in ops:
        op_name = op_item["op"]
        if op_name == "append":
            specs = _require_non_empty_specs(
                op_item, "blocks", resolved_assets=resolved_assets
            )
            blocks.extend(build_json_blocks(specs))
        elif op_name in ("insert_after", "insert_before"):
            target_id = op_item.get("target_block_id")
            if not isinstance(target_id, str) or not target_id.strip():
                raise _validation_error("target_block_id", "must be a non-empty string")
            target_id = target_id.strip()
            new_blocks = build_json_blocks(
                _require_non_empty_specs(
                    op_item, "blocks", resolved_assets=resolved_assets
                )
            )
            if op_name == "insert_after" and target_id == _INSERT_START_SENTINEL:
                blocks[0:0] = new_blocks
            elif op_name == "insert_before" and target_id == _INSERT_END_SENTINEL:
                blocks.extend(new_blocks)
            else:
                location = _find_json_block_location(blocks, target_id)
                if location is None:
                    raise _validation_error(
                        "target_block_id", f"block not found: {target_id}"
                    )
                parent_list, index = location
                insert_at = index + 1 if op_name == "insert_after" else index
                parent_list[insert_at:insert_at] = new_blocks
        elif op_name == "update_block":
            block_id = op_item.get("block_id")
            if not isinstance(block_id, str) or not block_id.strip():
                raise _validation_error("block_id", "must be a non-empty string")
            location = _find_json_block_location(blocks, block_id.strip())
            if location is None:
                raise _validation_error("block_id", f"block not found: {block_id}")
            parent_list, index = location
            _apply_json_update(
                parent_list[index], op_item, resolved_assets=resolved_assets
            )
        elif op_name == "delete_blocks":
            block_ids = _parse_block_id_list(op_item.get("block_ids"))
            for target_id in block_ids:
                location = _find_json_block_location(blocks, target_id)
                if location is None:
                    raise _validation_error(
                        "block_ids", f"block not found: {target_id}"
                    )
                parent_list, index = location
                del parent_list[index]
        elif op_name == "replace_all":
            specs = normalize_block_inputs(
                op_item.get("blocks"),
                op_item.get("paragraphs"),
                resolved_assets=resolved_assets,
            )
            _validate_operation_block_count(specs, "blocks")
            blocks = build_json_blocks(specs)

    _validate_document_block_count(len(blocks))
    return blocks, len(ops)


# ---------------------------------------------------------------------------
# Live Yjs CRDT editing & cross-worker Redis broadcast
# ---------------------------------------------------------------------------


def _yjs_attrs_for_spec(spec: BlockSpec) -> dict[str, str]:
    if spec.type == "embed":
        return {"url": spec.url or "", "title": spec.title or ""}
    if spec.type in MEDIA_BLOCK_TYPES:
        return {
            "url": spec.url or "",
            "name": spec.name or "",
            "caption": spec.caption or "",
            "assetId": spec.asset_id or "",
            "mime": spec.mime or "",
        }
    if spec.type == "table":
        return {"textColor": "default", "backgroundColor": "default"}
    if spec.type == "codeBlock":
        return {"language": spec.language or ""}
    attrs = {
        "textColor": "default",
        "backgroundColor": "default",
        "textAlignment": "left",
    }
    if spec.type == "heading":
        attrs["level"] = str(spec.level if spec.level is not None else 1)
    elif spec.type == "checkListItem":
        attrs["checked"] = "true" if spec.checked else "false"
    return attrs


def _merge_yjs_attrs(
    existing_attrs: dict[str, Any],
    spec: BlockSpec,
    *,
    current_type: str,
) -> dict[str, Any]:
    defaults = _yjs_attrs_for_spec(spec)
    if _block_family(current_type) != _block_family(spec.type):
        return defaults
    merged = dict(existing_attrs)
    for key, val in defaults.items():
        if key not in merged:
            merged[key] = val
    if current_type != spec.type:
        if spec.type != "heading":
            merged.pop("level", None)
        if spec.type != "checkListItem":
            merged.pop("checked", None)
        if spec.type != "codeBlock":
            merged.pop("language", None)
    if spec.type == "embed":
        merged["url"] = spec.url or ""
        merged["title"] = spec.title or ""
    elif spec.type in MEDIA_BLOCK_TYPES:
        merged["url"] = spec.url or ""
        merged["name"] = spec.name or ""
        merged["caption"] = spec.caption or ""
        merged["assetId"] = spec.asset_id or ""
        merged["mime"] = spec.mime or ""
    elif spec.type == "heading":
        merged["level"] = str(spec.level if spec.level is not None else 1)
    elif spec.type == "checkListItem":
        merged["checked"] = "true" if spec.checked else "false"
    elif spec.type == "codeBlock":
        merged["language"] = spec.language or ""
    return merged


def _apply_yjs_attrs(el: XmlElement, merged: dict[str, Any]) -> None:
    existing = dict(el.attributes)
    for key in existing:
        if key not in merged:
            del el.attributes[key]
    for key, val in merged.items():
        if existing.get(key) != val:
            el.attributes[key] = val


def _populate_yjs_table(table_el: XmlElement, spec: BlockSpec) -> None:
    rows = spec.rows or ()
    for row_idx, row in enumerate(rows):
        row_el = XmlElement("tableRow")
        table_el.children.append(row_el)
        cell_tag = "tableHeader" if (spec.header_row and row_idx == 0) else "tableCell"
        for cell_text in row:
            # ProseMirror/BlockNote expects numeric colspan/rowspan (never strings
            # like "1", which cause string concatenation in prosemirror-tables).
            cell_el = XmlElement(
                cell_tag,
                attributes={
                    "colspan": 1,
                    "rowspan": 1,
                    "backgroundColor": "default",
                    "textColor": "default",
                    "textAlignment": "left",
                },
            )
            row_el.children.append(cell_el)
            para_el = XmlElement("tableParagraph")
            cell_el.children.append(para_el)
            if cell_text:
                para_el.children.append(XmlText(cell_text))


def _populate_yjs_content(
    container: XmlElement, spec: BlockSpec, *, index: int | None = None
) -> None:
    el = XmlElement(spec.type, attributes=_yjs_attrs_for_spec(spec))
    if index is None:
        container.children.append(el)
    else:
        container.children.insert(index, el)
    if spec.type == "table":
        _populate_yjs_table(el, spec)
    elif spec.type != "embed" and spec.type not in MEDIA_BLOCK_TYPES and spec.text:
        el.children.append(XmlText(spec.text))


def _insert_yjs_block_container(
    group: XmlElement,
    spec: BlockSpec,
    *,
    index: int | None = None,
    block_id: str | None = None,
) -> XmlElement:
    container = XmlElement(
        "blockContainer",
        attributes={"id": block_id or str(uuid4())},
    )
    if index is None:
        group.children.append(container)
    else:
        group.children.insert(index, container)
    _populate_yjs_content(container, spec)
    return container


def _ensure_root_block_group(root: XmlFragment) -> XmlElement:
    for child in root.children:
        if isinstance(child, XmlElement) and child.tag == "blockGroup":
            return child
    group = XmlElement("blockGroup")
    root.children.append(group)
    return group


def _find_yjs_block(
    group: XmlElement, target_id: str
) -> tuple[XmlElement, int, XmlElement] | None:
    for idx, child in enumerate(group.children):
        if not isinstance(child, XmlElement) or child.tag != "blockContainer":
            continue
        if child.attributes.get("id") == target_id:
            return group, idx, child
        for nested in child.children:
            if isinstance(nested, XmlElement) and nested.tag == "blockGroup":
                found = _find_yjs_block(nested, target_id)
                if found is not None:
                    return found
    return None


def _yjs_inline_text_chunks(node: XmlText) -> list[tuple[Any, dict[str, Any] | None]]:
    diff = getattr(node, "diff", None)
    if callable(diff):
        return [(chunk, attrs) for chunk, attrs in diff()]
    return [(str(node), None)]


def _yjs_element_text(el: XmlElement, *, include_link_href: bool = True) -> str:
    parts: list[str] = []
    for child in el.children:
        if isinstance(child, XmlText):
            for chunk, _attrs in _yjs_inline_text_chunks(child):
                if isinstance(chunk, str):
                    parts.append(chunk)
        elif isinstance(child, XmlElement):
            if child.tag == "link":
                inner = _yjs_element_text(child)
                if include_link_href:
                    parts.append(_format_link_text(inner, child.attributes.get("href")))
                else:
                    parts.append(inner)
            elif child.tag == MENTION_TAG:
                label = (
                    child.attributes.get("label")
                    or child.attributes.get("userId")
                    or ""
                )
                parts.append(f"@{label}" if label else "@")
            elif child.tag == AGENT_MENTION_TAG:
                label = (
                    child.attributes.get("label")
                    or child.attributes.get("agentName")
                    or ""
                )
                parts.append(f"@{label}" if label else "@")
            elif child.tag == "mathInline":
                latex = child.attributes.get("latex") or ""
                parts.append(f"${latex}$")
    return "".join(parts)


def _snapshot_yjs_children(
    el: XmlElement,
) -> list[tuple[str, Any]]:
    """Snapshot an XmlElement's children before removing it from its parent."""
    snapshot: list[tuple[str, Any]] = []
    for child in el.children:
        if isinstance(child, XmlText):
            snapshot.append(("text", _yjs_inline_text_chunks(child)))
        elif isinstance(child, XmlElement):
            snapshot.append(
                (
                    "element",
                    (child.tag, dict(child.attributes), _snapshot_yjs_children(child)),
                )
            )
    return snapshot


def _restore_yjs_children(
    target: XmlElement,
    snapshot: list[tuple[str, Any]],
) -> None:
    """Re-create snapshotted children inside ``target``, preserving marks and inline nodes."""
    for kind, payload in snapshot:
        if kind == "text":
            xml_text = XmlText()
            target.children.append(xml_text)
            utf8_pos = 0
            for chunk, attrs in payload:
                if isinstance(chunk, str):
                    if chunk:
                        xml_text.insert(utf8_pos, chunk, attrs)
                        utf8_pos += len(chunk.encode("utf-8"))
                else:
                    xml_text.insert_embed(utf8_pos, chunk, attrs)
                    utf8_pos += 1
        elif kind == "element":
            tag, attrs, nested = payload
            child_el = XmlElement(tag, attributes=attrs)
            target.children.append(child_el)
            if nested:
                _restore_yjs_children(child_el, nested)


def _yjs_inline_segments(
    parent: XmlElement,
) -> list[dict[str, Any]]:
    """Collect editable XmlText chunks (with UTF-8 offsets) and atomic inline nodes."""
    segments: list[dict[str, Any]] = []
    for idx, child in enumerate(parent.children):
        if isinstance(child, XmlText):
            utf8_pos = 0
            for chunk, attrs in _yjs_inline_text_chunks(child):
                if isinstance(chunk, str):
                    utf8_len = len(chunk.encode("utf-8"))
                    segments.append(
                        {
                            "kind": "text",
                            "parent": parent,
                            "child_idx": idx,
                            "xml_text": child,
                            "utf8_start": utf8_pos,
                            "utf8_end": utf8_pos + utf8_len,
                            "attrs": attrs,
                            "text": chunk,
                        }
                    )
                    utf8_pos += utf8_len
                else:
                    utf8_pos += 1
        elif isinstance(child, XmlElement):
            if child.tag == "link":
                group = {"parent": parent, "child_idx": idx, "element": child}
                inner_segments = _yjs_inline_segments(child)
                for seg in inner_segments:
                    seg["link_group"] = group
                segments.extend(inner_segments)
                inner_text = "".join(seg["text"] for seg in inner_segments)
                href = str(child.attributes.get("href") or "").strip()
                if href:
                    segments.append(
                        {
                            "kind": "link_href",
                            "parent": parent,
                            "child_idx": idx,
                            "text": f" ({href})" if inner_text else href,
                            "link_group": group,
                        }
                    )
            elif child.tag == MENTION_TAG:
                label = (
                    child.attributes.get("label")
                    or child.attributes.get("userId")
                    or ""
                )
                segments.append(
                    {
                        "kind": "atomic",
                        "parent": parent,
                        "child_idx": idx,
                        "text": f"@{label}" if label else "@",
                    }
                )
            elif child.tag == AGENT_MENTION_TAG:
                label = (
                    child.attributes.get("label")
                    or child.attributes.get("agentName")
                    or ""
                )
                segments.append(
                    {
                        "kind": "atomic",
                        "parent": parent,
                        "child_idx": idx,
                        "text": f"@{label}" if label else "@",
                    }
                )
            elif child.tag == "mathInline":
                latex = child.attributes.get("latex") or ""
                segments.append(
                    {
                        "kind": "atomic",
                        "parent": parent,
                        "child_idx": idx,
                        "text": f"${latex}$",
                    }
                )
            else:
                segments.append(
                    {
                        "kind": "atomic",
                        "parent": parent,
                        "child_idx": idx,
                        "text": "",
                    }
                )
    return segments


def _apply_yjs_find_replace(
    el: XmlElement,
    needle: str,
    replacement: str,
    *,
    replace_all: bool,
) -> None:
    """Apply ``find``/``replace`` directly on Yjs inline nodes without dropping untouched nodes."""
    search_from = 0
    while True:
        segments = _yjs_inline_segments(el)
        spans: list[dict[str, Any]] = []
        groups: dict[int, dict[str, Any]] = {}
        cursor = 0
        for seg in segments:
            seg_end = cursor + len(seg["text"])
            spans.append({"start": cursor, "end": seg_end, "seg": seg})
            group = seg.get("link_group")
            if group is not None:
                group_id = id(group)
                info = groups.get(group_id)
                if info is None:
                    groups[group_id] = {
                        "group": group,
                        "start": cursor,
                        "end": seg_end,
                    }
                else:
                    info["start"] = min(info["start"], cursor)
                    info["end"] = max(info["end"], seg_end)
            cursor = seg_end
        full_text = "".join(seg["text"] for seg in segments)
        match_start = full_text.find(needle, search_from)
        if match_start < 0:
            break
        match_end = match_start + len(needle)
        overlapping = [
            span
            for span in spans
            if span["end"] > match_start and span["start"] < match_end
        ]
        if not overlapping:
            break

        for span in overlapping:
            seg = span["seg"]
            if seg["kind"] == "atomic" and not (
                match_start <= span["start"] and match_end >= span["end"]
            ):
                raise _validation_error(
                    "find",
                    "match partially overlaps an atomic inline node; "
                    "replace the entire token instead",
                )

        full_groups: dict[int, dict[str, Any]] = {}
        for span in overlapping:
            seg = span["seg"]
            group = seg.get("link_group")
            if group is None:
                continue
            group_id = id(group)
            info = groups[group_id]
            if match_start <= info["start"] and match_end >= info["end"]:
                full_groups[group_id] = info
            elif seg["kind"] == "link_href":
                raise _validation_error(
                    "find",
                    "match partially overlaps a link URL; "
                    "replace the entire link text instead",
                )

        first_span = overlapping[0]
        first_group = first_span["seg"].get("link_group")
        handled_groups: set[int] = set()
        # Apply from end to start so UTF-8 byte offsets and child indices stay valid.
        for span in reversed(overlapping):
            seg = span["seg"]
            group = seg.get("link_group")
            if group is not None and id(group) in full_groups:
                group_id = id(group)
                if group_id in handled_groups:
                    continue
                handled_groups.add(group_id)
                parent_el: XmlElement = group["parent"]
                child_idx: int = group["child_idx"]
                is_first = first_group is group
                if is_first and replacement:
                    parent_el.children[child_idx] = XmlText(replacement)
                else:
                    del parent_el.children[child_idx]
                continue

            seg_start = span["start"]
            is_first = span is first_span
            insert_text = replacement if is_first else ""
            if seg["kind"] == "text":
                seg_text = seg["text"]
                local_start = max(0, match_start - seg_start)
                local_end = min(len(seg_text), match_end - seg_start)
                del_start = seg["utf8_start"] + len(
                    seg_text[:local_start].encode("utf-8")
                )
                del_end = seg["utf8_start"] + len(seg_text[:local_end].encode("utf-8"))
                xml_text: XmlText = seg["xml_text"]
                if del_end > del_start:
                    del xml_text[del_start:del_end]
                if insert_text:
                    xml_text.insert(del_start, insert_text, seg["attrs"])
            else:
                parent_el: XmlElement = seg["parent"]
                child_idx = seg["child_idx"]
                del parent_el.children[child_idx]
                if insert_text:
                    parent_el.children.insert(child_idx, XmlText(insert_text))

        # Remove any link wrapper emptied by the edit (ignore its URL suffix).
        for idx in range(len(el.children) - 1, -1, -1):
            child = el.children[idx]
            if (
                isinstance(child, XmlElement)
                and child.tag == "link"
                and not _yjs_element_text(child, include_link_href=False)
            ):
                del el.children[idx]

        if not replace_all:
            break
        search_from = match_start + len(replacement)


def _find_yjs_content_child(container: XmlElement) -> tuple[int, XmlElement] | None:
    for idx, child in enumerate(container.children):
        if isinstance(child, XmlElement) and child.tag != "blockGroup":
            return idx, child
    return None


def _apply_yjs_update_block(
    container: XmlElement,
    op_item: dict[str, Any],
    *,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> None:
    found = _find_yjs_content_child(container)
    existing_idx = found[0] if found is not None else 0
    existing_el = found[1] if found is not None else None
    current_type = (
        existing_el.tag
        if existing_el is not None and existing_el.tag in SUPPORTED_BLOCK_TYPES
        else "paragraph"
    )
    new_type = op_item.get("type", current_type)
    if not isinstance(new_type, str) or new_type not in SUPPORTED_BLOCK_TYPES:
        raise _validation_error(
            "type",
            f"unsupported block type: {new_type!r}",
            allowed_types=sorted(SUPPORTED_BLOCK_TYPES),
        )

    attrs = dict(existing_el.attributes) if existing_el is not None else {}
    text_changed = False
    if new_type == "embed":
        spec = _normalize_single_block(
            {
                "type": "embed",
                "url": op_item.get("url", attrs.get("url", "")),
                "title": op_item.get("title", attrs.get("title", "")),
            },
            field_name="operations",
        )
    elif new_type in MEDIA_BLOCK_TYPES:
        if "asset_id" in op_item:
            spec = _normalize_single_block(
                {
                    "type": new_type,
                    "asset_id": op_item["asset_id"],
                    "name": op_item.get("name"),
                    "caption": op_item.get("caption", attrs.get("caption", "")),
                    "mime": op_item.get("mime", attrs.get("mime", "")),
                },
                field_name="operations",
                resolved_assets=resolved_assets,
            )
        else:
            existing_asset_id = str(attrs.get("assetId") or "")
            existing_url = str(attrs.get("url") or "")
            if not existing_url and not existing_asset_id:
                raise _validation_error(
                    "asset_id", f"{new_type} block requires 'asset_id'"
                )
            spec = BlockSpec(
                type=new_type,
                text="",
                url=existing_url,
                asset_id=existing_asset_id,
                name=(
                    str(op_item["name"])
                    if op_item.get("name") is not None
                    else str(attrs.get("name") or "")
                ),
                caption=(
                    str(op_item["caption"])
                    if op_item.get("caption") is not None
                    else str(attrs.get("caption") or "")
                ),
                mime=str(op_item.get("mime", attrs.get("mime") or "")),
            )
    elif new_type == "table":
        existing_header_row: bool | None = None
        if existing_el is not None and existing_el.tag == "table":
            first_row = next(
                (
                    row
                    for row in existing_el.children
                    if isinstance(row, XmlElement) and row.tag == "tableRow"
                ),
                None,
            )
            if first_row is not None:
                existing_header_row = any(
                    isinstance(cell, XmlElement) and cell.tag == "tableHeader"
                    for cell in first_row.children
                )
        header_row_value = (
            op_item["header_row"]
            if "header_row" in op_item
            else (existing_header_row if existing_header_row is not None else True)
        )
        spec = _normalize_single_block(
            {
                "type": "table",
                "rows": op_item.get("rows"),
                "header_row": header_row_value,
            },
            field_name="operations",
        )
    else:
        existing_text = (
            _yjs_element_text(existing_el) if existing_el is not None else ""
        )
        text_changed, effective_text = _resolve_updated_text(existing_text, op_item)
        spec_payload: dict[str, Any] = {"type": new_type, "text": effective_text}
        if new_type == "heading":
            raw_level = op_item.get("level")
            if raw_level is None:
                try:
                    raw_level = int(attrs.get("level", "1"))
                except ValueError:
                    raw_level = 1
            spec_payload["level"] = raw_level
        elif new_type == "checkListItem":
            raw_checked = op_item.get("checked")
            if raw_checked is None:
                raw_checked = attrs.get("checked") == "true"
            spec_payload["checked"] = raw_checked
        elif new_type == "codeBlock":
            spec_payload["language"] = op_item.get(
                "language", attrs.get("language", "")
            )
        spec = _normalize_single_block(spec_payload, field_name="operations")

    if existing_el is None:
        _populate_yjs_content(container, spec, index=0)
        return

    merged_attrs = _merge_yjs_attrs(attrs, spec, current_type=current_type)
    same_family = _block_family(current_type) == _block_family(spec.type)

    # Non-text blocks: preserve attributes in-place for embed/media; replace table structure.
    if spec.type == "embed" or spec.type in MEDIA_BLOCK_TYPES:
        if current_type == spec.type:
            _apply_yjs_attrs(existing_el, merged_attrs)
        else:
            del container.children[existing_idx]
            container.children.insert(
                existing_idx, XmlElement(spec.type, attributes=merged_attrs)
            )
        return
    if spec.type == "table":
        del container.children[existing_idx]
        table_el = XmlElement("table", attributes=merged_attrs)
        container.children.insert(existing_idx, table_el)
        _populate_yjs_table(table_el, spec)
        return

    # Text blocks: preserve children & inline nodes on metadata-only and find/replace edits.
    preserve_children = same_family and (not text_changed or "find" in op_item)
    if preserve_children and text_changed and "find" in op_item:
        replacement = op_item.get("replace", "")
        if replacement is None:
            replacement = ""
        _apply_yjs_find_replace(
            existing_el,
            op_item["find"],
            replacement,
            replace_all=bool(op_item.get("replace_all_matches", False)),
        )

    if current_type == spec.type and preserve_children:
        _apply_yjs_attrs(existing_el, merged_attrs)
        return

    if preserve_children:
        snapshot = _snapshot_yjs_children(existing_el)
        del container.children[existing_idx]
        new_el = XmlElement(spec.type, attributes=merged_attrs)
        container.children.insert(existing_idx, new_el)
        if snapshot:
            _restore_yjs_children(new_el, snapshot)
        return

    # Full text replacement or cross-family block conversion.
    del container.children[existing_idx]
    new_el = XmlElement(spec.type, attributes=merged_attrs)
    container.children.insert(existing_idx, new_el)
    if spec.text:
        new_el.children.append(XmlText(spec.text))


def apply_operations_to_yjs(
    state: bytes,
    operations: list[dict[str, Any]],
    *,
    resolved_assets: dict[str, dict[str, Any]] | None = None,
) -> tuple[bytes, int, int]:
    """Apply structured edit operations to an authoritative Yjs document state.

    Returns ``(delta_bytes, total_blocks, applied_operation_count)``.
    """
    ops = _validate_operations(operations)
    ydoc = Doc()
    if state:
        ydoc.apply_update(state)
    before_sv = ydoc.get_state()

    root = ydoc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    with ydoc.transaction():
        group = _ensure_root_block_group(root)
        for op_item in ops:
            op_name = op_item["op"]
            if op_name == "append":
                for spec in _require_non_empty_specs(
                    op_item, "blocks", resolved_assets=resolved_assets
                ):
                    _insert_yjs_block_container(group, spec)
            elif op_name in ("insert_after", "insert_before"):
                target_id = op_item.get("target_block_id")
                if not isinstance(target_id, str) or not target_id.strip():
                    raise _validation_error(
                        "target_block_id", "must be a non-empty string"
                    )
                target_id = target_id.strip()
                specs = _require_non_empty_specs(
                    op_item, "blocks", resolved_assets=resolved_assets
                )
                if op_name == "insert_after" and target_id == _INSERT_START_SENTINEL:
                    for offset, spec in enumerate(specs):
                        _insert_yjs_block_container(group, spec, index=offset)
                elif op_name == "insert_before" and target_id == _INSERT_END_SENTINEL:
                    for spec in specs:
                        _insert_yjs_block_container(group, spec)
                else:
                    found = _find_yjs_block(group, target_id)
                    if found is None:
                        raise _validation_error(
                            "target_block_id", f"block not found: {target_id}"
                        )
                    parent_group, index, _container = found
                    base_index = index + 1 if op_name == "insert_after" else index
                    for offset, spec in enumerate(specs):
                        _insert_yjs_block_container(
                            parent_group, spec, index=base_index + offset
                        )
            elif op_name == "update_block":
                block_id = op_item.get("block_id")
                if not isinstance(block_id, str) or not block_id.strip():
                    raise _validation_error("block_id", "must be a non-empty string")
                found = _find_yjs_block(group, block_id.strip())
                if found is None:
                    raise _validation_error("block_id", f"block not found: {block_id}")
                _parent_group, _index, container = found
                _apply_yjs_update_block(
                    container, op_item, resolved_assets=resolved_assets
                )
            elif op_name == "delete_blocks":
                block_ids = _parse_block_id_list(op_item.get("block_ids"))
                for target_id in block_ids:
                    found = _find_yjs_block(group, target_id)
                    if found is None:
                        raise _validation_error(
                            "block_ids", f"block not found: {target_id}"
                        )
                    parent_group, index, _container = found
                    del parent_group.children[index]
            elif op_name == "replace_all":
                specs = normalize_block_inputs(
                    op_item.get("blocks"),
                    op_item.get("paragraphs"),
                    resolved_assets=resolved_assets,
                )
                _validate_operation_block_count(specs, "blocks")
                while len(group.children) > 0:
                    del group.children[0]
                for spec in specs:
                    _insert_yjs_block_container(group, spec)

    delta = ydoc.get_update(before_sv)
    total_blocks = len(blocks_from_yjs(ydoc.get_update(), include_agent_tasks=True))
    _validate_document_block_count(total_blocks)
    return delta, total_blocks, len(ops)


def merge_yjs_state(state: bytes, delta: bytes) -> bytes:
    """Return the full Yjs state after applying ``delta`` to ``state``."""
    ydoc = Doc()
    if state:
        ydoc.apply_update(state)
    if delta:
        ydoc.apply_update(delta)
    return ydoc.get_update()


def _metadata_for_type_and_props(
    block_type: str,
    props: dict[str, Any],
    *,
    header_row: bool | None = None,
) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if block_type in MEDIA_BLOCK_TYPES:
        for out_key, in_key in (
            ("asset_id", "assetId"),
            ("name", "name"),
            ("caption", "caption"),
            ("url", "url"),
            ("mime", "mime"),
        ):
            val = props.get(in_key)
            if isinstance(val, str) and val != "":
                meta[out_key] = val
    elif block_type == "embed":
        for key in ("url", "title"):
            val = props.get(key)
            if isinstance(val, str) and val != "":
                meta[key] = val
    elif block_type == "table":
        if header_row is not None:
            meta["header_row"] = header_row
    elif block_type == "checkListItem":
        raw_checked = props.get("checked")
        meta["checked"] = raw_checked in (True, "true")
    elif block_type == "codeBlock":
        val = props.get("language")
        if isinstance(val, str) and val != "":
            meta["language"] = val
    return meta


def extract_block_metadata_from_json(
    content: list[dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """Return extra readable block fields keyed by block ID for JSON documents."""
    result: dict[str, dict[str, Any]] = {}

    def walk(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            block_id = item.get("id")
            block_type = item.get("type")
            if isinstance(block_id, str) and isinstance(block_type, str):
                props = item.get("props") if isinstance(item.get("props"), dict) else {}
                header_row: bool | None = None
                if block_type == "table":
                    body = item.get("content")
                    if isinstance(body, dict) and isinstance(
                        body.get("headerRows"), int
                    ):
                        header_row = body["headerRows"] > 0
                meta = _metadata_for_type_and_props(
                    block_type, props, header_row=header_row
                )
                if meta:
                    result[block_id] = meta
            walk(item.get("children"))

    walk(content)
    return result


def extract_block_metadata_from_yjs(state: bytes) -> dict[str, dict[str, Any]]:
    """Return extra readable block fields keyed by block ID for live Yjs documents."""
    if not state:
        return {}
    ydoc = Doc()
    ydoc.apply_update(state)
    root = ydoc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    result: dict[str, dict[str, Any]] = {}

    def walk_group(node: Any) -> None:
        if not isinstance(node, (XmlFragment, XmlElement)):
            return
        for child in node.children:
            if not isinstance(child, XmlElement):
                continue
            if child.tag == "blockGroup":
                walk_group(child)
                continue
            if child.tag != "blockContainer":
                continue
            block_id = child.attributes.get("id")
            found = _find_yjs_content_child(child)
            if isinstance(block_id, str) and found is not None:
                _idx, el = found
                header_row: bool | None = None
                if el.tag == "table":
                    first_row = next(
                        (
                            r
                            for r in el.children
                            if isinstance(r, XmlElement) and r.tag == "tableRow"
                        ),
                        None,
                    )
                    if first_row is not None:
                        header_row = any(
                            isinstance(c, XmlElement) and c.tag == "tableHeader"
                            for c in first_row.children
                        )
                meta = _metadata_for_type_and_props(
                    el.tag, dict(el.attributes), header_row=header_row
                )
                if meta:
                    result[block_id] = meta
            for nested in child.children:
                if isinstance(nested, XmlElement) and nested.tag == "blockGroup":
                    walk_group(nested)

    walk_group(root)
    return result


async def broadcast_yjs_update(document_id: UUID, delta: bytes) -> bool:
    """Publish a binary Yjs delta to Redis collab fan-out channels."""
    client: redis.Redis | None = None
    try:
        client = redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            password=settings.REDIS_PASSWORD,
            decode_responses=False,
        )
        payload = uuid4().bytes + UPDATE_PREFIX + delta
        await client.publish(channel_for(document_id), payload)
        return True
    except Exception:
        logger.warning(
            "Failed to broadcast Yjs update for document %s",
            document_id,
            exc_info=True,
        )
        return False
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:  # pragma: no cover - best-effort cleanup
                pass
