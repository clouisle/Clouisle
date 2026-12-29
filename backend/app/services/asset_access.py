"""Authorization for protected generated assets."""

from __future__ import annotations
from uuid import UUID


from app.api.conversation_access import can_access_conversation
from app.api.deps import check_api_key_agent_access, check_api_key_workflow_access
from app.models.agent import Conversation
from app.models.api_key import APIKey
from app.models.asset import (
    Asset,
    AssetScopeRef,
    AssetScopeType,
    AssetStatus,
)
from app.models.user import User
from app.models.workflow import WorkflowRun
from app.schemas.response import BusinessError, ResponseCode


COLSLAND_BOT_AVATAR_CATEGORY = "colsland-bot-avatars"

PROTECTED_FILE_CATEGORIES = frozenset(
    {
        "agent-attachments",
        "workflow-attachments",
        "sandbox-artifacts",
        "generated-images",
        "generated-videos",
        "im",
        "projects",
        COLSLAND_BOT_AVATAR_CATEGORY,
    }
)


async def authorize_asset_for_scope(
    asset_id: UUID,
    *,
    scope_type: AssetScopeType,
    scope_id: UUID,
    user: User | None,
    api_key: APIKey | None = None,
    expected_team_id: UUID | None = None,
    enforce_history_origin: bool = False,
) -> Asset:
    """Authorize an Asset against its owner/team and execution scope."""
    team_id = await authorize_asset_scope(
        scope_type=scope_type,
        scope_id=scope_id,
        user=user,
        api_key=api_key,
        expected_team_id=expected_team_id,
        enforce_history_origin=enforce_history_origin,
    )
    from app.services.asset import asset_service
    from app.services.document_agent_assets import document_bound_asset_denied

    if await document_bound_asset_denied(
        asset_id=asset_id,
        scope_type=scope_type,
        scope_id=scope_id,
        user_id=user.id if user is not None else None,
    ):
        # Asset-id access must not become a second, unchecked door into a
        # document run's resources.
        raise _not_found()
    asset = await asset_service.get_authorized(
        asset_id,
        team_id=team_id,
        user_id=user.id if user is not None else None,
        trusted_scope=scope_type == AssetScopeType.IM_CONVERSATION,
    )
    if enforce_history_origin:
        await _check_upload_origin(asset, scope_type, scope_id)
        # Raw asset IDs must not rebind files from another credential's history.
        refs = await AssetScopeRef.filter(asset_id=asset.id)
        if refs:
            await _authorize_via_ref(asset, refs, user=user, api_key=api_key)
    return asset


async def _check_upload_origin(
    asset: Asset, scope_type: AssetScopeType, scope_id: UUID
) -> None:
    provenance = getattr(asset, "provenance", {})
    key_id = provenance.get("upload_api_key_id")
    if not key_id:
        return
    workflow_id = provenance.get("upload_workflow_id")
    if workflow_id:
        if (
            scope_type != AssetScopeType.WORKFLOW_RUN
            or not await WorkflowRun.filter(
                id=scope_id,
                workflow_id=workflow_id,
                api_key_id=key_id,
                api_key_origin_unknown=False,
            ).exists()
        ):
            raise _access_denied()
        return
    if (
        scope_type != AssetScopeType.CONVERSATION
        or not await Conversation.filter(
            id=scope_id,
            api_key_id=key_id,
            api_key_origin_unknown=False,
            agent_id=provenance["upload_agent_id"],
        ).exists()
    ):
        raise _access_denied()


async def authorize_history_asset_import(
    asset: Asset, *, scope_type: AssetScopeType, scope_id: UUID, user: User | None
) -> None:
    """Keep worker-side URL/ID imports within their persisted history origin."""
    refs = await AssetScopeRef.filter(asset_id=asset.id)
    await _check_upload_origin(asset, scope_type, scope_id)
    if not refs or any(
        ref.scope_type == scope_type and ref.scope_id == scope_id for ref in refs
    ):
        return
    target: Conversation | WorkflowRun | None
    if scope_type == AssetScopeType.CONVERSATION:
        target = await Conversation.get_or_none(id=scope_id)
    elif scope_type == AssetScopeType.WORKFLOW_RUN:
        target = await WorkflowRun.get_or_none(id=scope_id)
    else:
        raise _access_denied()
    if target is None or target.api_key_origin_unknown:
        raise _access_denied()
    api_key = None
    if target.api_key_id is not None:
        api_key = await APIKey.get_or_none(id=target.api_key_id, is_active=True)
        if api_key is None or user is None or api_key.user_id != user.id:
            raise _access_denied()
    await _authorize_via_ref(asset, refs, user=user, api_key=api_key)


