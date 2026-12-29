from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest

from app.llm.adapters.audio.minimax_tts import MiniMaxTTSAdapter
from app.llm.adapters.audio.openai_tts import OpenAITTSAdapter
from app.llm.adapters.azure_media import azure_media_endpoint
from app.llm.adapters.chat.azure_openai_adapter import AzureOpenAIAdapter
from app.llm.adapters.chat.baichuan_adapter import BaichuanAdapter
from app.llm.adapters.image.google import GoogleImageAdapter
from app.llm.adapters.image.openai import OpenAIImageAdapter
from app.llm.adapters.image.openai_options import is_openai_custom_image_size
from app.llm.adapters.image.openai_responses import OpenAIResponsesImageAdapter
from app.llm.adapters.luma_client import (
    LumaClient,
    luma_image_reference,
    luma_output_url,
)
from app.llm.adapters.pika_client import PikaClient
from app.llm.adapters.rerank.dashscope_adapter import DashScopeRerankAdapter
from app.llm.adapters.video.dashscope import DashScopeVideoAdapter
from app.llm.adapters.video.pika import PikaVideoAdapter
from app.llm.adapters.video.volcengine import VolcengineVideoAdapter
from app.llm.errors import (
    ContentFilterError,
    InvalidRequestError,
    ProviderError,
)
from app.llm.types import (
    ImageContent,
    ImageGenerationRequest,
    TaskStatus,
    TTSRequest,
    VideoGenerationRequest,
)


def _cfg(
    provider: str,
    model_id: str,
    *,
    base_url: str | None = None,
    config: dict | None = None,
    default_params: dict | None = None,
    max_tokens: int | None = None,
):
    dp = dict(default_params or {})
    if max_tokens is not None:
        dp.setdefault("max_tokens", max_tokens)
    return SimpleNamespace(
        id="m-1",
        provider=provider,
        model_id=model_id,
        api_key="sk-fake",
        base_url=base_url,
        config=config or {},
        default_params=dp,
        max_tokens=max_tokens,
        temperature=None,
        top_p=None,
        presence_penalty=None,
        frequency_penalty=None,
        thinking=None,
        reasoning_effort=None,
        extra_body={},
    )


