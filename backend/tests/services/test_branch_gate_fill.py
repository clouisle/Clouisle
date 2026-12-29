from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError as OpenAIAuthError,
    BadRequestError,
    RateLimitError as OpenAIRateLimitError,
)
import httpx2

from app.llm.adapters.image.openai_responses import OpenAIResponsesImageAdapter
from app.llm.adapters.video.siliconflow import SiliconFlowVideoAdapter
from app.llm.errors import (
    AuthenticationError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
)
from app.llm.types import ImageContent, ImageGenerationRequest, VideoGenerationRequest
from app.schemas.response import BusinessError
from app.services import colsland_bot_admin_crud_tools as admin_crud
from app.services import colsland_bot_asset_authoring_tools as asset_auth
from app.services import colsland_bot_kb_manage_tools as kb_manage
from app.services import colsland_bot_orchestration_tools as orch


def test_bot_tool_helper_branches_for_coverage_gate():
    # orchestration helpers
    assert orch._truncate_outputs(None) == (None, False, 0)
    assert orch._truncate_outputs(object())[1] is False
    assert orch._compute_wall_time_ms(None, None, None) is None
    t1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert orch._compute_wall_time_ms(None, None, t1) is None
    assert orch._compute_wall_time_ms(t1, None, "bad") is None
    assert orch._is_valid_file_item({"url": "https://x/a.png"}) is True
    assert orch._is_valid_file_item("https://x/a.png") is True
    assert orch._is_valid_file_item(123) is False

    # admin_crud helpers
    assert admin_crud._iso_or_none(None) is None
    assert admin_crud._iso_or_none("2026-01-01") == "2026-01-01"
    assert admin_crud._iso_or_none(t1).startswith("2026-01-01")
    with pytest.raises(BusinessError):
        admin_crud._parse_uuid(None, field_name="id")
    with pytest.raises(BusinessError):
        admin_crud._parse_uuid("not-uuid", field_name="id")
    assert admin_crud._mask_secret_dict({"api_key": "abc", "password": "pw"}) == {
        "api_key": "***",
        "password": "***",
    }
    assert admin_crud._mask_secret_dict({"api_key": ""}) == {"api_key": None}

    # kb_manage helpers
    assert kb_manage._iso_or_none(None) is None
    assert kb_manage._iso_or_none("raw") == "raw"
    assert kb_manage._json_default(t1).startswith("2026-01-01")
    assert kb_manage._json_default(42) == "42"
    with pytest.raises(BusinessError):
        kb_manage._parse_uuid("", field_name="id")
    with pytest.raises(BusinessError):
        kb_manage._parse_uuid("bad", field_name="id")
    assert kb_manage._parse_optional_uuid(None, field_name="id") is None
    assert kb_manage._clamp_int(True, default=3, minimum=1, maximum=10) == 3
    assert kb_manage._clamp_int("x", default=3, minimum=1, maximum=10) == 3
    assert kb_manage._clean_optional_str(123) is None
    assert kb_manage._clean_optional_str("  ok  ") == "ok"

    # asset_authoring helpers
    assert asset_auth._iso_or_none(None) is None
    assert asset_auth._iso_or_none("raw") == "raw"
    assert asset_auth._truncate_text(None) is None
    assert asset_auth._truncate_text("a" * 500, 10).endswith("…")
    with pytest.raises(BusinessError):
        asset_auth._parse_uuid(None, field_name="id")
    with pytest.raises(BusinessError):
        asset_auth._parse_uuid("bad", field_name="id")
    assert asset_auth._clamp_int(True, default=4, minimum=1, maximum=10) == 4
    assert asset_auth._clamp_int("x", default=4, minimum=1, maximum=10) == 4
    assert asset_auth._clean_optional_str(None) is None
    assert asset_auth._clean_optional_str("  yes ") == "yes"


