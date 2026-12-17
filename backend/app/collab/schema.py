"""Collaboration schema capabilities shared by tickets, channels and rooms.

New document node types are understood only by newer editors. A client that
cannot represent such a node must neither receive a ticket for a document that
already contains one nor stay connected while a compatible peer introduces
one, otherwise its editor could silently drop or corrupt the content.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from anyio.lowlevel import checkpoint
from pycrdt import Doc, XmlElement, XmlFragment, XmlText, get_update

DOCUMENT_FRAGMENT = "document-store"
MENTION_TAG = "mention"
AGENT_MENTION_TAG = "agentMention"
AGENT_TASK_TAG = "agentTask"
MATH_INLINE_TAG = "mathInline"
MATH_BLOCK_TAG = "mathBlock"

CAP_MENTION = "mention_schema"
CAP_AGENT_TASK = "agent_task_schema"
CAP_MATH = "math_schema"
ALL_SCHEMA_CAPABILITIES = frozenset({CAP_MENTION, CAP_AGENT_TASK, CAP_MATH})

AGENT_NODE_TAGS = frozenset({AGENT_MENTION_TAG, AGENT_TASK_TAG})
MATH_NODE_TAGS = frozenset({MATH_INLINE_TAG, MATH_BLOCK_TAG})
SCHEMA_TAGS = {
    MENTION_TAG: CAP_MENTION,
    AGENT_MENTION_TAG: CAP_AGENT_TASK,
    AGENT_TASK_TAG: CAP_AGENT_TASK,
    MATH_INLINE_TAG: CAP_MATH,
    MATH_BLOCK_TAG: CAP_MATH,
}
SCHEMA_SCAN_BATCH_SIZE = 512
# Yjs v1 updates store XML tag names verbatim. Used only as a cheap prefilter
# before decoding a candidate state; the decoded document is authoritative.
SCHEMA_TAG_BYTES = tuple(tag.encode("utf-8") for tag in SCHEMA_TAGS)
CAPABILITY_ALIASES = {
    "mention": CAP_MENTION,
    "mentions": CAP_MENTION,
    "agent_task": CAP_AGENT_TASK,
    "agent_task_schema": CAP_AGENT_TASK,
    "agentMention": CAP_AGENT_TASK,
    "agentTask": CAP_AGENT_TASK,
    "math": CAP_MATH,
}


def _canonical_capability(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if value in ALL_SCHEMA_CAPABILITIES:
        return value
    return CAPABILITY_ALIASES.get(value)


def normalize_schema_capabilities(
    value: Any = None,
    *,
    mention_schema: bool | None = None,
    agent_task_schema: bool | None = None,
    math_schema: bool | None = None,
) -> frozenset[str]:
    """Normalize capability collections or flag keywords to canonical names."""
    capabilities: set[str] = set()
    if value:
        if isinstance(value, Mapping):
            for key, enabled in value.items():
                capability = _canonical_capability(key)
                if capability is not None and bool(enabled):
                    capabilities.add(capability)
        elif isinstance(value, str):
            capability = _canonical_capability(value)
            if capability is not None:
                capabilities.add(capability)
        elif isinstance(value, Iterable):
            for item in value:
                capability = _canonical_capability(item)
                if capability is not None:
                    capabilities.add(capability)
    for capability, flag in (
        (CAP_MENTION, mention_schema),
        (CAP_AGENT_TASK, agent_task_schema),
        (CAP_MATH, math_schema),
    ):
        if flag:
            capabilities.add(capability)
    return frozenset(capabilities)


def schema_capabilities_from_mapping(payload: Mapping[str, Any]) -> frozenset[str]:
    """Read capability claims from a ticket payload or client declaration."""
    capabilities = normalize_schema_capabilities(
        payload.get("schema_capabilities"),
        mention_schema=bool(
            payload.get("mention_schema", payload.get("mention", False))
        ),
        agent_task_schema=bool(
            payload.get("agent_task_schema", payload.get("agent_task", False))
        ),
        math_schema=bool(payload.get("math_schema", payload.get("math", False))),
    )
    nested = payload.get("schema")
    if nested:
        capabilities = capabilities | normalize_schema_capabilities(nested)
    return capabilities


def schema_capabilities_of(value: object) -> frozenset[str]:
    """Resolve capabilities from an identity-like object."""
    explicit = getattr(value, "schema_capabilities", None)
    if explicit is not None:
        return normalize_schema_capabilities(explicit)
    return normalize_schema_capabilities(
        mention_schema=bool(getattr(value, "mention_schema", False)),
        agent_task_schema=bool(getattr(value, "agent_task_schema", False)),
        math_schema=bool(getattr(value, "math_schema", False)),
    )


def _iter_schema_capabilities(doc: Doc) -> Iterator[str | None]:
    """Yield each visited node's capability, or ``None`` for other nodes."""
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    stack: list[XmlFragment | XmlElement | XmlText] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, XmlText):
            yield None
            continue
        yield SCHEMA_TAGS.get(node.tag) if isinstance(node, XmlElement) else None
        stack.extend(node.children)


