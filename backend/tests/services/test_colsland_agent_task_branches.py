"""Branch matrices for Colsland document agent, mention and history tasks.

The existing suites cover the happy paths; these tests pin the remaining
defensive branches (invalid payloads, revoked access, retry/backoff states and
retention chunking) without changing production behavior.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from tortoise import Tortoise

from app.collab.mentions import DOCUMENT_FRAGMENT, MENTION_TAG
from app.collab.store import append_update
from app.core.timezone import now_utc
from app.models.agent import Agent, AgentStatus, AgentVisibility, Conversation, Message
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectDocument,
    ProjectDocumentAgentTask,
    ProjectDocumentMentionEvent,
    ProjectDocumentUpdateArchive,
    ProjectDocumentYUpdate,
    ProjectMember,
)
from app.models.im import ImMessage, ImMessageType
from app.models.notification import (
    Notification,
    NotificationLevel,
    NotificationSource,
    NotificationScope,
)
from app.models.site_setting import SiteSetting
from app.models.user import Team, TeamMember, User
from app.schemas.response import BusinessError, ResponseCode
from app.services import document_agent, im_service
from app.tasks import document_history
from app.tasks import document_mentions as mentions_task


@pytest_asyncio.fixture
async def db():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        yield
    finally:
        await Tortoise.close_connections()


async def _allow(*_args, **_kwargs):
    return SimpleNamespace(effective_role="editor")


async def _deny(*_args, **_kwargs):
    raise BusinessError(
        code=ResponseCode.PERMISSION_DENIED,
        msg_key="operation_not_permitted",
        status_code=403,
    )


# ---------------------------------------------------------------------------
# document_agent: pure helpers
# ---------------------------------------------------------------------------


def _block(block_id, block_type="paragraph", text="", **extra):
    block = {"id": block_id, "type": block_type, "text": text, "depth": 0}
    block.update(extra)
    return block


def test_context_reuses_a_supplied_index():
    by_id = {"p": _block("p")}
    context = document_agent.DocumentAgentContext(
        task_id=uuid4(),
        run_id=uuid4(),
        document_id=uuid4(),
        project_id=uuid4(),
        agent_id=uuid4(),
        initiator_id=None,
        title="doc",
        snapshot_update_id=None,
        snapshot_hash="h",
        blocks=[_block("p")],
        _by_id=by_id,
    )
    assert context._by_id is by_id


def test_node_text_matrix_covers_mentions_agent_blocks_and_fragments():
    doc = Doc()
    fragment = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    fragment.children.append(XmlText("frag"))
    assert document_agent._node_text(fragment) == "frag"

    labeled = XmlElement(MENTION_TAG, attributes={"label": "Alice"})
    fragment.children.append(labeled)
    plain = XmlElement(MENTION_TAG)
    fragment.children.append(plain)
    assert document_agent._node_text(labeled) == "@Alice"
    assert document_agent._node_text(plain) == "@"

    task_block = XmlElement(
        document_agent.DOCUMENT_AGENT_BLOCK_TYPE, attributes={"taskId": "t"}
    )
    fragment.children.append(task_block)
    assert document_agent._node_text(task_block) == ""

    paragraph = XmlElement("paragraph")
    fragment.children.append(paragraph)
    paragraph.children.append(XmlText("a"))
    paragraph.children.append(XmlText("b"))
    assert document_agent._node_text(paragraph) == "ab"
    assert document_agent._node_text(object()) == ""


def test_first_content_element_and_child_group_skip_non_blocks():
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    container = XmlElement("blockContainer")
    root.children.append(container)
    group = XmlElement("blockGroup")
    container.children.append(group)
    assert document_agent._first_content_element(container) is None
    assert document_agent._child_group(container).tag == "blockGroup"

    content = XmlElement("paragraph")
    container.children.append(content)
    assert document_agent._first_content_element(container).tag == "paragraph"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("image/png", "image"),
        ("audio/mpeg", None),
        ("video/mp4", None),
        ("application/pdf", "file"),
    ],
)
def test_media_kind_from_mime(value, expected):
    assert document_agent._media_kind_from_mime(value) == expected


def test_media_row_items_parses_strings_and_rejects_other_shapes():
    assert document_agent._media_row_items("") == []
    assert document_agent._media_row_items("not-json") == []
    assert document_agent._media_row_items("[]") == []
    assert document_agent._media_row_items('[{"kind": "image"}]') == [{"kind": "image"}]
    assert document_agent._media_row_items({"kind": "image"}) == []
    assert document_agent._media_row_items([{"kind": "image"}]) == [{"kind": "image"}]


def test_media_entry_requires_identity_and_derives_name_from_storage_key():
    assert document_agent._media_entry(index=0, kind="image", attributes={}) is None
    assert (
        document_agent._media_entry(index=0, kind="image", attributes={"url": "x"})
        is None
    )

    derived = document_agent._media_entry(
        index=0,
        kind="file",
        attributes={"url": "/files/a%20b.pdf"},
    )
    # The URL has no storage key and no asset id, so it is not attachable.
    assert derived is None

    named = document_agent._media_entry(
        index=1,
        kind="file",
        attributes={
            "assetId": "asset-1",
            "url": "/api/v1/upload/files/projects/2026/11/a%20b.pdf",
            "mime": "application/pdf",
        },
    )
    assert named == {
        "index": 1,
        "kind": "file",
        "asset_id": "asset-1",
        "storage_key": "projects/2026/11/a%20b.pdf",
        "url": "/api/v1/upload/files/projects/2026/11/a%20b.pdf",
        "name": "a b.pdf",
        "mime": "application/pdf",
    }

    empty_derived = document_agent._media_entry(
        index=0,
        kind="file",
        attributes={"url": "/api/v1/upload/files/a/b/c/"},
    )
    assert empty_derived is not None
    assert "name" not in empty_derived


def test_block_media_row_matrix_skips_unusable_items():
    assert document_agent._block_media("paragraph", {}) == []
    assert document_agent._block_media("image", {}) == []

    image = document_agent._block_media(
        "image", {"assetId": "asset-1", "name": "cover.png"}
    )
    assert image == [
        {"index": 0, "kind": "image", "asset_id": "asset-1", "name": "cover.png"}
    ]

    media = document_agent._block_media(
        "mediaRow",
        {
            "items": [
                "skip-me",
                {"kind": "video"},
                {"mime": "audio/mpeg"},
                {"mime": "image/png", "assetId": "asset-2"},
                {"kind": "file"},
                {"kind": "file", "assetId": "asset-3"},
            ]
        },
    )
    assert [entry["index"] for entry in media] == [0, 1]
    assert media[0]["kind"] == "image"
    assert media[1]["asset_id"] == "asset-3"


def test_blocks_from_yjs_ignores_non_blocks_and_missing_ids():
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    root.children.append(XmlText("ignored"))
    root.children.append(XmlElement("paragraph"))
    root.children.append(XmlElement("blockContainer"))
    empty = XmlElement("blockContainer", attributes={"id": "empty"})
    root.children.append(empty)
    empty.children.append(XmlElement("blockGroup"))
    nested = XmlElement("blockContainer", attributes={"id": "nested"})
    root.children.append(nested)
    group = XmlElement("blockGroup")
    nested.children.append(group)
    inner = XmlElement("blockContainer", attributes={"id": "inner"})
    group.children.append(inner)
    inner.children.append(XmlElement("heading", attributes={"level": "2"}))
    nested.children.append(XmlElement("heading", attributes={"level": "1"}))

    blocks = document_agent.blocks_from_yjs(doc.get_update())
    assert [block["id"] for block in blocks] == ["nested", "inner"]
    assert [block["depth"] for block in blocks] == [0, 1]
    assert [block["level"] for block in blocks] == [1, 2]


def test_json_block_text_ignores_invalid_items_and_supports_mentions():
    content = [
        "not-a-dict",
        {"type": "text", "text": "Hello "},
        {"type": "mention", "props": {"userId": "u1"}},
        {"type": "mention", "props": {}},
        {"type": "other"},
    ]
    assert document_agent._json_block_text(content) == "Hello @u1@"
    assert document_agent._json_block_text("nope") == ""


def test_blocks_from_json_skips_invalid_entries():
    content = [
        None,
        3,
        {"id": 1, "type": "paragraph"},
        {"id": "x", "type": None},
        {
            "id": "ok",
            "type": "paragraph",
            "content": [{"type": "text", "text": "body"}],
        },
    ]
    blocks = document_agent.blocks_from_json(content)
    assert [block["id"] for block in blocks] == ["ok"]
    assert blocks[0]["text"] == "body"


def test_media_summaries_skip_invalid_entries():
    assert document_agent._media_summaries({"media": "no"}) == []
    assert document_agent._media_summaries(
        {
            "media": [
                "not-a-dict",
                {"kind": ""},
                {"kind": "image", "index": "0", "name": "a.png", "mime": "image/png"},
                {"kind": "file", "index": 3},
            ]
        }
    ) == [
        {"index": 2, "kind": "image", "name": "a.png", "mime": "image/png"},
        {"index": 3, "kind": "file"},
    ]


def test_build_task_message_follow_up_variants():
    blocks = [
        _block("empty", text=""),
        _block("p", text="Body"),
        _block("q", text="Later"),
    ]
    unchanged = document_agent.build_task_message(
        instruction="  refine  ",
        title="",
        blocks=blocks,
        anchor_block_id=None,
        block_id="p",
        is_follow_up=True,
        snapshot_changed=False,
        previous_result="previous answer",
    )
    assert "same unchanged document snapshot" in unchanged
    assert "[Previous turn context]" in unchanged
    assert "Previous result:\nprevious answer" in unchanged
    assert "Document: (untitled)" in unchanged
    # Empty nearby blocks are skipped.
    assert "- [empty]" not in unchanged

    with_instruction = document_agent.build_task_message(
        instruction="more",
        title="Doc",
        blocks=blocks,
        anchor_block_id="missing",
        block_id="p",
        is_follow_up=True,
        snapshot_changed=True,
        previous_instruction="first instruction",
    )
    assert "snapshot has been refreshed" in with_instruction
    assert "Previous instruction: first instruction" in with_instruction
    assert "[Previous turn context]" in with_instruction


def test_doc_agent_task_count_walks_text_and_container_props():
    task_id = uuid4()
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    root.children.append(XmlText("ignored"))
    root.children.append(
        XmlElement("blockContainer", attributes={"taskId": str(task_id)})
    )
    agent_block = XmlElement(
        document_agent.DOCUMENT_AGENT_BLOCK_TYPE,
        attributes={"taskId": str(task_id)},
    )
    root.children.append(agent_block)
    other = XmlElement("paragraph")
    root.children.append(other)
    other.children.append(XmlText("x"))

    assert document_agent._doc_agent_task_count(doc, task_id) == 2
    assert document_agent.state_contains_agent_task(doc.get_update(), task_id) is True
    assert document_agent.state_contains_agent_task(doc.get_update(), uuid4()) is False


# ---------------------------------------------------------------------------
# document_agent: asynchronous branches
# ---------------------------------------------------------------------------


async def _agent_world():
    team = await Team.create(name=f"agent-{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Project")
    document = await ProjectDocument.create(project_id=project.id, title="Design")
    user = await User.create(
        username=f"u-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        hashed_password="x",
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
    task = await ProjectDocumentAgentTask.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        operation_id=uuid4(),
        mention_id=uuid4(),
        block_id="result-block",
        anchor_block_id="anchor",
        agent_id=agent.id,
        initiator_id=user.id,
        instruction="Summarize",
        state="submitted",
        snapshot_title="Design",
        snapshot_hash="0" * 64,
        snapshot_blocks=[
            _block("h1", "heading", "Intro", level=1),
            _block("p1", "paragraph", "Alpha beta", parent_id="h1"),
            _block("h2", "heading", "Details", level=1),
            _block("p2", "paragraph", "Gamma"),
        ],
        run_id=uuid4(),
    )
    return SimpleNamespace(
        team=team,
        project=project,
        document=document,
        user=user,
        agent=agent,
        conversation=conversation,
        task=task,
    )


def _context(world, **overrides):
    task = world.task
    values = dict(
        task_id=task.id,
        run_id=task.run_id,
        document_id=task.document_id,
        project_id=task.project_id,
        agent_id=task.agent_id,
        initiator_id=task.initiator_id,
        title="Design",
        snapshot_update_id=1,
        snapshot_hash="0" * 64,
        blocks=list(task.snapshot_blocks),
    )
    values.update(overrides)
    return document_agent.DocumentAgentContext(**values)


@pytest.mark.asyncio
async def test_reauthorize_fails_closed_for_each_revocation(db, monkeypatch):
    world = await _agent_world()
    from app.api.v1.colsland import access

    monkeypatch.setattr(access, "check_project_access", _allow)
    set_document_context = document_agent.set_document_context

    cases = []

    # Missing project.
    cases.append(_context(world, project_id=uuid4()))
    # Missing document in the project.
    cases.append(_context(world, document_id=uuid4()))
    # No initiator, and an initiator that no longer exists.
    cases.append(_context(world, initiator_id=None))
    cases.append(_context(world, initiator_id=uuid4()))
    # Inactive initiator.
    await User.filter(id=world.user.id).update(is_active=False)
    cases.append(_context(world))
    await User.filter(id=world.user.id).update(is_active=True)
    # Agent no longer linked to the project.
    await ProjectAgent.all().delete()
    cases.append(_context(world))

    for context in cases:
        set_document_context(context)
        try:
            result = await document_agent.execute_document_tool("document_outline", {})
        finally:
            set_document_context(None)
        assert "document_access_revoked" in result

    # BusinessError from the access check is also a revocation.
    monkeypatch.setattr(access, "check_project_access", _deny)
    context = _context(world)
    set_document_context(context)
    try:
        result = await document_agent.execute_document_tool("document_outline", {})
    finally:
        set_document_context(None)
    assert "document_access_revoked" in result

    # Unexpected failures are an unavailable scope, never stale content.
    await ProjectAgent.create(project_id=world.project.id, agent_id=world.agent.id)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(access, "check_project_access", _boom)
    set_document_context(context)
    try:
        result = await document_agent.execute_document_tool("document_outline", {})
    finally:
        set_document_context(None)
    assert "document_access_unavailable" in result


@pytest.mark.asyncio
async def test_execute_tool_guards_and_trimming_branches(db, monkeypatch):
    world = await _agent_world()
    from app.api.v1.colsland import access

    monkeypatch.setattr(access, "check_project_access", _allow)

    # No scope at all.
    document_agent.set_document_context(None)
    assert "document_context_unavailable" in await document_agent.execute_document_tool(
        "document_outline", {}
    )

    context = _context(world)
    document_agent.set_document_context(context)
    try:
        # Non-dict arguments degrade to an empty mapping.
        outline = await document_agent.execute_document_tool("document_outline", None)
        assert '"total_blocks": 4' in outline

        # Outline payload over the per-call cap is trimmed explicitly.
        big = _context(world)
        big.blocks = [
            _block(f"b{index}" + "i" * 300, text="x" * 160) for index in range(90)
        ]
        big._by_id = {}
        big.__post_init__()
        document_agent.set_document_context(big)
        trimmed = json.loads(
            await document_agent.execute_document_tool("document_outline", {})
        )
        assert trimmed["truncated"] is True
        assert len(trimmed["blocks"]) < 90
        assert (
            len(await document_agent.execute_document_tool("document_outline", {}))
            <= document_agent.MAX_CALL_CHARS
        )

        # Search payload is trimmed the same way.
        searches = _context(world)
        searches.blocks = [
            _block(f"s{index}" + "i" * 300, text="needle " + "y" * 150)
            for index in range(90)
        ]
        searches._by_id = {}
        searches.__post_init__()
        document_agent.set_document_context(searches)
        search = json.loads(
            await document_agent.execute_document_tool(
                "document_search", {"query": "needle"}
            )
        )
        assert search["truncated"] is True
        assert (
            len(
                await document_agent.execute_document_tool(
                    "document_search", {"query": "needle"}
                )
            )
            <= document_agent.MAX_CALL_CHARS
        )
    finally:
        document_agent.set_document_context(None)


@pytest.mark.asyncio
async def test_read_block_and_section_edge_branches(db, monkeypatch):
    world = await _agent_world()
    from app.api.v1.colsland import access

    monkeypatch.setattr(access, "check_project_access", _allow)

    context = _context(world)
    context.blocks = [
        _block("parent", text="Parent"),
        _block("child", text="Child", parent_id="parent", media=[{"kind": "image"}]),
        _block("plain", text="Plain child", parent_id="parent"),
        _block("other", text="Other", parent_id="somewhere"),
        _block("h1", "heading", "Heading", level=1),
        _block("long", text="z" * (document_agent.MAX_BLOCK_CHARS + 10)),
        _block("sub", "heading", "Sub", level=2),
        _block("h2", "heading", "Next", level=1),
    ]
    context._by_id = {}
    context.__post_init__()
    document_agent.set_document_context(context)
    try:
        payload = json.loads(
            await document_agent.execute_document_tool(
                "document_read_block", {"block_id": "parent", "include_children": True}
            )
        )
        assert [row["id"] for row in payload["children"]] == ["child", "plain"]
        assert payload["children"][0]["media"] == [{"index": 0, "kind": "image"}]
        assert "media" not in payload["children"][1]

        # A block id absent from both the index and the list.
        context._by_id["ghost"] = {"id": "ghost", "type": "heading", "level": 1}
        ghost = await document_agent.execute_document_tool(
            "document_read_section", {"block_id": "ghost"}
        )
        assert "block_not_found" in ghost

        missing = await document_agent.execute_document_tool(
            "document_read_section", {"block_id": "nope"}
        )
        assert "block_not_found" in missing

        section = json.loads(
            await document_agent.execute_document_tool(
                "document_read_section", {"block_id": "h1"}
            )
        )
        # The long block is truncated and the same-level heading ends the section.
        assert section["truncated"] is True
        assert [row["id"] for row in section["blocks"]] == ["h1", "long", "sub"]
    finally:
        document_agent.set_document_context(None)


@pytest.mark.asyncio
async def test_load_context_link_failure_and_conversation_absence(db):
    world = await _agent_world()
    await ProjectDocumentAgentTask.filter(id=world.task.id).update(run_id=None)

    context = await document_agent.load_document_context(
        {"document_task_id": str(world.task.id), "run_id": str(uuid4())}
    )
    assert context is not None
    row = await ProjectDocumentAgentTask.get(id=world.task.id)
    assert row.conversation_id is None

    # A second run id cannot take over the now-linked task.
    assert (
        await document_agent.load_document_context(
            {"document_task_id": str(world.task.id), "run_id": str(uuid4())}
        )
        is None
    )


@pytest.mark.asyncio
async def test_resolve_agent_result_blocks_skips_unresolvable_tasks(db):
    world = await _agent_world()
    run = await AgentRun.create(
        agent_id=world.agent.id,
        user_id=world.user.id,
        conversation_id=world.conversation.id,
        mode=AgentRunMode.SEND,
        status=AgentRunStatus.COMPLETED,
    )
    await ProjectDocumentAgentTask.filter(id=world.task.id).update(
        run_id=run.id, result_text=None
    )
    blocks = [
        _block("body"),
        _block(
            "missing-text",
            document_agent.DOCUMENT_AGENT_BLOCK_TYPE,
            task_id=str(world.task.id),
        ),
        _block("bad-id", document_agent.DOCUMENT_AGENT_BLOCK_TYPE, task_id="bad"),
    ]

    resolved = await document_agent.resolve_agent_result_blocks(
        blocks, document_id=world.document.id, project_id=world.project.id
    )
    # No result text and no canonical message -> the task block is dropped,
    # while ordinary blocks are preserved.
    assert [block["id"] for block in resolved] == ["body"]

    await ProjectDocumentAgentTask.filter(id=world.task.id).update(state="submitted")
    assert (
        await document_agent.resolve_agent_result_blocks(
            [
                _block(
                    "x",
                    document_agent.DOCUMENT_AGENT_BLOCK_TYPE,
                    task_id=str(world.task.id),
                )
            ],
            document_id=uuid4(),
            project_id=world.project.id,
        )
        == []
    )


@pytest.mark.asyncio
async def test_store_document_task_result_guards(db):
    world = await _agent_world()
    message = await Message.create(
        conversation=world.conversation, role="assistant", content="answer"
    )

    await document_agent.store_document_task_result({}, message.id)
    await document_agent.store_document_task_result(
        {"document_task_id": "bad", "run_id": str(world.task.run_id)}, message.id
    )
    await document_agent.store_document_task_result(
        {"document_task_id": str(uuid4()), "run_id": str(world.task.run_id)},
        message.id,
    )
    await document_agent.store_document_task_result(
        {"document_task_id": str(world.task.id), "run_id": str(uuid4())},
        message.id,
    )
    await document_agent.store_document_task_result(
        {"document_task_id": str(world.task.id), "run_id": str(world.task.run_id)},
        uuid4(),
    )

    task = await ProjectDocumentAgentTask.get(id=world.task.id)
    assert task.result_text is None

    await document_agent.store_document_task_result(
        {"document_task_id": str(world.task.id), "run_id": str(world.task.run_id)},
        message.id,
    )
    task = await ProjectDocumentAgentTask.get(id=world.task.id)
    assert task.result_text == "answer"


# ---------------------------------------------------------------------------
# document_history: loop, empty retention and chunking
# ---------------------------------------------------------------------------


def test_history_event_loop_reuses_open_and_replaces_closed_loops():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        assert document_history._get_event_loop() is loop
        loop.close()
        replacement = document_history._get_event_loop()
        assert replacement is not loop
        assert replacement.is_closed() is False
    finally:
        current = asyncio.get_event_loop_policy().get_event_loop()
        if not current.is_closed():
            current.close()
        asyncio.set_event_loop(None)


def test_history_segment_payload_handles_optional_fields():
    rows = [
        SimpleNamespace(
            id=1,
            author_id=None,
            source="local",
            client_id=None,
            client_ids=None,
            update_hash=None,
            operation_id=None,
            operation_conflict=False,
            operation_group_id=None,
            byte_size=2,
            created_at=now_utc(),
            update=b"ab",
        )
    ]
    payload = document_history._segment_payload(rows)
    import gzip

    line = gzip.decompress(payload).decode("utf-8")
    decoded = json.loads(line)
    assert decoded["author_id"] is None
    assert decoded["client_ids"] == []
    assert decoded["operation_id"] is None
    assert decoded["operation_group_id"] is None


@pytest.mark.asyncio
async def test_history_retention_empty_and_failed_checkpoints(db, monkeypatch):
    result = await document_history._archive_document_history()
    assert result["documents"] == 0

    team = await Team.create(name=f"h-{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="P")
    document = await ProjectDocument.create(project_id=project.id, title="D")
    doc = Doc()
    doc.get(DOCUMENT_FRAGMENT, type=XmlFragment).children.append(
        XmlElement("paragraph")
    )
    await append_update(document.id, doc.get_update())
    await ProjectDocumentYUpdate.filter(document_id=document.id).update(
        created_at=now_utc() - timedelta(days=400)
    )
    await SiteSetting.set_value(
        "document_history_retention_days", 365, value_type="int"
    )
    await SiteSetting.set_value(
        "document_history_archive_enabled", False, value_type="bool"
    )

    import app.collab.store as collab_store

    async def _no_checkpoint(*_args, **_kwargs):
        return None

    monkeypatch.setattr(collab_store, "create_checkpoint", _no_checkpoint)
    result = await document_history._archive_document_history()
    assert result["documents"] == 0
    assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 1


@pytest.mark.asyncio
async def test_history_retention_chunk_loop_and_existing_archive(db, monkeypatch):
    team = await Team.create(name=f"h-{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="P")
    document = await ProjectDocument.create(project_id=project.id, title="D")
    doc = Doc()
    fragment = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    fragment.children.append(XmlElement("paragraph"))
    for _ in range(2):
        fragment.children.append(XmlElement("paragraph"))
        await append_update(document.id, doc.get_update())
    rows = await ProjectDocumentYUpdate.filter(document_id=document.id).order_by("id")
    assert len(rows) == 2
    # Seed an archive covering the first chunk so it is not written twice.
    await ProjectDocumentUpdateArchive.create(
        document_id=document.id,
        from_update_id=rows[0].id,
        to_update_id=rows[0].id,
        storage_key="existing",
        size_bytes=1,
        row_count=1,
    )
    await ProjectDocumentYUpdate.filter(document_id=document.id).update(
        created_at=now_utc() - timedelta(days=400)
    )
    await SiteSetting.set_value(
        "document_history_retention_days", 365, value_type="int"
    )
    await SiteSetting.set_value(
        "document_history_archive_enabled", True, value_type="bool"
    )

    monkeypatch.setattr(document_history, "ARCHIVE_CHUNK_ROWS", 1)

    saved = []

    class _Storage:
        async def save(self, key, payload, content_type):
            saved.append((key, content_type))

    async def _storage(_root):
        return _Storage()

    monkeypatch.setattr(
        "app.services.upload_storage.get_upload_storage_backend", _storage
    )

    result = await document_history._archive_document_history()
    assert result["deleted"] == 2
    # First chunk reused the pre-existing archive; the second was written.
    assert result["archived"] == 1
    assert len(saved) == 1
    assert await ProjectDocumentYUpdate.filter(document_id=document.id).count() == 0

    # A checkpoint with no covered rows breaks the loop without deleting.
    assert result["documents"] == 1


# ---------------------------------------------------------------------------
# document_mentions: claim, recipient and copy branches
# ---------------------------------------------------------------------------


def test_mentions_event_loop_reuses_open_and_replaces_closed_loops():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        assert mentions_task._get_event_loop() is loop
        loop.close()
        replacement = mentions_task._get_event_loop()
        assert replacement is not loop
        assert replacement.is_closed() is False
    finally:
        current = asyncio.get_event_loop_policy().get_event_loop()
        if not current.is_closed():
            current.close()
        asyncio.set_event_loop(None)


@pytest.mark.asyncio
async def test_postgres_claim_returns_returned_ids(monkeypatch):
    expected = uuid4()

    class _Connection:
        class capabilities:
            dialect = "postgres"

        async def execute_query_dict(self, sql, params):
            assert "FOR UPDATE SKIP LOCKED" in sql
            assert len(params) == 3
            return [{"id": expected}]

    monkeypatch.setattr(
        Tortoise, "get_connection", staticmethod(lambda _alias="default": _Connection())
    )
    assert await mentions_task._claim_due_events(5) == [expected]


async def _mention_world(
    *, active=True, document_deleted=False, member=True, seed_mention=True
):
    team = await Team.create(name=f"m-{uuid4().hex[:8]}")
    recipient = await User.create(
        username=f"r-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_active=active,
        is_superuser=True,
    )
    await TeamMember.create(team_id=team.id, user_id=recipient.id, role="member")
    project = await Project.create(team_id=team.id, name="Launch")
    if member:
        await ProjectMember.create(
            project_id=project.id, user_id=recipient.id, role="viewer"
        )
    document = await ProjectDocument.create(
        project_id=project.id,
        title="Secret",
        deleted_at=now_utc() if document_deleted else None,
    )
    mention_id = uuid4()
    if seed_mention:
        await _seed_mention_state(document.id, mention_id, recipient.id)
    event = await ProjectDocumentMentionEvent.create(
        document_id=document.id,
        project_id=project.id,
        team_id=team.id,
        mention_id=mention_id,
        operation_id=uuid4(),
        update_hash="a" * 64,
        actor_id=None,
        recipient_id=recipient.id,
        through_update_id=1,
        status=mentions_task.EVENT_STATUS_PENDING,
        attempts=0,
        next_attempt_at=now_utc(),
    )
    return SimpleNamespace(
        team=team,
        recipient=recipient,
        project=project,
        document=document,
        event=event,
    )


async def _seed_mention_state(document_id, mention_id, recipient_id):
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    container = XmlElement("blockContainer")
    root.children.append(container)
    paragraph = XmlElement("paragraph")
    container.children.append(paragraph)
    paragraph.children.append(XmlText("before "))
    paragraph.children.append(
        XmlElement(
            MENTION_TAG,
            attributes={
                "mentionId": str(mention_id),
                "userId": str(recipient_id),
                "label": "recipient",
            },
        )
    )
    await append_update(document_id, doc.get_update())


@pytest.mark.asyncio
async def test_recipient_can_read_rejects_ineligible_states(db, monkeypatch):
    monkeypatch.setattr(mentions_task, "check_project_access", _allow)

    world = await _mention_world()
    assert await mentions_task._recipient_can_read(world.event, world.recipient)

    inactive = await User.create(
        username=f"i-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        hashed_password="x",
        is_active=False,
    )
    assert not await mentions_task._recipient_can_read(world.event, inactive)

    # Unknown project.
    assert not await mentions_task._recipient_can_read(
        SimpleNamespace(
            project_id=uuid4(),
            team_id=world.team.id,
            document_id=world.document.id,
            recipient_id=world.recipient.id,
        ),
        world.recipient,
    )
    # Team mismatch.
    assert not await mentions_task._recipient_can_read(
        SimpleNamespace(
            project_id=world.project.id,
            team_id=uuid4(),
            document_id=world.document.id,
            recipient_id=world.recipient.id,
        ),
        world.recipient,
    )
    # Deleted document.
    await ProjectDocument.filter(id=world.document.id).update(deleted_at=now_utc())
    assert not await mentions_task._recipient_can_read(world.event, world.recipient)
    await ProjectDocument.filter(id=world.document.id).update(deleted_at=None)

    # Removed team membership.
    await TeamMember.filter(team_id=world.team.id).delete()
    assert not await mentions_task._recipient_can_read(world.event, world.recipient)

    # Removed project membership.
    await TeamMember.create(
        team_id=world.team.id, user_id=world.recipient.id, role="member"
    )
    await ProjectMember.filter(project_id=world.project.id).delete()
    assert not await mentions_task._recipient_can_read(world.event, world.recipient)

    # Access check failure.
    await ProjectMember.create(
        project_id=world.project.id, user_id=world.recipient.id, role="viewer"
    )
    monkeypatch.setattr(mentions_task, "check_project_access", _deny)
    assert not await mentions_task._recipient_can_read(world.event, world.recipient)


@pytest.mark.asyncio
async def test_reschedule_event_state_matrix(db):
    world = await _mention_world(seed_mention=False)
    event = world.event

    # Missing row is a no-op.
    await mentions_task._reschedule_event(uuid4())

    # Terminal rows are never resurrected.
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=mentions_task.EVENT_STATUS_DELIVERED
    )
    await mentions_task._reschedule_event(event.id)
    assert (
        await ProjectDocumentMentionEvent.get(id=event.id)
    ).status == mentions_task.EVENT_STATUS_DELIVERED

    # A committed notification is only waiting for the side-effect refresh.
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=mentions_task.EVENT_STATUS_PROCESSING,
        attempts=1,
        notification_id=uuid4(),
    )
    await mentions_task._reschedule_event(event.id)
    assert (
        await ProjectDocumentMentionEvent.get(id=event.id)
    ).status == mentions_task.EVENT_STATUS_DISPATCHING

    # Exhausted attempts fail permanently.
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=mentions_task.EVENT_STATUS_PROCESSING,
        attempts=mentions_task.MENTION_EVENT_MAX_ATTEMPTS,
        notification_id=None,
    )
    await mentions_task._reschedule_event(event.id)
    row = await ProjectDocumentMentionEvent.get(id=event.id)
    assert row.status == mentions_task.EVENT_STATUS_FAILED

    # A normal failure goes back to pending with bounded backoff.
    await ProjectDocumentMentionEvent.filter(id=event.id).update(
        status=mentions_task.EVENT_STATUS_PROCESSING,
        attempts=0,
        notification_id=None,
    )
    await mentions_task._reschedule_event(event.id)
    assert (
        await ProjectDocumentMentionEvent.get(id=event.id)
    ).status == mentions_task.EVENT_STATUS_PENDING


@pytest.mark.asyncio
async def test_mention_copy_falls_back_for_missing_document_and_actor(db):
    world = await _mention_world(seed_mention=False)
    recipient = world.recipient

    title, content, data = await mentions_task._mention_notification_copy(
        world.event, recipient
    )
    assert data["document_title"] == "Secret"
    assert data["actor_username"]
    assert data["project_name"] == "Launch"

    # Document title without an excerpt uses the where-copy.
    _, where_content, _ = await mentions_task._mention_notification_copy(
        SimpleNamespace(
            document_id=world.document.id,
            project_id=world.project.id,
            team_id=world.team.id,
            mention_id=world.event.mention_id,
            operation_id=world.event.operation_id,
            actor_id=None,
            excerpt="",
        ),
        recipient,
    )
    assert where_content

    # A vanished document falls back to the generic copy.
    _, generic_content, generic_data = await mentions_task._mention_notification_copy(
        SimpleNamespace(
            document_id=uuid4(),
            project_id=world.project.id,
            team_id=world.team.id,
            mention_id=world.event.mention_id,
            operation_id=world.event.operation_id,
            actor_id=None,
            excerpt="text",
        ),
        recipient,
    )
    assert generic_content
    assert generic_data["document_title"] == ""


@pytest.mark.asyncio
async def test_deliver_event_missing_terminal_and_exhausted(db):
    assert await mentions_task._deliver_event(uuid4()) == "missing"

    world = await _mention_world(seed_mention=False)
    await ProjectDocumentMentionEvent.filter(id=world.event.id).update(
        status=mentions_task.EVENT_STATUS_DELIVERED
    )
    assert await mentions_task._deliver_event(world.event.id) == "skipped"

    second = await _mention_world(seed_mention=False)
    await ProjectDocumentMentionEvent.filter(id=second.event.id).update(
        attempts=mentions_task.MENTION_EVENT_MAX_ATTEMPTS + 1,
        notification_id=None,
    )
    assert await mentions_task._deliver_event(second.event.id) == "failed"
    assert (
        await ProjectDocumentMentionEvent.get(id=second.event.id)
    ).status == mentions_task.EVENT_STATUS_FAILED


@pytest.mark.asyncio
async def test_deliver_event_cancels_when_recipient_disappears(db, monkeypatch):
    world = await _mention_world(seed_mention=False)

    class _MissingRecipientQuery:
        def prefetch_related(self, *_args):
            return self

        async def first(self):
            return None

    class _MissingRecipientUser:
        @staticmethod
        def filter(**_kwargs):
            return _MissingRecipientQuery()

    monkeypatch.setattr(mentions_task, "User", _MissingRecipientUser)
    assert await mentions_task._deliver_event(world.event.id) == "cancelled"
    assert (
        await ProjectDocumentMentionEvent.get(id=world.event.id)
    ).status == mentions_task.EVENT_STATUS_CANCELLED


@pytest.mark.asyncio
async def test_deliver_event_reuses_committed_notification(db, monkeypatch):
    world = await _mention_world()
    notification_id = mentions_task.mention_notification_id(world.event)
    await Notification.create(
        id=notification_id,
        scope=NotificationScope.USER,
        team_id=world.team.id,
        user_id=world.recipient.id,
        type="document_mention",
        source=NotificationSource.BIZ,
        title="Existing",
        content="Existing content",
        level=NotificationLevel.MEDIUM,
        data={},
    )
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        im_service,
        "refresh_system_message_side_effects",
        AsyncMock(return_value=True),
    )
    outcome = await mentions_task._deliver_event(world.event.id)
    assert outcome == "delivered"
    assert await Notification.filter(id=notification_id).count() == 1
    delivered = await ProjectDocumentMentionEvent.get(id=world.event.id)
    assert delivered.status == mentions_task.EVENT_STATUS_DELIVERED
    assert delivered.notification_id == notification_id


@pytest.mark.asyncio
async def test_deliver_event_keeps_current_excerpt(db, monkeypatch):
    from unittest.mock import AsyncMock

    world = await _mention_world()
    await ProjectDocumentMentionEvent.filter(id=world.event.id).update(
        excerpt="before @recipient"
    )
    monkeypatch.setattr(
        im_service,
        "refresh_system_message_side_effects",
        AsyncMock(return_value=True),
    )
    assert await mentions_task._deliver_event(world.event.id) == "delivered"
    event = await ProjectDocumentMentionEvent.get(id=world.event.id)
    assert event.excerpt == "before @recipient"


@pytest.mark.asyncio
async def test_deliver_event_committed_rows_can_retry_or_fall_through(db, monkeypatch):
    from unittest.mock import AsyncMock

    world = await _mention_world()
    conversation = await im_service.get_or_create_system_conversation(
        world.team.id, world.recipient.id
    )
    client_msg_id = mentions_task.mention_message_client_msg_id(world.event)
    message = await ImMessage.create(
        conversation_id=conversation.id,
        sender_id=None,
        client_msg_id=client_msg_id,
        seq=1,
        msg_type=ImMessageType.SYSTEM_NOTICE,
        content="persisted",
    )
    notification = await Notification.create(
        id=mentions_task.mention_notification_id(world.event),
        scope=NotificationScope.USER,
        team_id=world.team.id,
        user_id=world.recipient.id,
        type="document_mention",
        source=NotificationSource.BIZ,
        title="Existing",
        content="Existing content",
        level=NotificationLevel.MEDIUM,
        data={},
    )
    await ProjectDocumentMentionEvent.filter(id=world.event.id).update(
        status=mentions_task.EVENT_STATUS_PROCESSING,
        attempts=0,
        notification_id=notification.id,
    )
    monkeypatch.setattr(
        im_service,
        "refresh_system_message_side_effects",
        AsyncMock(return_value=False),
    )
    # Committed rows but an unhealthy cache refresh below the retry budget.
    assert await mentions_task._deliver_event(world.event.id) == "retried"
    assert message.id

    # A committed notification id whose derived rows are missing falls through
    # to the transaction and creates the missing rows once.
    second = await _mention_world()
    await ProjectDocumentMentionEvent.filter(id=second.event.id).update(
        status=mentions_task.EVENT_STATUS_PROCESSING,
        notification_id=uuid4(),
    )
    monkeypatch.setattr(
        im_service,
        "refresh_system_message_side_effects",
        AsyncMock(return_value=True),
    )
    assert await mentions_task._deliver_event(second.event.id) == "delivered"
    assert (
        await ImMessage.filter(
            client_msg_id=mentions_task.mention_message_client_msg_id(second.event)
        ).count()
        == 1
    )


@pytest.mark.asyncio
async def test_deliver_due_counts_unknown_outcomes(monkeypatch):
    claimed = [uuid4()]

    async def _claim(_limit):
        return claimed

    async def _deliver(_event_id):
        return "mystery"

    monkeypatch.setattr(mentions_task, "_claim_due_events", _claim)
    monkeypatch.setattr(mentions_task, "_deliver_event", _deliver)
    result = await mentions_task._deliver_due_mention_events()
    assert result == {
        "claimed": 1,
        "delivered": 0,
        "cancelled": 0,
        "failed": 0,
        "retried": 0,
        "skipped": 0,
    }
