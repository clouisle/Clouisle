"""Mistral Chat Completions reasoning blocks and history replay."""

from typing import Any


def split_mistral_content(content: Any) -> tuple[str | None, str | None]:
    if isinstance(content, str):
        return content, None
    if not isinstance(content, list):
        return None, None

    text: list[str] = []
    reasoning: list[str] = []
    for chunk in content:
        if not isinstance(chunk, dict):
            continue
        if chunk.get("type") == "text" and isinstance(chunk.get("text"), str):
            text.append(chunk["text"])
        elif chunk.get("type") == "thinking" and isinstance(
            chunk.get("thinking"), list
        ):
            reasoning.extend(
                part["text"]
                for part in chunk["thinking"]
                if isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
            )
    return "".join(text) or None, "".join(reasoning) or None


def append_mistral_chunks(chunks: list[dict[str, Any]], delta: Any) -> None:
    if isinstance(delta, str) and delta:
        delta = [{"type": "text", "text": delta}]
    if not isinstance(delta, list):
        return
    for part in delta:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind not in {"text", "thinking"}:
            continue
        last = chunks[-1] if chunks else None
        if (
            not last
            or last.get("type") != kind
            or last.get("closed")
            or last.get("signature")
        ):
            chunks.append(dict(part))
        elif kind == "text":
            last["text"] = (last.get("text") or "") + (part.get("text") or "")
        else:
            last["thinking"] = (last.get("thinking") or []) + (
                part.get("thinking") or []
            )
            last.update(
                (key, value) for key, value in part.items() if key != "thinking"
            )