@pytest.mark.anyio
async def test_siliconflow_video_h3_and_error_branches():
    h3 = SiliconFlowVideoAdapter(
        SimpleNamespace(
            model_id="MiniMaxAI/MiniMax-H3",
            api_key="sf-key",
            base_url="https://api.siliconflow.cn/v1",
            config={"timeout": 5},
        )
    )
    with patch.object(h3.client, "create_task", new=AsyncMock(return_value={})):
        with pytest.raises(ProviderError):
            await h3.generate(VideoGenerationRequest(prompt="run"))

    p_no_img = h3._build_payload(
        VideoGenerationRequest(prompt="run", aspect_ratio="16:9", duration=5, seed=7)
    )
    assert p_no_img["ratio"] == "16:9" and p_no_img["seed"] == 7

    p_img = h3._build_payload(
        VideoGenerationRequest(
            prompt="run",
            duration=5,
            start_image=ImageContent(base64="YWJj", format="png"),
        )
    )
    assert p_img["images"][0]["role"] == "first_frame"

    non_h3 = SiliconFlowVideoAdapter(
        SimpleNamespace(
            model_id="Wan-AI/Wan2.2-I2V-A14B",
            api_key="sf-key",
            base_url="https://api.siliconflow.cn/v1",
            config={"timeout": 5},
        )
    )
    p_non_h3 = non_h3._build_payload(
        VideoGenerationRequest(
            prompt="walk",
            start_image=ImageContent(base64="YWJj", format="png"),
        )
    )
    assert "image" in p_non_h3


@pytest.mark.anyio
async def test_openai_responses_image_error_mappings():
    adapter = OpenAIResponsesImageAdapter(
        SimpleNamespace(
            provider="openai",
            model_id="gpt-image-2",
            api_key="sk-fake",
            base_url="https://api.openai.com/v1",
            config={"timeout": 5},
            default_params={},
        )
    )
    req = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    resp = httpx2.Response(400, request=req)
    resp_500 = httpx2.Response(500, request=req)

    for exc, expected_type in [
        (OpenAIAuthError("bad key", response=resp, body=None), AuthenticationError),
        (OpenAIRateLimitError("slow", response=resp, body=None), RateLimitError),
        (BadRequestError("invalid", response=resp, body=None), InvalidRequestError),
        (APITimeoutError(request=req), ProviderError),
        (APIConnectionError(request=req), ProviderError),
        (APIStatusError("oops", response=resp_500, body=None), ProviderError),
    ]:
        client = MagicMock()
        client.responses.create = AsyncMock(side_effect=exc)
        client.close = AsyncMock()
        with (
            patch(
                "openai.AsyncOpenAI",
                return_value=client,
            ),
            patch(
                "app.llm.adapters.image.openai_responses.get_llm_client_headers",
                new=AsyncMock(return_value={}),
            ),
        ):
            with pytest.raises(expected_type):
                await adapter.generate(ImageGenerationRequest(prompt="draw a cat"))
            client.close.assert_awaited_once()


