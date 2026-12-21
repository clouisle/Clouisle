import json
from unittest.mock import AsyncMock

import httpx2
import pytest

from app.integrations import feishu
from app.integrations.credentials import encrypt_secret


@pytest.fixture
def transport_client(monkeypatch):
    original = httpx2.AsyncClient

    def install(handler):
        transport = httpx2.MockTransport(handler)
        monkeypatch.setattr(
            feishu.httpx2,
            "AsyncClient",
            lambda **kwargs: original(transport=transport, **kwargs),
        )
        monkeypatch.setattr(feishu.asyncio, "sleep", AsyncMock())
        return feishu.FeishuClient("app-id", encrypt_secret("never-display-secret"))

    return install


def token_response(request):
    if request.url.path.endswith("/internal"):
        return httpx2.Response(
            200, json={"code": 0, "tenant_access_token": "tenant-token"}
        )
    return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(200, text="not-json"),
        httpx2.Response(200, json=["not", "an", "object"]),
        httpx2.Response(200, json={"code": 0, "data": {"items": "invalid"}}),
        httpx2.Response(
            200, json={"code": 0, "data": {"items": [], "has_more": "yes"}}
        ),
    ],
)
async def test_wiki_malformed_page_responses_abort_scan(transport_client, response):
    def handler(request):
        return token_response(request) or response

    with pytest.raises(feishu.FeishuAPIError):
        await transport_client(handler).list_wiki_spaces()


@pytest.mark.asyncio
@pytest.mark.parametrize("page_token", [None, "", "first"])
async def test_wiki_pagination_must_advance(transport_client, page_token):
    calls = 0

    def handler(request):
        nonlocal calls
        auth = token_response(request)
        if auth:
            return auth
        calls += 1
        token = "first" if calls == 1 or page_token == "first" else page_token
        return httpx2.Response(
            200,
            json={
                "code": 0,
                "data": {"items": [], "has_more": True, "page_token": token},
            },
        )

    with pytest.raises(feishu.FeishuAPIError, match="did not advance"):
        await transport_client(handler).list_wiki_spaces()


@pytest.mark.asyncio
async def test_wiki_permission_denial_is_classified_and_scopes_are_validated(
    transport_client,
):
    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        return httpx2.Response(
            403,
            json={
                "code": 99991672,
                "msg": "sensitive provider diagnostic",
                "error": {
                    "permission_violations": [
                        {"subject": "wiki:space:retrieve"},
                        {"subject": "Bearer secret-token"},
                    ]
                },
            },
        )

    with pytest.raises(feishu.FeishuAPIError) as raised:
        await transport_client(handler).list_wiki_spaces()
    assert raised.value.permission_denied is False
    assert raised.value.required_scopes == ("wiki:space:retrieve",)
    from app.services.feishu_knowledge import public_error

    message = public_error(raised.value)
    assert "sensitive provider diagnostic" not in message
    assert "never-display-secret" not in message


@pytest.mark.asyncio
async def test_wiki_node_permission_error_marks_denied_subtree(transport_client):
    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        return httpx2.Response(403, json={"code": 131006, "msg": "denied"})

    with pytest.raises(feishu.FeishuAPIError) as raised:
        await transport_client(handler).list_wiki_nodes("space")
    assert raised.value.permission_denied
    assert raised.value.resource_scope == "wiki_space"


@pytest.mark.asyncio
async def test_directory_pagination_stops_when_more_has_no_token(transport_client):
    requests = []

    def handler(request):
        requests.append(request)
        auth = token_response(request)
        if auth:
            return auth
        if request.url.path.endswith("/tenant/query"):
            return httpx2.Response(
                200, json={"code": 0, "data": {"tenant": {"name": "Org"}}}
            )
        return httpx2.Response(
            200, json={"code": 0, "data": {"items": [], "has_more": True}}
        )

    # Directory APIs tolerate an absent cursor by stopping rather than looping forever.
    result = await transport_client(handler).list_departments()
    assert result[0].name == "Org"
    assert sum(request.url.path.endswith("/children") for request in requests) == 1


