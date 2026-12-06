import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import openai
import pytest

from app.api.v1.endpoints import prompt_generator
from app.schemas.response import ResponseCode
from app.llm.errors import InsufficientQuotaError


async def collect_events(response):
    return "".join([chunk async for chunk in response.body_iterator])


def mock_default_model(monkeypatch, model=None):
    query = MagicMock()
    query.first = AsyncMock(return_value=model)
    monkeypatch.setattr(prompt_generator.Model, "filter", MagicMock(return_value=query))
    return query


class FakeChatModel:
    def __init__(self, *contents, error=None):
        self.contents = contents
        self.error = error
        self.messages = None

    async def astream(self, messages):
        self.messages = messages
        if self.error:
            raise self.error
        for content in self.contents:
            yield SimpleNamespace(content=content)


@pytest.fixture
def audit_log(monkeypatch):
    log = AsyncMock()
    monkeypatch.setattr(prompt_generator.AuditLogService, "log", log)
    return log


def test_context_and_style_helpers_cover_empty_and_populated_boundaries():
    assert prompt_generator.build_context_string(None, "zh") == "无额外上下文"
    assert (
        prompt_generator.build_context_string(
            prompt_generator.PromptGenerateContext(), "en"
        )
        == "No additional context"
    )

    context = prompt_generator.PromptGenerateContext(
        agent_name="Researcher",
        agent_description="Find facts",
        rag_mode="hybrid",
        capabilities={
            "enable_attachments": True,
            "enable_memory": True,
            "memory_config": {"window": 3},
        },
        tools=[
            {
                "display_name": "Search",
                "type": "builtin",
                "description": "Search the web",
                "config": {"safe": True},
            },
            {},
        ],
        knowledge_bases=[
            {"name": "Docs", "description": "Manuals", "config": {"top_k": 4}}
        ],
        variables=[
            {
                "name": "query",
                "type": "text",
                "required": False,
                "label": "Question",
                "default": "",
                "options": ["a", "b"],
            }
        ],
    )

    rendered = prompt_generator.build_context_string(context, "en")

    assert "Agent Name: Researcher" in rendered
    assert "Enabled Capabilities: Files and Images, Memory" in rendered
    assert 'Capability Configs: {"memory_config":{"window":3}}' in rendered
    assert 'Search(builtin): Search the web config={"safe":true}' in rendered
    assert "unknown(unknown)" in rendered
    assert 'Docs: Manuals config={"top_k":4}' in rendered
    assert (
        'query(type=text, required=False, label=Question, options=["a","b"])'
        in rendered
    )
    assert (
        prompt_generator.get_tone_description("missing", "en")
        == "Professional and formal"
    )
    assert prompt_generator.get_focus_description("missing", "zh") == "任务与对话平衡"
    assert prompt_generator.get_task_type_description("support", "en").startswith(
        "Customer support"
    )
    assert prompt_generator.get_task_type_description("missing", "zh").startswith(
        "通用型"
    )
    assert prompt_generator.get_verbosity_description("missing", "zh").startswith(
        "标准"
    )
    assert prompt_generator.build_style_requirements(None, "en") == ""
    assert (
        prompt_generator.build_style_requirements(
            prompt_generator.PromptStyle(include_cot=True, include_constraints=False),
            "en",
        )
        == "- Include Chain-of-Thought guidance for showing reasoning process"
    )


@pytest.mark.parametrize("language", ["zh", "en"])
def test_disabled_capability_configs_do_not_override_current_switches(language):
    context = prompt_generator.PromptGenerateContext(
        capabilities={
            "enable_memory": False,
            "memory_config": {"auto_extract": True},
            "enable_attachments": False,
            "attachment_config": {"max_files": 8},
            "enable_image_generation": False,
            "image_generation_config": {"max_images": 4},
            "enable_video_generation": False,
            "video_generation_config": {"max_duration": 10},
            "enable_user_input_request": True,
        },
    )

    rendered = prompt_generator.build_context_string(context, language)

    assert "ask_user" in rendered
    for config_key in (
        "memory_config",
        "attachment_config",
        "image_generation_config",
        "video_generation_config",
    ):
        assert config_key not in rendered


def test_tool_callable_name_is_preserved_alongside_display_label():
    rendered = prompt_generator.build_context_string(
        prompt_generator.PromptGenerateContext(
            tools=[
                {
                    "type": "builtin",
                    "name": "web_search",
                    "display_name": "联网搜索",
                }
            ],
        ),
        "zh",
    )

    assert "web_search" in rendered
    assert "联网搜索" in rendered