async def resolve_authorized_asset_ref(
    ref: str,
    *,
    scope_type: AssetScopeType,
    scope_id: UUID,
    user: User | None,
    api_key: APIKey | None = None,
    expected_team_id: UUID | None = None,
    enforce_history_origin: bool = False,
) -> Asset:
    """Resolve a scope-local ref after authorizing its conversation or run."""
    team_id = await authorize_asset_scope(
        scope_type=scope_type,
        scope_id=scope_id,
        user=user,
        api_key=api_key,
        expected_team_id=expected_team_id,
        enforce_history_origin=enforce_history_origin,
    )
    from app.services.asset import asset_service

    asset = await asset_service.resolve_ref(
        scope_type=scope_type,
        scope_id=scope_id,
        ref=ref,
        team_id=team_id,
        user_id=user.id if user is not None else None,
    )
    if scope_type == AssetScopeType.CONVERSATION:
        from app.models.asset import MessageAsset
        from app.services.document_agent_assets import is_document_bound_ref

        # Document-bound refs are authorized by their run binding, not by a
        # message branch; an unrelated inactive attachment of the same asset
        # must not make the document resource unreadable.
        if not await is_document_bound_ref(
            scope_type=scope_type, scope_id=scope_id, ref=ref
        ):
            links = MessageAsset.filter(
                asset_id=asset.id, message__conversation_id=scope_id
            )
            if (
                await links.exists()
                and not await links.filter(message__is_active=True).exists()
            ):
                raise _not_found()
    return asset


async def list_authorized_assets(
    *,
    scope_type: AssetScopeType,
    scope_id: UUID,
    user: User | None,
    expected_team_id: UUID | None = None,
    query: str = "",
    kind: str | None = None,
    cursor: str | None = None,
    limit: int = 10,
) -> dict:
    """Discover scope-local assets without reading bytes or crossing branches."""
    from datetime import UTC, datetime
    from tortoise.expressions import Q, Subquery
    from app.models.asset import MessageAsset
    from app.services.asset import asset_service

    team_id = await authorize_asset_scope(
        scope_type=scope_type,
        scope_id=scope_id,
        user=user,
        api_key=None,
        expected_team_id=expected_team_id,
    )
    if type(limit) is not int or not 1 <= limit <= 30:
        raise ValueError("limit must be between 1 and 30")
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("query must be a filename substring of at most 200 characters")
    if kind not in (None, "image", "audio", "video", "file"):
        raise ValueError("kind must be image, audio, video, or file")
    if cursor is not None and (
        not isinstance(cursor, str)
        or len(cursor) != 4
        or any(c not in "0123456789abcdef" for c in cursor)
    ):
        raise ValueError("cursor must be a ref returned by list_assets")
    bindings = AssetScopeRef.filter(
        scope_type=scope_type,
        scope_id=scope_id,
        asset__status=AssetStatus.AVAILABLE,
    ).filter(
        Q(asset__expires_at__isnull=True) | Q(asset__expires_at__gt=datetime.now(UTC))
    )
    from app.services.document_agent_assets import hidden_document_scope_refs

    hidden_refs = await hidden_document_scope_refs(
        scope_type=scope_type,
        scope_id=scope_id,
        user_id=user.id if user is not None else None,
    )
    if hidden_refs:
        bindings = bindings.exclude(ref__in=hidden_refs)
    owner = Q(asset__created_by_id__isnull=True)
    if user is not None:
        owner |= Q(asset__created_by_id=user.id)
    access = Q(asset__team_id__isnull=True) & owner
    if team_id is not None:
        access |= Q(asset__team_id=team_id)
    if scope_type == AssetScopeType.CONVERSATION:
        from app.models.colsland import ProjectDocumentAgentAsset

        active = MessageAsset.filter(
            message__conversation_id=scope_id, message__is_active=True
        ).values("asset_id")
        inactive_assets = (
            MessageAsset.filter(message__conversation_id=scope_id)
            .exclude(asset_id__in=Subquery(active))
            .values("asset_id")
        )
        # A document-bound ref is authorized by its run binding, not by a
        # message branch, so an unrelated inactive attachment must not hide it.
        bound_refs = ProjectDocumentAgentAsset.filter(
            scope_type=scope_type, scope_id=scope_id
        ).values("ref")
        branch_hidden = set(
            await AssetScopeRef.filter(
                scope_type=scope_type,
                scope_id=scope_id,
                asset_id__in=Subquery(inactive_assets),
            )
            .exclude(ref__in=Subquery(bound_refs))
            .values_list("ref", flat=True)
        )
        if branch_hidden:
            bindings = bindings.exclude(ref__in=list(branch_hidden))
    if query.strip():
        bindings = bindings.filter(
            Q(asset__display_filename__icontains=query.strip())
            | Q(asset__original_filename__icontains=query.strip())
        )
    if kind in {"image", "audio", "video"}:
        bindings = bindings.filter(asset__content_type__istartswith=f"{kind}/")
    elif kind == "file":
        bindings = bindings.exclude(
            Q(asset__content_type__istartswith="image/")
            | Q(asset__content_type__istartswith="audio/")
            | Q(asset__content_type__istartswith="video/")
        )
    if cursor:
        bindings = bindings.filter(ref__gt=cursor)
    if scope_type != AssetScopeType.IM_CONVERSATION:
        bindings = bindings.filter(access)
    rows = await bindings.order_by("ref").prefetch_related("asset").limit(limit + 1)
    has_more = len(rows) > limit
    page = rows[:limit]
    return {
        "items": [
            {
                "ref": row.ref,
                "name": row.asset.display_filename,
                "type": row.asset.content_type,
                "size": row.asset.size,
                "origin": row.asset.source.value,
                "created_at": row.asset.created_at.isoformat(),
                "capabilities": asset_service.capabilities(row.asset),
            }
            for row in page
        ],
        "has_more": has_more,
        "next_cursor": page[-1].ref if has_more else None,
    }