@pytest.mark.asyncio
async def test_transport_error_does_not_expose_app_secret(transport_client):
    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        return httpx2.Response(500, text="provider echoed never-display-secret")

    with pytest.raises(feishu.FeishuAPIError) as raised:
        await transport_client(handler).list_wiki_spaces()
    assert "never-display-secret" not in str(raised.value)
    assert "never-display-secret" in (raised.value.detail or "")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item",
    [
        {},
        {"node_token": "n"},
        {"node_token": "n", "obj_token": "d", "obj_type": "docx"},
        {"node_token": "n", "obj_token": "d", "obj_type": "docx", "has_child": "false"},
    ],
)
async def test_invalid_wiki_node_never_looks_like_complete_inventory(
    transport_client, item
):
    def handler(request):
        return token_response(request) or httpx2.Response(
            200, json={"code": 0, "data": {"items": [item], "has_more": False}}
        )

    with pytest.raises(feishu.FeishuAPIError):
        await transport_client(handler).list_wiki_nodes("space")


@pytest.mark.asyncio
@pytest.mark.parametrize("item", [{}, {"space_id": ""}, {"space_id": 123}, None])
async def test_invalid_wiki_space_identity_aborts_inventory(transport_client, item):
    def handler(request):
        return token_response(request) or httpx2.Response(
            200, json={"code": 0, "data": {"items": [item], "has_more": False}}
        )

    with pytest.raises(feishu.FeishuAPIError):
        await transport_client(handler).list_wiki_spaces()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "items",
    [
        [None],
        [{}],
        [{"open_id": "", "user_id": "id", "name": "Name"}],
        [{"open_id": "open", "user_id": "id", "name": ""}],
    ],
)
async def test_directory_skips_unidentifiable_entries(transport_client, items):
    def handler(request):
        return token_response(request) or httpx2.Response(
            200, json={"code": 0, "data": {"items": items, "has_more": False}}
        )

    assert await transport_client(handler).list_users(["department"]) == []


@pytest.mark.asyncio
async def test_directory_missing_user_id_aborts_instead_of_creating_wrong_identity(
    transport_client,
):
    def handler(request):
        return token_response(request) or httpx2.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "items": [{"open_id": "open", "name": "Name"}],
                    "has_more": False,
                },
            },
        )

    with pytest.raises(feishu.FeishuAPIError, match="user_id"):
        await transport_client(handler).list_users(["department"])


@pytest.mark.asyncio
async def test_reply_text_sends_text_with_provider_idempotency(transport_client):
    requests = []

    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        requests.append(request)
        return httpx2.Response(200, json={"code": 0, "data": {"message_id": "reply"}})

    client = transport_client(handler)
    await client.reply_text("om_source", "hello 飞书", uuid="delivery-1")

    assert [request.url.path for request in requests] == [
        "/open-apis/im/v1/messages/om_source/reply"
    ]
    assert requests[0].headers["Authorization"] == "Bearer tenant-token"
    assert json.loads(requests[0].content) == {
        "msg_type": "text",
        "content": '{"text": "hello 飞书"}',
        "uuid": "delivery-1",
    }


@pytest.mark.asyncio
async def test_reply_markdown_uses_interactive_card_and_idempotency(transport_client):
    requests = []

    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        requests.append(request)
        return httpx2.Response(200, json={"code": 0, "data": {"message_id": "reply"}})

    await transport_client(handler).reply_markdown(
        "om_source", "**answer**", uuid="delivery-markdown"
    )

    assert requests[0].url.path == "/open-apis/im/v1/messages/om_source/reply"
    payload = json.loads(requests[0].content)
    assert payload["msg_type"] == "interactive"
    assert payload["uuid"] == "delivery-markdown"
    assert json.loads(payload["content"])["body"]["elements"] == [
        {"tag": "markdown", "content": "**answer**"}
    ]


