from types import SimpleNamespace
from uuid import UUID

import httpx2
import pytest
from fastapi import FastAPI

from app.api.v1.endpoints import chat_share


SHELL = (
    "<!doctype html><html><head>"
    "<!--app-title--><title>Clouisle</title><!--/app-title-->"
    '<!--chat-share-metadata--><meta name="description" content="Clouisle - Admin">'
    "<!--/chat-share-metadata-->"
    '</head><body><div id="root"></div></body></html>'
)


def test_render_injects_escaped_metadata_and_removes_markers():
    metadata = chat_share.ShareMetadata(
        title='Weather <script>alert("x")</script>',
        description='Tom & "Jerry"',
        icon_url="/avatars/weather.png",
        image_url="https://app.example.test/avatars/weather.png",
    )

    rendered = chat_share.render_chat_shell(SHELL, metadata)

    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert 'content="Tom &amp; &quot;Jerry&quot;"' in rendered
    assert '<link rel="icon" href="/avatars/weather.png">' in rendered
    assert (
        '<meta property="og:image" '
        'content="https://app.example.test/avatars/weather.png">'
    ) in rendered
    assert "<!--app-title-->" not in rendered
    assert "<!--chat-share-metadata-->" not in rendered


def test_generic_shell_uses_old_fallback_metadata():
    rendered = chat_share.render_chat_shell(SHELL, None)

    assert "<title>Chat</title>" in rendered
    assert '<meta name="description" content="AI Chat">' in rendered
    assert 'content="Clouisle - Admin"' not in rendered
    assert '<meta property="og:title" content="Chat">' in rendered
    assert "og:image" not in rendered
    assert '<link rel="icon"' not in rendered


def test_share_tags_are_inserted_before_head_when_marker_is_missing():
    shell = "<html><head><title>App</title></head><body></body></html>"

    rendered = chat_share.render_chat_shell(shell, None)

    assert '<meta name="description" content="AI Chat">' in rendered
    assert rendered.index("og:description") < rendered.index("</head>")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/avatars/a.png", "/avatars/a.png"),
        ("https://cdn.example.test/a.png", "https://cdn.example.test/a.png"),
        ("HTTP://CDN.EXAMPLE.TEST/a.png", "HTTP://CDN.EXAMPLE.TEST/a.png"),
        ("//evil.example.test/a.png", None),
        ("javascript:alert(1)", None),
        ("data:image/svg+xml;base64,AAAA", None),
        ("", None),
        (None, None),
    ],
)
def test_safe_resource_url_rejects_unsafe_values(value, expected):
    assert chat_share._safe_resource_url(value) == expected


def test_site_origin_requires_absolute_http_url():
    assert chat_share._site_origin("https://app.example.test/path?q=1") == (
        "https://app.example.test"
    )
    assert chat_share._site_origin("javascript:alert(1)") is None
    assert chat_share._site_origin("not a url") is None
    assert chat_share._site_origin("") is None


@pytest.mark.asyncio
async def test_agent_metadata_prefers_avatar_and_builds_absolute_og_image(monkeypatch):
    async def fake_get_value(key, default=None):
        assert key == "site_url"
        return "https://app.example.test/some/path"

    monkeypatch.setattr(chat_share.SiteSetting, "get_value", fake_get_value)
    agent = SimpleNamespace(
        name="Weather",
        description="",
        avatar_url="/weather.svg",
        icon="https://ignored.example.test/icon.png",
    )

    metadata = await chat_share._agent_share_metadata(agent)

    assert metadata.title == "Weather"
    assert metadata.description == "Chat with Weather"
    assert metadata.icon_url == "/weather.svg"
    assert metadata.image_url == "https://app.example.test/weather.svg"


@pytest.mark.asyncio
async def test_agent_metadata_falls_back_to_icon_when_avatar_is_unsafe(monkeypatch):
    async def fake_get_value(key, default=None):
        return ""

    monkeypatch.setattr(chat_share.SiteSetting, "get_value", fake_get_value)
    agent = SimpleNamespace(
        name="Support",
        description="Answers questions",
        avatar_url="javascript:alert(1)",
        icon="https://cdn.example.test/support.png",
    )

    metadata = await chat_share._agent_share_metadata(agent)

    assert metadata.icon_url == "https://cdn.example.test/support.png"
    assert metadata.image_url == "https://cdn.example.test/support.png"


@pytest.mark.asyncio
async def test_private_agent_fields_are_never_published(monkeypatch):
    async def fake_get_value(key, default=None):
        return ""

    monkeypatch.setattr(chat_share.SiteSetting, "get_value", fake_get_value)
    agent = SimpleNamespace(
        name="Support",
        description=None,
        avatar_url=None,
        icon=None,
        system_prompt="SECRET PROMPT",
        model_id="SECRET MODEL",
    )

    metadata = await chat_share._agent_share_metadata(agent)
    rendered = chat_share.render_chat_shell(SHELL, metadata)

    assert "SECRET" not in rendered
    assert metadata.description == "Chat with Support"


