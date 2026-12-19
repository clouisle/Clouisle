from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from app.core.timezone import now_utc
from app.models.im import ImMessageType
from app.models.notification import (
    AutoNotificationType,
    Notification,
    NotificationLevel,
    NotificationScope,
)
from app.services import im_system_bridge


class _RecordingLock:
    """记录加锁/释放，用于断言分布式锁没有泄漏。"""

    instances: list[_RecordingLock] = []

    def __init__(self, key: str, lease_seconds: int = 10) -> None:
        self.key = key
        self.lease_seconds = lease_seconds
        self.entered = False
        self.exited = False
        _RecordingLock.instances.append(self)

    async def __aenter__(self) -> bool:
        self.entered = True
        return True

    async def __aexit__(self, *exc_info: object) -> None:
        self.exited = True


class _FakeTransaction:
    async def __aenter__(self) -> _FakeTransaction:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False


def _fake_transaction() -> _FakeTransaction:
    return _FakeTransaction()


def _notification(
    type_: str,
    scope: NotificationScope,
    *,
    user_id: UUID | None = None,
    team_id: UUID | None = None,
) -> Notification:
    notif = Notification(
        id=uuid4(),
        scope=scope,
        type=type_,
        title="Title",
        content="Body",
        level=NotificationLevel.LOW,
        created_at=now_utc(),
    )
    notif.user_id = user_id
    notif.team_id = team_id
    return notif


def _notification_query_mock(
    pages: list[list[Notification]],
) -> tuple[MagicMock, MagicMock]:
    """模拟 Notification.filter(...).order_by(...).limit(...).all() 的分页返回。"""
    all_mock = AsyncMock(side_effect=pages)
    limit_mock = MagicMock(return_value=AsyncMock(all=all_mock))
    order_by_mock = MagicMock(return_value=MagicMock(limit=limit_mock))
    filter_mock = MagicMock(return_value=MagicMock(order_by=order_by_mock))
    return filter_mock, limit_mock


@pytest.fixture(autouse=True)
def _reset_recording_locks() -> None:
    _RecordingLock.instances.clear()


@pytest.fixture(autouse=True)
def _stub_team_membership_query(monkeypatch: pytest.MonkeyPatch) -> None:
    query = MagicMock(values_list=AsyncMock(return_value=[]))
    monkeypatch.setattr(
        "app.models.user.TeamMember.filter", MagicMock(return_value=query)
    )


@pytest.mark.asyncio
async def test_bridge_user_notification_to_im() -> None:
    user_id = uuid4()
    team_id = uuid4()
    notif = Notification(
        id=uuid4(),
        scope=NotificationScope.USER,
        type="workflow.pause_pending",
        title="Workflow Paused",
        content="Waiting for approval",
        level=NotificationLevel.HIGH,
        data={"run_id": "run-123"},
    )
    notif.user_id = user_id
    notif.team_id = team_id

    with patch(
        "app.services.im_service.send_system_message", new_callable=AsyncMock
    ) as mock_send:
        await im_system_bridge.bridge_notification_to_im(notif)
        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args.kwargs
        assert call_kwargs["recipient_user_id"] == user_id
        assert call_kwargs["msg_type"] == ImMessageType.CARD
        assert "Workflow Paused" in call_kwargs["content"]
        assert call_kwargs["payload"]["data"] == {"run_id": "run-123"}