@pytest.mark.asyncio
async def test_reply_text_rejects_invalid_provider_parameters(transport_client):
    client = transport_client(lambda _request: httpx2.Response(200, json={"code": 0}))

    with pytest.raises(ValueError):
        await client.reply_text("", "reply", uuid="delivery-1")

    with pytest.raises(ValueError):
        await client.reply_text("message", "reply", uuid="x" * 51)

    with pytest.raises(ValueError):
        await client.reply_text("message", "x" * (150 * 1024 + 1), uuid="delivery-1")


@pytest.mark.asyncio
async def test_upload_image_uses_authenticated_multipart_and_returns_key(
    transport_client,
):
    def handler(request):
        if token_response(request):
            return token_response(request)
        assert request.headers["authorization"] == "Bearer tenant-token"
        assert "multipart/form-data; boundary=" in request.headers["content-type"]
        body = request.read()
        assert b'name="image_type"' in body and b"message" in body
        assert b'name="image"; filename="photo.png"' in body
        assert b"Content-Type: image/png" in body
        assert b"png-bytes" in body
        return httpx2.Response(200, json={"code": 0, "data": {"image_key": "img-key"}})

    assert (
        await transport_client(handler).upload_image(
            b"png-bytes", filename="photo.png", content_type="image/png"
        )
        == "img-key"
    )


@pytest.mark.asyncio
async def test_upload_file_uses_authenticated_multipart_and_returns_key(
    transport_client,
):
    def handler(request):
        if token_response(request):
            return token_response(request)
        assert request.headers["authorization"] == "Bearer tenant-token"
        assert "multipart/form-data; boundary=" in request.headers["content-type"]
        body = request.read()
        assert b'name="file_type"' in body and b"mp4" in body
        assert b'name="file_name"' in body and b"video.mp4" in body
        assert b'name="file"; filename="video.mp4"' in body
        assert b"Content-Type: video/mp4" in body
        assert b"mp4-bytes" in body
        return httpx2.Response(200, json={"code": 0, "data": {"file_key": "file-key"}})

    assert (
        await transport_client(handler).upload_file(
            b"mp4-bytes",
            filename="video.mp4",
            content_type="video/mp4",
            file_type="mp4",
        )
        == "file-key"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,kwargs",
    [
        (
            "upload_image",
            {"content": b"", "filename": "a.png", "content_type": "image/png"},
        ),
        (
            "upload_image",
            {
                "content": b"x" * (10 * 1024 * 1024 + 1),
                "filename": "a.png",
                "content_type": "image/png",
            },
        ),
        (
            "upload_file",
            {
                "content": b"",
                "filename": "a",
                "content_type": "application/octet-stream",
            },
        ),
        (
            "upload_file",
            {
                "content": b"x" * (30 * 1024 * 1024 + 1),
                "filename": "a",
                "content_type": "application/octet-stream",
            },
        ),
    ],
)
async def test_upload_rejects_empty_or_oversized_before_network(
    transport_client, method, kwargs
):
    client = transport_client(lambda _request: pytest.fail("network must not be used"))
    with pytest.raises(ValueError):
        await getattr(client, method)(**kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body", [{"code": 0, "data": {}}, {"code": 0, "data": {"image_key": " "}}]
)
async def test_upload_image_rejects_missing_or_invalid_key(transport_client, body):
    def handler(request):
        if token_response(request):
            return token_response(request)
        return httpx2.Response(200, json=body)

    with pytest.raises(feishu.FeishuAPIError, match="image key"):
        await transport_client(handler).upload_image(
            b"x", filename="x.png", content_type="image/png"
        )


