"""On-demand document snapshot resources bound to one agent run.

A document task freezes its block tree, including the media identity of image
and file blocks. The model may then ask for one block's resources by id; this
module resolves the frozen identity, creates a conversation-scoped
``AssetScopeRef`` and records a durable binding between that ref and the exact
task/run/snapshot/block.

The binding is the authorization provenance, not a one-off check. Resolving a
document-bound ref outside its own run (another conversation, a later run, a
download endpoint, a continuation) is refused, and inside the run every use
re-checks the current document, project, initiator, agent link, resource
membership, asset status and frozen checksum. The same resource attached to an
active conversation message keeps its independent pre-existing authorization.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, Mapping, Sequence
from uuid import UUID

from tortoise.expressions import Q
from tortoise.exceptions import ConfigurationError, IntegrityError

from app.models.agent import Agent, AgentStatus, AgentVisibility, Conversation
from app.models.asset import (
    Asset,
    AssetScopeRef,
    AssetScopeType,
    AssetSource,
    AssetStatus,
    MessageAsset,
)
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectAsset,
    ProjectDocument,
    ProjectDocumentAgentAsset,
    ProjectDocumentAgentTask,
)
from app.models.user import User
from app.services.tool_context import current_run_id

logger = logging.getLogger(__name__)

MAX_MEDIA_PER_BLOCK = 32


def _error(code: str, **extra: Any) -> dict[str, Any]:
    return {"error": code, **extra}


def _as_uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _expired(asset: Asset) -> bool:
    expires_at = getattr(asset, "expires_at", None)
    if expires_at is None:
        return False
    now = datetime.now(UTC)
    if expires_at.tzinfo is None:
        now = now.replace(tzinfo=None)
    return expires_at <= now


def _block_by_id(
    blocks: Sequence[Mapping[str, Any]] | None, block_id: str
) -> Mapping[str, Any] | None:
    for block in blocks or []:
        if isinstance(block, Mapping) and str(block.get("id")) == block_id:
            return block
    return None


def _block_media(block: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(block, Mapping):
        return []
    media = block.get("media")
    if not isinstance(media, list):
        return []
    return [entry for entry in media if isinstance(entry, dict)]


def _media_index(entry: Mapping[str, Any]) -> int | None:
    value = entry.get("index")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


async def _resolve_project_asset(
    project: Project, entry: Mapping[str, Any]
) -> Asset | None:
    """Resolve one frozen media entry to a visible project Asset.

    ``asset_id`` may be the canonical Asset id or a historical
    ``ProjectAsset`` link id. ``storage_key`` is accepted only when it names an
    existing asset that is still linked into this project. External or data
    URLs are never fetched; an entry with no usable identity is rejected.
    """
    raw_id = entry.get("asset_id")
    asset_uuid = _as_uuid(raw_id)
    storage_key = entry.get("storage_key")
    storage_key = storage_key.strip() if isinstance(storage_key, str) else ""

    asset: Asset | None = None
    if asset_uuid is not None:
        link = (
            await ProjectAsset.filter(project_id=project.id, deleted_at__isnull=True)
            .filter(Q(id=asset_uuid) | Q(asset_id=asset_uuid))
            .prefetch_related("asset")
            .first()
        )
        if link is not None:
            asset = link.asset
    if asset is None and storage_key:
        candidate = await Asset.filter(storage_key=storage_key).first()
        if (
            candidate is not None
            and await ProjectAsset.filter(
                project_id=project.id,
                asset_id=candidate.id,
                deleted_at__isnull=True,
            ).exists()
        ):
            asset = candidate
    if asset is None:
        return None
    if (
        asset.status != AssetStatus.AVAILABLE
        or asset.source == AssetSource.DERIVED_TEXT
    ):
        return None
    if asset.team_id != project.team_id or _expired(asset):
        return None
    return asset


def _freeze_entry(entry: Mapping[str, Any], asset: Asset) -> dict[str, Any]:
    frozen = dict(entry)
    frozen["asset_id"] = str(asset.id)
    frozen["checksum"] = asset.checksum
    frozen["size"] = asset.size
    frozen["name"] = asset.display_filename
    frozen["mime"] = asset.content_type
    # Only a storage-key-derived protected URL is meaningful; never retain an
    # external or data URL as if the snapshot could fetch it later.
    if not isinstance(frozen.get("storage_key"), str) or not frozen["storage_key"]:
        frozen.pop("url", None)
    return frozen


async def freeze_snapshot_media_blocks(
    blocks: list[dict[str, Any]], *, project_id: UUID
) -> list[dict[str, Any]]:
    """Freeze canonical asset identity and checksums into a task snapshot.

    Task creation must call this before hashing/creating the task. Unresolvable
    entries are dropped instead of retained as an access path: only assets
    currently linked into this project survive, and no URL is ever fetched.
    """
    project = await Project.get_or_none(id=project_id, deleted_at__isnull=True)
    if project is None:
        return [
            {key: value for key, value in block.items() if key != "media"}
            if isinstance(block, dict)
            else block
            for block in blocks
        ]

    cache: dict[tuple[str, str], Asset | None] = {}
    frozen_blocks: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            frozen_blocks.append(block)
            continue
        media = _block_media(block)
        if not media:
            frozen_blocks.append({k: v for k, v in block.items() if k != "media"})
            continue
        truncated = len(media) > MAX_MEDIA_PER_BLOCK
        frozen_media: list[dict[str, Any]] = []
        seen: set[tuple[int | None, str]] = set()
        for entry in media[:MAX_MEDIA_PER_BLOCK]:
            cache_key = (
                str(entry.get("asset_id") or ""),
                str(entry.get("storage_key") or ""),
            )
            if cache_key not in cache:
                cache[cache_key] = await _resolve_project_asset(project, entry)
            asset = cache[cache_key]
            if asset is None:
                continue
            identity = (_media_index(entry), str(asset.id))
            if identity in seen:
                continue
            seen.add(identity)
            frozen_media.append(_freeze_entry(entry, asset))
        next_block = dict(block)
        if frozen_media:
            next_block["media"] = frozen_media
        else:
            next_block.pop("media", None)
        if truncated:
            next_block["media_truncated"] = True
        else:
            next_block.pop("media_truncated", None)
        frozen_blocks.append(next_block)
    return frozen_blocks


async def _authorize_task(
    task: ProjectDocumentAgentTask,
    *,
    run_id: UUID,
    user_id: UUID | None,
) -> tuple[Project, User] | None:
    """Re-check everything the run was created with; fail closed."""
    if task.run_id is None or str(task.run_id) != str(run_id):
        return None
    if task.state == "cancelled":
        return None
    if task.initiator_id is None or task.conversation_id is None:
        return None
    if user_id is not None and str(user_id) != str(task.initiator_id):
        return None

    project = await Project.get_or_none(id=task.project_id, deleted_at__isnull=True)
    if project is None or str(project.team_id) != str(task.team_id):
        return None
    document = await ProjectDocument.filter(
        id=task.document_id,
        project_id=task.project_id,
        deleted_at__isnull=True,
        folder__deleted_at__isnull=True,
    ).exists()
    if not document:
        return None

    conversation = await Conversation.get_or_none(id=task.conversation_id)
    if (
        conversation is None
        or str(conversation.user_id) != str(task.initiator_id)
        or str(conversation.agent_id) != str(task.agent_id)
    ):
        return None

    user = await User.get_or_none(id=task.initiator_id)
    if user is None or not user.is_active:
        return None
    from app.api.v1.colsland.access import check_project_access

    try:
        await check_project_access(project.id, user)
    except Exception:
        return None

    linked = await ProjectAgent.filter(
        project_id=project.id, agent_id=task.agent_id
    ).exists()
    if not linked:
        return None
    callable_agent = await Agent.filter(
        id=task.agent_id,
        status=AgentStatus.PUBLISHED,
        visibility__in=(AgentVisibility.TEAM, AgentVisibility.PUBLIC),
    ).exists()
    if not callable_agent:
        return None
    return project, user


async def _snapshot_media_has_asset(
    block: Mapping[str, Any], *, project: Project, asset: Asset
) -> bool:
    for entry in _block_media(block):
        checksum = entry.get("checksum")
        if isinstance(checksum, str) and checksum and checksum != asset.checksum:
            continue
        raw_id = str(entry.get("asset_id") or "")
        if raw_id and raw_id == str(asset.id):
            return True
        storage_key = entry.get("storage_key")
        if (
            isinstance(storage_key, str)
            and storage_key
            and storage_key == asset.storage_key
        ):
            return True
        # Unfrozen/legacy snapshots may still carry a ProjectAsset link id;
        # resolve it against this project before declaring the block unrelated.
        resolved = await _resolve_project_asset(project, entry)
        if resolved is not None and resolved.id == asset.id:
            return True
    return False


async def _binding_is_valid(
    binding: ProjectDocumentAgentAsset,
    *,
    run_id: UUID,
    user_id: UUID | None,
    task: ProjectDocumentAgentTask | None = None,
) -> bool:
    """Validate one binding against the current run, document and resource."""
    if str(binding.run_id) != str(run_id):
        return False
    if binding.scope_type != AssetScopeType.CONVERSATION:
        return False
    if task is None:
        task = await ProjectDocumentAgentTask.get_or_none(id=binding.task_id)
    if task is None:
        return False
    if (
        str(task.document_id) != str(binding.document_id)
        or str(task.project_id) != str(binding.project_id)
        or str(task.conversation_id) != str(binding.scope_id)
        or task.snapshot_hash != binding.snapshot_hash
    ):
        return False
    authorized = await _authorize_task(task, run_id=run_id, user_id=user_id)
    if authorized is None:
        return False
    project, _user = authorized

    block = _block_by_id(task.snapshot_blocks, binding.block_id)
    if block is None:
        return False

    asset = await Asset.get_or_none(id=binding.asset_id)
    if (
        asset is None
        or asset.status != AssetStatus.AVAILABLE
        or asset.source == AssetSource.DERIVED_TEXT
        or asset.team_id != project.team_id
        or _expired(asset)
        or asset.checksum != binding.asset_checksum
    ):
        return False

    scope_ref = await AssetScopeRef.get_or_none(id=binding.scope_ref_id)
    if (
        scope_ref is None
        or scope_ref.asset_id != binding.asset_id
        or scope_ref.ref != binding.ref
        or scope_ref.scope_type != binding.scope_type
        or str(scope_ref.scope_id) != str(binding.scope_id)
    ):
        return False

    if not await ProjectAsset.filter(
        project_id=project.id,
        asset_id=asset.id,
        deleted_at__isnull=True,
    ).exists():
        return False
    # The frozen block media is the snapshot's resource identity. Current
    # document edits deliberately do not change the run input; permission,
    # asset status, checksum and project membership are what must stay current.
    return await _snapshot_media_has_asset(block, project=project, asset=asset)


async def _independently_attached(asset_ids: set[UUID], *, scope_id: UUID) -> bool:
    if not asset_ids:
        return False
    return await MessageAsset.filter(
        message__conversation_id=scope_id,
        message__is_active=True,
        asset_id__in=asset_ids,
    ).exists()


async def _bindings_for_ref(
    *, scope_type: AssetScopeType, scope_id: UUID, ref: str
) -> list[ProjectDocumentAgentAsset]:
    return await ProjectDocumentAgentAsset.filter(
        scope_type=scope_type, scope_id=scope_id, ref=ref
    )


async def is_document_bound_ref(
    *, scope_type: AssetScopeType, scope_id: UUID, ref: str
) -> bool:
    """Whether this scope ref was created by a document snapshot binding."""
    if scope_type != AssetScopeType.CONVERSATION:
        return False
    from tortoise import Tortoise

    if not Tortoise.is_inited():
        return False
    try:
        return await ProjectDocumentAgentAsset.filter(
            scope_type=scope_type, scope_id=scope_id, ref=ref
        ).exists()
    except (ConfigurationError, RuntimeError):
        # Callers that build authorization decisions without an ORM session
        # (isolated unit tests, model construction during startup) have no
        # document bindings to consult. Production query failures still raise.
        return False


async def document_bound_asset_denied(
    *,
    asset_id: UUID,
    scope_type: AssetScopeType,
    scope_id: UUID,
    user_id: UUID | None,
) -> bool:
    """Whether an asset may only be used through a document run binding."""
    if scope_type != AssetScopeType.CONVERSATION:
        # Project/workflow/IM scopes carry their own independent authorization.
        return False
    from tortoise import Tortoise

    if not Tortoise.is_inited():
        return False
    # Query across conversations: a document resource must not become
    # attachable by asset id in another conversation just because that
    # conversation has no binding row of its own.
    bindings = await ProjectDocumentAgentAsset.filter(asset_id=asset_id)
    if not bindings:
        return False
    if await _independently_attached({asset_id}, scope_id=scope_id):
        return False
    run_id = current_run_id()
    if run_id is None or user_id is None:
        return True
    for binding in bindings:
        if binding.scope_id != scope_id:
            continue
        if await _binding_is_valid(binding, run_id=run_id, user_id=user_id):
            return False
    return True


async def document_bound_ref_denied(
    *,
    scope_type: AssetScopeType,
    scope_id: UUID,
    ref: str,
    user_id: UUID | None,
) -> bool:
    """Whether a document-bound ref must be refused in the current context.

    Returns ``False`` for ordinary refs. A document-bound ref is allowed inside
    its own run after full revalidation, or when the same asset is separately
    attached to an active message in the conversation. Everything else (another
    run, a plain HTTP download, a later continuation, a revoked document) is
    denied without revealing whether the ref exists.
    """
    if scope_type != AssetScopeType.CONVERSATION:
        return False
    from tortoise import Tortoise

    if not Tortoise.is_inited():
        return False
    bindings = await _bindings_for_ref(
        scope_type=scope_type, scope_id=scope_id, ref=ref
    )
    if not bindings:
        return False
    if await _independently_attached(
        {binding.asset_id for binding in bindings}, scope_id=scope_id
    ):
        return False

    run_id = current_run_id()
    if run_id is None or user_id is None:
        return True
    for binding in bindings:
        if await _binding_is_valid(binding, run_id=run_id, user_id=user_id):
            return False
    return True


async def hidden_document_scope_refs(
    *,
    scope_type: AssetScopeType,
    scope_id: UUID,
    user_id: UUID | None,
) -> set[str]:
    """Refs discoverable in this scope that the current context must not see."""
    if scope_type != AssetScopeType.CONVERSATION:
        return set()
    from tortoise import Tortoise

    if not Tortoise.is_inited():
        return set()
    bindings = await ProjectDocumentAgentAsset.filter(
        scope_type=scope_type, scope_id=scope_id
    )
    if not bindings:
        return set()
    attached = set(
        await MessageAsset.filter(
            message__conversation_id=scope_id,
            message__is_active=True,
            asset_id__in={binding.asset_id for binding in bindings},
        ).values_list("asset_id", flat=True)
    )
    run_id = current_run_id()
    tasks: dict[UUID, ProjectDocumentAgentTask | None] = {}
    hidden: set[str] = set()
    for binding in bindings:
        if binding.asset_id in attached:
            continue
        if run_id is not None and user_id is not None:
            if binding.task_id not in tasks:
                tasks[binding.task_id] = await ProjectDocumentAgentTask.get_or_none(
                    id=binding.task_id
                )
            task = tasks[binding.task_id]
            if task is not None and await _binding_is_valid(
                binding, run_id=run_id, user_id=user_id, task=task
            ):
                continue
        hidden.add(binding.ref)
    return hidden


async def _get_or_create_binding(
    *,
    task: ProjectDocumentAgentTask,
    block_id: str,
    asset: Asset,
    scope_ref: AssetScopeRef,
) -> tuple[ProjectDocumentAgentAsset, bool]:
    defaults = {
        "run_id": task.run_id,
        "document_id": task.document_id,
        "project_id": task.project_id,
        "scope_ref_id": scope_ref.id,
        "scope_type": scope_ref.scope_type,
        "scope_id": scope_ref.scope_id,
        "ref": scope_ref.ref,
        "asset_checksum": asset.checksum,
        "snapshot_hash": task.snapshot_hash,
    }
    try:
        return await ProjectDocumentAgentAsset.get_or_create(
            task_id=task.id,
            block_id=block_id,
            asset_id=asset.id,
            defaults=defaults,
        )
    except IntegrityError:
        existing = await ProjectDocumentAgentAsset.get_or_none(
            task_id=task.id, block_id=block_id, asset_id=asset.id
        )
        if existing is None:
            raise
        return existing, False


def _media_summary(
    *,
    entry: Mapping[str, Any],
    asset: Asset,
    ref: str,
    capabilities: list[str],
    already_attached: bool,
) -> dict[str, Any]:
    kind = entry.get("kind")
    if kind not in {"image", "file", "audio", "video"}:
        kind = "image" if asset.content_type.startswith("image/") else "file"
    return {
        "index": _media_index(entry),
        "kind": kind,
        "name": asset.display_filename,
        "mime": asset.content_type,
        "size": asset.size,
        "ref": ref,
        "capabilities": capabilities,
        "already_attached": already_attached,
    }


async def attach_snapshot_block_assets(
    *, task_id: UUID, block_id: str, index: int | None = None
) -> dict[str, Any]:
    """Bind a snapshot block's media into this run's conversation scope.

    The caller supplies only the model-facing ``block_id`` (and an optional
    media index for a media row). The run identity comes from the trusted tool
    context, and all media identity is re-read from the persisted task
    snapshot. Repeated calls are idempotent per (task, block, asset).
    """
    task = await ProjectDocumentAgentTask.get_or_none(id=task_id)
    if task is None:
        return _error("document_task_not_found")
    run_id = current_run_id()
    if run_id is None:
        return _error("run_scope_unavailable")
    if task.run_id is None or str(task.run_id) != str(run_id):
        return _error("run_scope_mismatch")
    authorized = await _authorize_task(task, run_id=run_id, user_id=None)
    if authorized is None:
        return _error("document_access_revoked")
    project, _user = authorized
    if task.conversation_id is None:
        return _error("conversation_unavailable")

    block = _block_by_id(task.snapshot_blocks, str(block_id))
    if block is None:
        return _error("block_not_found", block_id=str(block_id))
    all_entries = _block_media(block)
    if index is not None:
        all_entries = [entry for entry in all_entries if _media_index(entry) == index]
        if not all_entries:
            return _error("media_index_not_found", block_id=str(block_id), index=index)
    if not all_entries:
        return _error("no_media", block_id=str(block_id))
    truncated = len(all_entries) > MAX_MEDIA_PER_BLOCK
    entries = all_entries[:MAX_MEDIA_PER_BLOCK]

    from app.services.asset import asset_service

    summary: list[dict[str, Any]] = []
    attached = 0
    for entry in entries:
        asset = await _resolve_project_asset(project, entry)
        if asset is None:
            continue
        frozen_checksum = entry.get("checksum")
        if (
            isinstance(frozen_checksum, str)
            and frozen_checksum
            and frozen_checksum != asset.checksum
        ):
            # Replaced content is not the snapshot's resource.
            continue
        # The scope ref must never be visible without its document guard.
        # Both inserts commit together, including on cancellation or crash.
        from tortoise.transactions import in_transaction

        async with in_transaction():
            scope_ref = await asset_service.get_or_create_ref(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=task.conversation_id,
                asset=asset,
            )
            binding, created = await _get_or_create_binding(
                task=task,
                block_id=str(block_id),
                asset=asset,
                scope_ref=scope_ref,
            )
        if (
            binding.snapshot_hash != task.snapshot_hash
            or binding.scope_ref_id != scope_ref.id
            or binding.asset_checksum != asset.checksum
        ):
            return _error("binding_conflict", block_id=str(block_id))
        attached += int(created)
        summary.append(
            _media_summary(
                entry=entry,
                asset=asset,
                ref=scope_ref.ref,
                capabilities=asset_service.capabilities(asset),
                already_attached=not created,
            )
        )
    if not summary:
        return _error("no_resolvable_asset", block_id=str(block_id), index=index)
    return {
        "block_id": str(block_id),
        "index": index,
        "media": summary,
        "attached": attached,
        "truncated": truncated,
    }
