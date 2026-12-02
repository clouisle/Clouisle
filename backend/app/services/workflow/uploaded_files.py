"""Resolve workflow uploads without accepting files owned by another caller."""

from collections.abc import Iterable
from uuid import UUID

from app.models.asset import Asset, AssetStatus
from app.schemas.response import BusinessError
from app.services.asset_url_import import internal_storage_key


async def resolve_workflow_uploads(
    workflow_id: UUID, api_key_id: UUID | None, urls: Iterable[str]
) -> list[Asset]:
    assets = []
    seen = set()
    for url in urls:
        if not url.startswith(("/", "http://", "https://")):
            continue
        try:
            key = await internal_storage_key(url)
        except ValueError:
            continue
        if not key or not key.startswith("workflow-attachments/") or key in seen:
            continue
        seen.add(key)
        asset = await Asset.filter(
            storage_key=key, status=AssetStatus.AVAILABLE
        ).first()
        if (
            api_key_id is None
            or asset is None
            or asset.provenance.get("upload_api_key_id") != str(api_key_id)
            or asset.provenance.get("upload_workflow_id") != str(workflow_id)
        ):
            raise BusinessError(msg_key="access_denied", status_code=403)
        assets.append(asset)
    return assets
