from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.api import deps
from app.api.v1.endpoints import api_keys, knowledge_bases
from app.models.api_key import APIKey
from app.schemas.api_key import APIKeyCreate, APIKeyUpdate
from app.schemas.knowledge_base import KnowledgeBaseRetrieveRequest
from app.schemas.response import BusinessError, ResponseCode
from app.services import api_key_rate_limit


class _Query:
    def __init__(self, items=()):
        self.items = list(items)
        self.filters = []

    def prefetch_related(self, *relations):
        return self

    def using_db(self, _connection):
        return self

    def select_for_update(self):
        return self

    def filter(self, **kwargs):
        self.filters.append(kwargs)
        return self

    async def first(self):
        return self.items[0] if self.items else None

    def __await__(self):
        async def resolve():
            return self.items

        return resolve().__await__()


def _user(*, superuser=False, permissions=("kb:test",)):
    return SimpleNamespace(
        id=uuid4(),
        is_superuser=superuser,
        is_active=True,
        locale="en",
        roles=[
            SimpleNamespace(
                permissions=[SimpleNamespace(code=code) for code in permissions]
            )
        ],
    )


def _api_key(*, knowledge_bases=(), rate_limit=1000, restricted=False):
    return SimpleNamespace(
        id=uuid4(),
        name="fake key",
        key_prefix="clou_fakepre",
        user_id=uuid4(),
        scopes=[],
        is_active=True,
        expires_at=None,
        rate_limit=rate_limit,
        knowledge_base_restricted=restricted,
        knowledge_bases=SimpleNamespace(
            all=AsyncMock(return_value=list(knowledge_bases)),
            add=AsyncMock(),
            clear=AsyncMock(),
        ),
        update_from_dict=AsyncMock(),
        save=AsyncMock(),
    )


def _knowledge_base(*, status="active"):
    return SimpleNamespace(
        id=uuid4(),
        name="Docs",
        status=status,
        team_id=uuid4(),
        embedding_model_id=None,
        rerank_model_id=None,
        embedding_dimension=None,
        settings={},
        team=SimpleNamespace(id=uuid4()),
        created_by=None,
    )


def test_retrieve_request_trims_before_length_validation():
    trimmed = KnowledgeBaseRetrieveRequest(query="  hello  ")
    assert trimmed.query == "hello"

    padded = " " + ("x" * 1000) + " "
    assert KnowledgeBaseRetrieveRequest(query=padded).query == "x" * 1000

    with pytest.raises(ValueError):
        KnowledgeBaseRetrieveRequest(query="   ")


@pytest.mark.asyncio
async def test_update_audits_knowledge_base_binding_changes(
    monkeypatch, api_key_transaction
):
    user = _user()
    before = _knowledge_base()
    after = _knowledge_base()
    api_key = _api_key(knowledge_bases=[before])
    api_key.user = user
    api_key.user_id = user.id
    locked_before = _api_key(knowledge_bases=[before])
    locked_after = _api_key(knowledge_bases=[after])
    reloaded = _api_key(knowledge_bases=[after])
    reloaded.id = api_key.id
    audit = AsyncMock()

    monkeypatch.setattr(api_keys, "get_api_key_or_404", AsyncMock(return_value=api_key))
    monkeypatch.setattr(
        api_keys, "collect_allowed_knowledge_bases", AsyncMock(return_value=[after])
    )
    monkeypatch.setattr(
        api_keys.APIKey,
        "filter",
        MagicMock(
            side_effect=[
                _Query([locked_before]),
                _Query([locked_after]),
                _Query([reloaded]),
            ]
        ),
    )
    monkeypatch.setattr(
        api_keys, "build_api_key_response", AsyncMock(return_value={"id": reloaded.id})
    )
    monkeypatch.setattr(api_keys.AuditLogService, "log", audit)

    await api_keys.update_api_key(
        request=SimpleNamespace(),
        api_key_id=api_key.id,
        data=APIKeyUpdate(knowledge_base_ids=[after.id]),
        current_user=user,
    )

    changes = audit.await_args.kwargs["changes"]
    assert changes["before"]["knowledge_base_ids"] == [str(before.id)]
    assert changes["after"]["knowledge_base_ids"] == [str(after.id)]
    assert (
        locked_before.update_from_dict.await_args.args[0]["knowledge_base_restricted"]
        is True
    )


