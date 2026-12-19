from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch
from uuid import uuid4

import pytest

from app.models.notification import (
    AutoNotificationType,
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
    NotificationLevel,
    NotificationScope,
    NotificationSource,
)
from app.models.site_setting import SiteSetting
from app.services.auto_notification import AutoNotificationService, enrich_team_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (None, {}),
        ({"enabled_types": [AutoNotificationType.USER_ACTIVATED.value]}, True),
        ({"enabled_types": []}, False),
    ],
)
async def test_config_and_enabled_rules(config, expected):
    with patch.object(SiteSetting, "get_value", new=AsyncMock(return_value=config)):
        if config is None:
            assert await AutoNotificationService.get_config() == expected
        else:
            assert (
                await AutoNotificationService.is_enabled(
                    AutoNotificationType.USER_ACTIVATED
                )
                is expected
            )


@pytest.mark.asyncio
async def test_get_channels_ignores_unknown_values(caplog):
    config = {"channels": ["email", "unknown", "webhook"]}
    with patch.object(
        AutoNotificationService, "get_config", new=AsyncMock(return_value=config)
    ):
        channels = await AutoNotificationService.get_channels()

    assert channels == [NotificationChannel.EMAIL, NotificationChannel.WEBHOOK]
    assert "Unknown notification channel: unknown" in caplog.text


@pytest.mark.asyncio
async def test_send_skips_disabled_type_without_creating():
    with (
        patch.object(
            AutoNotificationService, "is_enabled", new=AsyncMock(return_value=False)
        ),
        patch.object(Notification, "create", new=AsyncMock()) as create,
    ):
        result = await AutoNotificationService.send(
            AutoNotificationType.USER_ACTIVATED,
            NotificationScope.USER,
            "Title",
            "Content",
            user_id=uuid4(),
        )

    assert result is None
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_creates_audit_and_dispatches_configured_channels():
    user_id = uuid4()
    notification = SimpleNamespace(id=uuid4())
    with (
        patch.object(
            AutoNotificationService, "is_enabled", new=AsyncMock(return_value=True)
        ),
        patch.object(
            Notification, "create", new=AsyncMock(return_value=notification)
        ) as create,
        patch(
            "app.services.auto_notification.create_notification", new=AsyncMock()
        ) as audit,
        patch.object(
            AutoNotificationService,
            "get_channels",
            new=AsyncMock(return_value=[NotificationChannel.EMAIL]),
        ),
        patch.object(
            AutoNotificationService, "_trigger_external_channels", new=AsyncMock()
        ) as dispatch,
    ):
        result = await AutoNotificationService.send_to_user(
            AutoNotificationType.USER_ACTIVATED,
            user_id,
            "Title",
            "Content",
            data={"key": "value"},
            link_url="/users/me",
            level=NotificationLevel.HIGH,
        )

    assert result is notification
    kwargs = create.await_args.kwargs
    assert {
        "scope": NotificationScope.USER,
        "user_id": user_id,
        "team_id": None,
        "type": AutoNotificationType.USER_ACTIVATED.value,
        "source": NotificationSource.SYSTEM,
        "title": "Title",
        "content": "Content",
        "level": NotificationLevel.HIGH,
        "data": {"key": "value"},
        "link_url": "/users/me",
    }.items() <= kwargs.items()
    audit.assert_awaited_once_with(notification)
    dispatch.assert_awaited_once_with(notification, [NotificationChannel.EMAIL])


@pytest.mark.asyncio
async def test_send_propagates_creation_error_without_audit():
    with (
        patch.object(
            AutoNotificationService, "is_enabled", new=AsyncMock(return_value=True)
        ),
        patch.object(
            Notification,
            "create",
            new=AsyncMock(side_effect=RuntimeError("database down")),
        ),
        patch(
            "app.services.auto_notification.create_notification", new=AsyncMock()
        ) as audit,
    ):
        with pytest.raises(RuntimeError, match="database down"):
            await AutoNotificationService.send_global(
                AutoNotificationType.SECURITY_ACCOUNT_LOCKED, "Title", "Content"
            )

    audit.assert_not_awaited()