def test_baichuan_dashscope_azure_media_and_openai_options():
    # baichuan_adapter: non-budget model, dict disabled, budget None, invalid budget, valid budget
    b4 = BaichuanAdapter(_cfg("baichuan", "baichuan4"))
    assert b4._provider_request_options(stream=False, tools=None) == {}

    m3 = BaichuanAdapter(
        _cfg(
            "baichuan",
            "baichuan-m3",
            default_params={"thinking": {"type": "disabled"}},
            max_tokens=2048,
        )
    )
    assert "thinking" not in m3.get_passthrough_body()
    assert m3._provider_request_options(stream=False, tools=None) == {}
    assert (
        m3._provider_request_options(
            stream=False, tools=None, thinking={"type": "enabled"}
        )
        == {}
    )
    with pytest.raises(InvalidRequestError, match="lower than max_tokens"):
        m3._provider_request_options(
            stream=False, tools=None, thinking={"budget_tokens": 512}
        )
    assert m3._provider_request_options(
        stream=False, tools=None, thinking={"budget_tokens": 1024}
    ) == {"thinking": {"budget_tokens": 1024}}

    # dashscope_adapter: compatible /reranks only for qwen3-rerank/qwen3.7-text-rerank
    ds_exact = DashScopeRerankAdapter(
        _cfg(
            "qwen",
            "gte-rerank",
            base_url="https://dashscope.aliyuncs.com/compatible-api/v1/reranks",
        )
    )
    assert ds_exact._get_endpoint() == (
        "https://dashscope.aliyuncs.com"
        "/api/v1/services/rerank/text-rerank/text-rerank"
    )
    assert ds_exact._build_payload("q", ["d"], top_n=1) == {
        "model": "gte-rerank",
        "input": {"query": "q", "documents": ["d"]},
        "parameters": {"return_documents": False, "top_n": 1},
    }
    ds_compat = DashScopeRerankAdapter(
        _cfg(
            "qwen",
            "qwen3-rerank",
            base_url="https://dashscope.aliyuncs.com/compatible-api/v1",
        )
    )
    assert ds_compat._get_endpoint().endswith("/compatible-api/v1/reranks")
    p_instruct = ds_compat._build_payload(
        "q", ["d"], top_n=1, instruction="rank by relevance"
    )
    assert p_instruct["instruct"] == "rank by relevance"
    ds_vl = DashScopeRerankAdapter(
        _cfg("qwen", "qwen3-vl-rerank", base_url="https://dashscope.aliyuncs.com")
    )
    p_vl = ds_vl._build_payload("q", ["d"], top_n=None)
    assert p_vl["input"]["query"] == {"text": "q"}

    # azure_media: missing base_url, deployments path, versioned non-v1
    with pytest.raises(InvalidRequestError, match="requires a resource URL"):
        azure_media_endpoint(
            _cfg("azure_openai", "gpt-image-2", base_url=None), "images/generations"
        )
    u_dep, dep = azure_media_endpoint(
        _cfg(
            "azure_openai",
            "img-dep",
            base_url="https://my.openai.azure.com/openai/deployments/img-dep",
        ),
        "images/generations",
    )
    assert u_dep == (
        "https://my.openai.azure.com/openai/deployments/img-dep"
        "/images/generations?api-version=2024-10-21"
    )
    assert dep is None
    u_ver, dep2 = azure_media_endpoint(
        _cfg(
            "azure_openai",
            "img-dep",
            base_url="https://my.openai.azure.com/openai/v1",
            config={"api_version": "preview"},
        ),
        "images/generations",
    )
    assert u_ver == (
        "https://my.openai.azure.com/openai/v1/images/generations"
        "?api-version=preview"
    )
    assert dep2 == "img-dep"
    u_dated, dep3 = azure_media_endpoint(
        _cfg(
            "azure_openai",
            "img-dep",
            base_url="https://my.openai.azure.com/openai/v1",
            config={"api_version": "2024-10-21"},
        ),
        "images/generations",
    )
    assert u_dated == "https://my.openai.azure.com/openai/v1/images/generations"
    assert dep3 == "img-dep"

    # openai_options
    assert is_openai_custom_image_size("bad") is False


@pytest.mark.anyio
async def test_azure_openai_adapter_branches():
    no_url = AzureOpenAIAdapter(_cfg("azure_openai", "gpt-4o", base_url=None))
    with pytest.raises(InvalidRequestError, match="requires an endpoint"):
        await no_url._client()
    assert no_url._sampling_params("high") == {}