@pytest.mark.asyncio
async def test_private_owner_must_still_belong_to_the_team(monkeypatch):
    user = _user()
    api_key = _api_key()
    kb = _knowledge_base()
    kb.visibility = "private"
    kb.created_by_id = user.id
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    deny = AsyncMock(
        side_effect=BusinessError(
            code=ResponseCode.NOT_TEAM_MEMBER,
            msg_key="not_team_member",
            status_code=403,
        )
    )
    monkeypatch.setattr(knowledge_bases, "check_team_access", deny)

    with pytest.raises(BusinessError) as caught:
        await knowledge_bases.authorize_knowledge_base_retrieval(
            kb.id, user, api_key=api_key
        )

    assert caught.value.code == ResponseCode.NOT_TEAM_MEMBER
    deny.assert_awaited_once_with(kb.team_id, user)


@pytest.mark.asyncio
async def test_retrieve_rejects_inactive_jwt_users(monkeypatch):
    user = _user()
    user.is_active = False
    authorize = AsyncMock()
    monkeypatch.setattr(
        knowledge_bases, "authorize_knowledge_base_retrieval", authorize
    )

    with pytest.raises(BusinessError) as caught:
        await knowledge_bases.retrieve_knowledge_base_api(
            uuid4(),
            KnowledgeBaseRetrieveRequest(query="q"),
            auth=(user, None),
        )

    assert caught.value.code == ResponseCode.INACTIVE_USER
    assert caught.value.status_code == 401
    authorize.assert_not_awaited()


def test_key_generation_keeps_generic_prefix():
    full_key, key_prefix, _ = APIKey.generate_key()

    assert full_key.startswith("clou_")
    assert key_prefix == full_key[:12]


@pytest.mark.asyncio
async def test_create_api_key_binds_knowledge_bases(monkeypatch, api_key_transaction):
    user = _user()
    kb = _knowledge_base()
    created = _api_key()
    reloaded = _api_key()
    reloaded.id = created.id

    monkeypatch.setattr(
        api_keys.APIKey,
        "generate_key",
        MagicMock(return_value=("clou_secret", "clou_secret", "hash")),
    )
    monkeypatch.setattr(api_keys.APIKey, "create", AsyncMock(return_value=created))
    monkeypatch.setattr(
        api_keys.APIKey,
        "filter",
        MagicMock(return_value=_Query([reloaded])),
    )
    monkeypatch.setattr(
        api_keys, "collect_allowed_knowledge_bases", AsyncMock(return_value=[kb])
    )
    monkeypatch.setattr(
        api_keys,
        "build_api_key_response",
        AsyncMock(return_value={"id": reloaded.id}),
    )
    monkeypatch.setattr(api_keys.AuditLogService, "log", AsyncMock())

    result = await api_keys.create_api_key(
        request=SimpleNamespace(),
        data=APIKeyCreate(name="kb access", knowledge_base_ids=[kb.id]),
        current_user=user,
    )

    created.knowledge_bases.add.assert_awaited_once_with(kb, using_db=None)
    assert api_keys.APIKey.create.await_args.kwargs["knowledge_base_restricted"] is True
    assert result["data"]["key"] == "clou_secret"


@pytest.mark.asyncio
async def test_key_without_bindings_may_retrieve_any_accessible_base():
    api_key = _api_key(knowledge_bases=())

    await deps.check_api_key_knowledge_base_access(api_key, uuid4())


@pytest.mark.asyncio
async def test_restricted_key_without_bindings_is_denied():
    api_key = _api_key(knowledge_bases=(), restricted=True)

    with pytest.raises(BusinessError) as caught:
        await deps.check_api_key_knowledge_base_access(api_key, uuid4())

    assert caught.value.code == ResponseCode.PERMISSION_DENIED
    assert caught.value.msg_key == "api_key_knowledge_base_restriction_empty"


@pytest.mark.asyncio
async def test_key_binding_restricts_retrieval_to_selected_bases():
    allowed = _knowledge_base()
    api_key = _api_key(knowledge_bases=[allowed])

    await deps.check_api_key_knowledge_base_access(api_key, allowed.id)

    with pytest.raises(BusinessError) as caught:
        await deps.check_api_key_knowledge_base_access(api_key, uuid4())

    assert caught.value.code == ResponseCode.PERMISSION_DENIED
    assert caught.value.status_code == 403
    assert caught.value.msg_key == "api_key_no_knowledge_base_access"


