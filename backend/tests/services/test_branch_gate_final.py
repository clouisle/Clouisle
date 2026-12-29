from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from pycrdt import Doc, XmlElement, XmlFragment
from tortoise import Tortoise

from app.llm.adapters.chat.anthropic_adapter import AnthropicAdapter
from app.llm.adapters.chat.openai_compatible_adapter import OpenAICompatibleAdapter
from app.llm.errors import InvalidRequestError
from app.llm.types import Message, MessageRole
from app.models.agent import AgentStatus, Conversation
from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
from app.models.bot_activity import (
    BotActivity,
    BotActivityCallbackStatus,
    BotActivityKind,
    BotActivityStatus,
    BotActivityTargetType,
)
from app.models.user import User
from app.schemas.response import BusinessError
from app.services import agent_run_worker as worker
from app.services import bot_activity as bot_svc
from app.services import builtin_tools
from app.services import chat_context
from app.services import colsland_bot_doc_edit as doc_edit
from app.services.colsland_bot import ensure_colsland_bot


def test_chat_context_omitted_asset_view_and_builtin_tools_branches():
    # _build_omitted_asset_view_content edge cases
    assert (
        chat_context._build_omitted_asset_view_content("{}", tool_name="other") is None
    )
    assert (
        chat_context._build_omitted_asset_view_content(
            "not-json", tool_name="view_asset"
        )
        is None
    )
    assert (
        chat_context._build_omitted_asset_view_content(
            json.dumps(
                {
                    "kind": "asset.view.persisted",
                    "version": 1,
                    "display": {"name": "a.png"},
                    "marker": "{bad-json",
                }
            ),
            tool_name="view_asset",
        )
        is None
    )
    assert (
        chat_context._build_omitted_asset_view_content(
            json.dumps({"kind": "other", "version": 2}), tool_name="view_asset"
        )
        is None
    )
    rendered = chat_context._build_omitted_asset_view_content(
        json.dumps(
            {
                "kind": "asset.view.persisted",
                "version": 1,
                "display": {"label": "chart"},
                "marker": json.dumps(
                    {
                        "kind": "asset.view",
                        "version": 1,
                        "ref": "asset_1",
                        "modality": "image",
                    }
                ),
            }
        ),
        tool_name="view_asset",
    )
    assert rendered is not None
    parsed = json.loads(rendered)
    assert parsed["ref"] == "asset_1"
    assert parsed["modality"] == "image"
    assert parsed["omitted_from_context"] is True

    # builtin_tools helpers
    assert builtin_tools.parse_optional_uuid("") is None
    uid = uuid4()
    assert builtin_tools.parse_optional_uuid(str(uid)) == uid
    with pytest.raises(BusinessError):
        builtin_tools.parse_optional_uuid("not-a-uuid")
    assert builtin_tools.extract_builtin_binding({}) == {
        "connection_mode": None,
        "connection_id": None,
    }
    assert builtin_tools.extract_builtin_binding(
        {"config": {"connectionMode": "oauth", "connectionId": "c1"}}
    ) == {
        "connection_mode": "oauth",
        "connection_id": "c1",
    }
    assert builtin_tools.extract_builtin_binding(
        {"connection_mode": "api_key", "connection_id": "c2"}
    ) == {
        "connection_mode": "api_key",
        "connection_id": "c2",
    }