def test_tool_output_renderers_and_volcengine_generation_extra_branches():
    from app.llm.adapters.audio.volcengine_generation import (
        VolcengineAudioGenerationAdapter,
    )
    from app.llm.types import AudioContent, AudioGenerationRequest
    from app.utils import tool_output_renderers as tor

    # tool_output_renderers remaining lines
    assert (
        tor._context_is_covered(
            {"line": 1, "text": "hello"},
            [{"line": 1, "text": "say hello world", "truncated": False}],
        )
        is True
    )
    assert tor._rows("not-a-list", identity_fields=("id",)) == []
    assert tor._web_results(
        {"results": [{"url": "https://x", "content": "c"}]}
    ).startswith("1. Untitled")
    assert tor._entries(
        {"rows": [{"id": "1"}], "answer": "ans", "message": "msg"},
        "rows",
        identity_fields=("id",),
    ).startswith("Answer: ans")
    assert tor._entries({"rows": "not-a-list"}, "rows", identity_fields=("id",))
    assert tor._knowledge_search({"contexts": "not-a-list"})

    # volcengine_generation payload validation branches
    vg = VolcengineAudioGenerationAdapter(
        SimpleNamespace(
            model_id="seed-audio-1.0",
            api_key="vk",
            base_url="https://openspeech.bytedance.com/api/v3",
            config={"timeout": 5},
            default_params={},
        )
    )
    with pytest.raises(InvalidRequestError):
        vg._build_payload(
            AudioGenerationRequest(prompt="hi", format="flac")  # type: ignore[arg-type]
        )
    vg_bad_rate = VolcengineAudioGenerationAdapter(
        SimpleNamespace(
            model_id="seed-audio-1.0",
            api_key="vk",
            base_url="https://openspeech.bytedance.com/api/v3",
            config={"timeout": 5, "sample_rate": 12345},
            default_params={},
        )
    )
    with pytest.raises(InvalidRequestError):
        vg_bad_rate._build_payload(
            AudioGenerationRequest(prompt="hi", format="ogg_opus")
        )

    p_ref, fmt = vg._build_payload(
        AudioGenerationRequest(
            prompt="hi",
            format="ogg_opus",
            audio_references=[AudioContent(base64="data:audio/wav;base64,YWJj")],
            extra_params={"watermark": True, "speech_rate": 1.0},
        )
    )
    assert fmt == "ogg_opus" and p_ref["watermark"] is True
    assert p_ref["audio_config"]["speech_rate"] == 1.0

    with pytest.raises(InvalidRequestError):
        vg._build_payload(
            AudioGenerationRequest(
                prompt="hi",
                format="wav",
                extra_params={"speaker": "speaker-1"},
                audio_references=[
                    AudioContent(url="https://x/1.wav"),
                    AudioContent(url="https://x/2.wav"),
                    AudioContent(url="https://x/3.wav"),
                ],
            )
        )

    vg_ark = VolcengineAudioGenerationAdapter(
        SimpleNamespace(
            model_id="doubao-seed-audio-1-5",
            api_key="vk",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            config={"timeout": 5, "watermark": False},
            default_params={},
        )
    )
    ark_payload, _ = vg_ark._build_ark_payload(
        AudioGenerationRequest(
            prompt="hi",
            format="wav",
            audio_references=[AudioContent(base64="YWJj", mime_type="audio/x-wav")],
        )
    )
    assert ark_payload["watermark"] is False
    assert "audio/wav" in ark_payload["content"][1]["audio_url"]["url"]
    with pytest.raises(InvalidRequestError):
        vg_bad_rate._build_ark_payload(
            AudioGenerationRequest(prompt="hi", format="ogg_opus")
        )