@pytest.mark.asyncio
async def test_jwt_requests_skip_key_binding_checks():
    await deps.check_api_key_knowledge_base_access(None, uuid4())


@pytest.mark.asyncio
async def test_create_api_key_accepts_regression_without_knowledge_bases(
    monkeypatch, api_key_transaction
):
    user = _user()
    created = _api_key()
    reloaded = _api_key()
    reloaded.id = created.id

    monkeypatch.setattr(
        api_keys.APIKey,
        "generate_key",
        MagicMock(return_value=("clou_secret", "clou_secret", "hash")),
    )
    monkeypatch.setattr(api_keys.APIKey, "create", AsyncMock(return_value=created))
    monkeypatch.setattr(
        api_keys.APIKey,
        "filter",
        MagicMock(return_value=_Query([reloaded])),
    )
    monkeypatch.setattr(
        api_keys,
        "collect_allowed_knowledge_bases",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        api_keys,
        "build_api_key_response",
        AsyncMock(return_value={"id": reloaded.id}),
    )
    monkeypatch.setattr(api_keys.AuditLogService, "log", AsyncMock())

    await api_keys.create_api_key(
        request=SimpleNamespace(),
        data=APIKeyCreate(name="agent key", agent_ids=[]),
        current_user=user,
    )

    created.knowledge_bases.add.assert_not_awaited()


@pytest.mark.asyncio
async def test_retrieval_hides_inaccessible_knowledge_base(monkeypatch):
    user = _user()
    api_key = _api_key()

    async def deny(*_args, **_kwargs):
        raise BusinessError(
            code=ResponseCode.KB_ACCESS_DENIED,
            msg_key="kb_access_denied",
            status_code=403,
        )

    monkeypatch.setattr(knowledge_bases, "check_kb_access", deny)

    with pytest.raises(BusinessError) as caught:
        await knowledge_bases.authorize_knowledge_base_retrieval(
            uuid4(), user, api_key=api_key
        )

    assert caught.value.code == ResponseCode.KB_NOT_FOUND
    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_retrieval_requires_test_permission(monkeypatch):
    user = _user(permissions=())
    api_key = _api_key()
    monkeypatch.setattr(
        knowledge_bases, "check_kb_access", AsyncMock(return_value=_knowledge_base())
    )

    with pytest.raises(BusinessError) as caught:
        await knowledge_bases.authorize_knowledge_base_retrieval(
            uuid4(), user, api_key=api_key
        )

    assert caught.value.code == ResponseCode.PERMISSION_DENIED
    assert caught.value.status_code == 403


@pytest.mark.asyncio
async def test_retrieval_rejects_inactive_knowledge_base(monkeypatch):
    user = _user()
    api_key = _api_key()
    monkeypatch.setattr(
        knowledge_bases,
        "check_kb_access",
        AsyncMock(return_value=_knowledge_base(status="archived")),
    )

    with pytest.raises(BusinessError) as caught:
        await knowledge_bases.authorize_knowledge_base_retrieval(
            uuid4(), user, api_key=api_key, require_active=True
        )

    assert caught.value.code == ResponseCode.KB_NOT_ACTIVE
    assert caught.value.status_code == 409


@pytest.mark.asyncio
async def test_retrieve_endpoint_returns_only_public_fields(monkeypatch):
    user = _user()
    api_key = _api_key()
    kb = _knowledge_base()
    kb.settings = {"top_k": 50}

    monkeypatch.setattr(
        knowledge_bases,
        "authorize_knowledge_base_retrieval",
        AsyncMock(return_value=kb),
    )
    monkeypatch.setattr(
        api_key_rate_limit, "enforce_knowledge_base_rate_limit", AsyncMock()
    )
    captured = {}

    async def fake_retrieve(request):
        captured["request"] = request
        return SimpleNamespace(
            results=(
                {
                    "chunk_id": str(uuid4()),
                    "document_id": str(uuid4()),
                    "document_name": "Handbook",
                    "content": "Reset your password from settings.",
                    "score": 0.87,
                    "metadata": {"secret": "internal"},
                    "rerank_reason": "internal",
                },
            )
        )

    import app.services.retrieval as retrieval

    monkeypatch.setattr(retrieval, "retrieve", fake_retrieve)

    result = await knowledge_bases.retrieve_knowledge_base_api(
        kb.id,
        KnowledgeBaseRetrieveRequest(query="reset password"),
        auth=(user, api_key),
    )

    assert captured["request"].top_k == 20
    assert captured["request"].targets[0].top_k == 20
    assert result["data"]["total"] == 1
    assert result["data"]["results"][0] == {
        "chunk_id": result["data"]["results"][0]["chunk_id"],
        "document_id": result["data"]["results"][0]["document_id"],
        "document_name": "Handbook",
        "content": "Reset your password from settings.",
        "score": 0.87,
    }


