"""One-shot database bootstrap for Clouisle.

The API used to run every schema compatibility migration, ``generate_schemas``
and the default seed from FastAPI's lifespan. Gunicorn then executed that work
concurrently in every worker, which deadlocked PostgreSQL on a cold start.

The whole sequence now lives here, verbatim and in the same order, and must run
once per deployment: ``python main.py bootstrap-db`` (or the pre-fork step in
``python main.py server``). PostgreSQL serializes concurrent processes with a
session-level advisory lock; SQLite (tests, local tooling) uses a process lock.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

import asyncpg
from tortoise import Tortoise, connections

from app.core.config import settings

logger = logging.getLogger(__name__)

# Arbitrary but stable key; must stay identical in every process.
BOOTSTRAP_LOCK_KEY = 0x636C6F757362
_SQLITE_LOCK = asyncio.Lock()


def database_url() -> str:
    return settings.DATABASE_URL or (
        f"postgres://{settings.POSTGRES_USER}:{settings.POSTGRES_PASSWORD}"
        f"@{settings.POSTGRES_SERVER}:{settings.POSTGRES_PORT}/{settings.POSTGRES_DB}"
    )


@contextlib.asynccontextmanager
async def bootstrap_lock() -> AsyncIterator[None]:
    """Serialize bootstraps across processes, not just across event loops."""
    database = connections.get("default")
    if database.capabilities.dialect == "sqlite":
        async with _SQLITE_LOCK:
            yield
        return

    # A dedicated session holds the lock; closing it always releases the lock,
    # including a killed process. The ORM keeps using its own pooled sessions.
    connection = await asyncpg.connect(
        host=database.host,
        port=database.port,
        user=database.user,
        password=database.password,
        database=database.database,
        server_settings=database.server_settings,
        **database.extra,
    )
    try:
        await connection.execute(
            "SELECT pg_advisory_lock($1::bigint)", BOOTSTRAP_LOCK_KEY
        )
        logger.info("Database bootstrap lock acquired")
        yield
    finally:
        await connection.close()


async def run_bootstrap_steps() -> None:
    """Apply every schema migration, generate missing tables and seed data."""
    from app.core.integration_migration import (
        initialize_integrations,
        migrate_integration_schema,
    )

    # Authentication configuration must be migrated before ORM schema generation.
    # Fail startup on a failed cutover rather than serving split configuration.
    await migrate_integration_schema()
    from app.core.tool_policy_migration import migrate_tool_policy_schema

    await migrate_tool_policy_schema()

    # API-key identity columns must exist before any ORM read of AgentRun or
    # ToolExecution. Existing databases are altered in place; the columns stay
    # nullable so an old pod can keep writing during a rolling deploy.
    from app.core.api_key_approval_migration import migrate_api_key_approval_schema

    await migrate_api_key_approval_schema()

    # Run migrations BEFORE generating schemas
    from app.core.init_data import (
        init_agent_tools_credentials,
        init_agent_powered_by_text,
        init_agent_attachment_fields,
        init_user_locale_field,
        fix_cascade_delete_policies,
        init_workflow_visibility_field,
        init_agent_visibility_values,
        init_agent_streaming_config,
        init_agent_context_compression_config,
        init_message_manual_stop_field,
        init_message_first_token_field,
        init_message_round_fields,
        init_message_branch_parent_field,
        init_message_history_index,
        init_feishu_placeholder_emails,
        init_conversation_context_summary_columns,
        init_conversation_memory_watermark_column,
        init_assets_tables,
        init_colsland_document_folder_field,
        init_colsland_trash_fields,
        init_colsland_history_fields,
        init_im_rich_media_columns,
        init_agent_run_fields,
        init_observability_run_error_index,
        init_observability_tool_payload_table,
        init_observability_trajectory_table,
        init_observability_run_fields,
        init_agent_user_input_request,
        init_agent_hide_tool_calls_field,
        init_agent_hide_message_actions_reasoning_fields,
        init_agent_enable_citations_field,
        init_agent_hide_artifact_list_field,
        init_agent_memory_fields,
        init_memory_tables,
        init_agent_media_generation_fields,
        init_password_expiration,
        init_permission_is_system_field,
        init_user_approval_status_field,
        init_totp_fields,
        init_agent_kb_search_mode,
        init_chunk_status,
        init_embed_config,
        init_workflow_run_page_config,
        init_workflow_pause_requests_table,
        drop_model_provider_uniqueness,
        migrate_model_input_modalities,
        revert_channel_id_to_model_id,
        init_kb_rerank_fields,
        init_kb_visibility_fields,
        init_tool_visibility_fields,
        init_tool_database_config,
        init_tool_type_field,
        init_skills_table,
        init_clouisle_import_sessions_table,
        init_postgres_lexical_search,
        drop_obsolete_retrieval_evaluation_tables,
        init_db,
    )

    try:
        await init_user_locale_field()
    except Exception as e:
        logger.warning(f"User locale migration failed: {e}")

    try:
        await init_agent_attachment_fields()
    except Exception as e:
        logger.warning(f"Agent attachment migration failed: {e}")
    try:
        await init_agent_tools_credentials()
    except Exception as e:
        logger.warning(f"Agent tools_credentials migration failed: {e}")

    try:
        await init_agent_powered_by_text()
    except Exception as e:
        logger.warning(f"Agent powered_by_text migration failed: {e}")
    try:
        await init_tool_database_config()
    except Exception as e:
        logger.warning(f"Tool database_config migration failed: {e}")
    try:
        await init_tool_type_field()
    except Exception as e:
        logger.warning(f"Tool type migration failed: {e}")

    try:
        await fix_cascade_delete_policies()
    except Exception as e:
        logger.warning(f"CASCADE delete policies migration failed: {e}")

    try:
        await init_workflow_visibility_field()
    except Exception as e:
        logger.warning(f"Workflow visibility migration failed: {e}")

    try:
        await init_agent_visibility_values()
    except Exception as e:
        logger.warning(f"Agent visibility normalization failed: {e}")

    try:
        await init_agent_streaming_config()
    except Exception as e:
        logger.warning(f"Agent streaming_config migration failed: {e}")

    try:
        await init_agent_context_compression_config()
    except Exception as e:
        logger.warning(f"Agent context_compression_config migration failed: {e}")

    try:
        await init_message_manual_stop_field()
    except Exception as e:
        logger.warning(f"Message manual stop migration failed: {e}")

    try:
        await init_message_first_token_field()
    except Exception as e:
        logger.warning(f"Message first token migration failed: {e}")

    try:
        await init_message_round_fields()
    except Exception as e:
        logger.warning(f"Message round metadata migration failed: {e}")

    try:
        await init_message_branch_parent_field()
    except Exception as e:
        logger.warning(f"Message branch parent migration failed: {e}")

    try:
        await init_feishu_placeholder_emails()
    except Exception as e:
        logger.warning(f"Feishu placeholder email migration failed: {e}")

    try:
        await init_message_history_index()
    except Exception as e:
        logger.warning(f"Message history index migration failed: {e}")

    try:
        await init_conversation_context_summary_columns()
    except Exception as e:
        logger.warning(f"Conversation context summary migration failed: {e}")

    try:
        await init_conversation_memory_watermark_column()
    except Exception as e:
        logger.warning(f"Conversation memory watermark migration failed: {e}")

    try:
        await init_agent_run_fields()
    except Exception:
        logger.exception(
            "AgentRun fields migration failed; refusing to start with an incompatible schema"
        )
        raise

    try:
        await init_agent_user_input_request()
    except Exception as e:
        logger.warning(f"Agent user input request migration failed: {e}")

    try:
        await init_agent_hide_tool_calls_field()
    except Exception as e:
        logger.warning(f"Agent hide_tool_calls migration failed: {e}")

    try:
        await init_agent_hide_message_actions_reasoning_fields()
    except Exception as e:
        logger.warning(
            f"Agent hide_message_actions/hide_reasoning migration failed: {e}"
        )
    try:
        await init_agent_enable_citations_field()
    except Exception as e:
        logger.warning(f"Agent enable_citations migration failed: {e}")

    # Agent APIs require this column, so do not serve an incompatible schema.
    await init_agent_hide_artifact_list_field()

    try:
        await init_memory_tables()
    except Exception as e:
        logger.warning(f"Memory tables migration failed: {e}")

    try:
        await init_agent_memory_fields()
    except Exception as e:
        logger.warning(f"Agent memory fields migration failed: {e}")
    try:
        await init_agent_media_generation_fields()
    except Exception as e:
        logger.warning(f"Agent media generation fields migration failed: {e}")

    try:
        await init_password_expiration()
    except Exception as e:
        logger.warning(f"Password expiration migration failed: {e}")

    try:
        await init_user_approval_status_field()
    except Exception as e:
        logger.warning(f"User approval_status migration failed: {e}")

    try:
        await init_totp_fields()
    except Exception as e:
        logger.warning(f"TOTP fields migration failed: {e}")

    try:
        await init_assets_tables()
    except Exception as e:
        logger.warning(f"Asset table migration failed: {e}")

    try:
        await init_permission_is_system_field()
    except Exception as e:
        logger.warning(f"Permission is_system field migration failed: {e}")

    try:
        await init_agent_kb_search_mode()
    except Exception as e:
        logger.warning(f"Agent KB search_mode field migration failed: {e}")

    try:
        await init_chunk_status()
    except Exception as e:
        logger.warning(f"Chunk status fields migration failed: {e}")

    try:
        await init_embed_config()
    except Exception as e:
        logger.warning(f"Embed config migration failed: {e}")

    try:
        await init_workflow_run_page_config()
    except Exception as e:
        logger.warning(f"Workflow run-page config migration failed: {e}")

    try:
        await revert_channel_id_to_model_id()
    except Exception as e:
        logger.warning(f"channel_id revert migration failed: {e}")

    try:
        await drop_model_provider_uniqueness()
    except Exception as e:
        logger.warning(f"Model provider uniqueness migration failed: {e}")

    await migrate_model_input_modalities()
    try:
        await init_kb_rerank_fields()
    except Exception as e:
        logger.warning(f"Knowledge base rerank migration failed: {e}")

    try:
        await init_kb_visibility_fields()
    except Exception as e:
        logger.warning(f"Knowledge base visibility migration failed: {e}")
    try:
        await init_tool_visibility_fields()
    except Exception as e:
        logger.warning(f"Tool visibility migration failed: {e}")

    try:
        await init_skills_table()
    except Exception as e:
        logger.warning(f"Skills table migration failed: {e}")

    try:
        await init_clouisle_import_sessions_table()
    except Exception as e:
        logger.warning(f"Clouisle import sessions table migration failed: {e}")

    try:
        await drop_obsolete_retrieval_evaluation_tables()
    except Exception as e:
        logger.warning(f"Retrieval evaluation table cleanup failed: {e}")

    await init_observability_run_fields()
    try:
        await init_observability_tool_payload_table()
    except Exception as e:
        logger.warning(f"Observability tool payload table migration failed: {e}")
    try:
        await init_observability_trajectory_table()
    except Exception as e:
        logger.warning(f"Observability trajectory table migration failed: {e}")
    from app.core.sso_link_migration import migrate_sso_link_sessions

    await migrate_sso_link_sessions()
    # Generate schemas
    await Tortoise.generate_schemas()

    try:
        await init_colsland_document_folder_field()
    except Exception as e:
        logger.warning(f"Colsland document folder migration failed: {e}")

    try:
        await init_colsland_trash_fields()
    except Exception as e:
        logger.warning(f"Colsland trash fields migration failed: {e}")

    try:
        await init_colsland_history_fields()
    except Exception as e:
        logger.warning(f"Colsland history fields migration failed: {e}")

    try:
        await init_im_rich_media_columns()
    except Exception as e:
        logger.warning(f"IM rich-media columns migration failed: {e}")

    # Retired designated-user/team-role approval gates can never become caller
    # confirmation or an implicit allow. Preserve every policy and historical
    # row, but cancel unstarted executions atomically so an old gate cannot
    # approve work after the cutover. Fatal on failure: a partially migrated
    # deployment could still let an external audience approve an execution.
    from app.core.tool_approval_caller_migration import (
        migrate_caller_only_tool_confirmation,
    )

    caller_only_migration = await migrate_caller_only_tool_confirmation()
    if (
        caller_only_migration["executions_cancelled"]
        or caller_only_migration["tools_with_legacy_gates"]
    ):
        logger.warning(
            "Caller-only tool confirmation cutover: %s; policies are preserved "
            "and must be reconfigured to caller confirmation",
            caller_only_migration,
        )

    # Removing the site/team/entrypoint layers must not silently relax an
    # unstarted execution that froze one of them: the cutover cancels those
    # rows with binding_changed instead of executing them under tool-only
    # rules. Duplicate runs are no-ops.
    from app.core.tool_approval_policy_cutover import (
        migrate_removed_approval_policy_layers,
    )

    policy_layer_cutover = await migrate_removed_approval_policy_layers()
    if policy_layer_cutover["executions_cancelled"]:
        logger.warning(
            "Removed approval policy layer cutover cancelled %s unstarted "
            "execution(s) bound to retired layers",
            policy_layer_cutover["executions_cancelled"],
        )

    # One-way cutover of legacy custom database tools. It must run before any
    # code loads a Tool row (the retired enum value is cleared inside), and
    # before the legacy secret migration, which otherwise would only see the
    # old database_config. A failure is fatal: losing a credential silently is
    # worse than stopping the release.
    from app.core.database_tool_migration import migrate_custom_database_tools

    database_tool_migration = await migrate_custom_database_tools()
    if database_tool_migration["tools"]:
        logger.info(
            "Legacy database tools migrated to builtin tools: %s",
            database_tool_migration,
        )
    try:
        from app.core.tool_policy_migration import (
            apply_tool_connection_constraints,
        )

        await apply_tool_connection_constraints()
    except Exception as e:
        logger.warning(f"Tool connection constraint migration failed: {e}")

    # Fail startup rather than dropping plaintext credentials that cannot be
    # migrated safely. Migrated non-web_search ToolConfig rows are deleted with
    # their connection; a global (teamless) row fails closed and must be
    # assigned to an explicit team with the migration CLI.
    from app.core.tool_secret_migration import migrate_legacy_tool_secrets

    await migrate_legacy_tool_secrets()
    from app.core.wechat_migration import migrate_wechat_knowledge_schema

    await migrate_wechat_knowledge_schema()
    from app.core.feishu_agent_migration import migrate_feishu_agent_selection

    await migrate_feishu_agent_selection()
    from app.core.integration_delivery_migration import migrate_integration_deliveries

    await migrate_integration_deliveries()
    from app.core.web_search_migration import migrate_site_web_search

    await migrate_site_web_search()
    await initialize_integrations()
    try:
        await init_observability_run_error_index()
    except Exception as e:
        logger.warning(f"Observability run index migration failed: {e}")
    try:
        await init_workflow_pause_requests_table()
    except Exception as e:
        logger.warning(f"Workflow pause requests table migration failed: {e}")

    # pg_search depends on the authoritative knowledge tables above. Detect and
    # initialize it on the first startup; validate it on every later startup.
    await init_postgres_lexical_search()

    # Initialize default data
    try:
        await init_db()
    except Exception as e:
        logger.error(f"Error seeding data: {e}")


async def bootstrap_database() -> None:
    """Own the Tortoise session for one complete, serialized bootstrap."""
    await Tortoise.init(
        db_url=database_url(),
        modules={"models": ["app.models"]},
        _enable_global_fallback=True,
    )
    try:
        async with bootstrap_lock():
            logger.info("Database bootstrap started")
            await run_bootstrap_steps()
            logger.info("Database bootstrap finished")
    finally:
        await Tortoise.close_connections()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    asyncio.run(bootstrap_database())


if __name__ == "__main__":
    main()