def doc_required_schema_capabilities(doc: Doc) -> frozenset[str]:
    """Capabilities required to represent every node in a Yjs document."""
    return frozenset(
        capability
        for capability in _iter_schema_capabilities(doc)
        if capability is not None
    )


async def doc_required_schema_capabilities_cooperative(
    doc: Doc, *, batch_size: int = SCHEMA_SCAN_BATCH_SIZE
) -> frozenset[str]:
    """Scan a document for schema capabilities, yielding every ``batch_size`` nodes."""
    required: set[str] = set()
    scanned = 0
    for capability in _iter_schema_capabilities(doc):
        if capability is not None:
            required.add(capability)
        scanned += 1
        if scanned >= batch_size:
            scanned = 0
            await checkpoint()
    return frozenset(required)


def state_required_schema_capabilities(
    checkpoint: bytes | None, updates: list[bytes]
) -> frozenset[str]:
    """Required capabilities for a checkpoint plus following updates.

    An undecodable state fails closed as requiring every known schema so an
    old client can never open content the server could not inspect.
    """
    if checkpoint is None and not updates:
        return frozenset()
    doc = Doc()
    try:
        if checkpoint is not None:
            doc.apply_update(checkpoint)
        for update in updates:
            doc.apply_update(update)
        return doc_required_schema_capabilities(doc)
    except Exception:
        return ALL_SCHEMA_CAPABILITIES


def update_mentions_schema_tag(update: bytes) -> bool:
    return any(tag in update for tag in SCHEMA_TAG_BYTES)


def update_has_unresolved_structs(update: bytes, state: bytes) -> bool:
    """Whether ``update`` still carries structs the document did not absorb.

    Yjs buffers a struct whose dependency is missing and hides it from
    ``Doc.get_update()`` until that dependency arrives. Comparing the update
    with the resulting state vector detects that unresolved payload so later
    updates can replay it when validating schema requirements.
    """
    try:
        remaining = get_update(update, state)
    except Exception:
        return True
    return remaining[:1] not in (b"", b"\x00")


def required_capabilities_after_update(
    current_doc: Doc,
    update: bytes,
    *,
    required_hint: Iterable[str] = (),
    pending_updates: Iterable[bytes] = (),
) -> frozenset[str]:
    """Capabilities needed after applying an update to ``current_doc``.

    Most edits carry no schema tag at all, so the byte prefilter keeps the
    common keystroke path free of document copies. When a tag name appears, or
    the document still holds unresolved updates that this update may integrate,
    the merged document decides: ordinary prose containing the text is not a
    node. The candidate must replay pending updates because ``get_update()``
    omits structs Yjs buffered while waiting for their dependencies.
    """
    required = set(normalize_schema_capabilities(required_hint))
    pending = tuple(pending_updates)
    if not pending and not update_mentions_schema_tag(update):
        return frozenset(required)
    candidate = Doc()
    try:
        candidate.apply_update(current_doc.get_update())
        for pending_update in pending:
            candidate.apply_update(pending_update)
        candidate.apply_update(update)
        required.update(doc_required_schema_capabilities(candidate))
        return frozenset(required)
    except Exception:
        return ALL_SCHEMA_CAPABILITIES
