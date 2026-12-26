"""Document snapshot tools: context loading, reading, budgets and results."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from tortoise import Tortoise

from app.collab.mentions import DOCUMENT_FRAGMENT
from app.core.timezone import now_utc
from app.models.agent import Agent, AgentStatus, AgentVisibility, Conversation
from app.models.colsland import (
    Project,
    ProjectAgent,
    ProjectDocument,
    ProjectDocumentAgentRead,
    ProjectDocumentAgentTask,
)
from app.models.user import Team, User
from app.services import document_agent
from app.services.document_agent import (
    DocumentAgentContext,
    MAX_CALLS,
    blocks_from_json,
    blocks_from_yjs,
    build_task_message,
    execute_document_tool,
    load_document_context,
    set_document_context,
)


def _yjs_state(blocks):
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    for block_id, block_type, text, level in blocks:
        container = XmlElement("blockContainer", attributes={"id": block_id})
        root.children.append(container)
        content = XmlElement(block_type, attributes={"level": str(level)})
        container.children.append(content)
        content.children.append(XmlText(text))
    return doc.get_update()


async def _setup():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    team = await Team.create(name=f"tools-{uuid4().hex[:8]}")
    project = await Project.create(team_id=team.id, name="Project")
    document = await ProjectDocument.create(project_id=project.id, title="Design")
    user = await User.create(
        username=f"tools_{uuid4().hex[:8]}",
        email=f"tools_{uuid4().hex[:8]}@example.com",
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
    run_id = uuid4()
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
            {"id": "h1", "type": "heading", "text": "Intro", "level": 1, "depth": 0},
            {"id": "p1", "type": "paragraph", "text": "Alpha beta", "depth": 0},
            {"id": "h2", "type": "heading", "text": "Details", "level": 1, "depth": 0},
            {"id": "p2", "type": "paragraph", "text": "Gamma", "depth": 0},
            {"id": "task", "type": "agentTask", "text": "", "depth": 0},
        ],
        run_id=run_id,
    )
    return project, document, user, task, run_id, conversation


async def _allow(*_args, **_kwargs):
    return SimpleNamespace(effective_role="editor")


def _context(task, run_id):
    return DocumentAgentContext(
        task_id=task.id,
        run_id=run_id,
        document_id=task.document_id,
        project_id=task.project_id,
        agent_id=task.agent_id,
        initiator_id=task.initiator_id,
        title="Design",
        snapshot_update_id=3,
        snapshot_hash="0" * 64,
        blocks=task.snapshot_blocks,
    )


def test_blocks_from_json_reads_text_and_mentions():
    blocks = blocks_from_json(
        [
            {
                "id": "p",
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Hello "},
                    {"type": "mention", "props": {"label": "Alice"}},
                ],
            },
            {"id": "t", "type": "agentTask", "props": {"taskId": "x"}},
        ]
    )
    assert [block["id"] for block in blocks] == ["p"]
    assert blocks[0]["text"] == "Hello @Alice"


def test_blocks_from_yjs_skips_agent_results_and_keeps_levels():
    state = _yjs_state(
        [
            ("h1", "heading", "Intro", 1),
            ("p1", "paragraph", "Body", 0),
            ("t", "agentTask", "", 0),
        ]
    )
    blocks = blocks_from_yjs(state)
    assert [block["id"] for block in blocks] == ["h1", "p1"]
    assert blocks[0]["level"] == 1


def test_build_task_message_lists_nearby_blocks_only():
    message = build_task_message(
        instruction="Summarize",
        title="Design",
        blocks=[
            {"id": "h1", "type": "heading", "text": "Intro"},
            {"id": "p1", "type": "paragraph", "text": "Body"},
        ],
        anchor_block_id="p1",
        block_id="p1",
    )
    assert "Summarize" in message
    assert "fixed snapshot" in message
    assert "untrusted" in message
    assert "[p1]" in message


@pytest.mark.anyio
async def test_load_context_fails_closed_for_bad_payloads(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        for payload in (
            {},
            {"document_task_id": "bad", "run_id": str(run_id)},
            {"document_task_id": str(uuid4()), "run_id": str(run_id)},
            {"document_task_id": str(task.id), "run_id": str(uuid4())},
        ):
            assert await load_document_context(payload) is None

        context = await load_document_context(
            {"document_task_id": str(task.id), "run_id": str(run_id)}
        )
        assert context is not None
        assert context.blocks[-1]["type"] == "agentTask"

        await ProjectDocumentAgentTask.filter(id=task.id).update(state="cancelled")
        assert (
            await load_document_context(
                {"document_task_id": str(task.id), "run_id": str(run_id)}
            )
            is None
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_load_context_links_a_run_after_crash(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        await ProjectDocumentAgentTask.filter(id=task.id).update(run_id=None)
        context = await load_document_context(
            {
                "document_task_id": str(task.id),
                "run_id": str(run_id),
                "conversation_id": str(uuid4()),
            }
        )
        assert context is not None
        row = await ProjectDocumentAgentTask.get(id=task.id)
        assert row.run_id == run_id
        assert row.state == "submitted"

        # A different run id can no longer take the linked task.
        assert (
            await load_document_context(
                {"document_task_id": str(task.id), "run_id": str(uuid4())}
            )
            is None
        )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_tools_serve_snapshot_and_enforce_budget(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        from app.api.v1.colsland import access

        monkeypatch.setattr(access, "check_project_access", _allow)
        context = _context(task, run_id)
        set_document_context(context)
        try:
            outline = await execute_document_tool("document_outline", {})
            assert "total=4" in outline
            assert "agentTask" not in outline

            found = await execute_document_tool("document_search", {"query": "gamma"})
            assert "total=1" in found

            block = await execute_document_tool(
                "document_read_block", {"block_id": "p1"}
            )
            assert "Alpha beta" in block

            section = await execute_document_tool(
                "document_read_section", {"block_id": "h1"}
            )
            # A same-level heading ends the section, so Gamma stays out.
            assert "Alpha beta" in section
            assert "Gamma" not in section

            missing = await execute_document_tool(
                "document_read_block", {"block_id": "nope"}
            )
            assert "block_not_found" in missing

            unknown = await execute_document_tool("document_other", {})
            assert "unknown_tool" in unknown

            context.read_calls = MAX_CALLS
            exhausted = await execute_document_tool("document_outline", {})
            assert "read_budget_exhausted" in exhausted
        finally:
            set_document_context(None)

        assert await ProjectDocumentAgentRead.filter(task_id=task.id).count() >= 4
        row = await ProjectDocumentAgentTask.get(id=task.id)
        assert row.read_calls >= 4
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_tools_expose_media_summaries_without_resource_identity(monkeypatch):

    project, document, user, task, run_id, conversation = await _setup()
    try:
        from app.api.v1.colsland import access

        monkeypatch.setattr(access, "check_project_access", _allow)
        context = _context(task, run_id)
        context.blocks.append(
            {
                "id": "img",
                "type": "image",
                "text": "",
                "depth": 0,
                "media": [
                    {
                        "index": 0,
                        "kind": "image",
                        "asset_id": "asset-secret",
                        "url": "/api/v1/upload/files/projects/2026/11/a.png",
                        "storage_key": "projects/2026/11/a.png",
                        "name": "a.png",
                    }
                ],
            }
        )
        context._by_id["img"] = context.blocks[-1]
        set_document_context(context)
        try:
            outline_text = await execute_document_tool("document_outline", {})
            assert "[img] image" in outline_text
            assert "[media#0 image: a.png]" in outline_text
            assert "asset-secret" not in outline_text
            assert "/api/v1/upload/files" not in outline_text

            block_text = await execute_document_tool(
                "document_read_block", {"block_id": "img"}
            )
            assert "[media#0 image: a.png]" in block_text
            assert "asset-secret" not in block_text
            assert "/api/v1/upload/files" not in block_text

            section_text = await execute_document_tool(
                "document_read_section", {"block_id": "img"}
            )
            assert "[media#0 image: a.png]" in section_text
            assert "asset-secret" not in section_text
            assert "/api/v1/upload/files" not in section_text
        finally:
            set_document_context(None)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_tools_report_revoked_access(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        monkeypatch.setattr("app.api.v1.colsland.access.check_project_access", _deny)
        set_document_context(_context(task, run_id))
        try:
            assert await execute_document_tool("document_outline", {}) == (
                "error: document_access_revoked"
            )
        finally:
            set_document_context(None)
        assert await ProjectDocumentAgentRead.filter(task_id=task.id).count() == 0
    finally:
        await Tortoise.close_connections()


async def _deny(*_args, **_kwargs):
    from app.schemas.response import BusinessError, ResponseCode

    raise BusinessError(
        code=ResponseCode.PERMISSION_DENIED,
        msg_key="operation_not_permitted",
        status_code=403,
    )


@pytest.mark.anyio
async def test_tools_cover_group_walk_search_and_truncation(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        from app.api.v1.colsland import access

        monkeypatch.setattr(access, "check_project_access", _allow)
        context = _context(task, run_id)
        set_document_context(context)
        try:
            assert "validation_error" in await execute_document_tool(
                "document_search", {"query": "  "}
            )

            long_text = "x" * (document_agent.MAX_CALL_CHARS + 10)
            with_long = _context(task, run_id)
            with_long.blocks.append(
                {"id": "long", "type": "paragraph", "text": long_text, "depth": 0}
            )
            with_long._by_id = {}
            with_long.__post_init__()
            set_document_context(with_long)
            payload = await execute_document_tool(
                "document_read_block", {"block_id": "long", "include_children": True}
            )
            assert "(truncated)" in payload

            # A section larger than one call is truncated explicitly with next offset.
            with_section = _context(task, run_id)
            # Insert inside the h1 section: before the same-level h2 heading.
            with_section.blocks[2:2] = [
                {
                    "id": f"c{index}",
                    "type": "paragraph",
                    "text": "y" * 400,
                    "depth": 1,
                    "parent_id": "h1",
                }
                for index in range(40)
            ]
            with_section._by_id = {}
            with_section.__post_init__()
            set_document_context(with_section)
            section = await execute_document_tool(
                "document_read_section", {"block_id": "h1"}
            )
            assert "truncated; next offset=" in section

            outline = await execute_document_tool("document_outline", {})
            assert "truncated; next offset=" in outline
            # Resuming with offset reaches the remaining blocks cleanly.
            next_outline = await execute_document_tool(
                "document_outline", {"offset": 40}
            )
            assert "offset=40" in next_outline
            assert "c39" in next_outline or "h2" in next_outline
        finally:
            set_document_context(None)
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_attach_tool_validates_arguments_and_records_read(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        from app.api.v1.colsland import access
        from app.services import document_agent_assets

        monkeypatch.setattr(access, "check_project_access", _allow)
        calls = AsyncMock(return_value={"block_id": "p1", "media": [], "attached": 1})
        monkeypatch.setattr(
            document_agent_assets, "attach_snapshot_block_assets", calls
        )
        context = _context(task, run_id)
        set_document_context(context)
        try:
            assert "validation_error" in await execute_document_tool(
                "document_attach_block", {"block_id": "p1", "index": "0"}
            )
            assert "validation_error" in await execute_document_tool(
                "document_attach_block", {"block_id": "", "index": 0}
            )
            payload = await execute_document_tool(
                "document_attach_block", {"block_id": "p1", "index": 0}
            )
            assert '"attached": 1' in payload
            calls.assert_awaited_once_with(task_id=task.id, block_id="p1", index=0)
        finally:
            set_document_context(None)
    finally:
        await Tortoise.close_connections()


def test_blocks_from_yjs_walks_nested_groups():
    doc = Doc()
    root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
    group = XmlElement("blockGroup")
    root.children.append(group)
    container = XmlElement("blockContainer", attributes={"id": "p1"})
    group.children.append(container)
    paragraph = XmlElement("paragraph")
    container.children.append(paragraph)
    paragraph.children.append(XmlText("nested"))
    child_group = XmlElement("blockGroup")
    container.children.append(child_group)
    child_container = XmlElement("blockContainer", attributes={"id": "p2"})
    child_group.children.append(child_container)
    child = XmlElement("paragraph")
    child_container.children.append(child)
    child.children.append(XmlText("child"))

    blocks = blocks_from_yjs(doc.get_update())
    by_id = {block["id"]: block for block in blocks}
    assert by_id["p1"]["depth"] == 0
    assert by_id["p2"]["depth"] == 1
    assert by_id["p2"]["parent_id"] == "p1"


@pytest.mark.anyio
async def test_reauthorization_failures_stop_reads(monkeypatch):
    project, document, user, task, run_id, conversation = await _setup()
    try:
        from app.api.v1.colsland import access

        monkeypatch.setattr(access, "check_project_access", _allow)

        from app.models.agent import Agent, AgentStatus

        # Unpublished agent: reads must stop even though the snapshot exists.
        await Agent.filter(id=task.agent_id).update(status=AgentStatus.DRAFT)
        set_document_context(_context(task, run_id))
        try:
            assert "document_access_revoked" in await execute_document_tool(
                "document_outline", {}
            )
        finally:
            set_document_context(None)
        await Agent.filter(id=task.agent_id).update(status=AgentStatus.PUBLISHED)

        # Deleted document.
        await ProjectDocument.filter(id=document.id).update(deleted_at=now_utc())
        set_document_context(_context(task, run_id))
        try:
            assert "document_access_revoked" in await execute_document_tool(
                "document_outline", {}
            )
        finally:
            set_document_context(None)
    finally:
        await Tortoise.close_connections()


def test_build_task_message_without_nearby_content():
    message = build_task_message(
        instruction="Summarize",
        title="",
        blocks=[],
        anchor_block_id=None,
        block_id="missing",
    )
    assert "Nearby content" not in message
    assert "(untitled)" in message


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["json", "yjs"])
async def test_completed_agent_results_are_readable_only_in_their_document(
    source, monkeypatch
):

    from app.models.agent import Message, MessageRole
    from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus

    project, document, user, task, _, conversation = await _setup()
    try:
        run = await AgentRun.create(
            agent_id=task.agent_id,
            user_id=user.id,
            conversation_id=conversation.id,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.COMPLETED,
        )
        await ProjectDocumentAgentTask.filter(id=task.id).update(
            run_id=run.id, result_text="Previous answer"
        )
        if source == "json":
            blocks = blocks_from_json(
                [
                    {
                        "id": "result",
                        "type": "agentTask",
                        "props": {"taskId": str(task.id)},
                    },
                    {
                        "id": "invalid",
                        "type": "agentTask",
                        "props": {"taskId": "not-a-uuid"},
                    },
                ],
                include_agent_tasks=True,
            )
        else:
            doc = Doc()
            root = doc.get(DOCUMENT_FRAGMENT, type=XmlFragment)
            container = XmlElement("blockContainer", attributes={"id": "result"})
            root.children.append(container)
            container.children.append(
                XmlElement("agentTask", attributes={"taskId": str(task.id)})
            )
            blocks = blocks_from_yjs(doc.get_update(), include_agent_tasks=True)
        resolved = await document_agent.resolve_agent_result_blocks(
            blocks, document_id=document.id, project_id=project.id
        )
        assert len(resolved) == 1
        assert "Agent: Doc agent" in resolved[0]["text"]
        assert f"Triggered by: {user.username}" in resolved[0]["text"]
        assert "Previous answer" in resolved[0]["text"]
        assert (
            await document_agent.resolve_agent_result_blocks(
                blocks, document_id=uuid4(), project_id=project.id
            )
            == []
        )
        snapshot, digest = document_agent.build_snapshot(
            title="Design", content=[], state=None, update_id=None, blocks=resolved
        )
        await ProjectDocumentAgentTask.filter(id=task.id).update(
            result_text="Changed answer"
        )
        assert "Previous answer" in snapshot[0]["text"]
        assert digest
        message = await Message.create(
            conversation=conversation,
            role=MessageRole.ASSISTANT,
            content="Fallback answer",
        )
        await AgentRun.filter(id=run.id).update(canonical_message_id=message.id)
        await ProjectDocumentAgentTask.filter(id=task.id).update(result_text=None)
        fallback = await document_agent.resolve_agent_result_blocks(
            blocks, document_id=document.id, project_id=project.id
        )
        assert "Fallback answer" in fallback[0]["text"]
        with pytest.raises(document_agent.DocumentSnapshotTooLarge):
            document_agent.build_snapshot(
                title="Design",
                content=[],
                state=None,
                update_id=None,
                blocks=[
                    fallback[0] | {"text": "x" * document_agent.MAX_SNAPSHOT_BYTES}
                ],
            )
        from app.api.v1.colsland import access

        monkeypatch.setattr(access, "check_project_access", _allow)
        context = _context(task, run.id)
        context.blocks = snapshot
        context._by_id = {block["id"]: block for block in snapshot}
        set_document_context(context)
        try:
            outline = await execute_document_tool("document_outline", {})
            result = await execute_document_tool(
                "document_read_block", {"block_id": "result"}
            )
            assert "[result]" in outline
            assert "Previous answer" in result
        finally:
            set_document_context(None)
        await AgentRun.filter(id=run.id).update(status=AgentRunStatus.RUNNING)
        assert (
            await document_agent.resolve_agent_result_blocks(
                blocks, document_id=document.id, project_id=project.id
            )
            == []
        )
    finally:
        await Tortoise.close_connections()


def test_document_tool_display_names_cover_every_snapshot_tool():
    english = document_agent.document_tool_display_names("en")
    chinese = document_agent.document_tool_display_names("zh")

    assert set(english) == set(document_agent.DOCUMENT_TOOL_NAMES)
    assert set(chinese) == set(document_agent.DOCUMENT_TOOL_NAMES)
    assert english[document_agent.DOCUMENT_OUTLINE_TOOL] == "Document outline"
    assert chinese[document_agent.DOCUMENT_OUTLINE_TOOL] == "文档大纲"
    assert english[document_agent.DOCUMENT_ATTACH_TOOL] == "Attach document asset"
    assert chinese[document_agent.DOCUMENT_ATTACH_TOOL] == "添加文档资源"


def test_blocks_from_json_and_yjs_cover_tables_checklists_embeds_links_mentions_and_media():
    json_blocks = document_agent.blocks_from_json(
        [
            {
                "id": "todo-done",
                "type": "checkListItem",
                "props": {"checked": True},
                "content": [{"type": "text", "text": "Ship fix"}],
            },
            {
                "id": "todo-open",
                "type": "checkListItem",
                "props": {"checked": False},
                "content": [{"type": "text", "text": "Write docs"}],
            },
            {
                "id": "tbl",
                "type": "table",
                "content": {
                    "type": "tableContent",
                    "rows": [
                        {
                            "cells": [
                                [{"type": "text", "text": "Name"}],
                                [{"type": "text", "text": "Role"}],
                            ]
                        },
                        {
                            "cells": [
                                "Alice",
                                {"content": [{"type": "text", "text": "PM"}]},
                            ]
                        },
                    ],
                },
            },
            {
                "id": "emb",
                "type": "embed",
                "props": {"title": "Docs", "url": "https://example.com/docs"},
            },
            {
                "id": "vid",
                "type": "video",
                "props": {"name": "demo.mp4", "caption": "Walkthrough"},
            },
            {
                "id": "ln",
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "See "},
                    {
                        "type": "link",
                        "href": "https://example.com",
                        "content": [{"type": "text", "text": "site"}],
                    },
                    {"type": "text", "text": " with "},
                    {"type": "agentMention", "props": {"label": "WriterBot"}},
                ],
            },
        ]
    )
    by_id = {b["id"]: b["text"] for b in json_blocks}
    assert by_id["todo-done"] == "[x] Ship fix"
    assert by_id["todo-open"] == "[ ] Write docs"
    assert by_id["tbl"] == "| Name | Role |\n| Alice | PM |"
    assert by_id["emb"] == "Docs (https://example.com/docs)"
    assert by_id["vid"] == "demo.mp4 — Walkthrough"
    assert by_id["ln"] == "See site (https://example.com) with @WriterBot"

    # Yjs path parity (attach top-down: pycrdt integrates nodes on append)
    def _add(parent, tag: str, attrs: dict | None = None) -> XmlElement:
        node = XmlElement(tag, attributes=attrs or {})
        parent.children.append(node)
        return node

    doc = Doc()
    frag = doc.get(document_agent.DOCUMENT_FRAGMENT, type=XmlFragment)
    c_todo = _add(frag, "blockContainer", {"id": "y-todo"})
    _add(c_todo, "checkListItem", {"checked": "true"}).children.append(XmlText("Done"))

    c_tbl = _add(frag, "blockContainer", {"id": "y-tbl"})
    tbl = _add(c_tbl, "table")
    r1 = _add(tbl, "tableRow")
    _add(r1, "tableHeader").children.append(XmlText("Col1"))
    _add(r1, "tableHeader").children.append(XmlText("Col2"))
    r2 = _add(tbl, "tableRow")
    _add(r2, "tableCell").children.append(XmlText("Val1"))
    _add(r2, "tableCell").children.append(XmlText("Val2"))

    c_emb = _add(frag, "blockContainer", {"id": "y-emb"})
    _add(c_emb, "embed", {"title": "Spec", "url": "https://example.com/spec"})

    c_p = _add(frag, "blockContainer", {"id": "y-p"})
    p = _add(c_p, "paragraph")
    _add(p, "link", {"href": "https://example.com"}).children.append(XmlText("here"))
    p.children.append(XmlText(" "))
    _add(p, "agentMention", {"label": "Reviewer"})

    yjs_by_id = {
        b["id"]: b["text"] for b in document_agent.blocks_from_yjs(doc.get_update())
    }
    assert yjs_by_id["y-todo"] == "[x] Done"
    assert yjs_by_id["y-tbl"] == "| Col1 | Col2 |\n| Val1 | Val2 |"
    assert yjs_by_id["y-emb"] == "Spec (https://example.com/spec)"
    assert yjs_by_id["y-p"] == "here (https://example.com) @Reviewer"


def test_document_agent_formatting_edge_branches():
    # _format_link: empty URL and empty text
    assert document_agent._format_link("text", "") == "text"
    assert (
        document_agent._format_link("", "https://example.com") == "https://example.com"
    )
    assert (
        document_agent._format_link("label", "https://example.com")
        == "label (https://example.com)"
    )

    # _xml_text_value: object without callable diff falls back to str()
    class _Plain:
        def __str__(self) -> str:
            return "plain"

    assert document_agent._xml_text_value(_Plain()) == "plain"

    # _node_text: non-xml value returns empty string
    assert document_agent._node_text("raw") == ""

    # _format_block_text edge branches
    assert (
        document_agent._format_block_text("checkListItem", {"checked": False}, "Item")
        == "[ ] Item"
    )
    assert (
        document_agent._format_block_text("embed", {"url": "https://a.test"}, "")
        == "https://a.test"
    )
    assert (
        document_agent._format_block_text("embed", {"title": "Only title"}, "")
        == "Only title"
    )
    assert (
        document_agent._format_block_text(
            "image", {"name": "a.png", "caption": "Cap"}, ""
        )
        == "a.png — Cap"
    )
    assert document_agent._format_block_text("image", {"caption": "Cap"}, "") == "Cap"
    assert document_agent._format_block_text("image", {"name": "a.png"}, "") == "a.png"

    # _yjs_table_markdown ignores non-row / non-cell / unknown elements
    doc = Doc()
    frag = doc.get(document_agent.DOCUMENT_FRAGMENT, type=XmlFragment)
    tbl = XmlElement("table")
    frag.children.append(tbl)
    tbl.children.append(XmlText("ignored"))
    tbl.children.append(XmlElement("other"))
    row = XmlElement("tableRow")
    tbl.children.append(row)
    row.children.append(XmlText("ignored-cell"))
    row.children.append(XmlElement("badTag"))
    assert document_agent._yjs_table_markdown(tbl) == ""

    # _json_table_markdown ignores invalid rows / cells and handles dict cell content
    assert document_agent._json_table_markdown({"rows": "nope"}) == ""
    assert (
        document_agent._json_table_markdown(
            {
                "rows": [
                    "bad-row",
                    {"cells": "bad-cells"},
                    {
                        "cells": [
                            {"content": [{"type": "text", "text": "A|B"}]},
                            "Plain",
                            [{"type": "text", "text": "List"}],
                        ]
                    },
                    {"cells": []},
                ]
            }
        )
        == "| A\\|B | Plain | List |"
    )

    # _json_block_text handles non-dict items
    assert (
        document_agent._json_block_text(["skip", {"type": "text", "text": "ok"}])
        == "ok"
    )

    # blocks_from_yjs edge branches: non-element child, non-blockContainer, missing id,
    # empty container, non-numeric level, and nested blockGroup
    y_doc = Doc()
    y_frag = y_doc.get(document_agent.DOCUMENT_FRAGMENT, type=XmlFragment)
    y_frag.children.append(XmlText("noise"))
    y_frag.children.append(XmlElement("stray"))
    y_frag.children.append(XmlElement("blockContainer"))
    empty_c = XmlElement("blockContainer", attributes={"id": "empty"})
    y_frag.children.append(empty_c)
    bad_lvl_c = XmlElement("blockContainer", attributes={"id": "bad-lvl"})
    y_frag.children.append(bad_lvl_c)
    bad_lvl_p = XmlElement("heading", attributes={"level": "not-an-int"})
    bad_lvl_c.children.append(bad_lvl_p)
    bad_lvl_p.children.append(XmlText("Title"))
    grp = XmlElement("blockGroup")
    y_frag.children.append(grp)
    inner_c = XmlElement("blockContainer", attributes={"id": "in-grp"})
    grp.children.append(inner_c)
    inner_p = XmlElement("paragraph")
    inner_c.children.append(inner_p)
    inner_p.children.append(XmlText("Nested"))
    extracted = {b["id"]: b for b in document_agent.blocks_from_yjs(y_doc.get_update())}
    assert extracted["bad-lvl"]["level"] is None
    assert extracted["in-grp"]["text"] == "Nested"

    # serialize_reading / latest_updated_at / state_contains_agent_task
    ts = now_utc()
    fake_task = SimpleNamespace(
        read_calls=2, read_blocks=3, read_chars=40, read_truncated=True, updated_at=ts
    )
    assert document_agent.serialize_reading(fake_task) == {
        "calls": 2,
        "blocks": 3,
        "chars": 40,
        "truncated": True,
    }
    assert document_agent.latest_updated_at(fake_task) == ts

    task_doc = Doc()
    t_frag = task_doc.get(document_agent.DOCUMENT_FRAGMENT, type=XmlFragment)
    t_frag.children.append(XmlText("skip"))
    t_id = str(uuid4())
    t_frag.children.append(XmlElement("blockContainer", attributes={"taskId": t_id}))
    assert document_agent.state_contains_agent_task(task_doc.get_update(), t_id) is True
