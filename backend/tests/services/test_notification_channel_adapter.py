from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.integrations.factory import (
    NotificationAction,
    NotificationMessage,
    WebhookNotificationIntegration,
)
from app.models.notification import NotificationScope
from app.services.notification_channel_adapter import adapt_notification_for_channel
from app.tasks import notification as tasks


def _notification(notification_type: str, link_url: str | None) -> SimpleNamespace:
    return SimpleNamespace(type=notification_type, link_url=link_url)


@pytest.mark.parametrize(
    ("notification_type", "locale", "label"),
    [
        ("workflow.pause_pending", "en", "Open in Clouisle"),
        ("tool.approval_pending", "zh", "前往处理"),
        ("colsland.document_mention", "en", "Open document"),
        ("colsland.document_mention", "zh", "打开文档"),
    ],
)
def test_action_cards_become_channel_actions(
    notification_type: str, locale: str, label: str
) -> None:
    adapted = adapt_notification_for_channel(
        _notification(notification_type, "https://app.example.test/run/1"),  # type: ignore[arg-type]
        title="Title",
        content="Body",
        locale=locale,
    )

    assert adapted.actions == (
        NotificationAction(
            label=label,
            url="https://app.example.test/run/1",
            style="primary",
        ),
    )
    assert adapted.link_label == label
    assert adapted.link_url == "https://app.example.test/run/1"
    assert adapted.presentation["kind"] == "action"


def test_action_cards_without_link_and_markdown_links_stay_text_only() -> None:
    no_link = adapt_notification_for_channel(
        _notification("workflow.pause_pending", None),  # type: ignore[arg-type]
        title="Title",
        content="Body",
        locale="en",
    )
    assert no_link.actions == ()
    assert no_link.link_label is None

    generic = adapt_notification_for_channel(
        _notification("workflow.run_success", "/app/apps/workflow/1"),  # type: ignore[arg-type]
        title="Title",
        content="Body",
        locale="en",
        resolved_link_url="https://app.example.test/app/apps/workflow/1",
    )
    assert generic.actions == ()
    assert generic.link_url == "https://app.example.test/app/apps/workflow/1"
    assert generic.presentation == {"kind": "markdown", "version": 1}


def test_email_renders_action_buttons_and_text_actions() -> None:
    actions = (
        NotificationAction(
            label="Open in Clouisle",
            url="https://app.example.test/run/1?a=1&b=2",
        ),
    )

    html = tasks._build_email_html(
        "Title",
        "<p>Body</p>",
        "https://app.example.test/run/1?a=1&b=2",
        "Clouisle",
        "en",
        actions=actions,
    )
    text = tasks._build_email_text(
        "Title",
        "Body",
        "https://app.example.test/run/1?a=1&b=2",
        "Clouisle",
        "en",
        actions=actions,
    )

    assert ">Open in Clouisle</a>" in html
    assert "https://app.example.test/run/1?a=1&amp;b=2" in html
    assert "View Details" not in html
    assert "Open in Clouisle: https://app.example.test/run/1?a=1&b=2" in text
    assert "View Details" not in text


@pytest.mark.asyncio
async def test_webhook_delivery_forwards_action_card_buttons() -> None:
    item = _notification(
        "workflow.pause_pending", "https://app.example.test/run/1"
    )
    context = tasks.NotificationContext(item, "Clouisle")  # type: ignore[arg-type]
    sender = AsyncMock(return_value=True)

    with (
        patch.object(tasks, "_update_delivery_status", new=AsyncMock()),
        patch.object(
            tasks, "_load_notification_context", new=AsyncMock(return_value=context)
        ),
        patch.object(
            tasks, "_build_notification_message", return_value=("Title", "Body")
        ),
        patch.object(
            tasks,
            "get_notification_integration",
            return_value=SimpleNamespace(send=sender),
        ),
    ):
        assert await tasks._send_notification_webhook(uuid4()) is True

    sender.assert_awaited_once_with(
        NotificationMessage(
            title="Title",
            content="Body",
            link_url="https://app.example.test/run/1",
            link_label="Open in Clouisle",
            actions=(
                NotificationAction(
                    label="Open in Clouisle",
                    url="https://app.example.test/run/1",
                ),
            ),
        )
    )


@pytest.mark.asyncio
async def test_webhook_integration_passes_actions_to_core_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    send = AsyncMock(return_value=True)
    monkeypatch.setattr("app.core.webhook.send_webhook_notification", send)
    message = NotificationMessage(
        title="Title",
        content="Body",
        link_url="https://app.example.test/run/1",
        link_label="Open in Clouisle",
        actions=(
            NotificationAction(
                label="Open in Clouisle",
                url="https://app.example.test/run/1",
            ),
        ),
    )

    assert await WebhookNotificationIntegration().send(message)
    send.assert_awaited_once_with(
        "Title",
        "Body",
        "https://app.example.test/run/1",
        link_label="Open in Clouisle",
        actions=[
            {
                "label": "Open in Clouisle",
                "url": "https://app.example.test/run/1",
                "style": "primary",
            }
        ],
    )