@pytest.mark.asyncio
async def test_sync_legacy_notifications_for_user_skips_already_imported() -> None:
    user_id = uuid4()
    team_id = uuid4()
    conv = MagicMock(id=uuid4(), latest_seq=1, save=AsyncMock())
    imported = _notification("notice", NotificationScope.GLOBAL)
    filter_mock, limit_mock = _notification_query_mock([[imported]])
    team_query = MagicMock(values_list=AsyncMock(return_value=[team_id]))

    with (
        patch("app.services.im_redis.DistributedLock", _RecordingLock),
        patch("app.models.user.TeamMember.filter", return_value=team_query),
        patch(
            "app.models.im.ImConversation.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=conv)),
        ),
        patch(
            "app.models.im.ImMessage.filter",
            return_value=AsyncMock(
                values_list=AsyncMock(
                    return_value=[im_system_bridge._legacy_client_msg_id(imported.id)]
                )
            ),
        ),
        patch("app.models.notification.Notification.filter", filter_mock),
        patch(
            "app.models.notification.NotificationRead.filter",
            return_value=MagicMock(values_list=AsyncMock(return_value=[])),
        ),
        patch("app.models.im.ImMessage.create", new_callable=AsyncMock) as mock_create,
        patch(
            "app.services.im_redis.increment_user_unread", new_callable=AsyncMock
        ) as mock_unread,
        patch(
            "app.services.im_system_bridge._raise_conversation_seq_counter",
            new_callable=AsyncMock,
        ) as mock_bump,
    ):
        await im_system_bridge.sync_legacy_notifications_for_user(user_id)

        # 已导入的通知不会重复导入，也不会重复累加未读数
        mock_create.assert_not_called()
        mock_unread.assert_not_called()
        mock_bump.assert_not_called()
        # 分页扫描必须带 limit，不允许无界全表扫描
        limit_mock.assert_called_once_with(im_system_bridge.LEGACY_NOTIF_BATCH_SIZE)
        # 加锁后必须释放，不能泄漏分布式锁
        assert len(_RecordingLock.instances) == 1
        assert _RecordingLock.instances[0].entered is True
        assert _RecordingLock.instances[0].exited is True


@pytest.mark.asyncio
async def test_sync_legacy_notifications_for_user_imports_new_pages() -> None:
    user_id = uuid4()
    team_id = uuid4()
    conv = MagicMock(
        id=uuid4(),
        latest_seq=5,
        last_message_content="older",
        last_message_at=None,
        save=AsyncMock(),
    )
    already_imported = _notification("notice", NotificationScope.USER, user_id=user_id)
    read_pending = _notification(
        AutoNotificationType.TOOL_APPROVAL_PENDING.value,
        NotificationScope.TEAM,
        team_id=team_id,
    )
    unread_pending = _notification("notice", NotificationScope.GLOBAL)
    participant = MagicMock(last_read_seq=2, save=AsyncMock())

    filter_mock, limit_mock = _notification_query_mock(
        [[already_imported, read_pending], [unread_pending]]
    )
    fake_redis = AsyncMock()
    fake_redis.get = AsyncMock(return_value="5")
    fake_redis.set = AsyncMock()
    team_query = MagicMock(values_list=AsyncMock(return_value=[team_id]))

    with (
        patch.object(im_system_bridge, "LEGACY_NOTIF_BATCH_SIZE", 2),
        patch("app.services.im_redis.DistributedLock", _RecordingLock),
        patch("app.models.user.TeamMember.filter", return_value=team_query),
        patch("app.services.im_redis.get_redis", AsyncMock(return_value=fake_redis)),
        patch("app.services.im_system_bridge.in_transaction", _fake_transaction),
        patch(
            "app.models.im.ImConversation.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=conv)),
        ),
        patch(
            "app.models.im.ImMessage.filter",
            return_value=AsyncMock(
                values_list=AsyncMock(
                    return_value=[
                        im_system_bridge._legacy_client_msg_id(already_imported.id)
                    ]
                )
            ),
        ),
        patch("app.models.notification.Notification.filter", filter_mock),
        patch(
            "app.models.notification.NotificationRead.filter",
            return_value=MagicMock(
                values_list=AsyncMock(return_value=[read_pending.id])
            ),
        ),
        patch("app.models.im.ImMessage.create", new_callable=AsyncMock) as mock_create,
        patch(
            "app.models.im.ImConversationParticipant.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=participant)),
        ),
        patch(
            "app.services.im_redis.increment_user_unread", new_callable=AsyncMock
        ) as mock_unread,
    ):
        await im_system_bridge.sync_legacy_notifications_for_user(user_id)

        # 分两页取回全部通知，只写入未导入的两条，seq 从会话 latest_seq 续写
        assert limit_mock.call_count == 2
        assert mock_create.call_count == 2
        first_call, second_call = mock_create.call_args_list
        assert first_call.kwargs["seq"] == 6
        assert first_call.kwargs["client_msg_id"] == (
            im_system_bridge._legacy_client_msg_id(read_pending.id)
        )
        assert first_call.kwargs["msg_type"] == ImMessageType.CARD
        assert second_call.kwargs["seq"] == 7
        assert second_call.kwargs["client_msg_id"] == (
            im_system_bridge._legacy_client_msg_id(unread_pending.id)
        )

        assert conv.latest_seq == 7
        # 会话已有未读历史（2 < 5）：单个游标无法表达空洞，任何一条都不推进
        assert participant.last_read_seq == 2
        participant.save.assert_not_awaited()
        assert [c.args for c in mock_unread.await_args_list] == [
            (user_id, conv.id, 1),
            (user_id, conv.id, 1),
        ]
        # Redis seq 计数器每批抬高一次，最终为新写入的 latest_seq
        seq_key = im_system_bridge.im_redis.CONV_SEQ_KEY_PREFIX.format(conv.id)
        assert [call.args for call in fake_redis.set.await_args_list] == [
            (seq_key, 6),
            (seq_key, 7),
        ]
        # sync 锁 + 每批一次的会话锁，全部释放
        assert len(_RecordingLock.instances) == 3
        assert all(lock.exited for lock in _RecordingLock.instances)


