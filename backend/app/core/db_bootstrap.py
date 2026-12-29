"""Database initialization invoked automatically during process startup.

Preserve the compatibility migration, schema generation and seed order.
PostgreSQL serializes concurrent initializers with a session-level advisory
lock; SQLite uses a process lock.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable

import asyncpg
from tortoise import Tortoise, connections

logger = logging.getLogger(__name__)

# Arbitrary but stable key; must stay identical in every process.
BOOTSTRAP_LOCK_KEY = 0x636C6F757362
_SQLITE_LOCK = asyncio.Lock()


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


async def _missing_tables(*names: str) -> list[str]:
    """Return the requested legacy tables that do not exist yet."""
    from app.core.tool_approval_caller_migration import existing_tables

    present = await existing_tables(connections.get("default"), names)
    return [name for name in names if name not in present]


async def _run_required_migration(
    label: str,
    migration: Callable[[], Awaitable[None]],
    *,
    requires: tuple[str, ...] = (),
) -> bool:
    """Run one migration whose failure must abort startup.

    Returns ``False`` when a prerequisite table does not exist yet, so the
    caller can run the helper again after ``Tortoise.generate_schemas()``
    creates it. ``requires`` is only used by helpers that alter tables created
    later by schema generation. On a brand-new database absence is expected;
    on a partially upgraded database the deferred retry still applies the
    helper, so no column or backfill is silently skipped.

    Do not add a broad ``except`` here. A helper that is genuinely optional
    must make that decision explicitly (for example by returning for a
    non-PostgreSQL dialect) instead of hiding a schema or data error.
    """
    if requires:
        missing = await _missing_tables(*requires)
        if missing:
            logger.info(
                "Deferring %s: table(s) %s do not exist yet",
                label,
                ", ".join(missing),
            )
            return False
    await migration()
    return True


async def run_bootstrap_steps() -> None:
    """Apply every required schema migration, generate tables and seed data.

    Migrations run in their historical order. Required failures propagate to
    ``ensure_runtime_schema`` so a schema revision is recorded only after the
    complete sequence (including validation) succeeds.
    """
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

    # A restricted knowledge-base key keeps its restriction when its last
    # binding is deleted. Existing keys default to unrestricted.
    from app.core.api_key_knowledge_base_restriction_migration import (
        migrate_api_key_knowledge_base_restriction,
    )

    await migrate_api_key_knowledge_base_restriction()

    # Run migrations BEFORE generating schemas
    from app.core.init_data import (
        init_agent_tools_credentials,
        init_agent_powered_by_text,
        init_agent_attachment_fields,
        init_user_locale_field,
        fix_cascade_delete_policies,
        init_workflow_visibility_field,
        init_retired_workflow_policy_defaults,
        init_agent_visibility_values,
        init_agent_streaming_config,
        init_agent_context_compression_config,
        init_message_manual_stop_field,
        init_message_first_token_field,
        init_message_agent_run_field,
        init_message_round_fields,
        init_message_provider_parts_field,
        init_message_branch_parent_field,
        init_message_history_index,
        init_agent_run_conversation_index,
        init_feishu_placeholder_emails,
        init_conversation_context_summary_columns,
        init_conversation_memory_watermark_column,
        init_assets_tables,
        init_colsland_document_folder_field,
        init_colsland_project_icon_width,
        init_colsland_project_custom_properties,
        init_colsland_trash_fields,
        init_colsland_history_fields,
        init_colsland_todo_optional_assignee,
        init_colsland_todo_personal_scope,
        init_colsland_bot_fields,
        enable_colsland_bot_memory_and_attachments,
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

    deferred: list[tuple[str, Callable[[], Awaitable[None]]]] = []

    async def required(
        label: str,
        migration: Callable[[], Awaitable[None]],
        *,
        requires: tuple[str, ...] = (),
    ) -> None:
        if not await _run_required_migration(label, migration, requires=requires):
            deferred.append((label, migration))

    await required("user locale migration", init_user_locale_field, requires=("users",))
    await required(
        "agent attachment migration",
        init_agent_attachment_fields,
        requires=("agents",),
    )
    await required(
        "agent tools_credentials migration",
        init_agent_tools_credentials,
        requires=("agents",),
    )
    await required(
        "Colsland bot agent fields migration",
        init_colsland_bot_fields,
        requires=("agents",),
    )
    await required(
        "agent powered_by_text migration",
        init_agent_powered_by_text,
        requires=("agents",),
    )
    await required(
        "tool database_config migration",
        init_tool_database_config,
        requires=("tools",),
    )
    await required("tool type migration", init_tool_type_field, requires=("tools",))
    await required(
        "CASCADE delete policies migration",
        fix_cascade_delete_policies,
        requires=(
            "users",
            "teams",
            "agents",
            "workflows",
            "workflow_runs",
            "tools",
            "tool_shares",
            "conversations",
        ),
    )
    await required(
        "workflow visibility migration",
        init_workflow_visibility_field,
        requires=("workflows",),
    )
    await required(
        "agent visibility normalization",
        init_agent_visibility_values,
        requires=("agents",),
    )
    await required(
        "agent streaming_config migration",
        init_agent_streaming_config,
        requires=("agents",),
    )
    await required(
        "agent context_compression_config migration",
        init_agent_context_compression_config,
        requires=("agents",),
    )
    await required(
        "message manual stop migration",
        init_message_manual_stop_field,
        requires=("messages",),
    )
    await required(
        "message first token migration",
        init_message_first_token_field,
        requires=("messages",),
    )
    await required(
        "message agent_run_id migration",
        init_message_agent_run_field,
        requires=("messages",),
    )
    await required(
        "message round metadata migration",
        init_message_round_fields,
        requires=("messages",),
    )
    await required(
        "message provider parts migration",
        init_message_provider_parts_field,
        requires=("messages",),
    )
    await required(
        "Feishu placeholder email migration",
        init_feishu_placeholder_emails,
        requires=("users",),
    )
    await required(
        "conversation context summary migration",
        init_conversation_context_summary_columns,
        requires=("conversations",),
    )
    await required(
        "conversation memory watermark migration",
        init_conversation_memory_watermark_column,
        requires=("conversations",),
    )
    # Agent APIs require this column, so do not serve an incompatible schema.
    await required(
        "AgentRun fields migration", init_agent_run_fields, requires=("agent_runs",)
    )
    await required(
        "Agent user input request migration",
        init_agent_user_input_request,
        requires=("agents",),
    )
    await required(
        "Agent hide_tool_calls migration",
        init_agent_hide_tool_calls_field,
        requires=("agents",),
    )
    await required(
        "Agent hide_message_actions/hide_reasoning migration",
        init_agent_hide_message_actions_reasoning_fields,
        requires=("agents",),
    )
    await required(
        "Agent enable_citations migration",
        init_agent_enable_citations_field,
        requires=("agents",),
    )
    # Agent APIs require this column, so do not serve an incompatible schema.
    await required(
        "Agent hide_artifact_list migration",
        init_agent_hide_artifact_list_field,
        requires=("agents",),
    )

    await required(
        "Agent memory fields migration",
        init_agent_memory_fields,
        requires=("agents",),
    )
    await required(
        "Colsland bot memory and attachments backfill",
        enable_colsland_bot_memory_and_attachments,
        requires=("agents",),
    )
    await required(
        "Agent media generation fields migration",
        init_agent_media_generation_fields,
        requires=("agents",),
    )
    await required(
        "User approval_status migration",
        init_user_approval_status_field,
        requires=("users",),
    )
    await required("TOTP fields migration", init_totp_fields, requires=("users",))
    await required(
        "Permission is_system field migration",
        init_permission_is_system_field,
        requires=("permissions",),
    )
    await required(
        "Agent KB search_mode field migration",
        init_agent_kb_search_mode,
        requires=("agent_knowledge_bases",),
    )
    await required(
        "chunk status fields migration",
        init_chunk_status,
        requires=("document_chunks",),
    )
    # The helper itself skips tables that do not exist yet.
    await init_embed_config()
    await required(
        "workflow run-page config migration",
        init_workflow_run_page_config,
        requires=("workflows",),
    )
    await required(
        "channel_id revert migration",
        revert_channel_id_to_model_id,
        requires=("models",),
    )
    await required(
        "model provider uniqueness migration",
        drop_model_provider_uniqueness,
        requires=("models",),
    )
    await migrate_model_input_modalities()
    await required(
        "knowledge base rerank migration",
        init_kb_rerank_fields,
        requires=("knowledge_bases",),
    )
    await required(
        "knowledge base visibility migration",
        init_kb_visibility_fields,
        requires=("knowledge_bases",),
    )
    await required(
        "tool visibility migration",
        init_tool_visibility_fields,
        requires=("tools",),
    )
    # Idempotent cleanup of the retired evaluation schema; IF EXISTS keeps a
    # fresh database a no-op, while an actual DDL failure must abort startup.
    await drop_obsolete_retrieval_evaluation_tables()

    # PostgreSQL-only helpers return immediately on other dialects. On
    # PostgreSQL they are required for observability drill-down, so failures
    # propagate like every other required schema change.
    await init_observability_run_fields()
    await init_observability_tool_payload_table()
    await init_observability_trajectory_table()
    from app.core.sso_link_migration import migrate_sso_link_sessions

    await migrate_sso_link_sessions()

    # Existing policy columns are retained for rollback, but the ORM no longer
    # supplies their values on insert. Refuse to serve if compatibility fails.
    await init_retired_workflow_policy_defaults()

    # Existing history tables need the credential columns before Tortoise
    # creates the indexes that reference them. Fresh tables can be skipped.
    from app.core.execution_history_migration import migrate_execution_history_schema

    await migrate_execution_history_schema()

    # Existing project_assets tables need source_document_id before Tortoise
    # creates the index declared in ProjectAsset.Meta.indexes. Fresh databases
    # defer this pass until after schema generation.
    from app.core.project_asset_source_migration import (
        migrate_project_asset_source_schema,
    )

    await required(
        "project_assets source ownership",
        migrate_project_asset_source_schema,
        requires=("project_assets", "project_documents", "project_document_media"),
    )

    # Existing conversations and messages tables need the new Bot activity
    # columns before Tortoise emits column comments/indexes in generate_schemas.
    from app.core.bot_activity_migration import init_bot_activity_schema

    await init_bot_activity_schema()

    # Generate schemas
    await Tortoise.generate_schemas()

    from app.core.conversation_feed_migration import migrate_conversation_feed

    await migrate_conversation_feed()
    from app.core.init_data import init_agent_run_event_log_fields

    await init_agent_run_event_log_fields()

    # Every helper deferred above was skipped only because a legacy table did
    # not exist yet. Schema generation has now created it, so replay the helper
    # before the remaining migrations and seed. A partial upgrade therefore
    # cannot silently omit a column or data backfill merely because one of its
    # prerequisite tables was missing on the first pass.
    for label, migration in deferred:
        logger.info("Running deferred %s after schema generation", label)
        await migration()
    deferred.clear()

    # These helpers create tables, columns or non-ORM indexes that must exist
    # before the API serves requests. They run after schema generation so a
    # fresh database has every referenced table (assets reference teams/users
    # and message_assets references messages). They remain idempotent on
    # upgraded databases and add indexes Tortoise cannot express in model Meta.
    await init_message_branch_parent_field()
    await init_message_history_index()
    await init_agent_run_conversation_index()
    await init_memory_tables()
    await init_password_expiration()
    await init_assets_tables()
    await init_skills_table()
    await init_clouisle_import_sessions_table()

    await init_colsland_document_folder_field()
    await init_colsland_project_icon_width()
    await init_colsland_project_custom_properties()
    await init_colsland_trash_fields()
    await init_colsland_history_fields()
    await init_colsland_todo_personal_scope()
    await init_colsland_todo_optional_assignee()
    await init_workflow_pause_requests_table()
    await init_im_rich_media_columns()
    from app.core.im_personal_conversation_migration import (
        migrate_im_personal_conversations,
    )

    await migrate_im_personal_conversations()

    from app.core.agent_run_error_detail_migration import init_agent_run_error_detail

    await init_agent_run_error_detail()

    from app.core.observability_cache_tokens_migration import (
        init_observability_cache_tokens,
    )

    await init_observability_cache_tokens()

    from app.core.message_output_truncated_migration import (
        init_message_output_truncated,
    )

    await init_message_output_truncated()

    from app.core.bot_activity_migration import init_bot_activity_schema

    await init_bot_activity_schema()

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
    from app.core.tool_policy_migration import apply_tool_connection_constraints

    # These constraints enforce connection identity that the ORM cannot
    # express. A failure means an incompatible or inconsistent schema, so it
    # must not be recorded as a completed revision.
    await apply_tool_connection_constraints()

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
    # Both helpers return explicitly when their table or dialect does not
    # apply; once they decide to act, a DDL failure is a migration failure.
    await init_observability_run_error_index()

    # pg_search depends on the authoritative knowledge tables above. Detect and
    # initialize it on the first startup; validate it on every later startup.
    await init_postgres_lexical_search()

    # Default roles, permissions and settings are required before serving.
    await init_db()
