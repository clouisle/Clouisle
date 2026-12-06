"""Deterministic branch coverage for knowledge base and site settings endpoints."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import app.core.celery as celery_module
import app.models.wechat_knowledge as wechat_knowledge_models
import app.services.kb_image_ingestion as kb_image_ingestion
import app.services.kb_preview_cache as kb_preview_cache
import app.services.wechat_cleanup as wechat_cleanup
from app.api.v1.admin.endpoints import site_settings
from app.api.v1.endpoints import knowledge_bases
from app.models import DEFAULT_SETTINGS
from app.models.knowledge_base import DocumentStatus
from app.schemas.knowledge_base import (
    ChunkInput,
    ChunkPreviewRequest,
    DocumentChunkUpdate,
    ProcessWithChunksRequest,
    RechunkRequest,
)
from app.schemas.response import BusinessError, ResponseCode
from app.schemas.site_setting import SiteSettingBulkUpdate, SiteSettingUpdate
from app.services.kb_image_ingestion import IMAGE_DEFAULTS
from app.services.kb_image_understanding import KBImageValidationError


class Query:
    """Minimal async ORM stand-in used by the endpoint modules."""

    def __init__(
        self,
        *,
        first=None,
        items=None,
        count_value=0,
        exists_value=False,
        await_items=None,
        update_error=None,
    ):
        self.first_value = first
        self.items = items or []
        self.count_value = count_value
        self.exists_value = exists_value
        self.await_items = self.items if await_items is None else await_items
        self.update_error = update_error

    def filter(self, *_args, **_kwargs):
        return self

    def exclude(self, *_args, **_kwargs):
        return self

    def prefetch_related(self, *_args, **_kwargs):
        return self

    def using_db(self, _connection):
        return self

    def select_for_update(self):
        return self

    def offset(self, _value):
        return self

    def limit(self, _value):
        return self

    def order_by(self, *_args):
        return self

    async def first(self):
        return self.first_value

    async def get(self):
        return self.first_value

    async def count(self):
        return self.count_value

    async def all(self):
        return self.items

    async def values_list(self, *_args, **_kwargs):
        return self.await_items

    async def exists(self):
        return self.exists_value

    async def update(self, **_values):
        if self.update_error:
            raise self.update_error
        return 1

    async def delete(self):
        return None

    def __await__(self):
        async def resolve():
            return self.await_items

        return resolve().__await__()


def _transaction_context(monkeypatch, module=knowledge_bases):
    connection = object()

    class Transaction:
        async def __aenter__(self):
            return connection

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    monkeypatch.setattr(module, "in_transaction", Transaction)
    return connection


def _enabled_image_settings():
    return {
        **IMAGE_DEFAULTS,
        "kb_image_understanding_enabled": True,
        "kb_image_understanding_model_id": "vision-model",
    }


# ---------------------------------------------------------------------------
# knowledge_bases module helpers
# ---------------------------------------------------------------------------


def test_retry_lexical_document_handles_dispatch_failures(monkeypatch):
    import app.tasks.knowledge_base as kb_tasks

    apply_async = MagicMock()
    monkeypatch.setattr(
        kb_tasks.index_document_lexically_task, "apply_async", apply_async
    )
    document_id = uuid4()

    knowledge_bases._retry_lexical_document(document_id)

    apply_async.assert_called_once_with(
        args=(str(document_id),),
        retry=True,
        retry_policy={"max_retries": 3, "interval_start": 1},
    )

    apply_async.side_effect = RuntimeError("broker down")
    knowledge_bases._retry_lexical_document(document_id)
    assert apply_async.call_count == 2


@pytest.mark.asyncio
async def test_dispatch_document_task_applies_metadata_updates_and_kwargs(monkeypatch):
    _transaction_context(monkeypatch)
    doc = SimpleNamespace(
        id=uuid4(),
        status=DocumentStatus.PENDING.value,
        error_message="previous",
        metadata=None,
        save=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "uuid4", lambda: "task-1")
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    task = SimpleNamespace(name="process-document", apply_async=MagicMock())

    task_id = await knowledge_bases._dispatch_document_task(
        doc,
        task,
        "doc-id",
        status=DocumentStatus.PROCESSING.value,
        metadata_updates={"chunk_size": 100},
        task_kwargs={"batch_id": "batch-1"},
    )

    assert task_id == "task-1"
    assert doc.metadata["chunk_size"] == 100
    assert doc.metadata["task_kwargs"] == {"batch_id": "batch-1"}
    task.apply_async.assert_called_once_with(
        args=("doc-id",), kwargs={"batch_id": "batch-1"}, task_id="task-1"
    )


@pytest.mark.asyncio
async def test_serialize_document_and_rechunk_staging_visibility():
    now = datetime.now(UTC)
    doc = SimpleNamespace(
        id=uuid4(),
        knowledge_base_id=uuid4(),
        name="guide.md",
        doc_type="markdown",
        file_path=None,
        file_size=None,
        source_url=None,
        status=DocumentStatus.COMPLETED.value,
        error_message=None,
        chunk_count=1,
        token_count=4,
        metadata=None,
        uploaded_by=None,
        created_at=now,
        updated_at=now,
        processed_at=None,
    )

    data = await knowledge_bases.serialize_document(doc)

    assert data["name"] == "guide.md"
    assert data["error_message"] is None

    doc.status = "rechunk_staging"
    with pytest.raises(BusinessError) as exc:
        knowledge_bases.ensure_document_is_visible(doc)
    assert exc.value.code == ResponseCode.DOCUMENT_NOT_FOUND


@pytest.mark.asyncio
async def test_kb_with_model_info_owned_team_membership(monkeypatch):
    team_id = uuid4()
    kb = SimpleNamespace(
        id=uuid4(),
        embedding_model_id=None,
        rerank_model_id=None,
        team_id=team_id,
        team=None,
    )
    user = SimpleNamespace(id=uuid4(), is_superuser=False)
    monkeypatch.setattr(
        knowledge_bases, "get_embedding_model_info", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        knowledge_bases, "get_rerank_model_info", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        knowledge_bases,
        "KnowledgeBaseSchema",
        SimpleNamespace(model_validate=lambda _kb: SimpleNamespace(model_dump=dict)),
    )
    monkeypatch.setattr(
        knowledge_bases.TeamMember,
        "filter",
        lambda **_kwargs: SimpleNamespace(
            values_list=AsyncMock(return_value=[team_id])
        ),
    )
    monkeypatch.setattr(
        knowledge_bases.KnowledgeBaseShare,
        "filter",
        lambda **_kwargs: Query(first=None),
    )

    result = await knowledge_bases.kb_with_model_info(
        kb, current_team_id=None, current_user=user
    )

    assert result["is_owned"] is True
    assert result["owner_team_id"] == team_id
    assert result["share_permission"] is None


# ---------------------------------------------------------------------------
# list_knowledge_bases share bookkeeping branches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_knowledge_bases_handles_membership_failure(monkeypatch):
    knowledge_bases._kb_access_mode.set("platform")
    user = SimpleNamespace(id=uuid4(), is_superuser=False)
    memberships = SimpleNamespace(values_list=AsyncMock(return_value=[]))
    monkeypatch.setattr(
        knowledge_bases.TeamMember,
        "filter",
        MagicMock(side_effect=[memberships, memberships, RuntimeError("boom")]),
    )
    query = Query(items=[], count_value=0)
    monkeypatch.setattr(knowledge_bases.KnowledgeBase, "all", lambda: query)
    share = SimpleNamespace(knowledge_base_id=uuid4(), shared_with_team_id=uuid4())
    monkeypatch.setattr(
        knowledge_bases.KnowledgeBaseShare,
        "filter",
        lambda **_kwargs: Query(items=[share]),
    )
    monkeypatch.setattr(
        knowledge_bases.Model, "filter", lambda **_kwargs: Query(items=[])
    )

    result = await knowledge_bases.list_knowledge_bases(
        include_shared=False, current_user=user
    )

    assert result["data"]["items"] == []


@pytest.mark.asyncio
async def test_list_knowledge_bases_ignores_duplicate_user_shares(monkeypatch):
    knowledge_bases._kb_access_mode.set("platform")
    team_id = uuid4()
    kb_id = uuid4()
    user = SimpleNamespace(id=uuid4(), is_superuser=False)
    memberships = SimpleNamespace(values_list=AsyncMock(return_value=[team_id]))
    monkeypatch.setattr(
        knowledge_bases.TeamMember, "filter", MagicMock(return_value=memberships)
    )
    query = Query(items=[], count_value=0)
    monkeypatch.setattr(knowledge_bases.KnowledgeBase, "all", lambda: query)
    shares = [
        SimpleNamespace(knowledge_base_id=kb_id, shared_with_team_id=team_id),
        SimpleNamespace(knowledge_base_id=kb_id, shared_with_team_id=team_id),
    ]
    monkeypatch.setattr(
        knowledge_bases.KnowledgeBaseShare,
        "filter",
        lambda **_kwargs: Query(items=shares),
    )
    monkeypatch.setattr(
        knowledge_bases.Model, "filter", lambda **_kwargs: Query(items=[])
    )

    result = await knowledge_bases.list_knowledge_bases(
        include_shared=False, current_user=user
    )

    assert result["data"]["items"] == []


# ---------------------------------------------------------------------------
# delete_knowledge_base cleanup branches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_knowledge_base_cleans_wechat_and_survives_external_failures(
    monkeypatch,
):
    kb_id = uuid4()
    kb = SimpleNamespace(id=kb_id, name="KB", team_id=uuid4(), delete=AsyncMock())
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.FeishuKnowledgeSource,
        "filter",
        lambda **_kwargs: SimpleNamespace(exists=AsyncMock(return_value=False)),
    )
    collected = [
        SimpleNamespace(id=uuid4(), file_path="stored.txt"),
        SimpleNamespace(id=uuid4(), file_path=None),
    ]
    documents = [
        SimpleNamespace(id=uuid4(), metadata=None, file_path=None),
        SimpleNamespace(
            id=uuid4(),
            metadata={"media_storage_document_id": "not-a-uuid"},
            file_path=None,
        ),
        SimpleNamespace(id=uuid4(), metadata=None, file_path="pending.txt"),
    ]

    def document_filter(**kwargs):
        if "id__in" in kwargs:
            return Query(items=collected)
        return Query(items=documents)

    monkeypatch.setattr(knowledge_bases.Document, "filter", document_filter)
    monkeypatch.setattr(
        knowledge_bases,
        "VectorStore",
        lambda *_args, **_kwargs: SimpleNamespace(
            delete_kb_vectors=AsyncMock(side_effect=RuntimeError("vector down"))
        ),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "delete_lexical_document",
        AsyncMock(side_effect=RuntimeError("lexical down")),
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor,
        "delete_media_assets",
        AsyncMock(side_effect=[None, None, RuntimeError("media down")]),
    )
    delete_file = AsyncMock()
    monkeypatch.setattr(knowledge_bases.document_processor, "delete_file", delete_file)
    delete_originals = AsyncMock()
    monkeypatch.setattr(wechat_cleanup, "delete_collection_originals", delete_originals)
    wechat_query = SimpleNamespace(
        exclude=MagicMock(
            return_value=SimpleNamespace(values_list=AsyncMock(return_value=[uuid4()]))
        )
    )
    monkeypatch.setattr(
        wechat_knowledge_models.WeChatKnowledgeItem,
        "filter",
        MagicMock(return_value=wechat_query),
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", AsyncMock())

    result = await knowledge_bases.delete_knowledge_base(
        kb_id, SimpleNamespace(), SimpleNamespace(id=uuid4())
    )

    assert result["data"] == {"id": str(kb_id)}
    kb.delete.assert_awaited_once()
    assert delete_originals.await_count == 2
    assert delete_file.await_count == 1


# ---------------------------------------------------------------------------
# delete_document media pointer and wechat cleanup branches
# ---------------------------------------------------------------------------


def _delete_document_setup(monkeypatch, doc):
    kb = SimpleNamespace(
        id=uuid4(),
        document_count=3,
        total_chunks=5,
        total_tokens=50,
        save=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(
        knowledge_bases,
        "VectorStore",
        lambda *_args, **_kwargs: SimpleNamespace(delete_document_vectors=AsyncMock()),
    )
    media = AsyncMock()
    monkeypatch.setattr(
        knowledge_bases.document_processor, "delete_media_assets", media
    )
    delete_file = AsyncMock()
    monkeypatch.setattr(knowledge_bases.document_processor, "delete_file", delete_file)
    originals = AsyncMock()
    monkeypatch.setattr(wechat_cleanup, "delete_collection_originals", originals)
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", AsyncMock())
    return media, delete_file, originals


@pytest.mark.asyncio
async def test_delete_document_removes_pointer_media_and_wechat_originals(monkeypatch):
    kb_id, doc_id = uuid4(), uuid4()
    pointer_id = uuid4()
    doc = SimpleNamespace(
        id=doc_id,
        name="doc",
        status=DocumentStatus.COMPLETED.value,
        metadata={"media_storage_document_id": str(pointer_id), "source": "wechat"},
        file_path="stored/doc.txt",
        chunk_count=1,
        token_count=4,
        delete=AsyncMock(),
    )
    media, delete_file, originals = _delete_document_setup(monkeypatch, doc)

    result = await knowledge_bases.delete_document(
        kb_id, doc_id, SimpleNamespace(), SimpleNamespace(id=uuid4())
    )

    assert result["data"] == {"id": str(doc_id)}
    assert media.await_count == 2
    originals.assert_awaited_once_with(doc)
    delete_file.assert_awaited_once_with("stored/doc.txt")


@pytest.mark.asyncio
async def test_delete_document_ignores_unparseable_media_pointer(monkeypatch):
    kb_id, doc_id = uuid4(), uuid4()
    doc = SimpleNamespace(
        id=doc_id,
        name="doc",
        status=DocumentStatus.COMPLETED.value,
        metadata={"media_storage_document_id": "not-a-uuid"},
        file_path=None,
        chunk_count=1,
        token_count=4,
        delete=AsyncMock(),
    )
    media, delete_file, originals = _delete_document_setup(monkeypatch, doc)

    result = await knowledge_bases.delete_document(
        kb_id, doc_id, SimpleNamespace(), SimpleNamespace(id=uuid4())
    )

    assert result["data"] == {"id": str(doc_id)}
    assert media.await_count == 1
    originals.assert_not_awaited()
    delete_file.assert_not_awaited()


# ---------------------------------------------------------------------------
# get_document_media storage and pointer branches
# ---------------------------------------------------------------------------


class LegacyStorage:
    def __init__(self, root, exists=True):
        self.root = root
        self.exists = AsyncMock(return_value=exists)
        self.response = AsyncMock(return_value=SimpleNamespace(headers={}))


def _media_doc(metadata=None):
    return SimpleNamespace(
        id=uuid4(),
        status=DocumentStatus.COMPLETED.value,
        metadata=metadata or {},
        file_path="doc.txt",
        name="image.png",
    )


def _media_setup(monkeypatch, doc):
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor, "_sanitize_filename", lambda name: name
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor, "_storage_root", lambda: Path("/tmp/kb")
    )


@pytest.mark.asyncio
async def test_get_document_media_rejects_invalid_filename(monkeypatch):
    doc = _media_doc()
    _media_setup(monkeypatch, doc)

    def explode(_filename):
        raise ValueError("unsafe")

    monkeypatch.setattr(
        knowledge_bases.document_processor, "_sanitize_filename", explode
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.get_document_media(
            uuid4(), doc.id, "bad", SimpleNamespace(id=uuid4())
        )
    assert exc.value.msg_key == "file_not_found"


@pytest.mark.asyncio
async def test_get_document_media_rejects_unparseable_pointer(monkeypatch):
    doc = _media_doc(metadata={"media_storage_document_id": "not-a-uuid"})
    _media_setup(monkeypatch, doc)

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.get_document_media(
            uuid4(), doc.id, "image.png", SimpleNamespace(id=uuid4())
        )
    assert exc.value.msg_key == "file_not_found"


@pytest.mark.asyncio
async def test_get_document_media_serves_feishu_pointer_with_headers(monkeypatch):
    doc = _media_doc(
        metadata={
            "feishu_source_id": "source-1",
            "feishu_media_document_id": str(uuid4()),
        }
    )
    _media_setup(monkeypatch, doc)
    response = SimpleNamespace(headers={})
    storage = SimpleNamespace(
        exists=AsyncMock(return_value=True),
        response=AsyncMock(return_value=response),
    )
    monkeypatch.setattr(
        knowledge_bases, "get_upload_storage_backend", AsyncMock(return_value=storage)
    )

    returned = await knowledge_bases.get_document_media(
        uuid4(), doc.id, "image.png", SimpleNamespace(id=uuid4())
    )

    assert returned is response
    assert response.headers["Content-Security-Policy"] == "sandbox; default-src 'none'"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_get_document_media_falls_back_to_legacy_local_storage(monkeypatch):
    doc = _media_doc()
    _media_setup(monkeypatch, doc)
    monkeypatch.setattr(knowledge_bases, "LocalUploadStorage", LegacyStorage)
    primary = SimpleNamespace(exists=AsyncMock(return_value=False))
    monkeypatch.setattr(
        knowledge_bases, "get_upload_storage_backend", AsyncMock(return_value=primary)
    )

    returned = await knowledge_bases.get_document_media(
        uuid4(), doc.id, "image.png", SimpleNamespace(id=uuid4())
    )

    assert returned.headers["Content-Security-Policy"] == "sandbox; default-src 'none'"
    assert returned.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_get_document_media_raises_when_local_storage_missing(monkeypatch):
    doc = _media_doc()
    _media_setup(monkeypatch, doc)
    monkeypatch.setattr(knowledge_bases, "LocalUploadStorage", LegacyStorage)
    storage = LegacyStorage("/tmp/kb", exists=False)
    monkeypatch.setattr(
        knowledge_bases, "get_upload_storage_backend", AsyncMock(return_value=storage)
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.get_document_media(
            uuid4(), doc.id, "image.png", SimpleNamespace(id=uuid4())
        )
    assert exc.value.msg_key == "file_not_found"


# ---------------------------------------------------------------------------
# process_document_with_chunks branches
# ---------------------------------------------------------------------------


def _process_with_chunks_setup(monkeypatch, doc, chunks=None):
    kb = SimpleNamespace(id=uuid4(), name="KB", team_id=uuid4())
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    create = AsyncMock(
        side_effect=lambda **kwargs: SimpleNamespace(
            id=uuid4(), content=kwargs["content"], save=AsyncMock()
        )
    )
    monkeypatch.setattr(knowledge_bases.DocumentChunk, "create", create)
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk,
        "filter",
        lambda **_kwargs: Query(items=[]),
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "build_changes", MagicMock(return_value={})
    )
    audit = AsyncMock()
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", audit)
    return kb, create, audit


def _process_request(**overrides):
    payload = {
        "chunks": [ChunkInput(content="hello world", chunk_index=0)],
    }
    payload.update(overrides)
    return ProcessWithChunksRequest(**payload)


@pytest.mark.asyncio
async def test_process_with_chunks_requires_cached_clean_text(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.ERROR.value,
        metadata=None,
        file_path="doc.txt",
        source_url=None,
        save=AsyncMock(),
    )
    _process_with_chunks_setup(monkeypatch, doc)
    monkeypatch.setattr(
        kb_image_ingestion,
        "image_settings",
        AsyncMock(return_value=_enabled_image_settings()),
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.process_document_with_chunks(
            kb_id=uuid4(),
            doc_id=doc.id,
            request=SimpleNamespace(),
            process_request=_process_request(preview_clean_text=None),
            current_user=SimpleNamespace(id=uuid4()),
        )
    assert exc.value.msg_key == "chunk_preview_failed"


@pytest.mark.asyncio
async def test_process_with_chunks_requires_matching_preview_entry(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.ERROR.value,
        metadata=None,
        file_path="doc.txt",
        source_url=None,
        save=AsyncMock(),
    )
    _process_with_chunks_setup(monkeypatch, doc)
    monkeypatch.setattr(
        kb_image_ingestion,
        "image_settings",
        AsyncMock(return_value=_enabled_image_settings()),
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor, "read_file", AsyncMock(return_value=b"raw")
    )
    cache = SimpleNamespace(get_existing=AsyncMock(return_value=None))
    monkeypatch.setattr(kb_preview_cache, "get_kb_preview_cache", lambda: cache)

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.process_document_with_chunks(
            kb_id=uuid4(),
            doc_id=doc.id,
            request=SimpleNamespace(),
            process_request=_process_request(
                preview_clean_text=True, preview_version="v1"
            ),
            current_user=SimpleNamespace(id=uuid4()),
        )
    assert exc.value.msg_key == "chunk_preview_failed"


@pytest.mark.asyncio
async def test_process_with_chunks_merges_preview_metadata_and_cancels_task(
    monkeypatch,
):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.ERROR.value,
        metadata={"task_id": "old-task"},
        file_path="doc.txt",
        source_url=None,
        chunk_count=0,
        token_count=0,
        save=AsyncMock(),
    )
    kb, create, audit = _process_with_chunks_setup(monkeypatch, doc)
    monkeypatch.setattr(
        kb_image_ingestion,
        "image_settings",
        AsyncMock(return_value=_enabled_image_settings()),
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor, "read_file", AsyncMock(return_value=b"raw")
    )
    entry = SimpleNamespace(metadata={"ocr": "meta"})
    cache = SimpleNamespace(get_existing=AsyncMock(return_value=entry))
    monkeypatch.setattr(kb_preview_cache, "get_kb_preview_cache", lambda: cache)
    monkeypatch.setattr(kb_preview_cache, "preview_version", lambda _entry: "v1")
    monkeypatch.setattr(
        celery_module,
        "celery_app",
        SimpleNamespace(
            control=SimpleNamespace(
                revoke=MagicMock(side_effect=RuntimeError("revoke failed"))
            )
        ),
    )
    dispatch = AsyncMock(return_value="task-1")
    monkeypatch.setattr(knowledge_bases, "_dispatch_document_task", dispatch)
    reloaded = SimpleNamespace(id=doc.id)
    monkeypatch.setattr(
        knowledge_bases.Document,
        "get",
        lambda **_kwargs: SimpleNamespace(
            prefetch_related=AsyncMock(return_value=reloaded)
        ),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "serialize_document",
        AsyncMock(return_value={"id": str(doc.id)}),
    )

    result = await knowledge_bases.process_document_with_chunks(
        kb_id=uuid4(),
        doc_id=doc.id,
        request=SimpleNamespace(),
        process_request=_process_request(preview_clean_text=True, preview_version="v1"),
        current_user=SimpleNamespace(id=uuid4(), locale="en"),
    )

    assert result["data"] == {"id": str(doc.id)}
    assert doc.metadata["ocr"] == "meta"
    create.assert_awaited_once()
    dispatch.assert_awaited_once()
    audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_with_chunks_rejects_empty_chunk_payload(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.COMPLETED.value,
        metadata=None,
        file_path=None,
        source_url=None,
        save=AsyncMock(),
    )
    _process_with_chunks_setup(monkeypatch, doc)

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.process_document_with_chunks(
            kb_id=uuid4(),
            doc_id=doc.id,
            request=SimpleNamespace(),
            process_request=_process_request(
                chunks=[ChunkInput(content="   ", chunk_index=0)]
            ),
            current_user=SimpleNamespace(id=uuid4()),
        )
    assert exc.value.msg_key == "document_no_chunks_generated"


@pytest.mark.asyncio
async def test_process_with_chunks_logs_batch_redis_failures(monkeypatch):
    import app.core.redis as redis_module

    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.PENDING.value,
        metadata=None,
        file_path=None,
        source_url=None,
        chunk_count=0,
        token_count=0,
        save=AsyncMock(),
    )
    _process_with_chunks_setup(monkeypatch, doc)
    monkeypatch.setattr(
        redis_module, "get_redis", AsyncMock(side_effect=RuntimeError("redis down"))
    )
    monkeypatch.setattr(
        knowledge_bases,
        "_dispatch_document_task",
        AsyncMock(side_effect=RuntimeError("broker down")),
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.process_document_with_chunks(
            kb_id=uuid4(),
            doc_id=doc.id,
            request=SimpleNamespace(),
            process_request=_process_request(batch_id=uuid4(), batch_total=5),
            current_user=SimpleNamespace(id=uuid4(), locale="en"),
        )
    assert exc.value.msg_key == "document_process_failed"
    assert doc.status == DocumentStatus.ERROR.value


@pytest.mark.asyncio
async def test_process_with_chunks_skips_batch_notification_above_zero(monkeypatch):
    import app.core.redis as redis_module

    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.PENDING.value,
        metadata=None,
        file_path=None,
        source_url=None,
        chunk_count=0,
        token_count=0,
        save=AsyncMock(),
    )
    _process_with_chunks_setup(monkeypatch, doc)
    redis_client = SimpleNamespace(
        set=AsyncMock(),
        sadd=AsyncMock(),
        decr=AsyncMock(return_value=3),
    )
    monkeypatch.setattr(redis_module, "get_redis", AsyncMock(return_value=redis_client))
    monkeypatch.setattr(
        knowledge_bases,
        "_dispatch_document_task",
        AsyncMock(side_effect=RuntimeError("broker down")),
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.process_document_with_chunks(
            kb_id=uuid4(),
            doc_id=doc.id,
            request=SimpleNamespace(),
            process_request=_process_request(batch_id=uuid4(), batch_total=5),
            current_user=SimpleNamespace(id=uuid4(), locale="en"),
        )
    assert exc.value.msg_key == "document_process_failed"
    redis_client.decr.assert_awaited_once()


# ---------------------------------------------------------------------------
# preview_document_chunks image cache branches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_preview_document_chunks_runs_image_cache_compute(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        file_path="doc.txt",
        source_url=None,
        doc_type="text",
        status=DocumentStatus.COMPLETED.value,
        metadata=None,
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases.Document,
        "filter",
        lambda **_kwargs: Query(first=doc),
    )
    monkeypatch.setattr(
        kb_image_ingestion,
        "image_settings",
        AsyncMock(return_value=_enabled_image_settings()),
    )
    monkeypatch.setattr(
        kb_image_ingestion,
        "prepare_document",
        AsyncMock(return_value=("processed text", {"format": "markdown"})),
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor, "read_file", AsyncMock(return_value=b"raw")
    )

    async def get_or_create(**kwargs):
        return await kwargs["compute"]()

    cache = SimpleNamespace(get_or_create=get_or_create)
    monkeypatch.setattr(kb_preview_cache, "get_kb_preview_cache", lambda: cache)
    monkeypatch.setattr(kb_preview_cache, "preview_version", lambda _entry: "v1")

    result = await knowledge_bases.preview_document_chunks(
        kb_id=uuid4(),
        doc_id=doc.id,
        preview_in=ChunkPreviewRequest(),
        current_user=SimpleNamespace(id=uuid4()),
    )

    assert result["data"].preview_version == "v1"
    assert result["data"].total_chunks >= 1


@pytest.mark.asyncio
async def test_preview_document_chunks_maps_image_validation_errors(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        file_path="doc.txt",
        source_url=None,
        doc_type="text",
        status=DocumentStatus.COMPLETED.value,
        metadata=None,
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases.Document,
        "filter",
        lambda **_kwargs: Query(first=doc),
    )
    monkeypatch.setattr(
        kb_image_ingestion,
        "image_settings",
        AsyncMock(return_value=_enabled_image_settings()),
    )
    monkeypatch.setattr(
        knowledge_bases.document_processor, "read_file", AsyncMock(return_value=b"raw")
    )
    cache = SimpleNamespace(
        get_or_create=AsyncMock(
            side_effect=KBImageValidationError(
                "no text", code="image_no_text_extracted"
            )
        )
    )
    monkeypatch.setattr(kb_preview_cache, "get_kb_preview_cache", lambda: cache)

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.preview_document_chunks(
            kb_id=uuid4(),
            doc_id=doc.id,
            preview_in=ChunkPreviewRequest(),
            current_user=SimpleNamespace(id=uuid4()),
        )

    assert exc.value.msg_key == "image_no_text_extracted"
    assert exc.value.data == {"vision_error": "image_no_text_extracted"}


# ---------------------------------------------------------------------------
# reprocess / retry failed chunks dispatch fallbacks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reprocess_completed_document_reports_dispatch_failure(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.COMPLETED.value,
        metadata={},
        error_message=None,
        save=AsyncMock(),
    )
    kb = SimpleNamespace(id=uuid4(), settings=None, team_id=uuid4())
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(
        knowledge_bases,
        "_dispatch_document_task",
        AsyncMock(side_effect=RuntimeError("broker down")),
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.reprocess_document(
            uuid4(), doc.id, SimpleNamespace(), SimpleNamespace(id=uuid4())
        )
    assert exc.value.msg_key == "task_dispatch_failed"


@pytest.mark.asyncio
async def test_reprocess_pending_document_survives_revoke_and_dispatch_failure(
    monkeypatch,
):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.PENDING.value,
        metadata={"task_id": "old-task"},
        error_message=None,
        save=AsyncMock(),
    )
    kb = SimpleNamespace(id=uuid4(), settings=None, team_id=uuid4())
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(knowledge_bases, "delete_lexical_document", AsyncMock())
    monkeypatch.setattr(
        celery_module,
        "celery_app",
        SimpleNamespace(
            control=SimpleNamespace(
                revoke=MagicMock(side_effect=RuntimeError("revoke failed"))
            )
        ),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "_dispatch_document_task",
        AsyncMock(side_effect=RuntimeError("broker down")),
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "build_changes", MagicMock(return_value={})
    )
    audit = AsyncMock()
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", audit)
    reloaded = SimpleNamespace(id=doc.id)
    monkeypatch.setattr(
        knowledge_bases.Document,
        "get",
        lambda **_kwargs: SimpleNamespace(
            prefetch_related=AsyncMock(return_value=reloaded)
        ),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "serialize_document",
        AsyncMock(return_value={"id": str(doc.id)}),
    )

    result = await knowledge_bases.reprocess_document(
        uuid4(), doc.id, SimpleNamespace(), SimpleNamespace(id=uuid4())
    )

    assert result["data"] == {"id": str(doc.id)}
    assert doc.status == DocumentStatus.PENDING.value
    audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_failed_chunks_survives_dispatch_failure(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.ERROR.value,
        metadata=None,
        error_message="failed",
        save=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk,
        "filter",
        lambda **_kwargs: Query(count_value=2),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "_dispatch_document_task",
        AsyncMock(side_effect=RuntimeError("broker down")),
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", AsyncMock())
    reloaded = SimpleNamespace(id=doc.id)
    monkeypatch.setattr(
        knowledge_bases.Document,
        "get",
        lambda **_kwargs: SimpleNamespace(
            prefetch_related=AsyncMock(return_value=reloaded)
        ),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "serialize_document",
        AsyncMock(return_value={"id": str(doc.id)}),
    )

    result = await knowledge_bases.retry_failed_chunks(
        uuid4(), doc.id, SimpleNamespace(), SimpleNamespace(id=uuid4())
    )

    assert result["data"] == {"id": str(doc.id)}
    assert doc.status == DocumentStatus.PROCESSING.value


# ---------------------------------------------------------------------------
# update / delete / create document chunk branches
# ---------------------------------------------------------------------------


def _chunk_update_setup(monkeypatch, kb, doc, chunk, vector_store, document_query):
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: document_query
    )
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk, "filter", lambda **_kwargs: Query(first=chunk)
    )
    monkeypatch.setattr(
        knowledge_bases.KnowledgeBase, "filter", lambda **_kwargs: Query()
    )
    monkeypatch.setattr(
        knowledge_bases, "VectorStore", lambda *_args, **_kwargs: vector_store
    )


@pytest.mark.asyncio
async def test_update_document_chunk_reports_vector_update_failure(monkeypatch):
    _transaction_context(monkeypatch)
    kb = SimpleNamespace(id=uuid4(), embedding_model_id=None, team_id=None)
    doc = SimpleNamespace(token_count=4, metadata=None)
    chunk = SimpleNamespace(
        id=uuid4(), chunk_index=0, token_count=1, content="old", save=AsyncMock()
    )
    vector_store = SimpleNamespace(
        update_chunk_vector=AsyncMock(return_value=False),
        restore_chunk_vector=AsyncMock(),
    )
    _chunk_update_setup(monkeypatch, kb, doc, chunk, vector_store, Query(first=doc))
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.update_document_chunk(
            kb_id=kb.id,
            doc_id=uuid4(),
            chunk_id=chunk.id,
            chunk_in=DocumentChunkUpdate(content="updated content"),
            request=SimpleNamespace(),
            current_user=SimpleNamespace(id=uuid4()),
        )

    assert exc.value.msg_key == "vector_update_failed"
    vector_store.restore_chunk_vector.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_document_chunk_logs_restore_failure(monkeypatch):
    _transaction_context(monkeypatch)
    kb = SimpleNamespace(id=uuid4(), embedding_model_id=None, team_id=None)
    doc = SimpleNamespace(token_count=4, metadata=None)
    chunk = SimpleNamespace(
        id=uuid4(), chunk_index=0, token_count=1, content="old", save=AsyncMock()
    )
    vector_store = SimpleNamespace(
        update_chunk_vector=AsyncMock(return_value=True),
        restore_chunk_vector=AsyncMock(side_effect=RuntimeError("restore down")),
    )
    _chunk_update_setup(
        monkeypatch,
        kb,
        doc,
        chunk,
        vector_store,
        Query(first=doc, update_error=RuntimeError("write failed")),
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.update_document_chunk(
            kb_id=kb.id,
            doc_id=uuid4(),
            chunk_id=chunk.id,
            chunk_in=DocumentChunkUpdate(content="updated content"),
            request=SimpleNamespace(),
            current_user=SimpleNamespace(id=uuid4()),
        )

    assert exc.value.msg_key == "vector_update_failed"
    vector_store.restore_chunk_vector.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_document_chunk_retries_lexical_index(monkeypatch):
    _transaction_context(monkeypatch)
    kb = SimpleNamespace(id=uuid4(), embedding_model_id=None, team_id=None)
    doc = SimpleNamespace(id=uuid4(), token_count=4, metadata=None)
    chunk = SimpleNamespace(
        id=uuid4(), chunk_index=0, token_count=1, content="old", save=AsyncMock()
    )
    vector_store = SimpleNamespace(
        update_chunk_vector=AsyncMock(return_value=True),
        restore_chunk_vector=AsyncMock(),
    )
    _chunk_update_setup(monkeypatch, kb, doc, chunk, vector_store, Query(first=doc))
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "build_changes", MagicMock(return_value={})
    )
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases,
        "index_lexical_chunk",
        AsyncMock(side_effect=RuntimeError("lexical down")),
    )
    retry = MagicMock()
    monkeypatch.setattr(knowledge_bases, "_retry_lexical_document", retry)
    monkeypatch.setattr(
        knowledge_bases,
        "serialize_chunk",
        AsyncMock(return_value={"id": str(chunk.id)}),
    )

    result = await knowledge_bases.update_document_chunk(
        kb_id=kb.id,
        doc_id=uuid4(),
        chunk_id=chunk.id,
        chunk_in=DocumentChunkUpdate(content="updated content"),
        request=SimpleNamespace(),
        current_user=SimpleNamespace(id=uuid4()),
    )

    assert result["data"] == {"id": str(chunk.id)}
    retry.assert_called_once()


@pytest.mark.asyncio
async def test_delete_document_chunk_missing_locked_row(monkeypatch):
    _transaction_context(monkeypatch)
    kb = SimpleNamespace(id=uuid4(), embedding_model_id=None)
    doc = SimpleNamespace(
        id=uuid4(), status=DocumentStatus.COMPLETED.value, metadata=None
    )
    chunk = SimpleNamespace(id=uuid4(), chunk_index=0, token_count=1)
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document,
        "filter",
        MagicMock(side_effect=[Query(first=doc), Query(first=None)]),
    )
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk,
        "filter",
        lambda **_kwargs: Query(first=chunk),
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.delete_document_chunk(
            kb.id,
            doc.id,
            chunk.id,
            SimpleNamespace(),
            SimpleNamespace(id=uuid4()),
        )
    assert exc.value.msg_key == "chunk_not_found"


@pytest.mark.asyncio
async def test_delete_document_chunk_retries_lexical_for_published_document(
    monkeypatch,
):
    _transaction_context(monkeypatch)
    kb = SimpleNamespace(id=uuid4(), embedding_model_id=None)
    doc = SimpleNamespace(
        id=uuid4(), status=DocumentStatus.COMPLETED.value, metadata=None
    )
    chunk = SimpleNamespace(
        id=uuid4(),
        chunk_index=2,
        token_count=4,
        delete=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document,
        "filter",
        lambda **_kwargs: Query(first=doc),
    )
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk,
        "filter",
        lambda **_kwargs: Query(first=chunk),
    )
    monkeypatch.setattr(
        knowledge_bases.KnowledgeBase, "filter", lambda **_kwargs: Query()
    )
    monkeypatch.setattr(
        knowledge_bases,
        "VectorStore",
        lambda *_args, **_kwargs: SimpleNamespace(delete_chunk_vector=AsyncMock()),
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", AsyncMock())
    retry = MagicMock()
    monkeypatch.setattr(knowledge_bases, "_retry_lexical_document", retry)

    result = await knowledge_bases.delete_document_chunk(
        kb.id,
        doc.id,
        chunk.id,
        SimpleNamespace(),
        SimpleNamespace(id=uuid4()),
    )

    assert result["data"] == {"id": str(chunk.id)}
    retry.assert_called_once_with(doc.id)


def _create_chunk_setup(monkeypatch, doc, vector_store):
    kb = SimpleNamespace(id=uuid4(), embedding_model_id=None, team_id=None)
    chunk = SimpleNamespace(
        id=uuid4(),
        status=None,
        error_message=None,
        save=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock(return_value=kb))
    monkeypatch.setattr(
        knowledge_bases.Document,
        "filter",
        lambda **_kwargs: Query(first=doc),
    )
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk,
        "filter",
        lambda **_kwargs: Query(count_value=0),
    )
    monkeypatch.setattr(
        knowledge_bases.DocumentChunk, "create", AsyncMock(return_value=chunk)
    )
    monkeypatch.setattr(
        knowledge_bases.KnowledgeBase, "filter", lambda **_kwargs: Query()
    )
    monkeypatch.setattr(
        knowledge_bases, "VectorStore", lambda *_args, **_kwargs: vector_store
    )
    return kb, chunk


@pytest.mark.asyncio
async def test_create_document_chunk_skips_rollback_before_vector_creation(
    monkeypatch,
):
    _transaction_context(monkeypatch)
    doc = SimpleNamespace(
        id=uuid4(), status=DocumentStatus.COMPLETED.value, metadata=None
    )
    vector_store = SimpleNamespace(
        add_chunk_vector=AsyncMock(side_effect=RuntimeError("embed down")),
        delete_chunk_vector=AsyncMock(),
    )
    _create_chunk_setup(monkeypatch, doc, vector_store)

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.create_document_chunk(
            kb_id=uuid4(),
            doc_id=doc.id,
            chunk_in=DocumentChunkUpdate(content="new chunk"),
            request=SimpleNamespace(),
            current_user=SimpleNamespace(id=uuid4()),
        )

    assert exc.value.msg_key == "vector_update_failed"
    vector_store.delete_chunk_vector.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_document_chunk_logs_rollback_delete_failure(monkeypatch):
    _transaction_context(monkeypatch)
    doc = SimpleNamespace(
        id=uuid4(), status=DocumentStatus.COMPLETED.value, metadata=None
    )
    vector_store = SimpleNamespace(
        add_chunk_vector=AsyncMock(),
        delete_chunk_vector=AsyncMock(side_effect=RuntimeError("delete down")),
    )
    _, chunk = _create_chunk_setup(monkeypatch, doc, vector_store)
    chunk.save = AsyncMock(side_effect=RuntimeError("save down"))

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.create_document_chunk(
            kb_id=uuid4(),
            doc_id=doc.id,
            chunk_in=DocumentChunkUpdate(content="new chunk"),
            request=SimpleNamespace(),
            current_user=SimpleNamespace(id=uuid4()),
        )

    assert exc.value.msg_key == "vector_update_failed"
    vector_store.delete_chunk_vector.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_document_chunk_retries_lexical_index(monkeypatch):
    _transaction_context(monkeypatch)
    doc = SimpleNamespace(
        id=uuid4(), status=DocumentStatus.COMPLETED.value, metadata=None
    )
    vector_store = SimpleNamespace(
        add_chunk_vector=AsyncMock(),
        delete_chunk_vector=AsyncMock(),
    )
    _, chunk = _create_chunk_setup(monkeypatch, doc, vector_store)
    monkeypatch.setattr(
        knowledge_bases,
        "index_lexical_chunk",
        AsyncMock(side_effect=RuntimeError("lexical down")),
    )
    retry = MagicMock()
    monkeypatch.setattr(knowledge_bases, "_retry_lexical_document", retry)
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases,
        "serialize_chunk",
        AsyncMock(return_value={"id": str(chunk.id)}),
    )

    result = await knowledge_bases.create_document_chunk(
        kb_id=uuid4(),
        doc_id=doc.id,
        chunk_in=DocumentChunkUpdate(content="new chunk"),
        request=SimpleNamespace(),
        current_user=SimpleNamespace(id=uuid4()),
    )

    assert result["data"] == {"id": str(chunk.id)}
    retry.assert_called_once_with(doc.id)


# ---------------------------------------------------------------------------
# rechunk_document branches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rechunk_pending_document_survives_revoke_failure(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.PENDING.value,
        metadata={"task_id": "old-task"},
        error_message=None,
        save=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(
        celery_module,
        "celery_app",
        SimpleNamespace(
            control=SimpleNamespace(
                revoke=MagicMock(side_effect=RuntimeError("revoke failed"))
            )
        ),
    )
    monkeypatch.setattr(
        knowledge_bases, "_dispatch_document_task", AsyncMock(return_value="task-1")
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "build_changes", MagicMock(return_value={})
    )
    audit = AsyncMock()
    monkeypatch.setattr(knowledge_bases.AuditLogService, "log", audit)
    reloaded = SimpleNamespace(id=doc.id)
    monkeypatch.setattr(
        knowledge_bases.Document,
        "get",
        lambda **_kwargs: SimpleNamespace(
            prefetch_related=AsyncMock(return_value=reloaded)
        ),
    )
    monkeypatch.setattr(
        knowledge_bases,
        "serialize_document",
        AsyncMock(return_value={"id": str(doc.id)}),
    )

    result = await knowledge_bases.rechunk_document(
        kb_id=uuid4(),
        doc_id=doc.id,
        rechunk_in=RechunkRequest(),
        request=SimpleNamespace(),
        current_user=SimpleNamespace(id=uuid4()),
    )

    assert result["data"] == {"id": str(doc.id)}
    audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rechunk_document_reports_dispatch_failure(monkeypatch):
    doc = SimpleNamespace(
        id=uuid4(),
        name="doc",
        status=DocumentStatus.COMPLETED.value,
        metadata={},
        error_message=None,
        save=AsyncMock(),
    )
    monkeypatch.setattr(knowledge_bases, "check_kb_access", AsyncMock())
    monkeypatch.setattr(
        knowledge_bases.Document, "filter", lambda **_kwargs: Query(first=doc)
    )
    monkeypatch.setattr(
        knowledge_bases.AuditLogService, "snapshot", MagicMock(return_value={})
    )
    monkeypatch.setattr(
        knowledge_bases,
        "_dispatch_document_task",
        AsyncMock(side_effect=RuntimeError("broker down")),
    )

    with pytest.raises(BusinessError) as exc:
        await knowledge_bases.rechunk_document(
            kb_id=uuid4(),
            doc_id=doc.id,
            rechunk_in=RechunkRequest(),
            request=SimpleNamespace(),
            current_user=SimpleNamespace(id=uuid4()),
        )
    assert exc.value.msg_key == "task_dispatch_failed"


def test_retrieval_exception_tokens_skips_empty_detail():
    tokens = knowledge_bases._retrieval_exception_tokens(
        [
            SimpleNamespace(detail=None),
            SimpleNamespace(detail=""),
            SimpleNamespace(detail="code=3101; raw"),
        ]
    )
    assert tokens == ("3101", "raw")


# ---------------------------------------------------------------------------
# site_settings validation and audit branches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_validate_image_capable_chat_model_rejects_invalid_uuid():
    with pytest.raises(BusinessError) as exc:
        await site_settings._validate_setting_value(
            "kb_image_ocr_model_id", "not-a-uuid"
        )
    assert exc.value.code == ResponseCode.VALIDATION_ERROR


@pytest.mark.asyncio
async def test_validate_restriction_switch_bool():
    await site_settings._validate_setting_value("ssrf_protection_enabled", True)


@pytest.mark.asyncio
async def test_validate_default_team_id_blank_values():
    await site_settings._validate_setting_value("default_team_id", None)
    await site_settings._validate_setting_value("default_team_id", "")


@pytest.mark.asyncio
async def test_validate_document_history_retention_bounds():
    await site_settings._validate_setting_value("document_history_retention_days", 30)
    with pytest.raises(BusinessError):
        await site_settings._validate_setting_value(
            "document_history_retention_days", 29
        )
    with pytest.raises(BusinessError):
        await site_settings._validate_setting_value(
            "document_history_retention_days", True
        )


@pytest.mark.asyncio
async def test_validate_document_history_archive_enabled():
    await site_settings._validate_setting_value(
        "document_history_archive_enabled", True
    )
    with pytest.raises(BusinessError):
        await site_settings._validate_setting_value(
            "document_history_archive_enabled", "yes"
        )


@pytest.mark.asyncio
async def test_validate_kb_image_model_settings():
    with pytest.raises(BusinessError):
        await site_settings._validate_setting_value(
            "kb_image_understanding_model_id", 123
        )
    with pytest.raises(BusinessError):
        await site_settings._validate_setting_value("kb_image_ocr_model_id", 123)

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(
            site_settings.SiteSetting, "get_value", AsyncMock(return_value="")
        )
        with pytest.raises(BusinessError):
            await site_settings._validate_setting_value(
                "kb_image_ocr_model_id",
                "",
                {"kb_image_understanding_enabled": True},
            )
        await site_settings._validate_setting_value(
            "kb_image_ocr_model_id",
            "",
            {
                "kb_image_understanding_enabled": True,
                "kb_image_understanding_model_id": "vision-model",
            },
        )
    finally:
        monkeypatch.undo()


def _site_setting_query(setting=None):
    return Query(first=setting)


@pytest.mark.asyncio
async def test_get_setting_returns_converted_value(monkeypatch):
    setting = SimpleNamespace(
        key="site_name",
        value="Clouisle",
        value_type="string",
        category="general",
        description="Site name",
        is_public=True,
    )
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "filter",
        lambda **_kwargs: _site_setting_query(setting),
    )

    result = await site_settings.get_setting(
        "site_name", current_user=SimpleNamespace(id=uuid4())
    )

    assert result["data"].key == "site_name"
    assert result["data"].value == "Clouisle"


@pytest.mark.asyncio
async def test_update_setting_creates_default_row(monkeypatch):
    setting = SimpleNamespace(
        key="site_name",
        value="New name",
        value_type="string",
        category="general",
        description="Site name",
        is_public=True,
    )
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "filter",
        lambda **_kwargs: _site_setting_query(None),
    )
    monkeypatch.setattr(
        site_settings.SiteSetting, "set_value", AsyncMock(return_value=setting)
    )
    monkeypatch.setattr(site_settings, "_validate_setting_value", AsyncMock())
    monkeypatch.setattr(site_settings, "_validate_storage_settings_update", AsyncMock())
    monkeypatch.setattr(site_settings.AuditLogService, "log", AsyncMock())

    result = await site_settings.update_setting(
        SimpleNamespace(),
        "site_name",
        SiteSettingUpdate(value="New name"),
        SimpleNamespace(id=uuid4()),
    )

    assert result["data"].key == "site_name"
    assert result["data"].value == "New name"


@pytest.mark.asyncio
async def test_bulk_update_equal_values_skip_audit_changes(monkeypatch):
    setting = SimpleNamespace(
        key="site_name",
        value="Clouisle",
        value_type="string",
        category="general",
        description="Site name",
        is_public=True,
    )
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "filter",
        lambda **_kwargs: _site_setting_query(setting),
    )
    monkeypatch.setattr(site_settings.SiteSetting, "set_value", AsyncMock())
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "get_all_by_category",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(site_settings, "_validate_setting_value", AsyncMock())
    monkeypatch.setattr(site_settings, "_validate_storage_settings_update", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(site_settings.AuditLogService, "log", audit)

    result = await site_settings.bulk_update_settings(
        SimpleNamespace(),
        SiteSettingBulkUpdate(settings={"site_name": "Clouisle"}),
        SimpleNamespace(id=uuid4()),
    )

    assert result["data"].settings == {}
    assert audit.await_args.kwargs["changes"] is None


@pytest.mark.asyncio
async def test_reset_settings_skips_integration_keys(monkeypatch):
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "filter",
        lambda **_kwargs: _site_setting_query(None),
    )
    monkeypatch.setattr(site_settings.SiteSetting, "set_value", AsyncMock())
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "get_all_by_category",
        AsyncMock(return_value={}),
    )
    audit = AsyncMock()
    monkeypatch.setattr(site_settings.AuditLogService, "log", audit)

    await site_settings.reset_settings(
        SimpleNamespace(), None, SimpleNamespace(id=uuid4())
    )

    assert audit.await_args.kwargs["metadata"]["reset_keys"]
    assert not any(
        site_settings._is_integration_setting(key)
        for key in audit.await_args.kwargs["metadata"]["reset_keys"]
    )


@pytest.mark.asyncio
async def test_reset_settings_category_with_equal_defaults_skips_changes(
    monkeypatch,
):
    category = "audit"

    def stored_setting(key):
        config = DEFAULT_SETTINGS[key]
        return SimpleNamespace(
            key=key,
            value=site_settings._setting_stored_str(config["value"], config["type"]),
            value_type=config["type"],
            category=config["category"],
            description=config["desc"],
            is_public=config["public"],
        )

    monkeypatch.setattr(
        site_settings.SiteSetting,
        "filter",
        lambda **kwargs: _site_setting_query(stored_setting(kwargs["key"])),
    )
    monkeypatch.setattr(site_settings.SiteSetting, "set_value", AsyncMock())
    monkeypatch.setattr(
        site_settings.SiteSetting,
        "get_all_by_category",
        AsyncMock(return_value={}),
    )
    audit = AsyncMock()
    monkeypatch.setattr(site_settings.AuditLogService, "log", audit)

    await site_settings.reset_settings(
        SimpleNamespace(), category, SimpleNamespace(id=uuid4())
    )

    assert audit.await_args.kwargs["changes"] is None