async def authorize_asset_scope(
    *,
    scope_type: AssetScopeType,
    scope_id: UUID,
    user: User | None,
    api_key: APIKey | None = None,
    expected_team_id: UUID | None = None,
    enforce_history_origin: bool = False,
) -> UUID | None:
    """Authorize the execution scope itself and return its team id.

    Call this before any attachment fetch or storage write so network and disk
    IO only happen for callers allowed to use the conversation/run.
    """
    team_id: UUID | None
    if scope_type == AssetScopeType.CONVERSATION:
        conversation = (
            await Conversation.filter(id=scope_id).prefetch_related("agent").first()
        )
        if (
            conversation is None
            or conversation.agent is None
            or conversation.agent_id is None
        ):
            raise _not_found()
        if (enforce_history_origin or api_key is not None) and not _matches_origin(
            conversation, conversation.user_id, user, api_key
        ):
            raise _access_denied()
        if user is None or not await can_access_conversation(conversation, user):
            raise _access_denied()
        try:
            await check_api_key_agent_access(api_key, conversation.agent_id)
        except BusinessError as error:
            if error.msg_key == "api_key_no_agent_access":
                raise _access_denied() from error
            raise
        agent_team_id = conversation.agent.team_id
        team_id = UUID(str(agent_team_id)) if agent_team_id else None
    elif scope_type == AssetScopeType.WORKFLOW_RUN:
        run = await WorkflowRun.filter(id=scope_id).prefetch_related("workflow").first()
        if run is None or run.workflow is None or run.workflow_id is None:
            raise _not_found()
        if (enforce_history_origin or api_key is not None) and not _matches_origin(
            run, run.triggered_by_id, user, api_key
        ):
            raise _access_denied()
        if user is not None and not await _can_access_workflow_run(run, user):
            raise _access_denied()
        try:
            await check_api_key_workflow_access(api_key, run.workflow_id)
        except BusinessError as error:
            if error.msg_key == "api_key_no_workflow_access":
                raise _access_denied() from error
            raise
        team_id = run.workflow.team_id
    elif scope_type == AssetScopeType.IM_CONVERSATION:
        if api_key is not None:
            raise _access_denied()
        from app.models.im import ImConversation

        conv = await ImConversation.filter(id=scope_id).first()
        if conv is None:
            raise _not_found()
        if user is None or (
            conv.user1_id != user.id
            and conv.user2_id != user.id
            and not user.is_superuser
        ):
            raise _access_denied()
        team_id = None
    elif scope_type == AssetScopeType.PROJECT:
        from app.api.v1.colsland.access import check_project_access

        if user is None:
            raise _access_denied()
        project_access = await check_project_access(scope_id, user)
        team_id = project_access.project.team_id
    else:
        raise _not_found()

    if expected_team_id is not None and team_id != expected_team_id:
        raise _access_denied()
    return team_id