@pytest.mark.asyncio
async def test_resolve_share_metadata_uses_public_lookup_with_parsed_uuid(monkeypatch):
    agent_id = "00000000-0000-0000-0000-000000000001"
    calls = []

    async def public_lookup(parsed_id, user):
        calls.append((parsed_id, user))
        return SimpleNamespace(
            name="Weather",
            description="Forecasts",
            avatar_url=None,
            icon=None,
        )

    monkeypatch.setattr(chat_share, "get_public_agent", public_lookup)

    metadata = await chat_share._resolve_share_metadata(agent_id)

    assert calls == [(UUID(agent_id), None)]
    assert metadata is not None
    assert metadata.title == "Weather"
    assert metadata.description == "Forecasts"


@pytest.mark.asyncio
async def test_unknown_agent_id_returns_generic_metadata_without_lookup(monkeypatch):
    lookup_called = False

    async def fail_if_called(*_args, **_kwargs):
        nonlocal lookup_called
        lookup_called = True
        raise AssertionError("invalid ids must not reach the database")

    monkeypatch.setattr(chat_share, "get_public_agent", fail_if_called)

    assert await chat_share._resolve_share_metadata("not-a-uuid") is None
    assert lookup_called is False


@pytest.mark.asyncio
async def test_unavailable_agent_returns_generic_metadata(monkeypatch):
    async def unauthorized(*_args, **_kwargs):
        raise RuntimeError("agent is not public")

    monkeypatch.setattr(chat_share, "get_public_agent", unauthorized)

    assert (
        await chat_share._resolve_share_metadata("00000000-0000-0000-0000-000000000001")
        is None
    )


@pytest.mark.asyncio
async def test_endpoint_serves_generic_shell_for_invalid_agent(monkeypatch):
    async def fake_fetch_shell():
        return SHELL

    async def fake_metadata(*_args, **_kwargs):
        return None

    monkeypatch.setattr(chat_share, "_fetch_shell", fake_fetch_shell)
    monkeypatch.setattr(chat_share, "_resolve_share_metadata", fake_metadata)

    response = await chat_share.chat_share_shell("unknown-id")

    body = response.body.decode()
    assert response.headers["cache-control"] == "no-store"
    assert "<title>Chat</title>" in body
    assert "<!--app-title-->" not in body
    assert "<!--chat-share-metadata-->" not in body


@pytest.mark.asyncio
async def test_asgi_route_serves_shell_without_a_listener(monkeypatch):
    app = FastAPI()
    app.include_router(chat_share.router, prefix="/chat")

    async def fake_fetch_shell():
        return SHELL

    lookup_users = []

    async def anonymous_lookup(_parsed_id, user):
        lookup_users.append(user)
        raise RuntimeError("anonymous lookup")

    monkeypatch.setattr(chat_share, "_fetch_shell", fake_fetch_shell)
    monkeypatch.setattr(chat_share, "get_public_agent", anonymous_lookup)

    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        response = await client.get(
            "/chat/00000000-0000-0000-0000-000000000001",
            headers={"Authorization": "Bearer browser-cookie-token"},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert "<title>Chat</title>" in response.text
    # A logged-in browser must not get a private-Agent preview from this path.
    assert lookup_users == [None]


class _FakeAsyncClient:
    response: httpx2.Response | None = None
    error: Exception | None = None
    calls: list[str] = []

    def __init__(self, **_kwargs):
        self.calls = type(self).calls
        self.calls.clear()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, url: str):
        self.calls.append(url)
        if type(self).error is not None:
            raise type(self).error
        return type(self).response


@pytest.mark.asyncio
async def test_fetches_shell_from_internal_frontend_origin(monkeypatch):
    request = httpx2.Request("GET", "http://frontend:3000/index.html")
    fake = _FakeAsyncClient
    fake.response = httpx2.Response(200, text=SHELL, request=request)
    fake.error = None
    monkeypatch.setattr(chat_share.httpx2, "AsyncClient", fake)
    monkeypatch.setattr(
        chat_share.settings, "FRONTEND_INTERNAL_URL", "http://frontend:3000/"
    )

    shell = await chat_share._fetch_shell()

    assert shell == SHELL
    assert fake.calls == ["http://frontend:3000/index.html"]


@pytest.mark.asyncio
async def test_shell_fetch_failure_returns_503_without_spa_html(monkeypatch):
    fake = _FakeAsyncClient
    fake.response = None
    fake.error = httpx2.ConnectError(
        "frontend down",
        request=httpx2.Request("GET", "http://frontend:3000/index.html"),
    )
    monkeypatch.setattr(chat_share.httpx2, "AsyncClient", fake)
    monkeypatch.setattr(
        chat_share.settings, "FRONTEND_INTERNAL_URL", "http://frontend:3000"
    )

    with pytest.raises(chat_share.HTTPException) as exc_info:
        await chat_share._fetch_shell()

    assert exc_info.value.status_code == 503
    assert "html" not in str(exc_info.value.detail).lower()
