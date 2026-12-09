"""Per-key rate limiting for the external knowledge-base retrieval API.

Only the knowledge-base retrieval endpoint enforces ``rate_limit``; the value
was historically stored metadata for generic keys. Accounting is per key and
shared across bound knowledge bases.
"""

from __future__ import annotations

from app.core.redis import get_redis
from app.core.timezone import now_utc
from app.models.api_key import APIKey
from app.schemas.response import BusinessError, ResponseCode

_WINDOW_SECONDS = 120
_INCREMENT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return current
"""


async def enforce_knowledge_base_rate_limit(api_key: APIKey) -> None:
    """Reject the request when this key exceeded its per-minute allowance.

    Failures to reach Redis are a hard ``503`` rather than an implicit bypass.
    """
    limit = int(getattr(api_key, "rate_limit", 0) or 0)
    if limit <= 0:
        return

    window = int(now_utc().timestamp() // 60)
    key = f"api-key:knowledge-base-rate:{api_key.id}:{window}"

    try:
        redis_client = await get_redis()
        current = await redis_client.eval(_INCREMENT_SCRIPT, 1, key, _WINDOW_SECONDS)
    except Exception as exc:
        raise BusinessError(
            code=ResponseCode.SERVICE_UNAVAILABLE,
            msg_key="api_key_rate_limit_unavailable",
            status_code=503,
        ) from exc

    if int(current) > limit:
        raise BusinessError(
            code=ResponseCode.RATE_LIMITED,
            msg_key="rate_limited",
            status_code=429,
        )


__all__ = ["enforce_knowledge_base_rate_limit"]