@pytest.mark.asyncio
async def test_trigger_external_channels_uses_factory_and_handles_dispatch_failure():
    notification = SimpleNamespace(id=uuid4())
    deliveries = [SimpleNamespace(save=AsyncMock()), SimpleNamespace(save=AsyncMock())]
    task_result = SimpleNamespace(id="task-id")
    dispatch = Mock(side_effect=[task_result, RuntimeError("broker down")])

    with (
        patch.object(
            AutoNotificationService,
            "_is_channel_enabled",
            new=AsyncMock(side_effect=[True, True]),
        ),
        patch.object(
            NotificationDelivery, "create", new=AsyncMock(side_effect=deliveries)
        ) as create,
        patch(
            "app.services.auto_notification.dispatch_notification_task",
            dispatch,
        ),
    ):
        await AutoNotificationService._trigger_external_channels(
            notification, [NotificationChannel.EMAIL, NotificationChannel.WEBHOOK]
        )

    assert create.await_count == 2
    assert [call.args for call in dispatch.call_args_list] == [
        (NotificationChannel.EMAIL, str(notification.id)),
        (NotificationChannel.WEBHOOK, str(notification.id)),
    ]
    assert deliveries[0].task_id == "task-id"
    assert deliveries[1].status is NotificationDeliveryStatus.FAILED
    assert deliveries[1].error_message == "task_dispatch_failed"


@pytest.mark.asyncio
async def test_send_to_team_sets_team_scope():
    team_id = uuid4()
    with patch.object(AutoNotificationService, "send", new=AsyncMock()) as send:
        await AutoNotificationService.send_to_team(
            AutoNotificationType.TEAM_MEMBER_ADDED, team_id, "Title", "Content"
        )

    assert send.await_args.kwargs["scope"] is NotificationScope.TEAM
    assert send.await_args.kwargs["team_id"] == team_id


@pytest.mark.asyncio
async def test_send_enriches_team_name_for_team_notifications():
    team_id = uuid4()
    notification = SimpleNamespace(id=uuid4())
    team_query = MagicMock(
        first=AsyncMock(return_value=SimpleNamespace(name="Research Team"))
    )
    with (
        patch.object(
            AutoNotificationService, "is_enabled", new=AsyncMock(return_value=True)
        ),
        patch("app.models.user.Team.filter", return_value=team_query),
        patch.object(
            Notification, "create", new=AsyncMock(return_value=notification)
        ) as create,
        patch("app.services.auto_notification.create_notification", new=AsyncMock()),
        patch(
            "app.services.im_system_bridge.bridge_notification_to_im",
            new=AsyncMock(),
        ),
        patch.object(
            AutoNotificationService, "get_channels", new=AsyncMock(return_value=[])
        ),
    ):
        await AutoNotificationService.send_to_team(
            AutoNotificationType.TEAM_MEMBER_ADDED, team_id, "Title", "Content"
        )

    assert create.await_args.kwargs["data"] == {
        "team_id": str(team_id),
        "team_name": "Research Team",
    }


@pytest.mark.asyncio
async def test_enrich_team_context_keeps_existing_team_name() -> None:
    team_id = uuid4()
    with patch("app.models.user.Team.filter") as team_filter:
        enriched = await enrich_team_context({"team_name": "Existing"}, team_id)

    assert enriched == {"team_id": str(team_id), "team_name": "Existing"}
    team_filter.assert_not_called()


@pytest.mark.asyncio
async def test_enrich_team_context_with_missing_team_keeps_team_id() -> None:
    team_id = uuid4()
    team_query = MagicMock(first=AsyncMock(return_value=None))
    with patch("app.models.user.Team.filter", return_value=team_query):
        enriched = await enrich_team_context(None, team_id)

    assert enriched == {"team_id": str(team_id)}


@pytest.mark.asyncio
async def test_trigger_external_channels_skips_disabled_channel() -> None:
    notification = SimpleNamespace(id=uuid4())
    with (
        patch.object(
            AutoNotificationService,
            "_is_channel_enabled",
            new=AsyncMock(return_value=False),
        ),
        patch.object(NotificationDelivery, "create", new=AsyncMock()) as create,
    ):
        await AutoNotificationService._trigger_external_channels(
            notification, [NotificationChannel.EMAIL]
        )

    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_required_approval_stays_in_app_when_type_is_disabled():
    notification = SimpleNamespace(id=uuid4())
    with (
        patch.object(
            AutoNotificationService, "is_enabled", new=AsyncMock(return_value=False)
        ),
        patch.object(Notification, "create", new=AsyncMock(return_value=notification)),
        patch("app.services.auto_notification.create_notification", new=AsyncMock()),
        patch(
            "app.services.im_system_bridge.bridge_notification_to_im", new=AsyncMock()
        ) as bridge,
        patch.object(
            AutoNotificationService,
            "get_channels",
            new=AsyncMock(return_value=[NotificationChannel.EMAIL]),
        ) as channels,
        patch.object(
            AutoNotificationService, "_trigger_external_channels", new=AsyncMock()
        ) as dispatch,
    ):
        result = await AutoNotificationService.send_to_user(
            AutoNotificationType.TOOL_APPROVAL_PENDING,
            uuid4(),
            "Title",
            "Content",
            required_in_app=True,
        )
    assert result is notification
    bridge.assert_awaited_once_with(notification)
    channels.assert_not_awaited()
    dispatch.assert_not_awaited()
