from __future__ import annotations

from enum import Enum
from typing import Any

from app.models.notification import AutoNotificationType

DOCUMENT_MENTION_NOTIFICATION_TYPE = "colsland.document_mention"
TEAM_NOTICE_CARD_TYPE = "team_notice"
IM_MESSAGE_PRESENTATION_VERSION = 1


class ImMessagePresentationKind(str, Enum):
    MARKDOWN = "markdown"
    ACTION = "action"
    ATTACHMENT = "attachment"
    CARD = "card"


class ImActionCardType(str, Enum):
    WORKFLOW_PAUSE = "workflow_pause"
    TOOL_APPROVAL = "tool_approval"
    DOCUMENT_MENTION = "document_mention"


ACTION_CARD_BY_NOTIFICATION_TYPE: dict[str, ImActionCardType] = {
    AutoNotificationType.WORKFLOW_PAUSE_PENDING.value: ImActionCardType.WORKFLOW_PAUSE,
    AutoNotificationType.TOOL_APPROVAL_PENDING.value: ImActionCardType.TOOL_APPROVAL,
    DOCUMENT_MENTION_NOTIFICATION_TYPE: ImActionCardType.DOCUMENT_MENTION,
}


def presentation_for_notification(
    notification_type: str,
    *,
    has_team_context: bool = False,
) -> dict[str, Any]:
    """Return the explicit IM presentation for one notification type.

    Only notification types in ``ACTION_CARD_BY_NOTIFICATION_TYPE`` are action
    cards. Other notifications with a team context render as a team notice
    card; everything else defaults to Markdown.
    """
    card_type = ACTION_CARD_BY_NOTIFICATION_TYPE.get(notification_type)
    if card_type is not None:
        return {
            "kind": ImMessagePresentationKind.ACTION.value,
            "card_type": card_type.value,
            "version": IM_MESSAGE_PRESENTATION_VERSION,
        }
    if has_team_context:
        return {
            "kind": ImMessagePresentationKind.CARD.value,
            "card_type": TEAM_NOTICE_CARD_TYPE,
            "version": IM_MESSAGE_PRESENTATION_VERSION,
        }
    return {
        "kind": ImMessagePresentationKind.MARKDOWN.value,
        "version": IM_MESSAGE_PRESENTATION_VERSION,
    }


def presentation_for_direct_message(msg_type: str) -> dict[str, Any]:
    """Direct chat messages are either Markdown text or file attachments."""
    kind = (
        ImMessagePresentationKind.ATTACHMENT
        if msg_type == "file"
        else ImMessagePresentationKind.MARKDOWN
    )
    return {"kind": kind.value, "version": IM_MESSAGE_PRESENTATION_VERSION}