def test_gemini_and_openai_compatible_extra_branches():
    from app.llm.adapters.chat.gemini_adapter import GeminiAdapter
    from app.llm.adapters.chat.openai_compatible_adapter import OpenAICompatibleAdapter

    g3 = GeminiAdapter(
        SimpleNamespace(
            id="g3",
            provider="google",
            model_id="gemini-3-flash",
            api_key="gk",
            base_url="https://generativelanguage.googleapis.com/v1beta",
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
        )
    )
    assert (
        g3._prompt_block_reason(
            SimpleNamespace(
                prompt_feedback=SimpleNamespace(
                    block_reason="BLOCKED_REASON_UNSPECIFIED"
                )
            )
        )
        is None
    )
    assert (
        g3._prompt_block_reason(
            SimpleNamespace(prompt_feedback=SimpleNamespace(block_reason="SAFETY"))
        )
        == "SAFETY"
    )
    assert g3._thinking_config({"thinking": False}) == {
        "include_thoughts": False,
        "thinking_level": "MINIMAL",
    }
    with pytest.raises(InvalidRequestError):
        g3._thinking_config({"thinking": True, "thinking_level": "bogus"})

    g25_pro = GeminiAdapter(
        SimpleNamespace(
            id="g25",
            provider="google",
            model_id="gemini-2.5-pro",
            api_key="gk",
            base_url=None,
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
        )
    )
    assert g25_pro._thinking_config(
        {"thinking": {"enabled": False, "include_thoughts": True}}
    ) == {"thinking_budget": 128, "include_thoughts": False}
    assert g25_pro._thinking_config({"thinking": {"enabled": True}}) == {
        "thinking_budget": 8192
    }

    # OpenAICompatibleAdapter openrouter reasoning options & qwen3.8-omni
    or_adapter = OpenAICompatibleAdapter(
        SimpleNamespace(
            id="or1",
            provider="custom",
            model_id="anthropic/claude-sonnet-4",
            api_key="ok",
            base_url="https://openrouter.ai/api/v1",
            config={},
            default_params={},
            max_tokens=None,
            temperature=None,
            top_p=None,
            presence_penalty=None,
            frequency_penalty=None,
            thinking={"enabled": True},
            reasoning_effort="high",
            extra_body={},
        ),
        provider_hint="custom",
    )
    or_opts = or_adapter._provider_request_options(
        stream=False, tools=None, thinking={"enabled": True}, reasoning_effort="high"
    )
    assert or_opts["reasoning"] == {"enabled": True, "effort": "high"}

    # Mistral content splitting with thinking block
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
    assert mistral._provider_hint == "mistral"


def test_bot_activity_truncate_and_serialize_edge_cases():
    from app.services import bot_activity as svc

    assert svc._truncate("short", 10) == "short"
    assert svc._truncate("a" * 20, 10) == ("a" * 9 + "…")
    assert svc._truncate("   ", 10) is None
    assert svc._truncate(None, 10) is None