@pytest.mark.asyncio
async def test_generate_prompt_streams_content_and_audits(monkeypatch, audit_log):
    model = SimpleNamespace(name="default-chat")
    mock_default_model(monkeypatch, model)
    chat_model = FakeChatModel("First", "", " second")
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=chat_model),
    )
    body = prompt_generator.PromptGenerateRequest(
        description="Answer questions",
        language="en",
        context=prompt_generator.PromptGenerateContext(agent_name="Helper"),
        style=prompt_generator.PromptStyle(tone="friendly", focus="task-oriented"),
    )
    request = MagicMock()
    user = MagicMock()

    events = await collect_events(
        await prompt_generator.generate_prompt(request, body, user)
    )

    assert "event: start" in events
    assert '"delta": "First"' in events
    assert '"delta": " second"' in events
    assert '"total_length": 12' in events
    generated_prompt = chat_model.messages[0].content
    assert "Answer questions" in generated_prompt
    assert "Agent Name: Helper" in generated_prompt
    assert "Friendly and approachable" in generated_prompt
    assert "Task type: General" in generated_prompt
    assert "Detail level: Standard" in generated_prompt
    assert "Generated Prompt Standard" in generated_prompt
    audit_log.assert_awaited_once_with(
        user=user,
        action="generate_prompt",
        resource_type="prompt",
        resource_id=None,
        resource_name=None,
        operation="create",
        status="success",
        request=request,
        metadata={"language": "en", "has_context": True},
    )


@pytest.mark.asyncio
async def test_generate_prompt_reports_missing_model(monkeypatch, audit_log):
    query = mock_default_model(monkeypatch)
    body = prompt_generator.PromptGenerateRequest(description="Help", language="")

    events = await collect_events(
        await prompt_generator.generate_prompt(MagicMock(), body, MagicMock())
    )

    payload = json.loads(events.split("data: ", 1)[1])
    assert payload["code"] == ResponseCode.MODEL_NOT_FOUND
    query.first.assert_awaited_once_with()
    audit_log.assert_awaited_once()


@pytest.mark.asyncio
async def test_generate_prompt_normalizes_provider_error(monkeypatch, audit_log):
    mock_default_model(monkeypatch, SimpleNamespace(name="broken"))
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=FakeChatModel(error=RuntimeError("secret"))),
    )

    events = await collect_events(
        await prompt_generator.generate_prompt(
            MagicMock(),
            prompt_generator.PromptGenerateRequest(description="Help"),
            MagicMock(),
        )
    )

    assert "event: start" in events
    assert f'"code": {ResponseCode.UNKNOWN_ERROR}' in events
    assert "secret" not in events


@pytest.mark.asyncio
async def test_optimize_prompt_streams_content_and_audits(monkeypatch, audit_log):
    mock_default_model(monkeypatch, SimpleNamespace(name="optimizer"))
    chat_model = FakeChatModel("Better")
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=chat_model),
    )
    request = MagicMock()
    user = MagicMock()

    events = await collect_events(
        await prompt_generator.optimize_prompt(
            request, "Old prompt", "Be clearer", user
        )
    )

    assert '"delta": "Better"' in events
    assert '"total_length": 6' in events
    assert "Old prompt" in chat_model.messages[0].content
    assert "Be clearer" in chat_model.messages[0].content
    audit_log.assert_awaited_once_with(
        user=user,
        action="optimize_prompt",
        resource_type="prompt",
        resource_id=None,
        resource_name=None,
        operation="update",
        status="success",
        request=request,
        metadata={"prompt_length": 10, "feedback_length": 10},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("model,error_code", [(None, ResponseCode.MODEL_NOT_FOUND)])
async def test_optimize_prompt_reports_missing_model(
    monkeypatch, audit_log, model, error_code
):
    mock_default_model(monkeypatch, model)

    events = await collect_events(
        await prompt_generator.optimize_prompt(
            MagicMock(), "Current", "Feedback", MagicMock()
        )
    )

    assert f'"code": {error_code}' in events
    audit_log.assert_awaited_once()


@pytest.mark.asyncio
async def test_optimize_prompt_normalizes_provider_error(monkeypatch, audit_log):
    mock_default_model(monkeypatch, SimpleNamespace(name="broken"))
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(side_effect=RuntimeError("secret")),
    )

    events = await collect_events(
        await prompt_generator.optimize_prompt(
            MagicMock(), "Current", "Feedback", MagicMock()
        )
    )

    assert "event: start" in events
    assert f'"code": {ResponseCode.UNKNOWN_ERROR}' in events
    assert "secret" not in events


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["generate", "optimize"])
@pytest.mark.parametrize("typed", [False, True])
async def test_provider_quota_errors_are_safe_and_terminal(
    monkeypatch, audit_log, endpoint, typed
):
    mock_default_model(monkeypatch, SimpleNamespace(name="default"))
    body = {
        "error": {
            "message": "Call failed: Insufficient token quota. secret-provider-data",
            "type": "rate_limit_error",
            "code": "too_many_requests",
        }
    }
    error = (
        InsufficientQuotaError(message="secret-provider-data")
        if typed
        else openai.APIStatusError(
            "Call failed: Insufficient token quota.",
            response=httpx.Response(
                402, request=httpx.Request("POST", "https://example.test")
            ),
            body=body,
        )
    )
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=FakeChatModel(error=error)),
    )
    if endpoint == "generate":
        response = await prompt_generator.generate_prompt(
            MagicMock(),
            prompt_generator.PromptGenerateRequest(description="Help"),
            MagicMock(),
        )
    else:
        response = await prompt_generator.optimize_prompt(
            MagicMock(), "Old prompt", "Improve", MagicMock()
        )

    events = await collect_events(response)
    payload = json.loads(events.split("event: error\ndata: ", 1)[1])

    assert payload["code"] == ResponseCode.MODEL_QUOTA_EXCEEDED
    assert payload["msg"] == prompt_generator.t("model_quota_exceeded")
    assert "secret-provider-data" not in events
    assert "event: complete" not in events


