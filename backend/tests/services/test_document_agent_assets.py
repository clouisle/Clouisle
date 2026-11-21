"""On-demand document snapshot asset bindings and their revocation guards."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.models.agent import (
    Agent,
    AgentStatus,
    AgentVisibility,
    Conversation,
    Message,
    MessageRole,
)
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
    ProjectDocumentMedia,
)
from app.models.user import Team, User
from app.schemas.response import BusinessError
from app.services import asset_access
from app.services.asset import asset_service
from app.services.document_agent import build_snapshot
from app.services.document_agent_assets import (
    attach_snapshot_block_assets,
    freeze_snapshot_media_blocks,
)
from app.services.tool_context import run_identity_scope


async def _setup(*, with_media=True):
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name=f"doc-assets-{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Project")
    user = await User.create(
        username=f"doc_assets_{uuid4().hex[:8]}",
        email=f"doc_assets_{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_superuser=True,
    )
    agent = await Agent.create(
        team_id=team.id,
        name="Doc agent",
        created_by_id=user.id,
        status=AgentStatus.PUBLISHED,
        visibility=AgentVisibility.TEAM,
    )
    await ProjectAgent.create(project_id=project.id, agent_id=agent.id)
    conversation = await Conversation.create(agent_id=agent.id, user_id=user.id)
    document = await ProjectDocument.create(
        id=uuid4(), project_id=project.id, title="Design", created_by_id=user.id
    )
    asset = await Asset.create(
        id=uuid4(),
        team_id=team.id,
        created_by_id=user.id,
        storage_key=f"projects/{uuid4().hex}.png",
        original_filename="diagram.png",
        display_filename="diagram.png",
        content_type="image/png",
        size=64,
        checksum="b" * 64,
        source=AssetSource.UPLOAD,
        status=AssetStatus.AVAILABLE,
    )
    link = await ProjectAsset.create(
        id=uuid4(), project_id=project.id, asset_id=asset.id, added_by_id=user.id
    )
    await ProjectDocumentMedia.create(
        id=uuid4(),
        document_id=document.id,
        project_id=project.id,
        asset_id=asset.id,
    )
    media = (
        [
            {
                "index": 0,
                "kind": "image",
                "asset_id": str(link.id),
                "storage_key": asset.storage_key,
                "name": "diagram.png",
            }
        ]
        if with_media
        else []
    )
    blocks = [
        {
            "id": "img-1",
            "type": "image",
            "text": "",
            "depth": 0,
            **({"media": media} if media else {}),
        },
        {"id": "p-1", "type": "paragraph", "text": "Body", "depth": 0},
    ]
    blocks, snapshot_hash = build_snapshot(
        title=document.title, content=[], state=None, update_id=None, blocks=blocks
    )
    run_id = uuid4()
    task = await ProjectDocumentAgentTask.create(
        id=uuid4(),
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        operation_id=uuid4(),
        mention_id=uuid4(),
        block_id="result-block",
        anchor_block_id="anchor",
        agent_id=agent.id,
        initiator_id=user.id,
        conversation_id=conversation.id,
        run_id=run_id,
        instruction="Describe the image",
        state="submitted",
        snapshot_title=document.title,
        snapshot_update_id=1,
        snapshot_hash=snapshot_hash,
        snapshot_blocks=blocks,
    )
    return {
        "team": team,
        "project": project,
        "user": user,
        "agent": agent,
        "conversation": conversation,
        "document": document,
        "asset": asset,
        "link": link,
        "task": task,
        "run_id": run_id,
    }


async def _attach(ctx, *, block_id="img-1", index=None, run_id=None):
    with run_identity_scope(run_id or ctx["run_id"]):
        return await attach_snapshot_block_assets(
            task_id=ctx["task"].id, block_id=block_id, index=index
        )


async def _resolve(ctx, ref, *, run_id=None):
    with run_identity_scope(run_id or ctx["run_id"]):
        return await asset_service.resolve_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=ctx["conversation"].id,
            ref=ref,
            team_id=ctx["team"].id,
            user_id=ctx["user"].id,
        )


@pytest.mark.anyio
async def test_attach_is_idempotent_and_scoped_to_conversation():
    ctx = await _setup()
    try:
        first = await _attach(ctx)
        assert first["attached"] == 1
        assert first["block_id"] == "img-1"
        item = first["media"][0]
        assert item["ref"]
        assert "asset_id" not in item
        assert item["name"] == "diagram.png"
        assert item["capabilities"][:1] == ["inspect"]

        second = await _attach(ctx)
        assert second["attached"] == 0
        assert second["media"][0]["ref"] == item["ref"]
        assert second["media"][0]["already_attached"] is True

        refs = await AssetScopeRef.filter(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=ctx["conversation"].id,
            asset_id=ctx["asset"].id,
        )
        assert len(refs) == 1
        assert (
            await ProjectDocumentAgentAsset.filter(task_id=ctx["task"].id).count() == 1
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_attached_image_materializes_only_for_vision_model(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.llm.capabilities import InputCapabilities
    from app.llm.errors import InvalidRequestError
    from app.llm.types import ContentType
    from app.services.asset_view import resolve_view_content

    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        monkeypatch.setattr(
            "app.services.upload_storage.get_upload_storage_backend",
            AsyncMock(return_value=object()),
        )
        monkeypatch.setattr(
            asset_service, "read_bounded", AsyncMock(return_value=b"image-bytes")
        )
        model = SimpleNamespace(provider="openai", base_url=None)
        caps = InputCapabilities(
            frozenset({ContentType.TEXT, ContentType.IMAGE}),
            {ContentType.IMAGE: frozenset({"image/png"})},
            {},
        )
        with run_identity_scope(ctx["run_id"]):
            _, part, _ = await resolve_view_content(
                ref,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                agent=ctx["agent"],
                model_config=model,
                input_capabilities=caps,
            )
            assert part.type == ContentType.IMAGE
            assert part.image.base64
            text_only = InputCapabilities(frozenset({ContentType.TEXT}), {}, {})
            with pytest.raises(InvalidRequestError, match="does not support image"):
                await resolve_view_content(
                    ref,
                    scope_type=AssetScopeType.CONVERSATION,
                    scope_id=ctx["conversation"].id,
                    user=ctx["user"],
                    agent=ctx["agent"],
                    model_config=model,
                    input_capabilities=text_only,
                )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_failed_binding_does_not_publish_unprotected_ref(monkeypatch):
    from app.services import document_agent_assets

    ctx = await _setup()
    try:

        async def fail_binding(**_kwargs):
            raise RuntimeError("binding failed")

        monkeypatch.setattr(
            document_agent_assets, "_get_or_create_binding", fail_binding
        )
        with pytest.raises(RuntimeError, match="binding failed"):
            await _attach(ctx)
        assert not await AssetScopeRef.filter(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=ctx["conversation"].id,
            asset_id=ctx["asset"].id,
        ).exists()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_attach_requires_the_owning_run_and_known_block():
    ctx = await _setup()
    try:
        foreign = await _attach(ctx, run_id=uuid4())
        assert foreign["error"] == "run_scope_mismatch"
        missing = await _attach(ctx, block_id="nope")
        assert missing["error"] == "block_not_found"
        no_media = await _attach(ctx, block_id="p-1")
        assert no_media["error"] == "no_media"
        bad_index = await _attach(ctx, index=3)
        assert bad_index["error"] == "media_index_not_found"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_attach_rejects_media_outside_the_project():
    ctx = await _setup(with_media=False)
    try:
        other_project = await Project.create(
            team_id=ctx["team"].id, name="Other project"
        )
        foreign_asset = await Asset.create(
            id=uuid4(),
            team_id=ctx["team"].id,
            created_by_id=ctx["user"].id,
            storage_key=f"projects/{uuid4().hex}.png",
            original_filename="other.png",
            display_filename="other.png",
            content_type="image/png",
            size=8,
            checksum="c" * 64,
            source=AssetSource.UPLOAD,
        )
        foreign_link = await ProjectAsset.create(
            id=uuid4(),
            project_id=other_project.id,
            asset_id=foreign_asset.id,
        )
        blocks = [
            {
                "id": "img-1",
                "type": "image",
                "text": "",
                "depth": 0,
                "media": [
                    {"index": 0, "kind": "image", "asset_id": str(foreign_link.id)},
                    {
                        "index": 1,
                        "kind": "image",
                        "url": "https://example.com/remote.png",
                    },
                ],
            }
        ]
        blocks, snapshot_hash = build_snapshot(
            title="Design", content=[], state=None, update_id=None, blocks=blocks
        )
        await ProjectDocumentAgentTask.filter(id=ctx["task"].id).update(
            snapshot_blocks=blocks, snapshot_hash=snapshot_hash
        )
        result = await _attach(ctx)
        assert result["error"] == "no_resolvable_asset"
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_document_ref_resolves_only_inside_its_run():
    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        asset = await _resolve(ctx, ref)
        assert asset.id == ctx["asset"].id

        with pytest.raises(BusinessError) as foreign:
            await _resolve(ctx, ref, run_id=uuid4())
        assert foreign.value.status_code == 404
        with pytest.raises(BusinessError) as absent:
            await asset_service.resolve_ref(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                ref=ref,
                team_id=ctx["team"].id,
                user_id=ctx["user"].id,
            )
        assert absent.value.status_code == 404
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_ref_revoked_when_document_or_resource_changes():
    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        await Asset.filter(id=ctx["asset"].id).update(checksum="d" * 64)
        with pytest.raises(BusinessError):
            await _resolve(ctx, ref)

        await Asset.filter(id=ctx["asset"].id).update(checksum="b" * 64)
        await ProjectDocument.filter(id=ctx["document"].id).update(
            deleted_at=datetime.now(UTC)
        )
        with pytest.raises(BusinessError):
            await _resolve(ctx, ref)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_resource_unlinked_from_project_revokes_ref():
    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        await ProjectAsset.filter(id=ctx["link"].id).update(
            deleted_at=datetime.now(UTC)
        )
        with pytest.raises(BusinessError):
            await _resolve(ctx, ref)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_list_assets_hides_document_refs_outside_the_run():
    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        with run_identity_scope(ctx["run_id"]):
            visible = await asset_access.list_authorized_assets(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
        assert [item["ref"] for item in visible["items"]] == [ref]

        hidden = await asset_access.list_authorized_assets(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=ctx["conversation"].id,
            user=ctx["user"],
            expected_team_id=ctx["team"].id,
        )
        assert hidden["items"] == []
        assert hidden["has_more"] is False
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_inactive_message_attachment_does_not_hide_document_ref():
    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        message = await Message.create(
            id=uuid4(),
            conversation_id=ctx["conversation"].id,
            role=MessageRole.USER,
            content="old",
            is_active=False,
        )
        await MessageAsset.create(
            id=uuid4(),
            message_id=message.id,
            asset_id=ctx["asset"].id,
            role="attachment",
        )
        with run_identity_scope(ctx["run_id"]):
            asset = await asset_access.resolve_authorized_asset_ref(
                ref,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
        assert asset.id == ctx["asset"].id
        with run_identity_scope(ctx["run_id"]):
            listing = await asset_access.list_authorized_assets(
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
        assert [item["ref"] for item in listing["items"]] == [ref]
        with pytest.raises(BusinessError):
            await asset_access.resolve_authorized_asset_ref(
                ref,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_active_message_attachment_keeps_independent_access():
    ctx = await _setup()
    try:
        ref = (await _attach(ctx))["media"][0]["ref"]
        message = await Message.create(
            id=uuid4(),
            conversation_id=ctx["conversation"].id,
            role=MessageRole.USER,
            content="attached",
            is_active=True,
        )
        await MessageAsset.create(
            id=uuid4(),
            message_id=message.id,
            asset_id=ctx["asset"].id,
            role="attachment",
        )
        # No run identity: the document binding alone is denied, but the same
        # asset is independently authorized as a conversation attachment.
        asset = await asset_service.resolve_ref(
            scope_type=AssetScopeType.CONVERSATION,
            scope_id=ctx["conversation"].id,
            ref=ref,
            team_id=ctx["team"].id,
            user_id=ctx["user"].id,
        )
        assert asset.id == ctx["asset"].id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_protected_download_does_not_use_document_binding_alone():
    ctx = await _setup()
    try:
        await _attach(ctx)
        authenticated = (ctx["user"], None)
        with pytest.raises(BusinessError):
            await asset_access.authorize_protected_asset(
                ctx["asset"].storage_key, authenticated=authenticated
            )
        with run_identity_scope(ctx["run_id"]):
            asset = await asset_access.authorize_protected_asset(
                ctx["asset"].storage_key, authenticated=authenticated
            )
        assert asset.id == ctx["asset"].id
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_asset_id_door_honors_document_bindings():
    ctx = await _setup()
    try:
        await _attach(ctx)
        with pytest.raises(BusinessError):
            await asset_access.authorize_asset_for_scope(
                ctx["asset"].id,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
        with run_identity_scope(ctx["run_id"]):
            asset = await asset_access.authorize_asset_for_scope(
                ctx["asset"].id,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=ctx["conversation"].id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
        assert asset.id == ctx["asset"].id

        other_conversation = await Conversation.create(
            agent_id=ctx["agent"].id, user_id=ctx["user"].id
        )
        with pytest.raises(BusinessError):
            await asset_access.authorize_asset_for_scope(
                ctx["asset"].id,
                scope_type=AssetScopeType.CONVERSATION,
                scope_id=other_conversation.id,
                user=ctx["user"],
                expected_team_id=ctx["team"].id,
            )
        with run_identity_scope(ctx["run_id"]):
            with pytest.raises(BusinessError):
                await asset_access.authorize_asset_for_scope(
                    ctx["asset"].id,
                    scope_type=AssetScopeType.CONVERSATION,
                    scope_id=other_conversation.id,
                    user=ctx["user"],
                    expected_team_id=ctx["team"].id,
                )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_freeze_snapshot_media_resolves_link_and_storage_key():
    ctx = await _setup()
    try:
        other_project = await Project.create(
            team_id=ctx["team"].id, name="Other project"
        )
        foreign_asset = await Asset.create(
            id=uuid4(),
            team_id=ctx["team"].id,
            created_by_id=ctx["user"].id,
            storage_key=f"projects/{uuid4().hex}.png",
            original_filename="foreign.png",
            display_filename="foreign.png",
            content_type="image/png",
            size=8,
            checksum="e" * 64,
            source=AssetSource.UPLOAD,
        )
        foreign_link = await ProjectAsset.create(
            id=uuid4(),
            project_id=other_project.id,
            asset_id=foreign_asset.id,
        )
        blocks = [
            {
                "id": "row-1",
                "type": "mediaRow",
                "text": "",
                "media": [
                    {
                        "index": 0,
                        "kind": "image",
                        "asset_id": str(ctx["link"].id),
                        "url": "https://example.com/pasted.png",
                    },
                    {
                        "index": 1,
                        "kind": "file",
                        "storage_key": ctx["asset"].storage_key,
                    },
                    {
                        "index": 2,
                        "kind": "image",
                        "url": "https://example.com/remote.png",
                    },
                    {
                        "index": 3,
                        "kind": "image",
                        "asset_id": str(foreign_link.id),
                    },
                ],
            }
        ]
        frozen = await freeze_snapshot_media_blocks(
            blocks, project_id=ctx["project"].id
        )
        media = frozen[0]["media"]
        assert [item["index"] for item in media] == [0, 1]
        assert {item["asset_id"] for item in media} == {str(ctx["asset"].id)}
        assert {item["checksum"] for item in media} == {"b" * 64}
        assert media[0]["name"] == "diagram.png"
        assert media[0]["mime"] == "image/png"
        assert "url" not in media[0]
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_freeze_drops_media_when_project_is_missing():
    await _setup()
    try:
        blocks = [{"id": "img-1", "media": [{"index": 0, "kind": "image"}]}]
        frozen = await freeze_snapshot_media_blocks(blocks, project_id=uuid4())
        assert "media" not in frozen[0]
    finally:
        await Tortoise.close_connections()
