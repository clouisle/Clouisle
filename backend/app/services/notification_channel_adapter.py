from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.i18n import t
from app.integrations.factory import NotificationAction
from app.models.notification import Notification
from app.services.im_message_presentation import (
    ImActionCardType,
    ImMessagePresentationKind,
    presentation_for_notification,
)


@dataclass(frozen=True)
class AdaptedNotification:
    """Channel-neutral envelope produced by the external notification adapter."""

    title: str
    content: str
    actions: tuple[NotificationAction, ...] = ()
    link_url: str | None = None
    link_label: str | None = None
    presentation: dict[str, Any] = field(default_factory=dict)


_ACTION_LABEL_KEYS: dict[str, str] = {
    ImActionCardType.WORKFLOW_PAUSE.value: "notification_action_open",
    ImActionCardType.TOOL_APPROVAL.value: "notification_action_open",
    ImActionCardType.DOCUMENT_MENTION.value: "notification_action_open_document",
}


def adapt_notification_for_channel(
    notification: Notification,
    *,
    title: str,
    content: str,
    locale: str,
    resolved_link_url: str | None = None,
) -> AdaptedNotification:
    """Convert one notification into channel-neutral text plus actions.

    Action cards (workflow pause/input, tool approval, document mention) are
    exposed as a button/link to the in-app surface that can safely handle the
    action. Plain or Markdown notifications keep their original link behavior.
    """
    notification_type = str(getattr(notification, "type", "") or "")
    presentation = presentation_for_notification(notification_type)
    raw_link = (
        resolved_link_url
        if resolved_link_url is not None
        else getattr(notification, "link_url", None)
    )
    link_url = (
        raw_link.strip() if isinstance(raw_link, str) and raw_link.strip() else None
    )

    actions: tuple[NotificationAction, ...] = ()
    link_label: str | None = None
    if (
        presentation.get("kind") == ImMessagePresentationKind.ACTION.value
        and link_url is not None
    ):
        label_key = _ACTION_LABEL_KEYS.get(str(presentation.get("card_type")), "")
        link_label = t(label_key or "email_view_details", lang=locale)
        actions = (
            NotificationAction(
                label=link_label,
                url=link_url,
                style="primary",
            ),
        )

    return AdaptedNotification(
        title=title,
        content=content,
        actions=actions,
        link_url=link_url,
        link_label=link_label,
        presentation=presentation,
    )
