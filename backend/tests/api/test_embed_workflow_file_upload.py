from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.api.v1.endpoints import embed, upload
from app.models.asset import Asset
from app.schemas.response import BusinessError


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["same", "other_key", "other_workflow"])
async def test_uploaded_workflow_file_must_match_run_origin(monkeypatch, owner):
    key = SimpleNamespace(id=uuid4())
    workflow = SimpleNamespace(id=uuid4())
    asset = SimpleNamespace(
        provenance={
            "upload_api_key_id": str(uuid4() if owner == "other_key" else key.id),
            "upload_workflow_id": str(
                uuid4() if owner == "other_workflow" else workflow.id
            ),
        }
    )
    monkeypatch.setattr(
        embed,
        "_embedded_workflow_input_parameters",
        lambda _: [{"name": "report", "type": "files"}],
    )
    monkeypatch.setattr(
        Asset,
        "filter",
        lambda **_: SimpleNamespace(first=AsyncMock(return_value=asset)),
    )
    inputs = {
        "report": ["/api/v1/upload/files/workflow-attachments/2026/12/report.pdf"]
    }
    if owner == "same":
        assert await embed._resolve_embed_workflow_files(workflow, key, inputs) == [
            asset
        ]
    else:
        with pytest.raises(BusinessError) as raised:
            await embed._resolve_embed_workflow_files(workflow, key, inputs)
        assert raised.value.status_code == 403


@pytest.mark.asyncio
async def test_workflow_upload_denies_before_saving(monkeypatch):
    monkeypatch.setattr(
        embed,
        "_get_embed_workflow",
        AsyncMock(side_effect=BusinessError(status_code=403)),
    )
    store = AsyncMock()
    monkeypatch.setattr(upload, "_store_uploaded_file", store)
    with pytest.raises(BusinessError) as raised:
        await embed.embed_upload_workflow_file(
            uuid4(), object(), object(), (object(), object())
        )
    assert raised.value.status_code == 403
    store.assert_not_awaited()