@pytest.mark.asyncio
async def test_bridge_user_notification_without_user_id_is_ignored() -> None:
    notif = _notification("notice", NotificationScope.USER)
    with (
        patch("app.models.user.TeamMember.filter") as member_filter,
        patch(
            "app.services.im_service.send_system_message", new_callable=AsyncMock
        ) as send,
    ):
        await im_system_bridge.bridge_notification_to_im(notif)

    member_filter.assert_not_called()
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_bridge_swallows_send_failures() -> None:
    notif = _notification(
        "notice", NotificationScope.USER, user_id=uuid4(), team_id=uuid4()
    )
    with patch(
        "app.services.im_service.send_system_message",
        new_callable=AsyncMock,
        side_effect=RuntimeError("redis down"),
    ):
        await im_system_bridge.bridge_notification_to_im(notif)


@pytest.mark.asyncio
async def test_raise_conversation_seq_counter_swallows_redis_errors() -> None:
    with patch(
        "app.services.im_redis.get_redis",
        new_callable=AsyncMock,
        side_effect=RuntimeError("redis down"),
    ):
        await im_system_bridge._raise_conversation_seq_counter(uuid4(), 5)


@pytest.mark.asyncio
async def test_backfill_cursor_advances_only_across_contiguous_reads() -> None:
    user_id = uuid4()
    team_id = uuid4()
    conv = MagicMock(
        id=uuid4(),
        latest_seq=5,
        last_message_content="older",
        last_message_at=None,
        save=AsyncMock(),
    )
    read_first = _notification("notice", NotificationScope.TEAM, team_id=team_id)
    unread_second = _notification("notice", NotificationScope.GLOBAL)
    participant = MagicMock(last_read_seq=5, save=AsyncMock())
    filter_mock, limit_mock = _notification_query_mock([[read_first, unread_second]])
    fake_redis = AsyncMock()
    fake_redis.get = AsyncMock(return_value="5")
    fake_redis.set = AsyncMock()

    with (
        patch("app.services.im_redis.DistributedLock", _RecordingLock),
        patch("app.services.im_redis.get_redis", AsyncMock(return_value=fake_redis)),
        patch("app.services.im_system_bridge.in_transaction", _fake_transaction),
        patch(
            "app.models.im.ImConversation.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=conv)),
        ),
        patch(
            "app.models.im.ImMessage.filter",
            return_value=AsyncMock(values_list=AsyncMock(return_value=[])),
        ),
        patch("app.models.notification.Notification.filter", filter_mock),
        patch(
            "app.models.notification.NotificationRead.filter",
            return_value=MagicMock(values_list=AsyncMock(return_value=[read_first.id])),
        ),
        patch("app.models.im.ImMessage.create", new_callable=AsyncMock),
        patch(
            "app.models.im.ImConversationParticipant.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=participant)),
        ),
        patch(
            "app.services.im_redis.increment_user_unread", new_callable=AsyncMock
        ) as mock_unread,
    ):
        await im_system_bridge.sync_legacy_notifications_for_user(user_id)

    limit_mock.assert_called_once()
    # read_first seq 6 推进游标；unread_second seq 7 之后停止
    assert participant.last_read_seq == 6
    participant.save.assert_awaited_once()
    mock_unread.assert_awaited_once_with(user_id, conv.id, 1)


