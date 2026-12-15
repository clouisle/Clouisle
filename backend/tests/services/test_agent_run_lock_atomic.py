from uuid import uuid4

import pytest

from app.services import agent_run_store


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["refresh", "release"])
async def test_expired_owner_cannot_modify_replacement_lease(monkeypatch, operation):
    conversation_id = uuid4()
    expired_run_id = uuid4()
    replacement_run_id = uuid4()
    lock_key = agent_run_store.RUN_LOCK_PREFIX.format(conversation_id=conversation_id)

    class RedisWithLeaseReplacement:
        def __init__(self):
            self.owner = str(expired_run_id)
            self.ttl = 17

        async def eval(self, script, numkeys, key, expected_owner, *args):
            assert numkeys == 1
            assert key == lock_key
            # The original lease expired before Redis executed the request.
            self.owner = str(replacement_run_id)
            if self.owner != expected_owner:
                return 0
            if "EXPIRE" in script:
                self.ttl = int(args[0])
            elif "DEL" in script:
                self.owner = None
            else:
                raise AssertionError("Unexpected lease script")
            return 1

    redis = RedisWithLeaseReplacement()

    async def get_redis():
        return redis

    monkeypatch.setattr(agent_run_store, "get_redis", get_redis)
    if operation == "refresh":
        assert (
            await agent_run_store.refresh_run_lock(expired_run_id, conversation_id)
            is False
        )
    else:
        await agent_run_store.release_run_lock(expired_run_id, conversation_id)

    assert redis.owner == str(replacement_run_id)
    assert redis.ttl == 17
