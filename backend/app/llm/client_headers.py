"""Shared outbound client identity headers for upstream LLM and model APIs."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from functools import lru_cache

from app.models.site_setting import SiteSetting

logger = logging.getLogger(__name__)

LLM_CLIENT_NAME = "Clouisle"
_SITE_URL_CACHE_TTL_SECONDS = 60.0
_site_url_cache: tuple[float, str] | None = None


@lru_cache(maxsize=1)
def get_llm_client_version() -> str:
    """Return the installed backend package version, falling back safely."""
    try:
        from importlib.metadata import version

        return version("clouisle-backend")
    except Exception:
        return "0.1.0"


def get_llm_user_agent() -> str:
    """Return the standard Clouisle User-Agent string for model requests."""
    return f"{LLM_CLIENT_NAME}/{get_llm_client_version()}"


def _normalize_site_url(value: object) -> str:
    normalized = str(value or "").strip().rstrip("/")
    if "\r" in normalized or "\n" in normalized:
        return ""
    return normalized


def clear_llm_site_url_cache() -> None:
    """Clear the in-process site_url cache."""
    global _site_url_cache
    _site_url_cache = None


def build_llm_client_headers(
    extra: Mapping[str, str] | None = None,
    *,
    site_url: str | None = None,
) -> dict[str, str]:
    """Build outbound identity headers merged with adapter-specific headers.

    When ``site_url`` is omitted, any cached value populated by
    :func:`get_llm_site_url` is reused without performing database I/O.
    """
    headers: dict[str, str] = {
        "User-Agent": get_llm_user_agent(),
        "X-Title": LLM_CLIENT_NAME,
    }
    raw_site_url = (
        _site_url_cache[1]
        if site_url is None and _site_url_cache is not None
        else site_url
    )
    resolved_site_url = _normalize_site_url(raw_site_url)
    if resolved_site_url:
        headers["HTTP-Referer"] = resolved_site_url
    if extra:
        headers.update(extra)
    return headers


async def get_llm_site_url() -> str:
    """Load ``site_url`` from ``SiteSetting`` with a short in-process TTL cache."""
    global _site_url_cache
    now = time.monotonic()
    if (
        _site_url_cache is not None
        and (now - _site_url_cache[0]) < _SITE_URL_CACHE_TTL_SECONDS
    ):
        return _site_url_cache[1]
    try:
        raw = await SiteSetting.get_value("site_url", "")
    except Exception:
        logger.debug("Failed to load site_url for LLM client headers", exc_info=True)
        return ""
    normalized = _normalize_site_url(raw)
    _site_url_cache = (now, normalized)
    return normalized


async def get_llm_client_headers(
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Refresh cached ``site_url`` and build outbound LLM identity headers."""
    site_url = await get_llm_site_url()
    return build_llm_client_headers(extra, site_url=site_url)
