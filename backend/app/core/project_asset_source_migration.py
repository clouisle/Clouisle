"""Idempotent startup migration adding source ownership to project_assets."""

from __future__ import annotations

import logging

from tortoise import connections

logger = logging.getLogger(__name__)


async def migrate_project_asset_source_schema() -> None:
    """Add ``source`` and ``source_document_id`` to ``project_assets`` and backfill.

    Existing assets linked to an active document via ``project_document_media``
    are assigned to the earliest linked document so they immediately nest under
    their owning document in the file tree. Safe to run repeatedly and safe for
    rolling upgrades (new columns are nullable / defaulted).
    """
    conn = connections.get("default")
    dialect = getattr(conn, "capabilities", None)
    dialect_name = getattr(dialect, "dialect", "") if dialect else ""

    if dialect_name == "postgres":
        await conn.execute_script(
            """
            ALTER TABLE project_assets
              ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'project';
            ALTER TABLE project_assets
              ADD COLUMN IF NOT EXISTS source_document_id UUID NULL
                REFERENCES project_documents(id) ON DELETE SET NULL;
            CREATE INDEX IF NOT EXISTS idx_project_assets_source_doc
              ON project_assets (project_id, source_document_id, created_at);
            UPDATE project_assets pa
               SET source = 'document',
                   source_document_id = picked.document_id
              FROM (
                SELECT DISTINCT ON (m.project_id, m.asset_id)
                       m.project_id,
                       m.asset_id,
                       m.document_id
                  FROM project_document_media m
                  JOIN project_documents d
                    ON d.id = m.document_id
                   AND d.deleted_at IS NULL
                 ORDER BY m.project_id, m.asset_id, m.created_at ASC
              ) picked
             WHERE pa.project_id = picked.project_id
               AND pa.asset_id = picked.asset_id
               AND pa.source_document_id IS NULL;
            """
        )
        logger.info("project_assets source ownership migration complete")
        return

    # Non-PostgreSQL fallback (e.g. SQLite unit test databases)
    rows = await conn.execute_query_dict("PRAGMA table_info(project_assets)")
    existing_columns = {row["name"] for row in rows}
    if not existing_columns:
        return
    if "source" not in existing_columns:
        await conn.execute_script(
            "ALTER TABLE project_assets ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'project';"
        )
    if "source_document_id" not in existing_columns:
        await conn.execute_script(
            "ALTER TABLE project_assets ADD COLUMN source_document_id CHAR(36) NULL;"
        )
    await conn.execute_script(
        "CREATE INDEX IF NOT EXISTS idx_project_assets_source_doc "
        "ON project_assets (project_id, source_document_id, created_at);"
    )