@pytest.mark.anyio
async def test_bot_activity_extra_dispatch_and_steer_branches():
    from uuid import uuid4

    from tortoise import Tortoise

    from app.models.agent import Conversation
    from app.models.agent_run import AgentRun, AgentRunMode, AgentRunStatus
    from app.models.bot_activity import (
        BotActivity,
        BotActivityKind,
        BotActivityStatus,
        BotActivityTargetType,
    )
    from app.models.user import User
    from app.services import bot_activity as svc
    from app.services.colsland_bot import ensure_colsland_bot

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
        worker_conv = await Conversation.create(
            id=uuid4(),
            agent_id=bot_agent.id,
            user_id=alice.id,
            title="Worker",
            is_internal_worker=True,
        )
        run = await AgentRun.create(
            id=uuid4(),
            agent=bot_agent,
            conversation=worker_conv,
            user=alice,
            mode=AgentRunMode.SEND,
            status=AgentRunStatus.RUNNING,
        )
        act = await BotActivity.create(
            id=uuid4(),
            user_id=alice.id,
            bot_conversation_id=conv.id,
            worker_conversation_id=worker_conv.id,
            target_type=BotActivityTargetType.DEFAULT_WORKER,
            target_id=bot_agent.id,
            underlying_run_type="agent_run",
            underlying_run_id=run.id,
            status=BotActivityStatus.RUNNING,
            kind=BotActivityKind.TASK,
            title="Running",
            result_summary="prev",
        )
        # Active steer enqueues STEER input
        with (
            patch("app.services.agent_run_store.enqueue_input", new=AsyncMock()) as enq,
            patch("app.services.audit_log.AuditLogService.log", new=AsyncMock()),
            patch.object(svc, "publish_bot_activity_event", new=AsyncMock()),
        ):
            res = await svc.steer_bot_activity(
                activity_id=act.id, user=alice, instruction="add charts"
            )
            assert res["mode"] == "steered"
            enq.assert_awaited_once()

        # Max concurrent activities limit hit on dispatch
        with patch.object(svc, "MAX_ACTIVE_ACTIVITIES_PER_USER", 1):
            with pytest.raises(BusinessError):
                await svc.dispatch_bot_activity(
                    user=alice,
                    bot_conversation_id=conv.id,
                    title="Over limit",
                    instruction="run",
                )

            # Max concurrent activities limit hit on terminal continuation steer
            act.status = BotActivityStatus.COMPLETED
            await act.save(update_fields=["status"])
            with patch.object(svc, "MAX_ACTIVE_ACTIVITIES_PER_USER", 0):
                with pytest.raises(BusinessError):
                    await svc.steer_bot_activity(
                        activity_id=act.id, user=alice, instruction="continue"
                    )
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_extra_buffer_branches_media_and_authoring_helpers():
    from app.llm.tools.builtin import media as media_tool
    from app.services import colsland_bot_app_authoring_tools as app_auth
    from app.services import colsland_bot_ops_tools as ops_tools
    from app.services import colsland_bot_team_tools as team_tools

    # app_authoring helpers & _validate_workflow_definition error branches
    assert app_auth._iso_or_none(None) is None
    assert app_auth._iso_or_none("x") == "x"
    assert app_auth._parse_optional_uuid(None, field_name="id") is None
    assert app_auth._clean_optional_str(None) is None
    assert app_auth._clean_optional_str("  a ") == "a"
    wf = SimpleNamespace(team_id="t1")
    with (
        patch.object(
            app_auth.ExecutionPlan,
            "from_workflow",
            side_effect=RuntimeError("bad plan"),
        ),
        patch.object(
            app_auth,
            "validate_container_nodes",
            new=AsyncMock(side_effect=RuntimeError("bad c")),
        ),
        patch.object(
            app_auth,
            "validate_pause_approvers",
            new=AsyncMock(side_effect=RuntimeError("bad p")),
        ),
    ):
        errs = await app_auth._validate_workflow_definition(
            wf, {"nodes": [{"id": "n1"}]}
        )
        assert errs == ["bad plan", "bad c", "bad p"]

    # ops_tools helpers
    assert ops_tools._clean_optional_str(123) is None
    assert ops_tools._clean_optional_str("  ok ") == "ok"
    assert ops_tools._clamp_int(True, default=2, minimum=1, maximum=10) == 2
    assert ops_tools._clamp_int("x", default=2, minimum=1, maximum=10) == 2
    assert ops_tools._round_floats([1.23456, {"v": 2.34567}]) == [1.2346, {"v": 2.3457}]
    assert ops_tools._resp_dict(SimpleNamespace(model_dump=lambda: {"a": 1})) == {
        "a": 1
    }
    assert ops_tools._resp_dict("bad") == {}

    # team_tools helpers
    assert team_tools._iso_or_none(None) is None
    assert team_tools._iso_or_none("s") == "s"
    with pytest.raises(BusinessError):
        team_tools._parse_uuid("", field_name="id")
    with pytest.raises(BusinessError):
        team_tools._parse_uuid("bad", field_name="id")

    # media tool validation branches
    with pytest.raises(BusinessError):
        await media_tool._resolve_generation_reference_refs(
            refs=["r1"],
            conversation_id=None,
            agent=None,
            user=None,
        )
    with pytest.raises(BusinessError):
        await media_tool._resolve_generation_reference_refs(
            refs=["r1"],
            conversation_id="not-a-uuid",
            agent=SimpleNamespace(team_id="t1"),
            user=SimpleNamespace(id="u1"),
        )
    with pytest.raises(BusinessError):
        await media_tool._resolve_generation_reference_refs(
            refs=["r1"],
            conversation_id=None,
            agent=SimpleNamespace(team_id="t1"),
            user=None,
            workflow_run_id="not-a-uuid",
        )
    with pytest.raises(BusinessError):
        await media_tool._resolve_generation_reference_refs(
            refs=["r1"],
            conversation_id=None,
            agent=SimpleNamespace(team_id="t1"),
            user=None,
            workflow_run_id=None,
        )
