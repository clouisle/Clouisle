"""Lifecycle of uploaded personal Bot avatars."""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from tortoise.queryset import QuerySet
from tortoise.transactions import in_transaction

from app.core.config import API_V1_PREFIX
from app.core.timezone import now_utc
from app.models.agent import Agent
from app.models.asset import (
    Asset,
    AssetScopeRef,
    AssetSource,
    AssetStatus,
    MessageAsset,
)
from app.models.colsland import Project, ProjectAsset
from app.models.im import ImMessage
from app.models.site_setting import SiteSetting
from app.models.skill import Skill
from app.models.tool import Tool
from app.models.user import Team, User
from app.models.workflow import Workflow
from app.schemas.response import BusinessError, ResponseCode
from app.services.asset_access import COLSLAND_BOT_AVATAR_CATEGORY

logger = logging.getLogger(__name__)

_UPLOAD_URL_PREFIX = f"{API_V1_PREFIX}/upload/files/"
_STORAGE_PREFIX = f"{COLSLAND_BOT_AVATAR_CATEGORY}/"
_RETIRED = "colsland_bot_avatar_retired"


def _avatar_assets(status: AssetStatus) -> QuerySet[Asset]:
    return Asset.filter(
        team_id__isnull=True,
        status=status,
        source=AssetSource.UPLOAD,
        storage_key__startswith=_STORAGE_PREFIX,
    )


async def get_bot_avatar_url(asset_id: UUID, user_id: UUID) -> str:
    asset = await _avatar_assets(AssetStatus.AVAILABLE).get_or_none(
        id=asset_id, created_by_id=user_id
    )
    if asset is None or asset.provenance.get("colsland_bot_avatar") is not True:
        raise BusinessError(
            code=ResponseCode.NOT_FOUND, msg_key="file_not_found", status_code=404
        )
    return f"{_UPLOAD_URL_PREFIX}{asset.storage_key}"


async def _is_referenced(asset: Asset) -> bool:
    url = f"{_UPLOAD_URL_PREFIX}{asset.storage_key}"
    return (
        await Agent.filter(avatar_url__endswith=url).exists()
        or await Agent.filter(icon__endswith=url).exists()
        or await User.filter(avatar_url__endswith=url).exists()
        or await Team.filter(avatar_url__endswith=url).exists()
        or await Project.filter(icon__endswith=url).exists()
        or await Workflow.filter(icon__endswith=url).exists()
        or await Tool.filter(icon__endswith=url).exists()
        or await Skill.filter(icon__endswith=url).exists()
        or await SiteSetting.filter(key="site_icon", value__endswith=url).exists()
        or await AssetScopeRef.filter(asset_id=asset.id).exists()
        or await MessageAsset.filter(asset_id=asset.id).exists()
        or await ProjectAsset.filter(asset_id=asset.id).exists()
        or await ImMessage.filter(asset_id=asset.id).exists()
        or await Asset.filter(parent_id=asset.id).exists()
    )


async def retire_bot_avatar(url: str | None, user_id: UUID) -> UUID | None:
    """Revoke an unused upload in the transaction that updates the Bot."""
    if not url or not url.startswith(f"{_UPLOAD_URL_PREFIX}{_STORAGE_PREFIX}"):
        return None
    asset = await (
        _avatar_assets(AssetStatus.AVAILABLE)
        .filter(storage_key=url.removeprefix(_UPLOAD_URL_PREFIX), created_by_id=user_id)
        .select_for_update()
        .first()
    )
    if (
        asset is None
        or asset.provenance.get("colsland_bot_avatar") is not True
        or await _is_referenced(asset)
    ):
        return None

    asset.status = AssetStatus.DELETED
    asset.deleted_at = now_utc()
    asset.provenance = {**asset.provenance, _RETIRED: True}
    await asset.save(update_fields=["status", "deleted_at", "provenance"])
    return asset.id


async def purge_retired_bot_avatar(asset_id: UUID) -> bool:
    """Delete stored bytes after commit, retaining the row on storage failure."""
    from app.api.v1.endpoints.upload import _upload_storage

    try:
        async with in_transaction():
            asset = await (
                _avatar_assets(AssetStatus.DELETED)
                .filter(id=asset_id)
                .select_for_update()
                .first()
            )
            if asset is None or asset.provenance.get(_RETIRED) is not True:
                return False
            if await _is_referenced(asset):
                asset.status = AssetStatus.AVAILABLE
                asset.deleted_at = None
                asset.provenance.pop(_RETIRED)
                await asset.save(update_fields=["status", "deleted_at", "provenance"])
                return False
            async with asyncio.timeout(5):
                storage = await _upload_storage()
                await storage.delete(asset.storage_key)
            await asset.delete()
    except Exception:
        logger.exception("Could not purge retired Bot avatar %s", asset_id)
        return False
    return True


async def purge_retired_bot_avatars(*, limit: int = 100) -> int:
    asset_ids = await (
        _avatar_assets(AssetStatus.DELETED)
        .order_by("deleted_at", "id")
        .limit(limit)
        .values_list("id", flat=True)
    )
    purged = 0
    for asset_id in asset_ids:
        purged += int(await purge_retired_bot_avatar(asset_id))
    return purged


async def purge_retired_bot_avatars_loop() -> None:
    """Retry incomplete deletes on the API process that owns upload storage."""
    while True:
        try:
            await purge_retired_bot_avatars()
        except Exception:
            logger.exception("Retired Bot avatar cleanup failed")
        await asyncio.sleep(15 * 60)