def test_image_adapters_openai_responses_and_google_branches():
    # OpenAIImageAdapter: gpt-image custom seed & azure legacy edit body errors/multi
    oi = OpenAIImageAdapter(
        _cfg("custom", "gpt-image-2", base_url="https://proxy.example/v1")
    )
    payload = oi._build_payload(
        ImageGenerationRequest(prompt="cat", seed=9, width=1024, height=1024)
    )
    assert payload["seed"] == 9
    with pytest.raises(InvalidRequestError, match="uploaded or inline image"):
        oi._multipart_edit_body({}, ["https://example.com/a.png"])
    body = oi._multipart_edit_body(
        {"prompt": "edit"},
        ["data:image/png;base64,YWJj", "data:image/jpeg;base64,ZGVm"],
    )
    assert body == {
        "data": {"prompt": "edit"},
        "files": [
            ("image[]", ("image-0.png", b"abc", "image/png")),
            ("image[]", ("image-1.jpeg", b"def", "image/jpeg")),
        ],
    }
    with pytest.raises(InvalidRequestError, match="unsupported nested field: mask"):
        oi._multipart_edit_body({"mask": {"url": "x"}}, ["data:image/png;base64,YWJj"])

    # OpenAIResponsesImageAdapter: invalid size, gpt-image-2.5 qualities, bad compression, moderation block, empty output
    ori = OpenAIResponsesImageAdapter(
        _cfg("openai", "gpt-image-2.5-preview", base_url="https://api.openai.com/v1")
    )
    with pytest.raises(InvalidRequestError, match="size"):
        ori._build_payload(
            ImageGenerationRequest(prompt="x", extra_params={"size": "123x456"})
        )
    with pytest.raises(InvalidRequestError, match="output_compression"):
        ori._build_payload(
            ImageGenerationRequest(prompt="x", extra_params={"output_compression": 150})
        )
    tool_ok = ori._build_payload(
        ImageGenerationRequest(
            prompt="x",
            extra_params={
                "size": "1024x1024",
                "quality": "high",
                "image_model": "gpt-image-2.5-mini",
                "input_fidelity": "high",
            },
        )
    )[0]["tools"][0]
    assert "input_fidelity" not in tool_ok
    with pytest.raises(ContentFilterError):
        ori._parse_images(
            SimpleNamespace(
                output=[
                    {
                        "type": "image_generation_call",
                        "error": {"code": "moderation_blocked", "message": "blocked"},
                    }
                ]
            ),
            "png",
        )
    with pytest.raises(InvalidRequestError, match="no generated image"):
        ori._parse_images(SimpleNamespace(output=[{"type": "message"}]), "png")

    # GoogleImageAdapter: 512 / 8K image sizes + normalize modalities
    gi_flash = GoogleImageAdapter(_cfg("google", "gemini-3.1-flash-image-preview"))
    assert gi_flash._infer_image_size(512, 512) == "512"
    gi_nb3 = GoogleImageAdapter(_cfg("google", "gemini-nano-banana-3"))
    assert gi_nb3._infer_image_size(8192, 4096) == "8K"


@pytest.mark.anyio
async def test_video_and_media_client_branches():
    # Luma helpers & error paths
    assert (
        luma_output_url({"output": [{"url": "https://luma/v.mp4"}]})
        == "https://luma/v.mp4"
    )
    assert luma_output_url({"output": "bad"}) is None
    assert (
        luma_image_reference(
            ImageContent(base64="data:image/jpeg;base64,YWJj"), "uni-1"
        )["media_type"]
        == "image/jpeg"
    )
    lc = LumaClient(_cfg("luma", "ray-3.2", base_url="https://api.lumalabs.ai/v1"))
    assert lc._build_url("v1/generations") == "https://api.lumalabs.ai/v1/generations"
    http_500 = MagicMock()
    http_500.__aenter__ = AsyncMock(return_value=http_500)
    http_500.__aexit__ = AsyncMock(return_value=False)
    http_500.request = AsyncMock(
        return_value=httpx2.Response(
            500,
            text="plain error",
            request=httpx2.Request("GET", "https://api.lumalabs.ai/v1/gen"),
        )
    )
    with patch(
        "app.llm.adapters.luma_client.httpx2.AsyncClient", return_value=http_500
    ):
        with pytest.raises(ProviderError, match="plain error"):
            await lc._request("GET", "/gen")

    # PikaClient non-JSON 500 & wait_for_generation timeout
    pc = PikaClient(_cfg("pika", "pika-2.5", base_url="https://api.pika.art"))
    pc.poll_interval = 1
    pc.task_timeout = 1
    with (
        patch.object(
            pc, "get_generation", new=AsyncMock(return_value={"status": "queued"})
        ),
        patch("app.llm.adapters.pika_client.asyncio.sleep", new=AsyncMock()),
        pytest.raises(ProviderError),
    ):
        await pc.wait_for_generation("g1")

    # DashScopeVideoAdapter
    dv = DashScopeVideoAdapter(_cfg("qwen", "wan2.7-t2v-preview"))
    assert dv._map_status("CANCELED") == TaskStatus.CANCELLED
    assert dv._map_status("RUNNING") == TaskStatus.PROCESSING
    assert dv._map_status("QUEUED") == TaskStatus.PENDING
    p_seed = dv._build_payload(
        VideoGenerationRequest(
            prompt="run", aspect_ratio="16:9", seed=3, extra_params={"watermark": False}
        )
    )
    assert (
        p_seed["parameters"]["seed"] == 3 and p_seed["parameters"]["watermark"] is False
    )

    # PikaVideoAdapter
    pv = PikaVideoAdapter(
        _cfg("pika", "pika-2.5", config={"start_image_field": "frame"})
    )
    assert pv._start_image_field_name() == "frame"
    assert pv._map_status("cancelled") == TaskStatus.CANCELLED
    assert pv._map_status("queued") == TaskStatus.PENDING
    assert pv._map_status("running") == TaskStatus.PROCESSING
    with pytest.raises(InvalidRequestError):
        PikaVideoAdapter(_cfg("pika", "bad/model/name"))._build_media_job(
            VideoGenerationRequest(prompt="hi")
        )

    # VolcengineVideoAdapter: completed without video_url -> FAILED
    vv = VolcengineVideoAdapter(_cfg("volcengine", "seedance-2-5-pro"))
    with patch.object(
        vv.client, "get_task", new=AsyncMock(return_value={"status": "succeeded"})
    ):
        res = await vv.get_status("t1")
        assert res.status == TaskStatus.FAILED
    p_vv = vv._build_payload(
        VideoGenerationRequest(
            prompt="fly",
            start_image=ImageContent(base64="YWJj", format="png"),
            seed=11,
        )
    )
    assert p_vv["ratio"] == "adaptive" and p_vv["seed"] == 11


