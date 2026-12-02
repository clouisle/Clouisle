from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.api.v1.endpoints import chat, upload
from app.models.asset import AssetScopeType
from app.schemas.response import BusinessError
from app.services import asset_access


@pytest.mark.asyncio
@pytest.mark.parametrize("denied", [None, "key", "owner", "attachments"])
async def test_upload_checks_access_before_storing(monkeypatch, denied):
    user, key, agent_id = object(), object(), uuid4()
    error = BusinessError(status_code=403)
    monkeypatch.setattr(
        chat.deps,
        "check_api_key_agent_access",
        AsyncMock(side_effect=error if denied == "key" else None),
    )
    monkeypatch.setattr(
        chat,
        "check_agent_chat_access",
        AsyncMock(
            side_effect=error if denied == "owner" else None,
            return_value=SimpleNamespace(enable_attachments=denied != "attachments"),
        ),
    )
    store = AsyncMock(return_value={"data": {"asset_id": str(uuid4())}})
    monkeypatch.setattr(upload, "_store_uploaded_file", store)
    request, file = object(), object()
    if denied:
        with pytest.raises(BusinessError) as raised:
            await chat.upload_agent_file(agent_id, request, file, (user, key))
        assert raised.value.status_code == 403
        store.assert_not_awaited()
    else:
        assert await chat.upload_agent_file(agent_id, request, file, (user, key)) == (
            store.return_value
        )
        store.assert_awaited_once_with(
            request, file, "agent-attachments", user, api_key=key, agent_id=agent_id
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("matches", [False, True])
async def test_uploaded_asset_import_requires_original_key_and_agent(
    monkeypatch, matches
):
    scope_id, key_id, agent_id = (uuid4() for _ in range(3))
    asset = SimpleNamespace(
        id=uuid4(),
        provenance={"upload_api_key_id": str(key_id), "upload_agent_id": str(agent_id)},
    )

    def filter_conversation(**filters):
        allowed = matches and filters == {
            "id": scope_id,
            "api_key_id": str(key_id),
            "api_key_origin_unknown": False,
            "agent_id": str(agent_id),
        }
        return SimpleNamespace(exists=AsyncMock(return_value=allowed))

    monkeypatch.setattr(asset_access.Conversation, "filter", filter_conversation)
    monkeypatch.setattr(
        asset_access.AssetScopeRef, "filter", AsyncMock(return_value=[])
    )
    kwargs = dict(scope_type=AssetScopeType.CONVERSATION, scope_id=scope_id, user=None)
    if matches:
        await asset_access.authorize_history_asset_import(asset, **kwargs)
    else:
        with pytest.raises(BusinessError) as raised:
            await asset_access.authorize_history_asset_import(asset, **kwargs)
        assert raised.value.status_code == 403