@pytest.mark.asyncio
async def test_backfill_cursor_stops_before_an_unread_that_precedes_reads() -> None:
    user_id = uuid4()
    team_id = uuid4()
    conv = MagicMock(
        id=uuid4(),
        latest_seq=5,
        last_message_content=None,
        last_message_at=None,
        save=AsyncMock(),
    )
    unread_first = _notification("notice", NotificationScope.GLOBAL)
    read_second = _notification("notice", NotificationScope.TEAM, team_id=team_id)
    participant = MagicMock(last_read_seq=5, save=AsyncMock())
    filter_mock, _limit_mock = _notification_query_mock([[unread_first, read_second]])
    fake_redis = AsyncMock()
    fake_redis.get = AsyncMock(return_value="5")
    fake_redis.set = AsyncMock()

    with (
        patch("app.services.im_redis.DistributedLock", _RecordingLock),
        patch("app.services.im_redis.get_redis", AsyncMock(return_value=fake_redis)),
        patch("app.services.im_system_bridge.in_transaction", _fake_transaction),
        patch(
            "app.models.im.ImConversation.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=conv)),
        ),
        patch(
            "app.models.im.ImMessage.filter",
            return_value=AsyncMock(values_list=AsyncMock(return_value=[])),
        ),
        patch("app.models.notification.Notification.filter", filter_mock),
        patch(
            "app.models.notification.NotificationRead.filter",
            return_value=MagicMock(
                values_list=AsyncMock(return_value=[read_second.id])
            ),
        ),
        patch("app.models.im.ImMessage.create", new_callable=AsyncMock),
        patch(
            "app.models.im.ImConversationParticipant.filter",
            return_value=AsyncMock(first=AsyncMock(return_value=participant)),
        ),
        patch(
            "app.services.im_redis.increment_user_unread", new_callable=AsyncMock
        ) as mock_unread,
    ):
        await im_system_bridge.sync_legacy_notifications_for_user(user_id)

    # 第一条未读即阻断；其后即使已读也不能越过未读推进游标
    assert participant.last_read_seq == 5
    participant.save.assert_not_awaited()
    mock_unread.assert_awaited_once_with(user_id, conv.id, 2)


@pytest.mark.asyncio
async def test_bridge_global_notification_enqueues_fanout() -> None:
    notif = _notification("notice", NotificationScope.GLOBAL)
    with patch("app.core.celery.celery_app.send_task") as send_task:
        await im_system_bridge.bridge_notification_to_im(notif)

    send_task.assert_called_once_with(
        "tasks.fanout_global_notification", args=[str(notif.id)]
    )


@pytest.mark.asyncio
async def test_bridge_swallows_fanout_enqueue_failures() -> None:
    notif = _notification("notice", NotificationScope.GLOBAL)
    with patch(
        "app.core.celery.celery_app.send_task",
        side_effect=RuntimeError("broker down"),
    ):
        await im_system_bridge.bridge_notification_to_im(notif)


def test_build_notification_message_prefixes_team_name() -> None:
    notif = _notification("team.member_added", NotificationScope.TEAM, team_id=uuid4())
    notif.title = "New member joined"
    notif.content = "**bob** has joined the team with role **member**."
    notif.data = {"team_name": "Research Team"}

    content, msg_type, payload = im_system_bridge._build_notification_message(notif)

    assert content.startswith("**[Research Team] New member joined**")
    assert msg_type is ImMessageType.SYSTEM_NOTICE
    assert payload["data"]["team_name"] == "Research Team"


def test_build_notification_message_maps_team_notifications_to_cards() -> None:
    team_id = uuid4()
    notif = _notification("team.member_added", NotificationScope.TEAM, team_id=team_id)
    notif.title = "新成员加入"
    notif.content = "**bob** 已加入团队，角色为 **member**。"
    notif.data = {"team_id": str(team_id), "team_name": "Research Team"}

    _, msg_type, payload = im_system_bridge._build_notification_message(notif)

    assert msg_type is ImMessageType.SYSTEM_NOTICE
    assert payload["presentation"] == {
        "kind": "card",
        "card_type": "team_notice",
        "version": 1,
    }
    assert payload["title"] == "新成员加入"
    assert payload["body"] == "**bob** 已加入团队，角色为 **member**。"
    assert payload["team_id"] == str(team_id)
    assert payload["team_name"] == "Research Team"


