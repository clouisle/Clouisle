from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import uuid4

import pytest

from app.services import im_redis


@pytest.mark.asyncio
async def test_acquire_and_release_dedup_lock() -> None:
    client_msg_id = "msg-123456"

    # 空 client_msg_id 返回 True
    assert await im_redis.acquire_dedup_lock("") is True

    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    fake_redis.delete = AsyncMock(return_value=1)

    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        # 成功获取锁
        acquired = await im_redis.acquire_dedup_lock(client_msg_id, ttl_seconds=30)
        assert acquired is True
        fake_redis.set.assert_called_once_with(
            f"im:dedup:{client_msg_id}", "1", ex=30, nx=True
        )

        # 锁已存在 (SETNX 返回 None/False)
        fake_redis.set = AsyncMock(return_value=None)
        acquired_again = await im_redis.acquire_dedup_lock(client_msg_id)
        assert acquired_again is False

        # 释放锁
        await im_redis.release_dedup_lock(client_msg_id)
        fake_redis.delete.assert_called_once_with(f"im:dedup:{client_msg_id}")


@pytest.mark.asyncio
async def test_generate_next_seq_normal() -> None:
    conv_id = uuid4()
    fake_redis = AsyncMock()
    fake_redis.incr = AsyncMock(return_value=42)

    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        seq = await im_redis.generate_next_seq(conv_id)
        assert seq == 42
        fake_redis.incr.assert_called_once_with(f"im:conv:{conv_id}:seq")


@pytest.mark.asyncio
async def test_reconcile_conversation_sequences_updates_and_deletes_keys() -> None:
    conv_with_messages, empty_conv = uuid4(), uuid4()
    fake_pipe = MagicMock()
    fake_pipe.execute = AsyncMock(return_value=[])
    fake_redis = MagicMock()
    fake_redis.pipeline = MagicMock(return_value=fake_pipe)

    with patch(
        "app.services.im_redis.get_redis",
        new=AsyncMock(return_value=fake_redis),
    ):
        await im_redis.reconcile_conversation_sequences(
            [(conv_with_messages, 5), (empty_conv, 0)]
        )

    fake_redis.pipeline.assert_called_once_with(transaction=False)
    fake_pipe.set.assert_called_once_with(f"im:conv:{conv_with_messages}:seq", 5)
    fake_pipe.delete.assert_called_once_with(f"im:conv:{empty_conv}:seq")
    fake_pipe.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_reconcile_conversation_sequences_noop_without_entries() -> None:
    with patch("app.services.im_redis.get_redis", new=AsyncMock()) as get_redis:
        await im_redis.reconcile_conversation_sequences([])

    get_redis.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalidate_user_unread_caches_deletes_unique_user_keys() -> None:
    user_a, user_b = uuid4(), uuid4()
    fake_pipe = MagicMock()
    fake_pipe.execute = AsyncMock(return_value=[])
    fake_redis = MagicMock()
    fake_redis.pipeline = MagicMock(return_value=fake_pipe)

    with patch(
        "app.services.im_redis.get_redis",
        new=AsyncMock(return_value=fake_redis),
    ):
        await im_redis.invalidate_user_unread_caches([user_a, user_b, user_a])

    fake_redis.pipeline.assert_called_once_with(transaction=False)
    assert fake_pipe.delete.call_args_list == [
        call(f"im:user:{user_a}:total_unread"),
        call(f"im:user:{user_a}:conv_unread"),
        call(f"im:user:{user_b}:total_unread"),
        call(f"im:user:{user_b}:conv_unread"),
    ]
    fake_pipe.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalidate_user_unread_caches_noop_without_users() -> None:
    with patch("app.services.im_redis.get_redis", new=AsyncMock()) as get_redis:
        await im_redis.invalidate_user_unread_caches([])

    get_redis.assert_not_awaited()


@pytest.mark.asyncio
async def test_increment_and_mark_read_in_cache() -> None:
    user_id = uuid4()
    conv_id = uuid4()

    fake_redis = AsyncMock()
    fake_redis.eval = AsyncMock(return_value=2)

    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        await im_redis.increment_user_unread(user_id, conv_id, amount=2)
        fake_redis.eval.assert_called_once()

    # 标记已读扣减
    fake_redis.eval = AsyncMock(return_value=2)
    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        deducted = await im_redis.mark_conversation_read_in_cache(user_id, conv_id)
        assert deducted == 2
        assert fake_redis.eval.call_count == 1


@pytest.mark.asyncio
async def test_get_and_rebuild_unread_cache() -> None:
    user_id = uuid4()
    conv_id = uuid4()
    fake_pipe = AsyncMock()
    fake_pipe.execute = AsyncMock(return_value=[b"5", {str(conv_id).encode(): b"5"}])

    fake_redis = AsyncMock()
    fake_redis.pipeline = lambda **kwargs: fake_pipe

    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        total, conv_map = await im_redis.get_user_unread_counts(user_id)
        assert total == 5
        assert conv_map == {str(conv_id): 5}

    # 重建缓存
    fake_pipe_rebuild = AsyncMock()
    fake_redis.pipeline = lambda **kwargs: fake_pipe_rebuild
    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        await im_redis.rebuild_unread_cache(user_id, 3, {str(conv_id): 3})
        fake_pipe_rebuild.set.assert_called_once_with(
            f"im:user:{user_id}:total_unread", 3, ex=86400 * 7
        )
        fake_pipe_rebuild.delete.assert_called_once_with(
            f"im:user:{user_id}:conv_unread"
        )
        fake_pipe_rebuild.hset.assert_called_once()


@pytest.mark.asyncio
async def test_rebuild_unread_cache_version_cas() -> None:
    user_id = uuid4()
    conv_id = uuid4()
    fake_redis = AsyncMock()
    fake_redis.eval = AsyncMock(return_value=1)

    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        assert (
            await im_redis.rebuild_unread_cache(
                user_id, 2, {str(conv_id): 2}, expected_version=5
            )
            is True
        )
    assert fake_redis.eval.await_args.args[0] is im_redis._REBUILD_UNREAD_LUA
    assert fake_redis.eval.await_args.args[1] == 3

    fake_redis.eval = AsyncMock(return_value=0)
    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        assert (
            await im_redis.rebuild_unread_cache(user_id, 2, {}, expected_version=6)
            is False
        )


@pytest.mark.asyncio
async def test_get_unread_version_reads_and_falls_back() -> None:
    user_id = uuid4()
    fake_redis = AsyncMock()
    fake_redis.get = AsyncMock(return_value=b"4")
    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        assert await im_redis.get_unread_version(user_id) == 4

    fake_redis.get = AsyncMock(side_effect=RuntimeError("redis down"))
    with patch("app.services.im_redis.get_redis", return_value=fake_redis):
        assert await im_redis.get_unread_version(user_id) == 0