@pytest.mark.asyncio
async def test_retrieve_endpoint_sanitizes_retrieval_failures(monkeypatch):
    user = _user()
    api_key = _api_key()
    monkeypatch.setattr(
        knowledge_bases,
        "authorize_knowledge_base_retrieval",
        AsyncMock(return_value=_knowledge_base()),
    )
    monkeypatch.setattr(
        api_key_rate_limit, "enforce_knowledge_base_rate_limit", AsyncMock()
    )

    import app.services.retrieval as retrieval

    async def fail(_request):
        raise retrieval.RetrievalError(
            "boom", (retrieval.RetrievalDiagnostic(uuid4(), "failed"),)
        )

    monkeypatch.setattr(retrieval, "retrieve", fail)

    with pytest.raises(BusinessError) as caught:
        await knowledge_bases.retrieve_knowledge_base_api(
            uuid4(),
            KnowledgeBaseRetrieveRequest(query="q"),
            auth=(user, api_key),
        )

    assert caught.value.code == ResponseCode.SERVICE_UNAVAILABLE
    assert caught.value.status_code == 503
    assert caught.value.data is None


@pytest.mark.asyncio
async def test_jwt_retrieval_does_not_enforce_key_rate_limit(monkeypatch):
    user = _user()
    kb = _knowledge_base()
    monkeypatch.setattr(
        knowledge_bases,
        "authorize_knowledge_base_retrieval",
        AsyncMock(return_value=kb),
    )
    rate_limit = AsyncMock()
    monkeypatch.setattr(
        api_key_rate_limit, "enforce_knowledge_base_rate_limit", rate_limit
    )

    import app.services.retrieval as retrieval

    monkeypatch.setattr(
        retrieval,
        "retrieve",
        AsyncMock(
            return_value=SimpleNamespace(
                results=(
                    {
                        "chunk_id": str(uuid4()),
                        "document_id": str(uuid4()),
                        "document_name": "Docs",
                        "content": "text",
                        "score": 0.5,
                    },
                )
            )
        ),
    )

    await knowledge_bases.retrieve_knowledge_base_api(
        kb.id,
        KnowledgeBaseRetrieveRequest(query="q"),
        auth=(user, None),
    )

    rate_limit.assert_not_awaited()


@pytest.mark.asyncio
async def test_rate_limit_rejects_after_limit(monkeypatch):
    api_key = _api_key(rate_limit=2)
    redis_client = SimpleNamespace(eval=AsyncMock(side_effect=[1, 3]))
    monkeypatch.setattr(
        api_key_rate_limit, "get_redis", AsyncMock(return_value=redis_client)
    )

    await api_key_rate_limit.enforce_knowledge_base_rate_limit(api_key)

    with pytest.raises(BusinessError) as caught:
        await api_key_rate_limit.enforce_knowledge_base_rate_limit(api_key)

    assert caught.value.code == ResponseCode.RATE_LIMITED
    assert caught.value.status_code == 429


@pytest.mark.asyncio
async def test_rate_limit_bypasses_when_unlimited(monkeypatch):
    api_key = _api_key(rate_limit=0)
    get_redis = AsyncMock()
    monkeypatch.setattr(api_key_rate_limit, "get_redis", get_redis)

    await api_key_rate_limit.enforce_knowledge_base_rate_limit(api_key)

    get_redis.assert_not_awaited()


@pytest.mark.asyncio
async def test_rate_limit_fails_closed_without_redis(monkeypatch):
    api_key = _api_key(rate_limit=10)
    monkeypatch.setattr(
        api_key_rate_limit,
        "get_redis",
        AsyncMock(side_effect=ConnectionError("redis down")),
    )

    with pytest.raises(BusinessError) as caught:
        await api_key_rate_limit.enforce_knowledge_base_rate_limit(api_key)

    assert caught.value.code == ResponseCode.SERVICE_UNAVAILABLE
    assert caught.value.status_code == 503