@pytest.mark.asyncio
async def test_feishu_integration_forwards_action_buttons(monkeypatch) -> None:
    from app.integrations import factory

    send = AsyncMock(return_value=True)
    monkeypatch.setattr(factory, "_send_feishu_message", send)
    actions = (
        NotificationAction(
            label="Open in Clouisle",
            url="https://app.example.test/run/1",
        ),
    )
    message = NotificationMessage(
        title="Title",
        content="Body",
        link_url="https://app.example.test/run/1",
        link_label="Open in Clouisle",
        recipient="ou_1",
        actions=actions,
    )

    assert await factory.FeishuNotificationIntegration().send(message)
    send.assert_awaited_once_with(
        "ou_1",
        "Title",
        "Body",
        "https://app.example.test/run/1",
        "Open in Clouisle",
        actions=actions,
    )


def test_build_notification_message_adds_team_context_to_user_scope() -> None:
    item = SimpleNamespace(
        scope=NotificationScope.USER,
        title="Workflow approval requested",
        content="Workflow **Flow** is waiting for approval.",
        link_url="/run/workflow-1",
        data={"team_name": "Research Team"},
    )
    ctx = tasks.NotificationContext(
        item,  # type: ignore[arg-type]
        "Clouisle",
        user=SimpleNamespace(username="alice"),  # type: ignore[arg-type]
    )

    title, content = tasks._build_notification_message(ctx, "en")

    assert title == "【Clouisle】[Research Team] [@alice] Workflow approval requested"
    assert content.startswith(
        "**Team**: Research Team\n\n**User**: alice\n\n"
    )


@pytest.mark.asyncio
async def test_email_delivery_for_action_card_renders_action_button() -> None:
    item = SimpleNamespace(
        id=uuid4(),
        type="tool.approval_pending",
        scope=NotificationScope.USER,
        title="Tool approval requested",
        content="**alpha** is waiting for your approval before it runs.",
        link_url="https://app.example.test/run/execution-1",
        user_id=uuid4(),
        data={},
    )
    context = tasks.NotificationContext(
        item,  # type: ignore[arg-type]
        "Clouisle",
        user=SimpleNamespace(username="alice"),  # type: ignore[arg-type]
    )
    sender = AsyncMock(return_value=True)

    with (
        patch.object(tasks, "_update_delivery_status", new=AsyncMock()),
        patch.object(
            tasks, "_load_notification_context", new=AsyncMock(return_value=context)
        ),
        patch.object(
            tasks,
            "_get_notification_recipients",
            new=AsyncMock(return_value=[("alice@example.test", "en")]),
        ),
        patch.object(
            tasks,
            "get_notification_integration",
            return_value=SimpleNamespace(send=sender),
        ),
    ):
        await tasks._send_notification_email(item.id)

    message = sender.await_args.args[0]
    assert ">Open in Clouisle</a>" in message.html_content
    assert "https://app.example.test/run/execution-1" in message.html_content
    assert "Open in Clouisle: https://app.example.test/run/execution-1" in message.content


@pytest.mark.asyncio
async def test_feishu_delivery_for_action_card_passes_action_buttons() -> None:
    item = SimpleNamespace(
        id=uuid4(),
        type="workflow.pause_pending",
        scope=NotificationScope.USER,
        title="Workflow approval requested",
        content="Workflow **Flow** is waiting for approval.",
        link_url="https://app.example.test/run/workflow-1",
        user_id=uuid4(),
        data={},
    )
    context = tasks.NotificationContext(
        item,  # type: ignore[arg-type]
        "Clouisle",
        user=SimpleNamespace(username="alice"),  # type: ignore[arg-type]
    )
    sender = AsyncMock(return_value=True)
    integration = SimpleNamespace(
        is_enabled=True,
        enabled_capabilities=["notification"],
        config={},
        credentials={},
    )

    with (
        patch.object(tasks, "_update_delivery_status", new=AsyncMock()),
        patch.object(
            tasks, "_load_notification_context", new=AsyncMock(return_value=context)
        ),
        patch.object(
            tasks.Integration,
            "get_or_none",
            new=AsyncMock(return_value=integration),
        ),
        patch.object(tasks, "active_features", return_value={"notification"}),
        patch.object(
            tasks,
            "_get_feishu_recipients",
            new=AsyncMock(return_value=[("ou_1", "en")]),
        ),
        patch.object(
            tasks,
            "get_notification_integration",
            return_value=SimpleNamespace(send=sender),
        ),
    ):
        assert await tasks._send_notification_feishu(item.id) is True

    message = sender.await_args.args[0]
    assert message.link_label == "Open in Clouisle"
    assert message.actions == (
        NotificationAction(
            label="Open in Clouisle",
            url="https://app.example.test/run/workflow-1",
        ),
    )
