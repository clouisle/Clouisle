"""Bootstrap-time schema creation for durable document agent tasks."""

from __future__ import annotations

import pytest
from tortoise import Tortoise


@pytest.mark.anyio
async def test_generate_schemas_creates_document_agent_task_tables():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        conn = Tortoise.get_connection("default")

        _, table_rows = await conn.execute_query(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        tables = {row["name"] for row in table_rows}
        assert "project_document_agent_tasks" in tables
        assert "project_document_agent_reads" in tables
        assert "project_document_agent_artifacts" in tables
        assert "project_document_agent_pending_videos" in tables

        _, task_columns = await conn.execute_query(
            "PRAGMA table_info(project_document_agent_tasks)"
        )
        column_names = {row["name"] for row in task_columns}
        assert {
            "document_id",
            "project_id",
            "operation_id",
            "block_id",
            "anchor_block_id",
            "conversation_id",
            "run_id",
            "snapshot_blocks",
            "result_text",
            "read_calls",
        } <= column_names

        _, read_columns = await conn.execute_query(
            "PRAGMA table_info(project_document_agent_reads)"
        )
        assert {
            "task_id",
            "tool_name",
            "block_ids",
            "chars",
            "snapshot_update_id",
        } <= {row["name"] for row in read_columns}

        _, artifact_columns = await conn.execute_query(
            "PRAGMA table_info(project_document_agent_artifacts)"
        )
        assert {
            "task_id",
            "run_id",
            "project_id",
            "document_id",
            "team_id",
            "origin_asset_id",
            "asset_id",
            "source",
        } <= {row["name"] for row in artifact_columns}
    finally:
        await Tortoise.close_connections()
