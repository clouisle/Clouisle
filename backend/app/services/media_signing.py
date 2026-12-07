"""Short-lived signed URLs for protected project media."""

from __future__ import annotations

import hashlib
import hmac
from urllib.parse import urlencode, urlparse

from app.core.config import settings
from app.core.timezone import now_utc

MEDIA_FILE_PREFIX = "/api/v1/upload/files/"
SIGNATURE_PREFIX = "media"


def _signature(storage_key: str, expires_at: int) -> str:
    payload = f"{SIGNATURE_PREFIX}:{storage_key}:{expires_at}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), payload, hashlib.sha256).hexdigest()


def sign_media_url(
    storage_key: str, *, ttl_seconds: int | None = None
) -> tuple[str, int]:
    """Return a same-origin signed file URL and its expiry timestamp."""
    ttl = (
        ttl_seconds
        if ttl_seconds is not None
        else settings.COLLAB_MEDIA_URL_TTL_SECONDS
    )
    expires_at = int(now_utc().timestamp()) + ttl
    query = urlencode({"exp": expires_at, "sig": _signature(storage_key, expires_at)})
    return f"{MEDIA_FILE_PREFIX}{storage_key}?{query}", expires_at


def verify_media_signature(
    storage_key: str, expires_at: int | None, signature: str | None
) -> bool:
    if expires_at is None or not signature:
        return False
    if expires_at < int(now_utc().timestamp()):
        return False
    return hmac.compare_digest(_signature(storage_key, expires_at), signature)


def storage_key_from_media_url(value: str) -> str | None:
    """Extract a storage key from a same-origin protected media URL."""
    if not isinstance(value, str) or not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme and parsed.netloc:
        path = parsed.path
    elif parsed.scheme:
        return None
    else:
        path = parsed.path or value
    if not path.startswith(MEDIA_FILE_PREFIX):
        return None
    key = path[len(MEDIA_FILE_PREFIX) :]
    if key.count("/") < 3 or ".." in key:
        return None
    return key