@pytest.mark.anyio
async def test_anthropic_and_openai_compatible_remaining_branches():
    adapter = AnthropicAdapter(
        SimpleNamespace(
            id="a1",
            provider="anthropic",
            model_id="claude-sonnet-4-6",
            api_key="sk-fake",
            base_url=None,
            config={},
            default_params={"temperature": 0.2},
            max_tokens=None,
            temperature=0.2,
            top_p=None,
            presence_penalty=None,
            frequency_penalty=None,
            thinking=None,
            reasoning_effort=None,
            extra_body={},
        )
    )
    cfg, eff = adapter._thinking_request_config(
        {"thinking": {"type": "between_tools"}, "reasoning_effort": "low"},
        4096,
    )
    assert cfg == {"type": "between_tools"} and eff == "low"

    # json_schema without nested "schema" key + top-level schema + transform error
    with patch("anthropic.transform_schema", return_value={"type": "object"}):
        out = adapter._structured_output_config(
            {"type": "json_schema", "json_schema": {"type": "object", "properties": {}}}
        )
        assert out == {"format": {"type": "json_schema", "schema": {"type": "object"}}}
        out2 = adapter._structured_output_config(
            {"type": "json_schema", "schema": {"type": "object"}}
        )
        assert out2 == {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    with (
        patch("anthropic.transform_schema", side_effect=ValueError("invalid schema")),
        pytest.raises(InvalidRequestError, match="Invalid Anthropic JSON schema"),
    ):
        adapter._structured_output_config(
            {"type": "json_schema", "json_schema": {"schema": {"type": "object"}}}
        )

    # _request_params legacy temperature branch
    legacy = AnthropicAdapter(
        SimpleNamespace(
            id="a2",
            provider="anthropic",
            model_id="claude-sonnet-4-5",
            api_key="sk-fake",
            base_url=None,
            config={"anthropic_version": "2023-06-01"},
            default_params={"temperature": 0.3},
            max_tokens=None,
            temperature=0.3,
            top_p=None,
            presence_penalty=None,
            frequency_penalty=None,
            thinking=None,
            reasoning_effort=None,
            extra_body={},
        )
    )
    params = legacy._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        {},
    )
    assert params["temperature"] == 0.3

    # OpenAICompatibleAdapter Mistral thinking content conversion branch
    mistral = OpenAICompatibleAdapter(
        SimpleNamespace(
            id="m1",
            provider="custom",
            model_id="magistral-medium",
            api_key="mk",
            base_url="https://api.mistral.ai/v1",
            config={},
            default_params={},
            max_tokens=None,
            temperature=None,
            top_p=None,
            presence_penalty=None,
            frequency_penalty=None,
            thinking=None,
            reasoning_effort=None,
            extra_body={},
        ),
        provider_hint="mistral",
    )
    fake_msg = SimpleNamespace(
        content=[
            {"type": "thinking", "thinking": [{"type": "text", "text": "reason"}]},
            {"type": "text", "text": "final"},
        ],
        tool_calls=None,
        model_extra={},
    )
    fake_client = MagicMock()
    fake_client.chat.completions.create = AsyncMock(
        return_value=SimpleNamespace(
            id="resp-1",
            model="magistral-medium",
            choices=[SimpleNamespace(message=fake_msg, finish_reason="stop")],
            usage=None,
        )
    )
    fake_client.close = AsyncMock()
    with (
        patch(
            "openai.AsyncOpenAI",
            return_value=fake_client,
        ),
        patch(
            "app.llm.adapters.chat.openai_compatible_adapter.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
    ):
        parsed_resp = await mistral.chat([Message(role=MessageRole.USER, content="hi")])
    assert parsed_resp.content == "final"
    assert parsed_resp.reasoning_content == "reason"
    assert parsed_resp.provider_parts is not None


def test_doc_edit_yjs_metadata_extraction_branches():
    ydoc = Doc()
    root = ydoc.get("document-store", type=XmlFragment)
    with ydoc.transaction():
        group = XmlElement("blockGroup")
        root.children.append(group)
        # Non-blockContainer skipped
        group.children.append(XmlElement("paragraph"))
        # Nested blockGroup walked
        inner_group = XmlElement("blockGroup")
        group.children.append(inner_group)
        # Table block with headerRow
        bc_table = XmlElement("blockContainer", attributes={"id": "tbl-1"})
        inner_group.children.append(bc_table)
        tbl = XmlElement("table")
        bc_table.children.append(tbl)
        row = XmlElement("tableRow")
        tbl.children.append(row)
        row.children.append(XmlElement("tableHeader"))
        # Code block with language
        bc_code = XmlElement("blockContainer", attributes={"id": "code-1"})
        inner_group.children.append(bc_code)
        bc_code.children.append(
            XmlElement("codeBlock", attributes={"language": "rust"})
        )

    state = ydoc.get_update()
    meta = doc_edit.extract_block_metadata_from_yjs(state)
    assert meta["tbl-1"]["header_row"] is True
    assert meta["code-1"]["language"] == "rust"


@pytest.mark.anyio
async def test_agent_run_worker_prior_discovered_tools_and_bot_activity_edges():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    await Tortoise.generate_schemas()
    try:
        alice = await User.create(
            id=uuid4(),
            username="alice",
            email="alice@example.com",
            hashed_password="x",
            is_active=True,
            locale="en",
        )
        _bot, bot_agent = await ensure_colsland_bot(alice)
        conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Primary",
            is_internal_worker=False,
        )
        prior_run = await AgentRun.create(
            id=uuid4(),
            agent=bot_agent,
            conversation=conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.COMPLETED,
            worker_payload={"discovered_tools": ["colsland_read_document"]},
        )
        captured: dict = {}

        async def _fake_build(_tools, *, loaded_names=None, **_kwargs):
            captured["loaded_names"] = loaded_names
            return None

        with patch(
            "app.services.tool_discovery.build_tool_discovery", side_effect=_fake_build
        ):
            await worker._build_tool_discovery_state(
                [],
                payload={
                    "run_id": str(uuid4()),
                    "conversation_id": str(conv.id),
                },
                agent=bot_agent,
                user_id=alice.id,
            )
        assert captured["loaded_names"] is None
        assert prior_run.id is not None

        # When tool discovery is called directly with explicit prior_runs query mock:
        with (
            patch(
                "app.services.tool_discovery.build_tool_discovery",
                side_effect=_fake_build,
            ),
            patch.object(
                worker.AgentRun,
                "filter",
                return_value=SimpleNamespace(
                    exclude=lambda **_kw: SimpleNamespace(
                        order_by=lambda *_a: SimpleNamespace(
                            limit=lambda _n: AsyncMock(return_value=[prior_run])()
                        )
                    )
                ),
            ),
        ):
            await worker._build_tool_discovery_state(
                [],
                payload={
                    "run_id": str(uuid4()),
                    "conversation_id": str(conv.id),
                },
                agent=bot_agent,
                user_id=alice.id,
            )
        assert captured["loaded_names"] == ["colsland_read_document"]

        # Exception branch in prior_runs lookup is swallowed safely
        with patch(
            "app.services.tool_discovery.build_tool_discovery", side_effect=_fake_build
        ):
            await worker._build_tool_discovery_state(
                [],
                payload={
                    "run_id": "not-a-uuid",
                    "conversation_id": str(conv.id),
                },
                agent=bot_agent,
                user_id=alice.id,
            )

        # bot_activity: steer continuation when worker_conversation_id is None creates new conv with result_summary prefix
        act_no_worker = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            worker_conversation_id=None,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            status=BotActivityStatus.COMPLETED,
            kind=BotActivityKind.TASK,
            title="Old Task",
            result_summary="Previous output summary",
            callback_status=BotActivityCallbackStatus.DELIVERED,
        )
        sub = MagicMock()
        sub.run_id = uuid4()
        sub.dispatch = AsyncMock()
        with (
            patch(
                "app.services.agent_submission.submit_chat_run",
                new=AsyncMock(return_value=sub),
            ) as mock_submit,
            patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()),
            patch.object(bot_svc, "publish_bot_activity_event", new=AsyncMock()),
        ):
            res = await bot_svc.steer_bot_activity(
                activity_id=act_no_worker.id,
                user=alice,
                instruction="refine section 2",
            )
            assert res["mode"] == "continued"
            sent_msg = mock_submit.await_args.kwargs["chat_in"].message
            assert "Previous output summary" in sent_msg
            assert "refine section 2" in sent_msg

        # steer continuation failure marks activity FAILED
        act_no_worker.status = BotActivityStatus.COMPLETED
        await act_no_worker.save(update_fields=["status"])
        with (
            patch(
                "app.services.agent_submission.submit_chat_run",
                new=AsyncMock(side_effect=RuntimeError("submit err")),
            ),
            patch.object(bot_svc, "publish_bot_activity_event", new=AsyncMock()),
        ):
            with pytest.raises(RuntimeError, match="submit err"):
                await bot_svc.steer_bot_activity(
                    activity_id=act_no_worker.id,
                    user=alice,
                    instruction="retry",
                )
        await act_no_worker.refresh_from_db()
        assert act_no_worker.status == BotActivityStatus.FAILED

        # sync_bot_activity_terminal: missing run -> None, cancelled -> suppressed, exception swallowed
        assert (
            await bot_svc.sync_bot_activity_terminal(
                uuid4(), status=BotActivityStatus.COMPLETED
            )
            is None
        )
        cancel_run_id = uuid4()
        act_cancel = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=cancel_run_id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Cancel Me",
        )
        with patch.object(bot_svc, "publish_bot_activity_event", new=AsyncMock()):
            done_cancel = await bot_svc.sync_bot_activity_terminal(
                cancel_run_id,
                status=BotActivityStatus.CANCELLED,
                error_message="stopped",
            )
            assert done_cancel is not None
            assert done_cancel.callback_status == BotActivityCallbackStatus.SUPPRESSED
        assert act_cancel.id is not None

        # _build_system_prompt + Coordinator ledger injection path in chat_context
        from app.services.chat_context import _build_system_prompt

        assert _build_system_prompt(
            agent=bot_agent, conversation=conv, user_locale="en"
        )
        assert bot_agent.status == AgentStatus.PUBLISHED
    finally:
        await Tortoise.close_connections()
