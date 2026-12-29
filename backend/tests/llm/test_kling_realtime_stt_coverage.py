from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest

from app.llm.adapters.audio.openai_realtime_tts import synthesize_realtime
from app.llm.adapters.kling_client import KlingClient
from app.llm.errors import (
    AuthenticationError,
    InvalidRequestError,
    ProviderError,
    RateLimitError,
    TaskNotFoundError,
)


def _kling_model(base_url: str | None = "https://api.klingai.com/v1"):
    return SimpleNamespace(
        model_id="kling-v2",
        api_key="kling-key",
        base_url=base_url,
        config={"timeout": 5, "poll_interval_seconds": 1, "task_timeout_seconds": 5},
    )


def _resp(status: int, *, json_data=None, text: str = ""):
    req = httpx2.Request("GET", "https://api.klingai.com/v1/test")
    if json_data is not None:
        return httpx2.Response(status, json=json_data, request=req)
    return httpx2.Response(status, text=text, request=req)


@pytest.mark.anyio
async def test_kling_client_error_and_polling_branches():
    client = KlingClient(_kling_model())
    assert (
        client._build_url("v1/videos/text2video")
        == "https://api.klingai.com/v1/videos/text2video"
    )

    # Timeout & request error
    for err in [
        httpx2.ReadTimeout("slow"),
        httpx2.RequestError(
            "offline", request=httpx2.Request("GET", "https://api.klingai.com")
        ),
    ]:
        http_client = MagicMock()
        http_client.__aenter__ = AsyncMock(return_value=http_client)
        http_client.__aexit__ = AsyncMock(return_value=False)
        http_client.request = AsyncMock(side_effect=err)
        with patch(
            "app.llm.adapters.kling_client.httpx2.AsyncClient", return_value=http_client
        ):
            with pytest.raises(ProviderError):
                await client._request("GET", "/v1/videos/text2video/1")

    # HTTP status mappings
    for method, status, body, exc_type in [
        ("GET", 401, {}, AuthenticationError),
        ("GET", 404, {}, TaskNotFoundError),
        ("POST", 404, {}, InvalidRequestError),
        ("POST", 429, {}, RateLimitError),
        ("POST", 500, {"message": "server err"}, ProviderError),
        ("GET", 200, {"code": 1001, "message": "biz err"}, ProviderError),
    ]:
        http_client = MagicMock()
        http_client.__aenter__ = AsyncMock(return_value=http_client)
        http_client.__aexit__ = AsyncMock(return_value=False)
        http_client.request = AsyncMock(return_value=_resp(status, json_data=body))
        with patch(
            "app.llm.adapters.kling_client.httpx2.AsyncClient", return_value=http_client
        ):
            with pytest.raises(exc_type):
                await client._request(method, "/v1/videos/text2video/1")

    # Non-JSON 500 body
    http_client = MagicMock()
    http_client.__aenter__ = AsyncMock(return_value=http_client)
    http_client.__aexit__ = AsyncMock(return_value=False)
    http_client.request = AsyncMock(return_value=_resp(500, text="plain fail"))
    with patch(
        "app.llm.adapters.kling_client.httpx2.AsyncClient", return_value=http_client
    ):
        with pytest.raises(ProviderError, match="plain fail"):
            await client._request("POST", "/v1/videos/text2video")

    # get_media_task found & missing
    with patch.object(
        client,
        "_request",
        new=AsyncMock(return_value={"data": [{"id": "t-1", "status": "ok"}]}),
    ):
        assert (await client.get_media_task("t-1"))["status"] == "ok"
        with pytest.raises(TaskNotFoundError):
            await client.get_media_task("missing")

    # wait_for_task succeeds & times out
    with (
        patch.object(
            client,
            "get_task",
            new=AsyncMock(
                side_effect=[
                    {"task_status": "processing"},
                    {"task_status": "succeed"},
                ]
            ),
        ),
        patch("app.llm.adapters.kling_client.asyncio.sleep", new=AsyncMock()),
    ):
        done = await client.wait_for_task("t-1")
        assert done["task_status"] == "succeed"

    with (
        patch.object(
            client,
            "get_task",
            new=AsyncMock(return_value={"task_status": "processing"}),
        ),
        patch("app.llm.adapters.kling_client.asyncio.sleep", new=AsyncMock()),
    ):
        with pytest.raises(ProviderError):
            await client.wait_for_task("t-2")


@pytest.mark.anyio
async def test_openai_realtime_tts_branches():
    model = SimpleNamespace(
        model_id="gpt-4o-realtime",
        api_key="sk-fake",
        base_url="https://api.openai.com/v1",
        config={"timeout": 5},
    )

    with pytest.raises(InvalidRequestError, match="speed"):
        await synthesize_realtime(model, "hi", "alloy", None, 2.0, "wav")
    with pytest.raises(InvalidRequestError, match="wav and pcm"):
        await synthesize_realtime(model, "hi", "alloy", None, 1.0, "mp3")

    def _make_openai_ctx(events):
        conn = SimpleNamespace(
            session=SimpleNamespace(update=AsyncMock()),
            conversation=SimpleNamespace(item=SimpleNamespace(create=AsyncMock())),
            response=SimpleNamespace(create=AsyncMock()),
            recv=AsyncMock(side_effect=events),
        )
        rt_cm = MagicMock()
        rt_cm.__aenter__ = AsyncMock(return_value=conn)
        rt_cm.__aexit__ = AsyncMock(return_value=False)
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.realtime.connect = MagicMock(return_value=rt_cm)
        return client

    pcm = base64.b64encode(b"\x00\x00" * 100).decode()
    with (
        patch(
            "app.llm.adapters.audio.openai_realtime_tts.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
        patch(
            "app.llm.adapters.audio.openai_realtime_tts.AsyncOpenAI",
            return_value=_make_openai_ctx(
                [
                    SimpleNamespace(type="response.output_audio.delta", delta=pcm),
                    SimpleNamespace(
                        type="response.done",
                        response=SimpleNamespace(status="completed"),
                    ),
                ]
            ),
        ),
    ):
        res = await synthesize_realtime(model, "hi", "voice_custom", "calm", 1.0, "wav")
        assert res.audio.format == "wav" and res.audio.base64

    # Incomplete status, error event, empty audio, timeout
    for events, exc_match in [
        (
            [
                SimpleNamespace(
                    type="response.done",
                    response=SimpleNamespace(status="failed"),
                )
            ],
            "failed",
        ),
        (
            [
                SimpleNamespace(
                    type="error",
                    error=SimpleNamespace(message="bad realtime"),
                )
            ],
            "bad realtime",
        ),
        (
            [
                SimpleNamespace(
                    type="response.done",
                    response=SimpleNamespace(status="completed"),
                )
            ],
            "no audio",
        ),
    ]:
        with (
            patch(
                "app.llm.adapters.audio.openai_realtime_tts.get_llm_client_headers",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "app.llm.adapters.audio.openai_realtime_tts.AsyncOpenAI",
                return_value=_make_openai_ctx(events),
            ),
        ):
            with pytest.raises(ProviderError, match=exc_match):
                await synthesize_realtime(model, "hi", "alloy", None, 1.0, "pcm")

    with (
        patch(
            "app.llm.adapters.audio.openai_realtime_tts.get_llm_client_headers",
            new=AsyncMock(return_value={}),
        ),
        patch(
            "app.llm.adapters.audio.openai_realtime_tts.AsyncOpenAI",
            side_effect=TimeoutError("slow"),
        ),
    ):
        with pytest.raises(ProviderError):
            await synthesize_realtime(model, "hi", "alloy", None, 1.0, "pcm")