@pytest.mark.asyncio
async def test_upload_permission_failure_uses_sanitized_feishu_error(transport_client):
    def handler(request):
        if token_response(request):
            return token_response(request)
        return httpx2.Response(403, json={"code": 99991672, "msg": "permission denied"})

    with pytest.raises(feishu.FeishuAPIError) as raised:
        await transport_client(handler).upload_file(
            b"x", filename="x", content_type="application/octet-stream"
        )
    assert "im:resource:upload" in raised.value.required_scopes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "msg_type,expected",
    [
        ("image", {"image_key": "resource"}),
        ("file", {"file_key": "resource"}),
        ("media", {"file_key": "resource"}),
    ],
)
async def test_reply_media_sends_resource_with_provider_idempotency(
    transport_client, msg_type, expected
):
    def handler(request):
        if token_response(request):
            return token_response(request)
        assert request.url.path.endswith("/messages/om_media/reply")
        payload = json.loads(request.content)
        assert payload == {
            "msg_type": msg_type,
            "content": json.dumps(expected),
            "uuid": "stable-delivery",
        }
        return httpx2.Response(200, json={"code": 0})

    await transport_client(handler).reply_media(
        "om_media", msg_type=msg_type, key="resource", uuid="stable-delivery"
    )


@pytest.mark.asyncio
async def test_reply_media_rejects_invalid_parameters_before_network(transport_client):
    client = transport_client(lambda _request: pytest.fail("network must not be used"))
    for args in [
        ("", "image", "k", "u"),
        ("m", "text", "k", "u"),
        ("m", "image", "", "u"),
        ("m", "file", "k", ""),
        ("m" * 256, "media", "k", "u"),
        ("m", "media", "k", "u" * 51),
    ]:
        with pytest.raises(ValueError):
            await client.reply_media(
                args[0], msg_type=args[1], key=args[2], uuid=args[3]
            )


@pytest.mark.asyncio
async def test_directory_user_pagination_merges_departments_and_normalizes_fields(
    transport_client,
):
    requests = []

    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        requests.append(request)
        if request.url.params.get("department_id") == "dept-a":
            if request.url.params.get("page_token"):
                return httpx2.Response(
                    200,
                    json={"code": 0, "data": {"items": [], "has_more": False}},
                )
            return httpx2.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "items": [
                            {
                                "user_id": "user-1",
                                "open_id": "open-1",
                                "name": "Ada",
                                "email": " ADA@EXAMPLE.COM ",
                                "avatar": {"avatar_240": "https://img.example/a"},
                                "department_ids": ["dept-a", 8, ""],
                            }
                        ],
                        "has_more": True,
                        "page_token": "page-2",
                    },
                },
            )
        return httpx2.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "items": [
                        {
                            "user_id": "user-1",
                            "open_id": "open-1",
                            "name": "Ada Lovelace",
                            "union_id": "union-1",
                            "email": "ada@example.com",
                            "avatar": {
                                "avatar_240": "",
                                "avatar_72": "https://img.example/a-small",
                            },
                            "department_ids": ["dept-b"],
                        }
                    ],
                    "has_more": False,
                },
            },
        )

    users = await transport_client(handler).list_users(["dept-a", "dept-b"])

    assert len(users) == 1
    assert users[0].name == "Ada Lovelace"
    assert users[0].email == "ada@example.com"
    assert users[0].union_id == "union-1"
    assert users[0].avatar_url == "https://img.example/a-small"
    assert users[0].department_ids == frozenset({"dept-a", "dept-b"})
    assert requests[1].url.params["page_token"] == "page-2"
    assert requests[2].url.params["department_id"] == "dept-b"


@pytest.mark.asyncio
async def test_department_tree_handles_missing_parent_and_skips_malformed_rows(
    transport_client,
):
    def handler(request):
        auth = token_response(request)
        if auth:
            return auth
        if request.url.path.endswith("/tenant/query"):
            return httpx2.Response(
                200, json={"code": 0, "data": {"tenant": {"name": "  Acme  "}}}
            )
        if request.url.path.endswith("/0/children"):
            return httpx2.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "items": [
                            None,
                            {"open_department_id": "bad", "name": 3},
                            {
                                "open_department_id": "dept-a",
                                "name": "Engineering",
                                "parent_department_id": "missing-parent",
                            },
                        ],
                        "has_more": False,
                    },
                },
            )
        return httpx2.Response(200, json={"code": 0, "data": {"items": []}})

    root = (await transport_client(handler).list_departments())[0]

    assert root.name == "Acme"
    assert [
        (child.department_id, child.parent_department_id) for child in root.children
    ] == [("dept-a", "missing-parent")]
