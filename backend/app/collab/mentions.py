"""Validation for durable Colsland document mention intents."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from uuid import UUID

from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from app.api.v1.colsland.access import check_project_access
from app.collab.protocol import MentionIntent, update_client_ids
from app.collab.schema import (
    AGENT_MENTION_TAG as AGENT_MENTION_TAG,
    AGENT_NODE_TAGS as AGENT_NODE_TAGS,
    AGENT_TASK_TAG as AGENT_TASK_TAG,
    DOCUMENT_FRAGMENT,
    MATH_BLOCK_TAG as MATH_BLOCK_TAG,
    MATH_INLINE_TAG as MATH_INLINE_TAG,
    MATH_NODE_TAGS as MATH_NODE_TAGS,
    MENTION_TAG,
)
from app.models.colsland import ProjectDocument, ProjectMember
from app.models.user import TeamMember, User
from app.schemas.response import BusinessError

# Agent task nodes belonging to the newer client schema. A legacy client that
# cannot represent these would drop or corrupt them, so tickets are gated.
MENTION_LABEL_MAX_LENGTH = 50


@dataclass(frozen=True, slots=True)
class MentionContext:
    project_id: UUID
    team_id: UUID
    actor_id: UUID
    recipient_id: UUID
    client_id: int


class MentionRejected(ValueError):
    """An intent is malformed, unauthorized, or not yet causally applicable."""


def _canonical(
    node: XmlFragment | XmlElement | XmlText,
    *,
    omit_mention_id: str | None = None,
) -> tuple:
    if isinstance(node, XmlText):
        text = str(node)
        if not text:
            # ProseMirror has no text node for an empty block, but Yjs keeps a
            # zero-length XmlText when an edit removes every character. Adding
            # a mention at the start of such a block rewrites the paragraph and
            # drops that node, which is not a content change: marks need
            # characters to apply to, so nothing visible is removed.
            return ()
        return ("text", text, tuple(sorted(node.attributes)))

    if isinstance(node, XmlElement) and node.tag == MENTION_TAG:
        if node.attributes.get("mentionId") == omit_mention_id:
            return ()
        return (
            "element",
            node.tag,
            tuple(sorted(node.attributes)),
            tuple(_canonical(child) for child in node.children),
        )

    children: list[tuple] = []
    for child in node.children:
        item = _canonical(child, omit_mention_id=omit_mention_id)
        if item:
            if item[0] == "text" and children and children[-1][0] == "text":
                previous = children[-1]
                if previous[2] == item[2]:
                    children[-1] = ("text", previous[1] + item[1], item[2])
                    continue
            children.append(item)
    if isinstance(node, XmlElement):
        return ("element", node.tag, tuple(sorted(node.attributes)), tuple(children))
    return ("fragment", tuple(children))


def _mention_nodes(doc: Doc) -> list[tuple[str | None, str | None, str | None]]:
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    found: list[tuple[str | None, str | None, str | None]] = []

    def visit(node: XmlFragment | XmlElement | XmlText) -> None:
        if isinstance(node, XmlElement) and node.tag == MENTION_TAG:
            found.append(
                (
                    node.attributes.get("mentionId"),
                    node.attributes.get("userId"),
                    node.attributes.get("label"),
                )
            )
        if isinstance(node, (XmlFragment, XmlElement)):
            for child in node.children:
                visit(child)

    visit(root)
    return found


def validate_mention_update(current_state: bytes, intent: MentionIntent) -> int:
    """Prove the isolated update adds only its declared mention node."""
    before = Doc()
    after = Doc()
    try:
        before.apply_update(current_state)
        after.apply_update(current_state)
        before_nodes = _mention_nodes(before)
        before_tree = _canonical(before.get(DOCUMENT_FRAGMENT, type=XmlFragment))
        after.apply_update(intent.update)
        after_nodes = _mention_nodes(after)
        client_ids = update_client_ids(intent.update)
        current_clients = set(update_client_ids(current_state) or [])
    except Exception as exc:
        raise MentionRejected("invalid_update") from exc

    if client_ids is None or len(client_ids) != 1 or client_ids[0] in current_clients:
        raise MentionRejected("invalid_client_id")

    before_counts = Counter(node[0] for node in before_nodes)
    added = [node for node in after_nodes if before_counts[node[0]] == 0]
    if len(added) != 1 or len(after_nodes) != len(before_nodes) + 1:
        raise MentionRejected("mention_not_new")

    mention_id, recipient_id, label = added[0]
    try:
        if UUID(mention_id or "") != intent.mention_id:
            raise MentionRejected("mention_id_mismatch")
        if UUID(recipient_id or "") != intent.recipient_id:
            raise MentionRejected("recipient_mismatch")
    except ValueError as exc:
        raise MentionRejected("invalid_mention_identity") from exc
    if not label or len(label) > MENTION_LABEL_MAX_LENGTH:
        raise MentionRejected("invalid_mention_label")

    after_tree = _canonical(
        after.get(DOCUMENT_FRAGMENT, type=XmlFragment), omit_mention_id=mention_id
    )
    if after_tree != before_tree:
        raise MentionRejected("update_changes_other_content")
    return client_ids[0]


async def validate_mention_permissions(
    document_id: UUID, actor_id: UUID, recipient_id: UUID
) -> MentionContext:
    """Re-check writer and recipient permissions against current database state."""
    document = await ProjectDocument.filter(
        id=document_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
        project__deleted_at__isnull=True,
    ).first()
    if document is None or actor_id == recipient_id:
        raise MentionRejected("unavailable")

    actor = (
        await User.filter(id=actor_id).prefetch_related("roles__permissions").first()
    )
    recipient = (
        await User.filter(id=recipient_id)
        .prefetch_related("roles__permissions")
        .first()
    )
    if (
        actor is None
        or not actor.is_active
        or actor.approval_status != "approved"
        or recipient is None
        or not recipient.is_active
        or recipient.approval_status != "approved"
    ):
        raise MentionRejected("unavailable")

    try:
        await check_project_access(document.project_id, actor, write=True)
        await check_project_access(document.project_id, recipient)
    except BusinessError as exc:
        raise MentionRejected("access_denied") from exc

    recipient_membership = await ProjectMember.filter(
        project_id=document.project_id, user_id=recipient_id
    ).exists()
    team_ids = (
        await ProjectDocument.filter(id=document_id)
        .limit(1)
        .values_list("project__team_id", flat=True)
    )
    team_id = team_ids[0] if team_ids else None
    if not recipient_membership or team_id is None:
        raise MentionRejected("unavailable")
    team_member = await TeamMember.filter(
        team_id=team_id, user_id=recipient_id
    ).exists()
    if not team_member:
        raise MentionRejected("unavailable")

    return MentionContext(
        project_id=document.project_id,
        team_id=team_id,
        actor_id=actor_id,
        recipient_id=recipient_id,
        client_id=0,
    )


def _node_text(node: object) -> str:
    if isinstance(node, XmlText):
        return str(node)
    if isinstance(node, XmlElement):
        if node.tag == MENTION_TAG:
            label = node.attributes.get("label") or ""
            return f"@{label}" if label else "@"
        return "".join(_node_text(child) for child in node.children)
    if isinstance(node, XmlFragment):
        return "".join(_node_text(child) for child in node.children)
    return ""


def _parent_of_mention(
    node: XmlFragment | XmlElement | XmlText, mention_id: str
) -> XmlFragment | XmlElement | None:
    """The element that directly contains the mention node.

    BlockNote nests every block inside a root ``blockGroup`` and block
    containers hold child blocks in their own ``blockGroup``. Taking a
    top-level block would therefore include the whole document; the direct
    parent is the paragraph/heading/cell that owns the mention.
    """
    if not isinstance(node, (XmlElement, XmlFragment)):
        return None
    for child in node.children:
        if (
            isinstance(child, XmlElement)
            and child.tag == MENTION_TAG
            and child.attributes.get("mentionId") == mention_id
        ):
            return node
    for child in node.children:
        found = _parent_of_mention(child, mention_id)
        if found is not None:
            return found
    return None


def _excerpt_for_mention(doc: Doc, mention_id: str, limit: int) -> str | None:
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    parent = _parent_of_mention(root, mention_id)
    text = _node_text(parent) if parent is not None else ""
    normalized = " ".join(text.split())
    if not normalized:
        return None
    if len(normalized) > limit:
        normalized = normalized[: limit - 1].rstrip() + "…"
    return normalized


def mention_excerpt(
    current_state: bytes, intent: MentionIntent, limit: int = 200
) -> str | None:
    """Plain text of the block that received the mention, for the notification."""
    doc = Doc()
    try:
        doc.apply_update(current_state)
        doc.apply_update(intent.update)
    except Exception:
        return None
    return _excerpt_for_mention(doc, str(intent.mention_id), limit)


def _document_from_state(current_state: bytes) -> Doc:
    doc = Doc()
    doc.apply_update(current_state)
    return doc


def mention_exists_in_state(
    current_state: bytes, mention_id: UUID, recipient_id: UUID
) -> bool:
    """Whether the persisted state still contains this exact mention node.

    Used by delivery-time verification: a stale excerpt or a deleted node must
    never produce a notification.
    """
    doc = _document_from_state(current_state)
    return any(
        node_id == str(mention_id) and user_id == str(recipient_id)
        for node_id, user_id, _label in _mention_nodes(doc)
    )


def mention_excerpt_from_state(
    current_state: bytes, mention_id: UUID, limit: int = 200
) -> str | None:
    """Plain text of the block that currently contains the mention."""
    try:
        doc = _document_from_state(current_state)
    except Exception:
        return None
    return _excerpt_for_mention(doc, str(mention_id), limit)


def validate_mention_update_for_context(
    current_state: bytes, intent: MentionIntent, context: MentionContext
) -> MentionContext:
    return MentionContext(
        project_id=context.project_id,
        team_id=context.team_id,
        actor_id=context.actor_id,
        recipient_id=context.recipient_id,
        client_id=validate_mention_update(current_state, intent),
    )
