"""Browser shell for ``/chat/{agent_id}`` with per-Agent share metadata.

The React app is served as static files. Page navigations for the public chat
route still reach FastAPI so that the ``<title>`` and Open Graph tags describe
the Agent, exactly like the former Next.js ``generateMetadata``. The shell is
read from the internal frontend origin (``FRONTEND_INTERNAL_URL``) and the
agreement markers around the title and description elements are replaced with
escaped values.

Only the metadata already exposed by the public Agent endpoint is published.
Missing, invalid, unauthorized and private Agents all fall back to the generic
shell.

The lookup is deliberately anonymous, matching the former Next.js server-side
fetch: browser credentials are never forwarded on this HTML path, so an
authenticated visitor cannot turn the page shell into a private-Agent preview.
"""

import asyncio
import html
import logging
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

import httpx2
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from app.api.v1.endpoints.chat import get_public_agent
from app.core.config import settings
from app.models.site_setting import SiteSetting

logger = logging.getLogger(__name__)

router = APIRouter()

TITLE_MARKER = "<!--app-title-->"
TITLE_MARKER_END = "<!--/app-title-->"
SHARE_MARKER = "<!--chat-share-metadata-->"
SHARE_MARKER_END = "<!--/chat-share-metadata-->"
GENERIC_TITLE = "Chat"
GENERIC_DESCRIPTION = "AI Chat"
SHELL_TIMEOUT = httpx2.Timeout(5.0, connect=2.0)


@dataclass(frozen=True)
class ShareMetadata:
    """Public metadata injected into the chat page shell."""

    title: str
    description: str
    icon_url: str | None = None
    image_url: str | None = None


def _safe_resource_url(value: str | None) -> str | None:
    """Return a resource URL that may be emitted into the shell.

    Only root-relative paths and absolute http(s) URLs are accepted. Rejecting
    protocol-relative URLs keeps externally supplied values from pointing the
    browser or crawler at an unapproved host.
    """
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    if not value or value.startswith("//"):
        return None
    if value.startswith("/"):
        return value
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return value
    return None


def _site_origin(value: str | None) -> str | None:
    """Extract a validated ``scheme://host[:port]`` origin from a site URL."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _absolute_image_url(icon_url: str | None, site_origin: str | None) -> str | None:
    """Build the Open Graph image URL; crawlers cannot resolve relative paths."""
    if not icon_url:
        return None
    if icon_url.startswith("/"):
        return f"{site_origin}{icon_url}" if site_origin else None
    return icon_url


async def _agent_share_metadata(agent) -> ShareMetadata:
    """Project the public Agent fields into shell metadata."""
    name = (agent.name or "").strip() or GENERIC_TITLE
    description = (agent.description or "").strip() or f"Chat with {name}"

    icon_url = _safe_resource_url(agent.avatar_url) or _safe_resource_url(agent.icon)
    site_origin = None
    if icon_url and icon_url.startswith("/"):
        site_origin = _site_origin(await SiteSetting.get_value("site_url", ""))

    return ShareMetadata(
        title=name,
        description=description,
        icon_url=icon_url,
        image_url=_absolute_image_url(icon_url, site_origin),
    )


def _render_share_tags(metadata: ShareMetadata | None) -> str:
    """Render the head metadata block; generic values keep old fallbacks."""
    title = metadata.title if metadata else GENERIC_TITLE
    description = metadata.description if metadata else GENERIC_DESCRIPTION
    tags = [
        f'<meta name="description" content="{html.escape(description, quote=True)}">',
        f'<meta property="og:title" content="{html.escape(title, quote=True)}">',
        (
            '<meta property="og:description" '
            f'content="{html.escape(description, quote=True)}">'
        ),
    ]
    if metadata and metadata.icon_url:
        tags.append(
            f'<link rel="icon" href="{html.escape(metadata.icon_url, quote=True)}">'
        )
    if metadata and metadata.image_url:
        tags.append(
            '<meta property="og:image" '
            f'content="{html.escape(metadata.image_url, quote=True)}">'
        )
    return "\n    ".join(tags)


def _replace_marked(shell: str, opening: str, closing: str, replacement: str) -> str:
    start = shell.find(opening)
    if start == -1:
        return shell
    end = shell.find(closing, start + len(opening))
    if end == -1:
        return shell
    return f"{shell[:start]}{replacement}{shell[end + len(closing) :]}"


def render_chat_shell(shell: str, metadata: ShareMetadata | None) -> str:
    """Inject escaped metadata into the static SPA shell.

    Both markers are optional in the source so the endpoint still returns a
    usable shell if the frontend build changes; when the share marker is absent
    the tags are appended before ``</head>``.
    """
    title = metadata.title if metadata else GENERIC_TITLE
    rendered = _replace_marked(
        shell, TITLE_MARKER, TITLE_MARKER_END, f"<title>{html.escape(title)}</title>"
    )

    tags = _render_share_tags(metadata)
    shared = _replace_marked(rendered, SHARE_MARKER, SHARE_MARKER_END, tags)
    if shared is rendered:
        return rendered.replace("</head>", f"{tags}\n  </head>", 1)
    return shared


def _frontend_shell_url() -> str:
    base = (settings.FRONTEND_INTERNAL_URL or "").strip()
    parsed = _site_origin(base)
    if not parsed:
        raise ValueError("FRONTEND_INTERNAL_URL must be an absolute http(s) URL")
    return f"{base.rstrip('/')}/index.html"


async def _fetch_shell() -> str:
    """Read the SPA shell from the internal frontend origin."""
    try:
        url = _frontend_shell_url()
        async with httpx2.AsyncClient(timeout=SHELL_TIMEOUT) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.text
    except (httpx2.HTTPError, ValueError) as exc:
        logger.warning("Unable to load the frontend shell: %s", exc)
        raise HTTPException(
            status_code=503, detail="Frontend shell unavailable"
        ) from exc


async def _resolve_share_metadata(agent_id: str) -> ShareMetadata | None:
    """Resolve publicly visible Agent metadata without any caller identity.

    ``get_public_agent`` rejects anonymous callers, so this HTML path always
    renders generic metadata; a logged-in browser cannot expose a private or
    draft Agent name through a link preview.
    """
    try:
        parsed_id = UUID(agent_id)
    except (AttributeError, TypeError, ValueError):
        return None

    try:
        agent = await get_public_agent(parsed_id, None)
        return await _agent_share_metadata(agent)
    except Exception as exc:  # noqa: BLE001 - the shell must always render
        logger.debug("No public metadata for agent %s: %s", agent_id, exc)
        return None


@router.get("/{agent_id}", response_class=HTMLResponse)
async def chat_share_shell(agent_id: str) -> HTMLResponse:
    """Serve the app shell for a chat link, with Agent metadata when public."""
    shell, metadata = await asyncio.gather(
        _fetch_shell(), _resolve_share_metadata(agent_id)
    )
    return HTMLResponse(
        render_chat_shell(shell, metadata),
        headers={"Cache-Control": "no-store"},
    )
