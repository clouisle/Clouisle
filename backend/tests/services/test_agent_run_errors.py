"""Tests for two-tier AgentRun error classification, fallback copy, and diagnostics."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.i18n import t
from app.llm.errors import (
    AuthenticationError,
    ContentFilterError,
    ContextLengthError,
    InsufficientQuotaError,
    ModelDisabledError,
    ModelNotFoundError,
    ProviderError,
    QuotaExceededError,
    RateLimitError,
    TimeoutError as LLMTimeoutError,
)
from app.models.agent import MessageRole, MessageRoundRole, MessageRoundStatus
from app.models.agent_run import AgentRunStatus
from app.schemas.response import BusinessError
from app.services import observability_v2
from app.services.agent_run_errors import (
    MAX_ERROR_DETAIL_LENGTH,
    build_error_detail,
    classify_and_format_agent_error,
)


def test_connection_error_returns_friendly_fallback_and_full_detail():
    class FakeAPIConnectionError(Exception):
        pass

    root = ConnectionRefusedError("[Errno 61] Connection refused")
    sdk_err = FakeAPIConnectionError("Connection error.")
    sdk_err.__cause__ = root
    wrapped = ProviderError("Connection error.", provider="openai", model="gpt-4o")
    wrapped.__cause__ = sdk_err
    wrapped.details["original_error"] = "FakeAPIConnectionError"

    code, msg_zh, detail = classify_and_format_agent_error(wrapped, locale="zh")
    _, msg_en, _ = classify_and_format_agent_error(wrapped, locale="en")

    assert code == "ProviderError"
    assert msg_zh == t("agent_run_connection_error", lang="zh")
    assert msg_en == t("agent_run_connection_error", lang="en")
    assert "Connection error." not in msg_zh
    assert "Connection error." not in msg_en
    assert "ProviderError: Connection error." in detail
    assert "provider=openai" in detail
    assert "model=gpt-4o" in detail
    assert "FakeAPIConnectionError: Connection error." in detail
    assert "ConnectionRefusedError: [Errno 61] Connection refused" in detail


@pytest.mark.parametrize(
    ("exc_factory", "expected_key"),
    [
        (
            lambda: LLMTimeoutError("Read timed out", provider="openai", model="m"),
            "agent_run_timeout_error",
        ),
        (
            lambda: RateLimitError(
                "429 too many requests", provider="openai", model="m"
            ),
            "agent_run_rate_limit_error",
        ),
        (
            lambda: QuotaExceededError("quota", quota_type="tokens", model="m"),
            "agent_run_quota_error",
        ),
        (
            lambda: InsufficientQuotaError("balance low", provider="openai", model="m"),
            "agent_run_quota_error",
        ),
        (
            lambda: AuthenticationError("bad key", provider="openai", model="m"),
            "agent_run_auth_error",
        ),
        (lambda: ModelNotFoundError("404", model="m"), "agent_run_model_unavailable"),
        (
            lambda: ModelDisabledError("disabled", model="m"),
            "agent_run_model_unavailable",
        ),
        (
            lambda: ContentFilterError("blocked", provider="openai", model="m"),
            "agent_run_content_filter",
        ),
        (
            lambda: ContextLengthError("too long", max_tokens=100, actual_tokens=200),
            "context_budget_exceeded",
        ),
        (
            lambda: ProviderError(
                "unexpected 502", status_code=502, provider="openai", model="m"
            ),
            "agent_run_service_unavailable",
        ),
        (lambda: RuntimeError("internal bug"), "agent_run_service_unavailable"),
    ],
)
def test_classify_agent_error_maps_all_categories(exc_factory, expected_key):
    exc = exc_factory()
    code, msg_zh, detail = classify_and_format_agent_error(exc, locale="zh")
    assert code == type(exc).__name__
    assert msg_zh == t(expected_key, lang="zh")
    assert type(exc).__name__ in detail


def test_classify_preserves_business_error_translation():
    exc = BusinessError(msg_key="agent_tool_connection_required", tool_name="Linear")
    code, msg, detail = classify_and_format_agent_error(exc, locale="en")
    assert code == "BusinessError"
    assert msg == t("agent_tool_connection_required", lang="en", tool_name="Linear")
    assert "msg_key=agent_tool_connection_required" in detail


def test_build_error_detail_redacts_secrets_and_truncates():
    err = ProviderError(
        "x" * (MAX_ERROR_DETAIL_LENGTH + 500), provider="openai", model="gpt-4o"
    )
    err.details["api_key"] = "sk-secret"
    err.details["status_code"] = 502

    detail = build_error_detail(err)
    assert "sk-secret" not in detail
    assert len(detail) <= MAX_ERROR_DETAIL_LENGTH
    assert detail.endswith("...")


@pytest.mark.asyncio
async def test_build_message_round_payloads_gates_error_detail(monkeypatch):
    from app.api.v1.endpoints import chat as chat_endpoints

    run_id = uuid4()
    msg_id = uuid4()
    conv_id = uuid4()
    round_id = uuid4()
    canonical = SimpleNamespace(
        id=msg_id,
        conversation_id=conv_id,
        role=MessageRole.ASSISTANT,
        content="Sorry, I couldn't reach the AI service right now.",
        images=None,
        file_urls=None,
        tool_calls=None,
        tool_call_id=None,
        tool_name=None,
        reasoning_content=None,
        model_used="gpt-4o",
        token_usage=None,
        duration_ms=10,
        first_token_ms=None,
        is_manually_stopped=False,
        rag_context=None,
        created_at=datetime.now(UTC),
        round_id=round_id,
        round_index=1,
        round_role=MessageRoundRole.ASSISTANT_FINAL,
        is_round_canonical=True,
        iteration_index=1,
        round_status=MessageRoundStatus.ERROR,
        parent_id=None,
        branch_parent_id=None,
        is_active=True,
        version_number=1,
        version_count=1,
        versions=None,
    )

    class _RunQuery:
        def annotate(self, **_kwargs):
            return self

        async def values(self, *_fields):
            return [
                {
                    "id": run_id,
                    "canonical_message_id": msg_id,
                    "active_round_id": round_id,
                    "compression_events": None,
                    "status": AgentRunStatus.FAILED,
                    "error_code": "ProviderError",
                    "error_message": "Sorry, I couldn't reach the AI service right now.",
                    "error_detail": "ProviderError: Connection error. | provider=openai",
                    "finished_at": datetime.now(UTC),
                }
            ]

    monkeypatch.setattr(
        chat_endpoints, "build_round_steps_map", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        chat_endpoints._AgentRunModel, "filter", lambda **_kwargs: _RunQuery()
    )

    user_payloads = await chat_endpoints.build_message_round_payloads([canonical])
    assert str(user_payloads[0]["run_id"]) == str(run_id)
    assert user_payloads[0]["error_code"] == "ProviderError"
    assert (
        user_payloads[0]["error_message"]
        == "Sorry, I couldn't reach the AI service right now."
    )
    assert user_payloads[0]["error_detail"] is None

    admin_payloads = await chat_endpoints.build_message_round_payloads(
        [canonical], include_error_detail=True
    )
    assert (
        admin_payloads[0]["error_detail"]
        == "ProviderError: Connection error. | provider=openai"
    )


@pytest.mark.asyncio
async def test_observability_run_detail_includes_agent_run_error_detail(monkeypatch):
    run_id = uuid4()
    conv_id = uuid4()
    submitted_at = datetime(2026, 10, 8, tzinfo=UTC)
    row = SimpleNamespace(
        id=run_id,
        source="agent",
        resource_id=str(uuid4()),
        resource_name="Support Agent",
        team_id=str(uuid4()),
        team_name="Support",
        status="failed",
        submitted_at=submitted_at,
        started_at=submitted_at,
        message_started_at=submitted_at,
        finished_at=submitted_at,
        queue_duration_ms=10,
        execution_duration_ms=20,
        total_duration_ms=30,
        first_token_ms=None,
        total_tokens=0,
        model_name="gpt-4o",
        error_category="execution",
        error_code="ProviderError",
        trace_available=True,
        trace_complete=False,
        dependency_metrics=[],
        dependency_metrics_truncated=False,
    )

    class _AgentRunQuery:
        def first(self):
            return self

        async def values(self, *_fields):
            return {
                "error_code": "ProviderError",
                "error_message": "Friendly fallback",
                "error_detail": "ProviderError: Connection error. | provider=openai",
                "conversation_id": conv_id,
            }

    monkeypatch.setattr(
        observability_v2.ObservabilityRun, "get_or_none", AsyncMock(return_value=row)
    )
    monkeypatch.setattr(
        observability_v2.AgentRun, "filter", lambda **_kwargs: _AgentRunQuery()
    )
    monkeypatch.setattr(
        "app.services.observability_payload.payload_metadata",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        "app.services.observability_trajectory.trajectory_entries",
        AsyncMock(return_value=[]),
    )

    detail = await observability_v2.run_detail("agent", run_id)
    assert detail is not None
    assert detail["run"]["error_message"] == "Friendly fallback"
    assert (
        detail["run"]["error_detail"]
        == "ProviderError: Connection error. | provider=openai"
    )
    assert detail["run"]["conversation_id"] == str(conv_id)


@pytest.mark.asyncio
async def test_init_agent_run_error_detail_migrates_legacy_sqlite_table():
    from tortoise import Tortoise

    from app.core.agent_run_error_detail_migration import init_agent_run_error_detail

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        conn = Tortoise.get_connection("default")
        await conn.execute_query(
            "CREATE TABLE agent_runs (id TEXT PRIMARY KEY, error_code TEXT, error_message TEXT)"
        )
        await init_agent_run_error_detail()
        # Running a second time must be a safe no-op.
        await init_agent_run_error_detail()

        cols = await conn.execute_query_dict('PRAGMA table_info("agent_runs")')
        assert any(col["name"] == "error_detail" for col in cols)
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_init_agent_run_error_detail_postgres_path(monkeypatch):
    from app.core import agent_run_error_detail_migration as migration

    executed: list[str] = []

    class _FakePostgresConn:
        capabilities = SimpleNamespace(dialect="postgres")

        async def execute_query(self, sql: str):
            return 1, [{"table_name": "agent_runs"}]

    async def _exec(_conn, sql: str):
        executed.append(sql)

    monkeypatch.setattr(
        migration.Tortoise, "get_connection", lambda _name: _FakePostgresConn()
    )
    monkeypatch.setattr(migration, "execute_startup_migration_query", _exec)

    await migration.init_agent_run_error_detail()
    assert len(executed) == 1
    assert "ADD COLUMN IF NOT EXISTS error_detail TEXT" in executed[0]


@pytest.mark.asyncio
async def test_init_message_output_truncated_migrates_legacy_sqlite_table():
    from tortoise import Tortoise

    from app.core.message_output_truncated_migration import (
        init_message_output_truncated,
    )

    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        conn = Tortoise.get_connection("default")
        # Absent table must be a safe no-op before schema generation.
        await init_message_output_truncated()

        await conn.execute_query(
            "CREATE TABLE messages (id TEXT PRIMARY KEY, content TEXT, is_manually_stopped INTEGER NOT NULL DEFAULT 0)"
        )
        await init_message_output_truncated()
        # Running a second time must be a safe no-op.
        await init_message_output_truncated()

        cols = await conn.execute_query_dict('PRAGMA table_info("messages")')
        assert any(col["name"] == "is_output_truncated" for col in cols)

        await conn.execute_query(
            'ALTER TABLE messages ADD COLUMN "round_status" TEXT NULL'
        )
        await conn.execute_query(
            """
            INSERT INTO messages (id, content, is_manually_stopped, round_status, is_output_truncated)
            VALUES ('m1', 'partial', 0, 'output_truncated', 0),
                   ('m2', 'ok', 0, 'completed', 0)
            """
        )
        await init_message_output_truncated()
        rows = await conn.execute_query_dict(
            "SELECT id, round_status, is_output_truncated FROM messages ORDER BY id"
        )
        assert rows == [
            {"id": "m1", "round_status": "completed", "is_output_truncated": 1},
            {"id": "m2", "round_status": "completed", "is_output_truncated": 0},
        ]
    finally:
        await Tortoise.close_connections()


@pytest.mark.asyncio
async def test_init_message_output_truncated_postgres_path(monkeypatch):
    from app.core import message_output_truncated_migration as migration

    executed: list[tuple[str, float | None]] = []
    tables_result: list[dict[str, str]] = []
    batch_counts = [5000, 3]

    class _FakePostgresConn:
        capabilities = SimpleNamespace(dialect="postgres")

        async def execute_query(self, sql: str):
            return len(tables_result), tables_result

    async def _exec(_conn, sql: str, timeout_seconds: float | None = None):
        executed.append((sql, timeout_seconds))
        if "WITH batch AS" in sql and batch_counts:
            return batch_counts.pop(0), []
        return 0, []

    monkeypatch.setattr(
        migration.Tortoise, "get_connection", lambda _name: _FakePostgresConn()
    )
    monkeypatch.setattr(migration, "execute_startup_migration_query", _exec)

    await migration.init_message_output_truncated()
    assert executed == []

    tables_result = [{"table_name": "messages"}]
    await migration.init_message_output_truncated()
    assert len(executed) == 3
    assert (
        "ADD COLUMN IF NOT EXISTS is_output_truncated BOOLEAN NOT NULL DEFAULT FALSE"
        in executed[0][0]
    )
    assert executed[0][1] is None
    assert "WHERE round_status = 'output_truncated'" in executed[1][0]
    assert executed[1][1] == 60.0
    assert "WHERE round_status = 'output_truncated'" in executed[2][0]
    assert executed[2][1] == 60.0