def _tool(key: str) -> prompt_generator.PromptToolCatalogItem:
    return prompt_generator.PromptToolCatalogItem(
        key=key,
        name=key,
        display_name=key.title(),
        description=f"{key} description",
        type="builtin",
    )


@pytest.mark.asyncio
async def test_recommend_tools_filters_unknown_duplicates_and_limits(
    monkeypatch, audit_log
):
    mock_default_model(monkeypatch, SimpleNamespace(name="recommender"))
    raw = """```json
    {"tools": [
      {"key": "web_search", "reason": "Needs fresh facts"},
      {"key": "web_search", "reason": "duplicate"},
      {"key": "invented", "reason": "not in catalog"},
      {"key": "calculator", "reason": "Needs arithmetic"},
      {"key": "datetime", "reason": "Needs current time"},
      {"key": "file_reader", "reason": "Needs files"},
      {"key": "code_runner", "reason": "Needs code"}
    ]}
    ```"""
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=FakeChatModel(raw)),
    )
    body = prompt_generator.PromptRecommendToolsRequest(
        description="Answer questions with fresh data",
        language="en",
        available_tools=[
            _tool("web_search"),
            _tool("calculator"),
            _tool("datetime"),
            _tool("file_reader"),
            _tool("code_runner"),
        ],
    )

    result = await prompt_generator.recommend_tools(MagicMock(), body, MagicMock())

    tools = result["data"]["tools"]
    assert [item["key"] for item in tools] == [
        "web_search",
        "calculator",
        "datetime",
        "file_reader",
        "code_runner",
    ]
    assert tools[0]["reason"] == "Needs fresh facts"
    audit_log.assert_awaited_once()


@pytest.mark.asyncio
async def test_recommend_tools_degrades_to_empty_on_invalid_output(
    monkeypatch, audit_log
):
    mock_default_model(monkeypatch, SimpleNamespace(name="recommender"))
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=FakeChatModel("not json at all")),
    )

    result = await prompt_generator.recommend_tools(
        MagicMock(),
        prompt_generator.PromptRecommendToolsRequest(
            description="Anything", available_tools=[_tool("web_search")]
        ),
        MagicMock(),
    )

    assert result["data"]["tools"] == []
    audit_log.assert_awaited_once()


@pytest.mark.asyncio
async def test_recommend_tools_degrades_to_empty_on_provider_or_missing_model(
    monkeypatch, audit_log
):
    body = prompt_generator.PromptRecommendToolsRequest(
        description="Anything", available_tools=[_tool("web_search")]
    )

    mock_default_model(monkeypatch, None)
    missing = await prompt_generator.recommend_tools(MagicMock(), body, MagicMock())
    assert missing["data"]["tools"] == []

    mock_default_model(monkeypatch, SimpleNamespace(name="broken"))
    monkeypatch.setattr(
        "app.llm.adapters.chat.factory.create_chat_model",
        MagicMock(return_value=FakeChatModel(error=RuntimeError("secret"))),
    )
    failed = await prompt_generator.recommend_tools(MagicMock(), body, MagicMock())
    assert failed["data"]["tools"] == []
    assert audit_log.await_count == 2


@pytest.mark.asyncio
async def test_recommend_tools_skips_model_when_catalog_is_empty(
    monkeypatch, audit_log
):
    query = mock_default_model(monkeypatch, SimpleNamespace(name="unused"))

    result = await prompt_generator.recommend_tools(
        MagicMock(),
        prompt_generator.PromptRecommendToolsRequest(description="Anything"),
        MagicMock(),
    )

    assert result["data"]["tools"] == []
    query.first.assert_not_awaited()
    audit_log.assert_awaited_once()