def test_build_notification_message_avoids_duplicate_team_name() -> None:
    notif = _notification("team.member_added", NotificationScope.USER, user_id=uuid4())
    notif.title = "You have joined a team"
    notif.content = "You have been added to team **Research Team**."
    notif.data = {"team_name": "Research Team"}

    content, _, _ = im_system_bridge._build_notification_message(notif)

    assert content.startswith("**You have joined a team**")
    assert content.count("Research Team") == 1


@pytest.mark.parametrize(
    ("notification_type", "card_type"),
    [
        (AutoNotificationType.WORKFLOW_PAUSE_PENDING.value, "workflow_pause"),
        (AutoNotificationType.TOOL_APPROVAL_PENDING.value, "tool_approval"),
        (im_system_bridge.DOCUMENT_MENTION_NOTIFICATION_TYPE, "document_mention"),
    ],
)
def test_build_notification_message_marks_action_cards_explicitly(
    notification_type: str, card_type: str
) -> None:
    notif = _notification(notification_type, NotificationScope.USER, user_id=uuid4())

    _, msg_type, payload = im_system_bridge._build_notification_message(notif)

    assert msg_type is ImMessageType.CARD
    assert payload["presentation"] == {
        "kind": "action",
        "card_type": card_type,
        "version": 1,
    }


@pytest.mark.parametrize(
    "notification_type",
    [
        AutoNotificationType.WORKFLOW_RUN_SUCCESS.value,
        AutoNotificationType.KB_DOC_INDEXED.value,
        "custom.admin.notice",
    ],
)
def test_build_notification_message_defaults_to_markdown(
    notification_type: str,
) -> None:
    notif = _notification(notification_type, NotificationScope.USER, user_id=uuid4())

    _, msg_type, payload = im_system_bridge._build_notification_message(notif)

    assert msg_type is ImMessageType.SYSTEM_NOTICE
    assert payload["presentation"] == {"kind": "markdown", "version": 1}


def test_build_notification_message_ignores_blank_team_name() -> None:
    team_id = uuid4()
    notif = _notification("team.member_added", NotificationScope.TEAM, team_id=team_id)
    notif.title = "New member joined"
    notif.content = "**bob** has joined the team."
    notif.data = {"team_id": str(team_id), "team_name": "   "}

    _, msg_type, payload = im_system_bridge._build_notification_message(notif)

    assert msg_type is ImMessageType.SYSTEM_NOTICE
    assert payload["team_name"] is None
    assert payload["presentation"] == {"kind": "markdown", "version": 1}


@pytest.mark.asyncio
async def test_bridge_skips_document_mention_notifications() -> None:
    notif = _notification(
        im_system_bridge.DOCUMENT_MENTION_NOTIFICATION_TYPE,
        NotificationScope.USER,
        user_id=uuid4(),
    )
    with patch(
        "app.services.im_service.send_system_message", new_callable=AsyncMock
    ) as send:
        await im_system_bridge.bridge_notification_to_im(notif)

    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_import_legacy_notifications_skips_empty_mention_batch() -> None:
    notif = _notification(
        im_system_bridge.DOCUMENT_MENTION_NOTIFICATION_TYPE,
        NotificationScope.USER,
        user_id=uuid4(),
    )

    created = await im_system_bridge._import_legacy_notifications(
        MagicMock(), uuid4(), [notif], set()
    )

    assert created == 0


@pytest.mark.asyncio
async def test_raise_conversation_seq_counter_skips_set_when_current_is_not_lower() -> (
    None
):
    redis = MagicMock(
        get=AsyncMock(return_value="5"),
        set=AsyncMock(),
    )
    with patch(
        "app.services.im_redis.get_redis",
        new_callable=AsyncMock,
        return_value=redis,
    ):
        assert (
            await im_system_bridge._raise_conversation_seq_counter(uuid4(), 5) is True
        )

    redis.set.assert_not_awaited()
