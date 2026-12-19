"""Required-migration failure propagation in the real bootstrap sequence.

These tests keep the orchestration code under test and replace only the
individual migration helpers, because the legacy helpers execute
PostgreSQL-only DDL. They assert that a helper failure escapes
``run_bootstrap_steps`` (and therefore prevents a schema revision), while a
helper skipped for a not-yet-created table is replayed after schema generation.
"""

from __future__ import annotations

import pytest
from tortoise import Tortoise

from app.core import api_key_approval_migration
from app.core import database_tool_migration
from app.core import db_bootstrap
from app.core import execution_history_migration
from app.core import feishu_agent_migration
from app.core import init_data
from app.core import integration_delivery_migration
from app.core import integration_migration
from app.core import message_output_truncated_migration
from app.core import runtime_schema
from app.core import sso_link_migration
from app.core import tool_approval_caller_migration
from app.core import tool_approval_policy_cutover
from app.core import tool_policy_migration
from app.core import tool_secret_migration
from app.core import web_search_migration
from app.core import wechat_migration
from app.core.runtime_schema import current_schema_revision, ensure_runtime_schema

_INIT_DATA_STEPS = (
    "init_agent_tools_credentials",
    "init_agent_powered_by_text",
    "init_agent_attachment_fields",
    "init_user_locale_field",
    "fix_cascade_delete_policies",
    "init_workflow_visibility_field",
    "init_retired_workflow_policy_defaults",
    "init_agent_visibility_values",
    "init_agent_streaming_config",
    "init_agent_context_compression_config",
    "init_message_manual_stop_field",
    "init_message_first_token_field",
    "init_message_round_fields",
    "init_message_branch_parent_field",
    "init_message_history_index",
    "init_feishu_placeholder_emails",
    "init_conversation_context_summary_columns",
    "init_conversation_memory_watermark_column",
    "init_assets_tables",
    "init_colsland_document_folder_field",
    "init_colsland_project_icon_width",
    "init_colsland_project_custom_properties",
    "init_colsland_trash_fields",
    "init_colsland_history_fields",
    "init_im_rich_media_columns",
    "init_agent_run_fields",
    "init_observability_run_error_index",
    "init_observability_tool_payload_table",
    "init_observability_trajectory_table",
    "init_observability_run_fields",
    "init_agent_user_input_request",
    "init_agent_hide_tool_calls_field",
    "init_agent_hide_message_actions_reasoning_fields",
    "init_agent_enable_citations_field",
    "init_agent_hide_artifact_list_field",
    "init_agent_memory_fields",
    "init_memory_tables",
    "init_agent_media_generation_fields",
    "init_password_expiration",
    "init_permission_is_system_field",
    "init_user_approval_status_field",
    "init_totp_fields",
    "init_agent_kb_search_mode",
    "init_chunk_status",
    "init_embed_config",
    "init_workflow_run_page_config",
    "init_workflow_pause_requests_table",
    "drop_model_provider_uniqueness",
    "migrate_model_input_modalities",
    "revert_channel_id_to_model_id",
    "init_kb_rerank_fields",
    "init_kb_visibility_fields",
    "init_tool_visibility_fields",
    "init_tool_database_config",
    "init_tool_type_field",
    "init_skills_table",
    "init_clouisle_import_sessions_table",
    "init_postgres_lexical_search",
    "drop_obsolete_retrieval_evaluation_tables",
    "init_db",
)

_EXTERNAL_STEPS = (
    (integration_migration, "migrate_integration_schema", None),
    (integration_migration, "initialize_integrations", None),
    (tool_policy_migration, "migrate_tool_policy_schema", None),
    (tool_policy_migration, "apply_tool_connection_constraints", None),
    (api_key_approval_migration, "migrate_api_key_approval_schema", None),
    (sso_link_migration, "migrate_sso_link_sessions", None),
    (execution_history_migration, "migrate_execution_history_schema", None),
    (
        tool_approval_caller_migration,
        "migrate_caller_only_tool_confirmation",
        {"executions_cancelled": 0, "tools_with_legacy_gates": 0},
    ),
    (
        tool_approval_policy_cutover,
        "migrate_removed_approval_policy_layers",
        {"executions_cancelled": 0},
    ),
    (database_tool_migration, "migrate_custom_database_tools", {"tools": 0}),
    (tool_secret_migration, "migrate_legacy_tool_secrets", {}),
    (wechat_migration, "migrate_wechat_knowledge_schema", None),
    (feishu_agent_migration, "migrate_feishu_agent_selection", None),
    (integration_delivery_migration, "migrate_integration_deliveries", None),
    (web_search_migration, "migrate_site_web_search", None),
    (message_output_truncated_migration, "init_message_output_truncated", None),
)