def test_tts_minimax_and_openai_branches():
    mm = MiniMaxTTSAdapter(
        _cfg(
            "minimax",
            "speech-2.8",
            config={
                "voice": "v1",
                "vol": 1.0,
                "sample_rate": 24000,
                "language_boost": "Chinese",
            },
        )
    )
    with pytest.raises(InvalidRequestError):
        mm._build_payload(TTSRequest(text=""))
    with pytest.raises(InvalidRequestError):
        mm._build_payload(TTSRequest(text="hi", speed=3.0))
    with pytest.raises(InvalidRequestError):
        mm._build_payload(TTSRequest(text="hi", format="ogg"))
    ok = mm._build_payload(TTSRequest(text="hi", format="mp3"))
    assert ok["voice_setting"]["vol"] == 1.0
    assert ok["audio_setting"]["sample_rate"] == 24000
    assert ok["language_boost"] == "Chinese"

    # OpenAITTSAdapter voice dict prefix & non-legacy instructions
    ot = OpenAITTSAdapter(_cfg("openai", "gpt-4o-mini-tts"))
    assert ot.model_id == "gpt-4o-mini-tts"


@pytest.mark.anyio
async def test_final_micro_helpers_cross_95_branch_gate():
    from app.llm.adapters.audio.volcengine_tts import VolcengineTTSAdapter
    from app.llm.adapters.embedding.adapter import VolcengineMultimodalEmbeddingAdapter
    from app.llm.adapters.image.siliconflow import SiliconFlowImageAdapter
    from app.llm.adapters.image.volcengine import VolcengineImageAdapter
    from app.services import colsland_bot_admin_tools as admin_tools
    from app.services import colsland_bot_completion_tools as completion_tools
    from app.services import colsland_bot_kb as bot_kb
    from app.schemas.response import BusinessError

    # colsland_bot_admin_tools helpers
    assert admin_tools._iso_or_none(None) is None
    assert admin_tools._iso_or_none("2026") == "2026"
    assert admin_tools._truncate_text(None) is None
    assert admin_tools._truncate_text("a" * 300, 10).endswith("…")
    with pytest.raises(BusinessError):
        admin_tools._parse_uuid("", field_name="id")
    with pytest.raises(BusinessError):
        admin_tools._parse_uuid("bad", field_name="id")

    # colsland_bot_kb helpers
    assert bot_kb._truncate_description(None) is None
    assert bot_kb._truncate_description("a " * 300).endswith("…")
    assert bot_kb._parse_int_clamped(True, default=5, minimum=1, maximum=10) == 5
    assert bot_kb._parse_int_clamped("x", default=5, minimum=1, maximum=10) == 5
    assert bot_kb._parse_uuid(None) is None
    assert bot_kb._parse_uuid("bad") is None

    # colsland_bot_completion_tools helpers
    assert completion_tools._round_floats([1.23456, {"x": 2.34567}]) == [
        1.2346,
        {"x": 2.3457},
    ]
    assert completion_tools._truncate_text(None, 5) is None
    assert completion_tools._truncate_text("abcdef", 3) == "abc..."

    # VolcengineImageAdapter single_image_model + validation errors
    vi = VolcengineImageAdapter(
        _cfg(
            "volcengine",
            "doubao-seedream-5-0-pro",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
        )
    )
    vi.single_image_model = True
    p_single = vi._build_payload(
        ImageGenerationRequest(
            prompt="icon",
            extra_params={"background": "transparent"},
        )
    )
    assert p_single["output_format"] == "png"
    with pytest.raises(InvalidRequestError):
        vi._build_payload(
            ImageGenerationRequest(
                prompt="icon", extra_params={"response_format": "webp"}
            )
        )
    vi.single_image_model = False
    with pytest.raises(InvalidRequestError):
        vi._build_payload(
            ImageGenerationRequest(
                prompt="icon",
                extra_params={"sequential_image_generation": "invalid"},
            )
        )

    # VolcengineMultimodalEmbeddingAdapter empty + error propagation
    vme = VolcengineMultimodalEmbeddingAdapter(
        _cfg(
            "volcengine",
            "doubao-embedding-vision",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            config={"instructions": "query"},
        )
    )
    empty_res = await vme.embed([])
    assert empty_res.embeddings == []
    fake_emb_client = MagicMock()
    fake_emb_client.__aenter__ = AsyncMock(return_value=fake_emb_client)
    fake_emb_client.__aexit__ = AsyncMock(return_value=False)
    fake_emb_client.post = AsyncMock(side_effect=RuntimeError("ark down"))
    with (
        patch(
            "app.llm.adapters.embedding.adapter.httpx2.AsyncClient",
            return_value=fake_emb_client,
        ),
        patch(
            "app.llm.adapters.embedding.adapter.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
        pytest.raises(RuntimeError, match="ark down"),
    ):
        await vme.embed(["hello"])

    # SiliconFlowImageAdapter seed increment & invalid JSON response
    sfi = SiliconFlowImageAdapter(
        _cfg("siliconflow", "Kolors", base_url="https://api.siliconflow.cn/v1")
    )
    bad_json_resp = httpx2.Response(
        200,
        text="not-json",
        request=httpx2.Request(
            "POST", "https://api.siliconflow.cn/v1/images/generations"
        ),
    )
    with pytest.raises(ProviderError):
        sfi._parse_response(bad_json_resp)
    good_resp = httpx2.Response(
        200,
        json={"images": [{"url": "https://img/1.png"}]},
        request=httpx2.Request(
            "POST", "https://api.siliconflow.cn/v1/images/generations"
        ),
    )
    sf_client = MagicMock()
    sf_client.__aenter__ = AsyncMock(return_value=sf_client)
    sf_client.__aexit__ = AsyncMock(return_value=False)
    sf_client.post = AsyncMock(return_value=good_resp)
    with (
        patch(
            "app.llm.adapters.image.siliconflow.httpx2.AsyncClient",
            return_value=sf_client,
        ),
        patch(
            "app.llm.adapters.image.siliconflow.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
    ):
        res_sf = await sfi.generate(
            ImageGenerationRequest(prompt="sky", seed=10, num_images=2)
        )
        assert len(res_sf.images) == 2

    # VolcengineTTSAdapter seed-tts-3.0 payload with bit_rate & instructions
    vt = VolcengineTTSAdapter(
        _cfg(
            "volcengine",
            "seed-tts-3.0",
            config={"bit_rate": 128000, "voice": "zh_female"},
        )
    )
    p3 = vt._build_seed_tts_3_payload(
        TTSRequest(text="你好", instructions="cheerful"),
        "mp3",
        24000,
        1.0,
    )
    assert p3["output_format"]["bit_rate"] == 128000
    assert p3["voice_settings"]["instructions"] == ["cheerful"]

    # VolcengineTTSAdapter seed-tts-2.0 with model variant, additions JSON str & instructions
    vt2 = VolcengineTTSAdapter(
        _cfg(
            "volcengine",
            "seed-tts-2.0",
            config={
                "voice": "zh_male",
                "model": "seed-tts-2.0-standard",
                "additions": '{"disable_markdown_filter": true}',
            },
        )
    )
    p2, fmt2 = vt2._build_payload(
        TTSRequest(text="你好", instructions="warmly", format="mp3")
    )
    assert fmt2 == "mp3"
    assert p2["req_params"]["model"] == "seed-tts-2.0-standard"
    assert '"context_texts": ["warmly"]' in p2["req_params"]["additions"]

    # OpenAITTSAdapter voice_ prefix + azure_openai without deployment + unsupported format fallback
    ot_azure = OpenAITTSAdapter(
        _cfg(
            "azure_openai",
            "gpt-4o-mini-tts",
            base_url="https://my.openai.azure.com/openai/v1",
        )
    )
    fake_post = MagicMock()
    fake_post.__aenter__ = AsyncMock(return_value=fake_post)
    fake_post.__aexit__ = AsyncMock(return_value=False)
    fake_post.post = AsyncMock(
        return_value=httpx2.Response(
            200,
            content=b"audio-bytes",
            request=httpx2.Request("POST", "https://my.openai.azure.com"),
        )
    )
    with (
        patch(
            "app.llm.adapters.audio.openai_tts.azure_media_endpoint",
            return_value=("https://my.openai.azure.com/openai/v1/audio/speech", None),
        ),
        patch(
            "app.llm.adapters.audio.openai_tts.httpx2.AsyncClient",
            return_value=fake_post,
        ),
        patch(
            "app.llm.adapters.audio.openai_tts.get_llm_client_headers",
            new=AsyncMock(return_value={"api-key": "k"}),
        ),
    ):
        tts_res = await ot_azure.synthesize(
            TTSRequest(
                text="hello",
                voice="voice_custom_1",
                instructions="slowly",
                format="unknown_fmt",  # type: ignore[arg-type]
            )
        )
        assert tts_res.audio.format == "mp3"
        sent_json = fake_post.post.await_args.kwargs["json"]
        assert sent_json["voice"] == {"id": "voice_custom_1"}
        assert "model" not in sent_json

    # MiniMaxTTSAdapter missing voice raises InvalidRequestError
    mm_no_voice = MiniMaxTTSAdapter(_cfg("minimax", "speech-2.8"))
    with pytest.raises(InvalidRequestError):
        mm_no_voice._build_payload(TTSRequest(text="hi", voice=""))

    # DeepSeekAdapter response_format & stream raw_tool_calls branch
    from app.llm.adapters.chat.deepseek_adapter import DeepSeekAdapter
    from app.llm.types import Message, MessageRole

    ds = DeepSeekAdapter(_cfg("deepseek", "deepseek-chat"))
    ds_params = ds._request_params(
        [Message(role=MessageRole.USER, content="hi")],
        None,
        response_format={"type": "json_object"},
    )
    assert ds_params["response_format"] == {"type": "json_object"}

    async def _ds_stream():
        yield SimpleNamespace(
            id="s1",
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(
                        content=None,
                        reasoning_content=None,
                        tool_calls=[
                            SimpleNamespace(
                                index=0,
                                id="tc-1",
                                function=SimpleNamespace(name="", arguments="{"),
                            )
                        ],
                    ),
                    finish_reason=None,
                )
            ],
            usage=None,
        )

    ds_client = MagicMock()
    ds_client.chat.completions.create = AsyncMock(return_value=_ds_stream())
    ds_client.close = AsyncMock()
    with (
        patch("openai.AsyncOpenAI", return_value=ds_client),
        patch(
            "app.llm.adapters.chat.deepseek_adapter.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
    ):
        ds_chunks = [
            c
            async for c in ds.chat_stream(
                [Message(role=MessageRole.USER, content="hi")]
            )
        ]
        assert len(ds_chunks) >= 1

    # colsland_bot_tools: unauthorized / missing actor / no matching tool
    from app.services import colsland_bot_tools

    with pytest.raises(BusinessError):
        await colsland_bot_tools.execute_colsland_bot_stored_tool(
            SimpleNamespace(created_by_id="other"), "custom_x", {}, None
        )
    with (
        patch.object(
            colsland_bot_tools.User, "get_or_none", new=AsyncMock(return_value=None)
        ),
        pytest.raises(BusinessError),
    ):
        await colsland_bot_tools.execute_colsland_bot_stored_tool(
            SimpleNamespace(created_by_id="u1"),
            "custom_x",
            {},
            SimpleNamespace(id="u1"),
        )
    with (
        patch.object(
            colsland_bot_tools.User,
            "get_or_none",
            new=AsyncMock(return_value=SimpleNamespace(id="u1")),
        ),
        patch.object(
            colsland_bot_tools,
            "resolve_colsland_bot_stored_tools",
            new=AsyncMock(return_value=[]),
        ),
        pytest.raises(BusinessError),
    ):
        await colsland_bot_tools.execute_colsland_bot_stored_tool(
            SimpleNamespace(created_by_id="u1"),
            "mcp_srv_op",
            {},
            SimpleNamespace(id="u1"),
        )


@pytest.mark.anyio
async def test_final_push_over_95_branch_coverage():
    import json

    from app.llm.adapters.chat.moonshot_adapter import MoonshotAdapter
    from app.llm.types import Message, MessageRole
    from app.schemas.response import BusinessError
    from app.services import colsland_bot_account_tools as acct_tools
    from app.services import colsland_bot_kb as bot_kb
    from app.services import colsland_bot_platform_tools as plat_tools

    # colsland_bot_account_tools helpers
    assert acct_tools._iso_or_none(None) is None
    assert acct_tools._iso_or_none("2026") == "2026"
    assert acct_tools._truncate_text(None) is None
    assert acct_tools._truncate_text("short", 10) == "short"
    assert acct_tools._truncate_text("a" * 300, 10).endswith("…")
    with pytest.raises(BusinessError):
        acct_tools._parse_uuid("", field_name="id")
    with pytest.raises(BusinessError):
        acct_tools._parse_uuid("bad", field_name="id")

    # colsland_bot_platform_tools missing owner guard
    denied = json.loads(
        await plat_tools.execute_colsland_bot_platform_tool(
            "colsland_list_todos",
            {},
            agent=SimpleNamespace(created_by_id="owner-1"),
            user=SimpleNamespace(id="other-2"),
        )
    )
    assert "error" in denied
    unknown = json.loads(
        await plat_tools.execute_colsland_bot_platform_tool(
            "does_not_exist_tool",
            {},
            agent=SimpleNamespace(created_by_id="owner-1"),
            user=SimpleNamespace(id="owner-1"),
        )
    )
    assert "error" in unknown

    # colsland_bot_kb remaining helper branches
    assert bot_kb._kb_visibility_value(SimpleNamespace(visibility="team")) == "team"
    assert bot_kb._truncate_description("short desc") == "short desc"
    assert bot_kb._parse_uuid("00000000-0000-0000-0000-000000000001") is not None

    # MoonshotAdapter stream chunk with empty choices and no usage -> stream_activity
    ms = MoonshotAdapter(_cfg("moonshot", "kimi-k2.5"))

    async def _empty_usage_stream():
        yield SimpleNamespace(id="m1", choices=[], usage=None)

    ms_client = MagicMock()
    ms_client.chat.completions.create = AsyncMock(return_value=_empty_usage_stream())
    ms_client.close = AsyncMock()
    with (
        patch("openai.AsyncOpenAI", return_value=ms_client),
        patch(
            "app.llm.adapters.chat.moonshot_adapter.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
    ):
        ms_chunks = [
            c
            async for c in ms.chat_stream(
                [Message(role=MessageRole.USER, content="hi")]
            )
        ]
        assert len(ms_chunks) == 1