def _matches_origin(
    record: Conversation | WorkflowRun,
    owner_id: UUID | None,
    user: User | None,
    api_key: APIKey | None,
) -> bool:
    if record.api_key_origin_unknown:
        return False
    if api_key is None:
        return record.api_key_id is None
    return user is not None and user.id == owner_id and record.api_key_id == api_key.id


def _access_denied() -> BusinessError:
    return BusinessError(
        code=ResponseCode.PERMISSION_DENIED,
        msg_key="access_denied",
        status_code=403,
    )


async def authorize_agent_log_asset(
    storage_key: str, *, conversation_id: UUID, user: User
) -> Asset:
    """Allow a log viewer to read only files bound to their logged conversation."""
    from app.api.deps import user_has_global_permission
    from app.api.v1.endpoints.agents import check_agent_access

    if not user.is_active or not user_has_global_permission(user, "conversation:read"):
        raise _access_denied()
    conversation = await Conversation.get_or_none(id=conversation_id, user=user)
    if conversation is None or conversation.agent_id is None:
        raise _not_found()
    await check_agent_access(conversation.agent_id, user)
    asset = await Asset.get_or_none(storage_key=storage_key)
    if (
        asset is None
        or not await AssetScopeRef.filter(
            asset_id=asset.id,
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=conversation_id,
        ).exists()
    ):
        raise _not_found()
    return await authorize_asset_for_scope(
        asset.id,
        scope_type=AssetScopeType.CONVERSATION,
        scope_id=conversation_id,
        user=user,
    )


async def authorize_protected_asset(
    storage_key: str,
    *,
    authenticated: tuple[User, APIKey | None] | None,
) -> Asset:
    """Authorize a protected file through any valid Asset scope."""
    if authenticated is None:
        raise BusinessError(
            code=ResponseCode.UNAUTHORIZED,
            msg_key="not_authenticated",
            status_code=401,
        )

    user, api_key = authenticated
    from app.models.asset import AssetSource

    asset = await Asset.filter(
        storage_key=storage_key,
        status=AssetStatus.AVAILABLE,
    ).first()
    if asset is None or getattr(asset, "source", None) == AssetSource.DERIVED_TEXT:
        raise _not_found()

    refs = await AssetScopeRef.filter(asset_id=asset.id)
    if not refs:
        if getattr(asset, "provenance", {}).get("upload_api_key_id"):
            raise _not_found()
        if api_key is None and (
            user.is_superuser or getattr(asset, "created_by_id", None) == user.id
        ):
            return asset
        raise _not_found()

    await _authorize_via_ref(asset, refs, user=user, api_key=api_key)
    return asset


async def _authorize_via_ref(
    asset: Asset,
    refs: list[AssetScopeRef],
    *,
    user: User | None,
    api_key: APIKey | None,
) -> None:
    from app.services.asset import asset_service

    for ref in refs:
        from app.services.document_agent_assets import document_bound_ref_denied

        ref_value = getattr(ref, "ref", None)
        if ref_value is not None and await document_bound_ref_denied(
            scope_type=ref.scope_type,
            scope_id=ref.scope_id,
            ref=ref_value,
            user_id=user.id if user is not None else None,
        ):
            # A document-bound ref is not a download authorization by itself.
            # Another (e.g. project/message) scope ref may still grant access.
            continue
        try:
            team_id = await authorize_asset_scope(
                scope_type=ref.scope_type,
                scope_id=ref.scope_id,
                user=user,
                api_key=api_key,
                enforce_history_origin=True,
            )
            await asset_service.get_authorized(
                asset.id,
                team_id=team_id,
                user_id=user.id if user is not None else None,
                trusted_scope=ref.scope_type == AssetScopeType.IM_CONVERSATION,
            )
        except BusinessError as error:
            if error.status_code in (403, 404):
                continue
            raise
        return

    raise _access_denied()


async def _can_access_workflow_run(run: WorkflowRun, user: User) -> bool:
    from app.api.workflow_access import check_workflow_access

    if run.triggered_by_id == user.id or user.is_superuser:
        return True
    if run.workflow_id is None:
        return False
    try:
        await check_workflow_access(run.workflow_id, user)
    except BusinessError:
        return False
    return True


def _not_found() -> BusinessError:
    return BusinessError(
        code=ResponseCode.NOT_FOUND,
        msg_key="file_not_found",
        status_code=404,
    )