def _stub_bootstrap(
    monkeypatch,
    *,
    fail: str | None = None,
    keep: tuple[str, ...] = (),
    events: list[str] | None = None,
    stub_schema_generation: bool = True,
) -> None:
    """Replace every migration helper except ``keep`` (and optionally fail one)."""

    async def noop() -> None:
        return None

    def result(value):
        async def fake():
            return value

        return fake

    def raiser(name: str):
        async def raise_migration_failure() -> None:
            raise RuntimeError(f"{name} failed")

        return raise_migration_failure

    for name in _INIT_DATA_STEPS:
        if name in keep:
            continue
        if name == fail:
            monkeypatch.setattr(init_data, name, raiser(name))
        else:
            monkeypatch.setattr(init_data, name, noop)

    for module, name, value in _EXTERNAL_STEPS:
        if name in keep:
            continue
        if name == fail:
            monkeypatch.setattr(module, name, raiser(name))
        else:
            monkeypatch.setattr(module, name, result(value))

    if stub_schema_generation:
        monkeypatch.setattr(Tortoise, "generate_schemas", noop)
        return

    real_generate_schemas = Tortoise.generate_schemas

    async def generate_schemas_and_record() -> None:
        if events is not None:
            events.append("generate_schemas")
        await real_generate_schemas()

    monkeypatch.setattr(Tortoise, "generate_schemas", generate_schemas_and_record)


async def _init_sqlite(generate: bool = True) -> None:
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    if generate:
        await Tortoise.generate_schemas()


@pytest.mark.anyio
async def test_required_pre_schema_migration_failure_stops_the_sequence(monkeypatch):
    await _init_sqlite()
    events: list[str] = []

    async def later_migration() -> None:
        events.append("init_user_locale_field")

    monkeypatch.setattr(init_data, "init_user_locale_field", later_migration)
    _stub_bootstrap(monkeypatch, fail="migrate_tool_policy_schema")
    try:
        with pytest.raises(RuntimeError, match="migrate_tool_policy_schema failed"):
            await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()

    assert events == []


@pytest.mark.anyio
async def test_required_legacy_column_migration_failure_propagates(monkeypatch):
    await _init_sqlite()
    _stub_bootstrap(monkeypatch, fail="init_conversation_memory_watermark_column")
    try:
        with pytest.raises(
            RuntimeError, match="init_conversation_memory_watermark_column failed"
        ):
            await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_required_legacy_data_migration_failure_propagates(monkeypatch):
    await _init_sqlite()
    _stub_bootstrap(monkeypatch, fail="init_agent_visibility_values")
    try:
        with pytest.raises(RuntimeError, match="init_agent_visibility_values failed"):
            await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_post_generation_migration_failure_propagates(monkeypatch):
    await _init_sqlite()
    _stub_bootstrap(monkeypatch, fail="migrate_legacy_tool_secrets")
    try:
        with pytest.raises(RuntimeError, match="migrate_legacy_tool_secrets failed"):
            await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_seed_failure_propagates(monkeypatch):
    await _init_sqlite()
    _stub_bootstrap(monkeypatch, fail="init_db")
    try:
        with pytest.raises(RuntimeError, match="init_db failed"):
            await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_failure_does_not_record_revision_and_retry_succeeds(monkeypatch):
    await _init_sqlite()
    _stub_bootstrap(monkeypatch, fail="init_agent_run_fields")
    try:
        with pytest.raises(RuntimeError, match="init_agent_run_fields failed"):
            await ensure_runtime_schema()
        assert await current_schema_revision() is None

        async def recovered() -> None:
            return None

        monkeypatch.setattr(init_data, "init_agent_run_fields", recovered)
        await ensure_runtime_schema()
        assert await current_schema_revision() == runtime_schema.SCHEMA_REVISION
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_absent_table_migrations_replay_after_schema_generation(monkeypatch):
    await _init_sqlite(generate=False)
    events: list[str] = []

    async def record_fix_cascade() -> None:
        events.append("fix_cascade_delete_policies")

    monkeypatch.setattr(init_data, "fix_cascade_delete_policies", record_fix_cascade)
    _stub_bootstrap(
        monkeypatch,
        keep=("fix_cascade_delete_policies",),
        events=events,
        stub_schema_generation=False,
    )
    try:
        await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()

    assert events == ["generate_schemas", "fix_cascade_delete_policies"]


@pytest.mark.anyio
async def test_partial_upgrade_replays_a_deferred_multi_table_migration(monkeypatch):
    await _init_sqlite()
    await Tortoise.get_connection("default").execute_query("DROP TABLE tool_shares")
    events: list[str] = []

    async def record_fix_cascade() -> None:
        events.append("fix_cascade_delete_policies")

    monkeypatch.setattr(init_data, "fix_cascade_delete_policies", record_fix_cascade)
    _stub_bootstrap(
        monkeypatch,
        keep=("fix_cascade_delete_policies",),
        events=events,
        stub_schema_generation=False,
    )
    try:
        await db_bootstrap.run_bootstrap_steps()
    finally:
        await Tortoise.close_connections()

    assert events == ["generate_schemas", "fix_cascade_delete_policies"]
