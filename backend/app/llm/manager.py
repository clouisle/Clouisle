"""
统一模型管理器

提供统一的 LLM 调用接口，从数据库加载模型配置，
根据模型类型分发到对应的适配器。

支持团队级调用，自动追踪 token 用量和配额检查。

模型标识符格式:
    所有方法的 model_id 参数只接受以下形式：
    - UUID: 模型配置主键 (e.g., "550e8400-e29b-41d4-a716-446655440000")
    - None: 使用该类型的默认模型
"""

import json
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from uuid import UUID
from typing import Any

from app.core.i18n import t
from app.models.model import Model, ModelType, TeamModel, ModelProvider
from app.schemas.response import BusinessError, ResponseCode
from app.core.model_endpoint_policy import (
    ModelEndpointPolicyError,
    ensure_model_endpoint_allowed,
)
from app.services.usage_tracker import usage_tracker, QuotaExceededError

from .adapters import (
    create_audio_generation_adapter,
    create_decision_adapter,
    create_embedding_adapter,
    create_image_adapter,
    create_ocr_adapter,
    create_rerank_adapter,
    create_stt_adapter,
    create_tts_adapter,
    create_video_adapter,
)
from .adapters.chat import (
    AzureOpenAIAdapter,
    BaichuanAdapter,
    BaseChatAdapter,
    OpenAIAdapter,
    OpenAIResponsesAdapter,
    DeepSeekAdapter,
    MoonshotAdapter,
    OllamaAdapter,
    AnthropicAdapter,
    GeminiAdapter,
    create_xai_chat_adapter,
    ZhipuAdapter,
    OpenAICompatibleAdapter,
)
from .errors import (
    LLMError,
    ModelNotFoundError,
    ModelDisabledError,
    ProviderError,
    AuthenticationError,
    RateLimitError,
    ContextLengthError,
    ContentFilterError,
    InvalidRequestError,
    InsufficientQuotaError,
    QuotaExceededError as LLMQuotaExceededError,
    TaskNotFoundError,
)
from .types import (
    Message,
    ChatResponse,
    ChatStreamChunk,
    DecisionRequest,
    DecisionResponse,
    OCRRequest,
    OCRResponse,
    ToolDefinition,
    ImageGenerationRequest,
    ImageGenerationResponse,
    VideoGenerationRequest,
    VideoGenerationResponse,
    TTSRequest,
    TTSResponse,
    AudioGenerationRequest,
    AudioGenerationResponse,
    STTRequest,
    STTResponse,
    RerankResponse,
)

logger = logging.getLogger(__name__)

# Quota estimate for providers that do not report tokens. This is a fixed
# policy rate, not measured token usage or the provider's billing rate.
_OCR_TOKENS_PER_PAGE = 1000


class ModelManager:
    """
    统一模型管理器

    使用示例:
        from app.llm import model_manager

        # Chat
        response = await model_manager.chat(messages=[...])

        # Stream
        async for chunk in model_manager.chat_stream(messages=[...]):
            print(chunk.delta.content)

        # Embedding
        vectors = await model_manager.embed(["text1", "text2"])
    """

    # ==================== 内部辅助方法 ====================
    async def _ensure_model_endpoint_allowed(self, model_config: Model) -> None:
        try:
            await ensure_model_endpoint_allowed(model_config.get_effective_base_url())
        except ModelEndpointPolicyError as exc:
            raise BusinessError(
                code=ResponseCode.VALIDATION_ERROR,
                msg_key=exc.msg_key,
                origin=exc.origin or "",
            ) from exc

    def _parse_model_identifier(self, identifier: str) -> str | None:
        """Return a valid model configuration UUID, or ``None``."""
        try:
            uuid.UUID(identifier)
        except (TypeError, ValueError, AttributeError):
            return None
        return identifier

    async def _get_model_config(
        self, model_id: str | None = None, model_type: ModelType | None = ModelType.CHAT
    ) -> Model:
        """Load an enabled model configuration by UUID or type default.

        ``model_type`` of ``None`` accepts any type and requires ``model_id``;
        callers that branch on the resolved type use it.
        """
        if model_id:
            parsed_uuid = self._parse_model_identifier(model_id)
            if parsed_uuid is None:
                raise BusinessError(
                    code=ResponseCode.MODEL_NOT_FOUND,
                    msg_key="model_not_found",
                )
            filters: dict[str, Any] = {"id": parsed_uuid}
            if model_type is not None:
                filters["model_type"] = model_type
            model = await Model.filter(**filters).first()
        else:
            if model_type is None:
                raise ValueError(
                    "A model_type is required to resolve the default model"
                )
            model = await Model.filter(model_type=model_type, is_default=True).first()

        if not model:
            raise ModelNotFoundError(
                message=f"No model found for identifier: {model_id or model_type}",
                model=model_id,
            )

        if not model.is_enabled:
            raise ModelDisabledError(
                message=f"Model {model.name} is disabled",
                model=str(model.id),
            )

        await self._ensure_model_endpoint_allowed(model)
        return model

    def _get_chat_adapter(self, model_config: Model) -> BaseChatAdapter:
        """
        根据服务商获取对应的 Chat 适配器

        Args:
            model_config: 模型配置

        Returns:
            BaseChatAdapter: Chat 适配器实例
        """
        provider = model_config.provider
        provider_value = provider.value if hasattr(provider, "value") else str(provider)

        # 原生适配器
        if provider_value == ModelProvider.OPENAI.value:
            return OpenAIAdapter(model_config)
        elif provider_value == ModelProvider.OPENAI_RESPONSES.value:
            return OpenAIResponsesAdapter(model_config)
        elif provider_value == ModelProvider.ANTHROPIC.value:
            return AnthropicAdapter(model_config)
        elif provider_value == ModelProvider.GOOGLE.value:
            return GeminiAdapter(model_config)
        elif provider_value == ModelProvider.DEEPSEEK.value:
            return DeepSeekAdapter(model_config)
        elif provider_value == ModelProvider.MOONSHOT.value:
            return MoonshotAdapter(model_config)
        elif provider_value == ModelProvider.OLLAMA.value:
            return OllamaAdapter(model_config)
        elif provider_value == ModelProvider.XAI.value:
            return create_xai_chat_adapter(model_config)

        # OpenAI 兼容服务商
        elif provider_value == ModelProvider.AZURE_OPENAI.value:
            return AzureOpenAIAdapter(model_config)
        elif provider_value == ModelProvider.ZHIPU.value:
            return ZhipuAdapter(model_config)
        elif provider_value == ModelProvider.QWEN.value:
            return OpenAICompatibleAdapter(model_config, provider_hint="qwen")
        elif provider_value == ModelProvider.BAICHUAN.value:
            return BaichuanAdapter(model_config)
        elif provider_value == ModelProvider.MINIMAX.value:
            return OpenAICompatibleAdapter(model_config, provider_hint="minimax")
        elif provider_value == ModelProvider.VOLCENGINE.value:
            return OpenAICompatibleAdapter(model_config, provider_hint="volcengine")
        elif provider_value == ModelProvider.SILICONFLOW.value:
            return OpenAICompatibleAdapter(model_config, provider_hint="siliconflow")
        elif provider_value == ModelProvider.MISTRAL.value:
            return OpenAICompatibleAdapter(model_config, provider_hint="mistral")
        elif provider_value == ModelProvider.CUSTOM.value:
            return OpenAICompatibleAdapter(model_config, provider_hint="custom")

        # 默认使用 OpenAI 兼容适配器
        return OpenAICompatibleAdapter(model_config)

    def _handle_error(self, e: Exception, provider: str, model: str) -> LLMError:
        """统一处理异常"""
        error_msg = str(e).lower()
        status_code = getattr(e, "status_code", None)
        if status_code is None:
            response = getattr(e, "response", None)
            status_code = getattr(response, "status_code", None)
        extra_details: dict[str, Any] = {"original_error": type(e).__name__}
        if status_code is not None:
            extra_details["status_code"] = status_code

        # Check for OpenAI NotFoundError (404)
        err: LLMError
        if (
            "notfounderror" in type(e).__name__.lower()
            or "404" in error_msg
            or "does not exist" in error_msg
            or "not found" in error_msg
        ):
            err = ModelNotFoundError(
                message=str(e),
                model=model,
                provider=provider,
            )
        elif (
            status_code == 401
            or "authenticationerror" in type(e).__name__.lower()
            or "authentication" in error_msg
            or "api key" in error_msg
            or "invalid_api_key" in error_msg
        ):
            err = AuthenticationError(
                message=str(e),
                provider=provider,
                model=model,
            )
        elif (
            "insufficient balance" in error_msg
            or "insufficient quota" in error_msg
            or "quota exceeded" in error_msg
            or "credit balance" in error_msg
            or "payment required" in error_msg
            or "402" in error_msg
            and "balance" in error_msg
        ):
            err = InsufficientQuotaError(
                message=str(e),
                provider=provider,
                model=model,
            )
        elif "rate limit" in error_msg or "rate_limit" in error_msg:
            err = RateLimitError(
                message=str(e),
                provider=provider,
                model=model,
            )
        elif any(
            marker in error_msg
            for marker in (
                "context length",
                "context_length_exceeded",
                "context window",
                "token count exceeds max",
                "prompt is too long",
                "input is too long",
                "exceeds the maximum number of tokens",
            )
        ):
            err = ContextLengthError(
                message=str(e),
                provider=provider,
                model=model,
            )
        elif "content filter" in error_msg or "safety" in error_msg:
            err = ContentFilterError(
                message=str(e),
                provider=provider,
                model=model,
            )
        else:
            err = ProviderError(
                message=str(e),
                status_code=status_code if isinstance(status_code, int) else None,
                provider=provider,
                model=model,
            )
        err.details.update(extra_details)
        return err

    async def _get_team_model(
        self,
        team_id: str,
        model_id: str | None,
        model_type: ModelType | None = ModelType.CHAT,
    ) -> tuple[Model, TeamModel]:
        """
        获取团队授权的模型

        Args:
            team_id: 团队 ID
            model_id: 模型标识符

        Returns:
            (Model, TeamModel) 元组

        Raises:
            ModelNotFoundError: 找不到模型或团队未授权该模型
            ModelDisabledError: 模型或团队授权已禁用
        """
        # 先获取模型配置
        model_config = await self._get_model_config(model_id or None, model_type)

        # 查找团队授权
        team_model = await TeamModel.filter(
            team_id=team_id, model_id=model_config.id
        ).first()

        if not team_model:
            raise ModelNotFoundError(
                message=f"Model {model_config.name} is not authorized for this team",
                model=str(model_config.id),
            )

        if not team_model.is_enabled:
            raise ModelDisabledError(
                message=f"Model {model_config.name} is disabled for this team",
                model=str(model_config.id),
            )
        return model_config, team_model

    async def resolve_team_chat_model(
        self,
        team_id: str,
        model_id: str | None = None,
    ) -> tuple[Model, TeamModel]:
        """Resolve a team-authorized chat model for both context budgeting and calls.

        Mirrors ``team_chat`` model resolution so callers that need model
        metadata (e.g. ``context_length``) before the LLM call use the same
        model that ``team_chat`` will actually invoke. ``model_id`` follows
        the same convention as ``team_chat``: ``None`` resolves the global
        default chat model.
        """
        return await self._get_team_model(team_id, model_id, ModelType.CHAT)

    async def resolve_system_chat_model(self, model_id: str | None = None) -> Model:
        """Resolve an enabled chat model for team-less agents (Colsland Bot).

        Prefers an explicitly configured model ID, then the global default chat
        model, and finally the first enabled chat model by sort order/name.
        """
        if model_id:
            return await self._get_model_config(model_id, ModelType.CHAT)

        model = await Model.filter(
            model_type=ModelType.CHAT, is_enabled=True, is_default=True
        ).first()
        if model is None:
            model = (
                await Model.filter(model_type=ModelType.CHAT, is_enabled=True)
                .order_by("sort_order", "name")
                .first()
            )
        if model is None:
            raise ModelNotFoundError(
                message="No enabled chat model found",
                model=None,
            )
        await self._ensure_model_endpoint_allowed(model)
        return model

    async def resolve_team_model(
        self, team_id: str, model_id: str
    ) -> tuple[Model, TeamModel]:
        """Resolve a team-authorized model of any type by UUID.

        Callers that branch on the resolved model type (a chat model or a
        dedicated OCR model) resolve first and then pick the matching call
        path, so the same provenance and quota checks apply to both.
        """
        return await self._get_team_model(team_id, model_id, model_type=None)

    async def _check_and_record_usage(
        self,
        team_id: str,
        model_id: str,
        tokens_used: int,
        request_count: int = 1,
    ) -> None:
        """
        检查配额并记录用量

        Args:
            team_id: 团队 ID
            model_id: 模型 UUID
            tokens_used: 使用的 token 数
            request_count: 请求次数
        """
        try:
            await usage_tracker.check_and_record_usage(
                team_id=team_id,
                model_id=model_id,
                tokens_used=tokens_used,
                request_count=request_count,
            )
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=model_id,
            )

    # ==================== Chat 方法 ====================

    async def chat(
        self,
        messages: list[Message | dict],
        model_id: str | None = None,
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """
        Chat 调用

        Args:
            messages: 消息列表，可以是 Message 对象或 dict
            model_id: 模型 ID（数据库主键或 model_id 字段），不指定则使用默认
            tools: 工具定义列表
            **kwargs: 额外参数传递给模型

        Returns:
            ChatResponse: 响应对象
        """
        # 转换 dict 为 Message
        converted_messages: list[Message] = [
            Message(**m) if isinstance(m, dict) else m for m in messages
        ]

        model_config = await self._get_model_config(model_id, ModelType.CHAT)
        adapter = self._get_chat_adapter(model_config)

        try:
            return await adapter.chat(converted_messages, tools=tools, **kwargs)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Chat error: {e}")
            raise self._handle_error(
                e, model_config.provider, model_config.model_id
            ) from e

    async def chat_stream(
        self,
        messages: list[Message | dict],
        model_id: str | None = None,
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamChunk]:
        """
        Chat 流式调用

        Args:
            messages: 消息列表
            model_id: 模型 ID
            tools: 工具定义列表
            **kwargs: 额外参数

        Yields:
            ChatStreamChunk: 流式响应块
        """
        converted_messages: list[Message] = [
            Message(**m) if isinstance(m, dict) else m for m in messages
        ]

        model_config = await self._get_model_config(model_id, ModelType.CHAT)
        adapter = self._get_chat_adapter(model_config)

        try:
            async for chunk in adapter.chat_stream(
                converted_messages, tools=tools, **kwargs
            ):
                yield chunk
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Chat stream error: {e}")
            raise self._handle_error(
                e, model_config.provider, model_config.model_id
            ) from e

    # ==================== Embedding 方法 ====================

    async def embed(
        self,
        texts: list[str],
        model_id: str | None = None,
    ) -> list[list[float]]:
        """
        文本嵌入

        Args:
            texts: 文本列表
            model_id: 模型 ID

        Returns:
            list[list[float]]: 嵌入向量列表
        """
        model_config = await self._get_model_config(model_id, ModelType.EMBEDDING)
        adapter = create_embedding_adapter(model_config)

        try:
            response = await adapter.embed(texts)
            return response.embeddings
        except Exception as e:
            logger.exception(f"Embedding error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def embed_query(
        self,
        text: str,
        model_id: str | None = None,
    ) -> list[float]:
        """
        单个查询文本嵌入

        Args:
            text: 文本
            model_id: 模型 ID

        Returns:
            list[float]: 嵌入向量
        """
        model_config = await self._get_model_config(model_id, ModelType.EMBEDDING)
        adapter = create_embedding_adapter(model_config)

        try:
            response = await adapter.embed([text])
            return response.embeddings[0] if response.embeddings else []
        except Exception as e:
            logger.exception(f"Embed query error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def get_embedding(
        self, text: str, user_id: UUID | None = None, model_id: str | None = None
    ) -> dict:
        """
        Generate embedding vector for text.

        If ``user_id`` is provided and the user belongs to a team, attempts
        team-level embedding with quota checking and token usage tracking.
        Falls back to global default embedding if no team is found or user_id is None.

        Args:
            text: Text to embed
            user_id: User ID (for team model resolution and usage tracking)
            model_id: Optional model ID override

        Returns:
            Dict with 'embedding' (list of floats) and 'model_id' (str identifier)
        """
        if user_id:
            try:
                from app.models.user import TeamMember

                membership = await TeamMember.filter(user_id=user_id).first()
                if membership:
                    team_id = str(membership.team_id)
                    vectors = await self.team_embed(
                        team_id=team_id,
                        texts=[text],
                        model_id=model_id,
                    )
                    model_config, _ = await self._get_team_model(
                        team_id, model_id, ModelType.EMBEDDING
                    )
                    return {
                        "embedding": vectors[0],
                        "model_id": model_config.model_id
                        if hasattr(model_config, "model_id")
                        else str(model_config.id),
                    }
            except (
                LLMQuotaExceededError,
                ModelNotFoundError,
                ModelDisabledError,
            ):
                raise
            except Exception as exc:
                logger.debug(
                    "Team embedding resolution failed for user %s, falling back to default: %s",
                    user_id,
                    exc,
                )
        # Fallback to global model without team quota
        model_config = await self._get_model_config(model_id, ModelType.EMBEDDING)
        adapter = create_embedding_adapter(model_config)
        response = await adapter.embed([text])
        embedding_vector = response.embeddings[0] if response.embeddings else []

        return {
            "embedding": embedding_vector,
            "model_id": model_config.model_id
            if hasattr(model_config, "model_id")
            else str(model_config.id),
        }

    # ==================== Rerank 方法 ====================

    async def rerank(
        self,
        query: str,
        documents: list[str],
        model_id: str | None = None,
        top_n: int | None = None,
        **kwargs: Any,
    ) -> RerankResponse:
        """
        文档重排序

        Args:
            query: 查询文本
            documents: 候选文档列表
            model_id: 模型 ID
            top_n: 返回结果数量

        Returns:
            RerankResponse: 重排序结果
        """
        model_config = await self._get_model_config(model_id, ModelType.RERANK)
        adapter = create_rerank_adapter(model_config)

        try:
            return await adapter.rerank(query, documents, top_n=top_n, **kwargs)
        except Exception as e:
            logger.exception(f"Rerank error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    # ==================== Decision 方法 ====================

    async def decide(
        self,
        request: DecisionRequest | dict[str, Any],
        model_id: str | None = None,
        **kwargs: Any,
    ) -> DecisionResponse:
        """
        对 state 上的类型化问题求值（决策模型）

        Args:
            request: 决策请求（state + questions）
            model_id: 模型 ID

        Returns:
            DecisionResponse: 每个问题的类型化答案
        """
        if isinstance(request, dict):
            request = DecisionRequest(**request)

        model_config = await self._get_model_config(model_id, ModelType.DECISION)
        adapter = create_decision_adapter(model_config)

        try:
            return await adapter.decide(request, **kwargs)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Decision error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    # ==================== OCR 方法 ====================

    async def ocr(
        self,
        request: OCRRequest | dict[str, Any],
        model_id: str | None = None,
        **kwargs: Any,
    ) -> OCRResponse:
        """
        识别图像或文档中的文字（OCR 模型）

        Args:
            request: 识别请求（source + 可选提取选项）
            model_id: 模型 ID

        Returns:
            OCRResponse: 按页返回的识别结果
        """
        if isinstance(request, dict):
            request = OCRRequest(**request)

        model_config = await self._get_model_config(model_id, ModelType.OCR)
        adapter = create_ocr_adapter(model_config)

        try:
            return await adapter.recognize(request, **kwargs)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"OCR error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    # ==================== Image 方法 ====================

    async def generate_image(
        self,
        request: ImageGenerationRequest | dict,
        model_id: str | None = None,
    ) -> ImageGenerationResponse:
        """
        图像生成

        Args:
            request: 图像生成请求
            model_id: 模型 ID

        Returns:
            ImageGenerationResponse: 生成结果
        """
        if isinstance(request, dict):
            request = ImageGenerationRequest(**request)

        model_config = await self._get_model_config(model_id, ModelType.TEXT_TO_IMAGE)
        adapter = create_image_adapter(model_config)

        try:
            return await adapter.generate(request)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Image generation error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    # ==================== Video 方法 ====================

    async def generate_video(
        self,
        request: VideoGenerationRequest | dict,
        model_id: str | None = None,
    ) -> VideoGenerationResponse:
        """
        视频生成

        Args:
            request: 视频生成请求
            model_id: 模型 ID

        Returns:
            VideoGenerationResponse: 生成任务状态
        """
        if isinstance(request, dict) and (
            request.get("image") is not None or request.get("end_image") is not None
        ):
            raise InvalidRequestError(
                message=t("image_to_video_removed_from_project"),
                field="image",
            )

        if isinstance(request, dict):
            request = VideoGenerationRequest(**request)

        model_config = await self._get_model_config(model_id, ModelType.TEXT_TO_VIDEO)
        adapter = create_video_adapter(model_config)

        try:
            return await adapter.generate(request)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Video generation error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def resolve_video_model_id(self, model_id: str | None = None) -> str:
        """Return the durable UUID of the video model that will run.

        Callers that persist a pending provider task must pin this id: the
        response's ``model`` field is provider-side metadata, and resolving a
        default again later could select a different model.
        """
        model_config = await self._get_model_config(model_id, ModelType.TEXT_TO_VIDEO)
        return str(model_config.id)

    async def get_video_status(
        self,
        task_id: str,
        model_id: str | None = None,
    ) -> VideoGenerationResponse:
        """
        获取视频生成任务状态

        Args:
            task_id: 视频任务 ID
            model_id: 模型 ID

        Returns:
            VideoGenerationResponse: 当前任务状态
        """
        candidate_models: list[Model] = []

        if model_id:
            candidate_models.append(
                await self._get_model_config(model_id, ModelType.TEXT_TO_VIDEO)
            )
        else:
            candidate_models = await Model.filter(
                model_type=ModelType.TEXT_TO_VIDEO.value,
                is_enabled=True,
            ).order_by("-is_default", "sort_order", "name")

        last_error: Exception | None = None
        for model_config in candidate_models:
            if not model_id:
                await self._ensure_model_endpoint_allowed(model_config)
            adapter = create_video_adapter(model_config)
            try:
                return await adapter.get_status(task_id)
            except TaskNotFoundError as exc:
                last_error = exc
                continue
            except LLMError as exc:
                last_error = exc
                if model_id:
                    raise
                continue
            except Exception as e:
                last_error = e
                logger.exception(f"Video status error: {e}")
                if model_id:
                    raise self._handle_error(
                        e, model_config.provider, model_config.model_id
                    )

        if last_error:
            if isinstance(last_error, LLMError):
                raise last_error
            raise last_error

        raise ModelNotFoundError(message=t("no_enabled_video_model_configured"))

    # ==================== Audio 方法 ====================

    async def text_to_speech(
        self,
        request: TTSRequest | dict,
        model_id: str | None = None,
    ) -> TTSResponse:
        """
        语音合成

        Args:
            request: TTS 请求
            model_id: 模型 ID

        Returns:
            TTSResponse: 合成结果
        """
        if isinstance(request, dict):
            request = TTSRequest(**request)

        model_config = await self._get_model_config(model_id, ModelType.TTS)
        adapter = create_tts_adapter(model_config)

        try:
            return await adapter.synthesize(request)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"TTS error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def generate_audio(
        self,
        request: AudioGenerationRequest | dict,
        model_id: str | None = None,
    ) -> AudioGenerationResponse:
        """Generate audio from a prompt and optional references."""
        if isinstance(request, dict):
            request = AudioGenerationRequest(**request)

        model_config = await self._get_model_config(
            model_id, ModelType.AUDIO_GENERATION
        )
        adapter = create_audio_generation_adapter(model_config)

        try:
            return await adapter.generate(request)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Audio generation error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def speech_to_text(
        self,
        request: STTRequest | dict,
        model_id: str | None = None,
    ) -> STTResponse:
        """
        语音识别

        Args:
            request: STT 请求
            model_id: 模型 ID

        Returns:
            STTResponse: 识别结果
        """
        if isinstance(request, dict):
            request = STTRequest(**request)

        model_config = await self._get_model_config(model_id, ModelType.STT)
        adapter = create_stt_adapter(model_config)

        try:
            return await adapter.transcribe(request)
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"STT error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    # ==================== 团队级 Chat 方法 (带用量追踪) ====================

    async def team_chat(
        self,
        team_id: str,
        messages: Sequence[Message | dict[str, Any]],
        model_id: str | None = None,
        tools: list[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        """
        团队级 Chat 调用（带配额检查和用量追踪）

        Args:
            team_id: 团队 ID
            messages: 消息列表
            model_id: 模型 ID
            tools: 工具定义列表
            **kwargs: 额外参数

        Returns:
            ChatResponse: 响应对象

        Raises:
            QuotaExceededError: 配额超限
            ModelNotFoundError: 团队未授权该模型
        """
        # 获取团队授权的模型
        model_config, team_model = await self._get_team_model(
            team_id, model_id, ModelType.CHAT
        )

        # 检查配额（使用已获取的 team_model，避免重复查询）
        try:
            await usage_tracker.check_quota_with_model(team_model)
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=str(model_config.id),
            )

        # 调用模型
        converted_messages: list[Message] = [
            Message(**m) if isinstance(m, dict) else m for m in messages
        ]

        adapter = self._get_chat_adapter(model_config)

        try:
            result = await adapter.chat(converted_messages, tools=tools, **kwargs)

            reported_tokens = int(
                getattr(getattr(result, "usage", None), "total_tokens", 0) or 0
            )
            if reported_tokens:
                tokens_used = reported_tokens
            else:
                from app.llm.token_counter import (
                    count_message_tokens,
                    count_tokens,
                    count_tool_definition_tokens,
                    serialize_tool_calls,
                )

                messages_for_counting = [
                    message.model_dump(exclude_none=True)
                    for message in converted_messages
                ]
                completion_tokens = count_tokens(
                    getattr(result, "content", None) or "",
                    model_config.model_id,
                    model_config.provider,
                ) + count_tokens(
                    getattr(result, "reasoning_content", None) or "",
                    model_config.model_id,
                    model_config.provider,
                )
                tool_calls = getattr(result, "tool_calls", None)
                if tool_calls:
                    completion_tokens += count_tokens(
                        serialize_tool_calls(tool_calls),
                        model_config.model_id,
                        model_config.provider,
                    )
                tokens_used = (
                    count_message_tokens(
                        messages_for_counting,
                        model_config.model_id,
                        model_config.provider,
                        include_tool_calls=True,
                    )
                    + count_tool_definition_tokens(
                        tools,
                        model_config.model_id,
                        model_config.provider,
                    )
                    + completion_tokens
                )

            await self._check_and_record_usage(
                team_id=team_id,
                model_id=str(model_config.id),
                tokens_used=tokens_used,
            )

            return result
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Team chat error: {e}")
            raise self._handle_error(
                e, model_config.provider, model_config.model_id
            ) from e

    async def team_chat_stream(
        self,
        team_id: str,
        messages: Sequence[Message | dict[str, Any]],
        model_id: str | None = None,
        tools: list[ToolDefinition] | None = None,
        record_usage: bool = True,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamChunk]:
        """
        团队级 Chat 流式调用（带配额检查和用量追踪）

        注意：流式调用时，用量记录会在流正常结束后自动进行。
        如果调用方提前 break，用量不会被记录，除非调用方手动调用 record_stream_usage()。
        建议使用 `async with aclosing(stream)` 来确保资源正确清理。

        Args:
            team_id: 团队 ID
            messages: 消息列表
            model_id: 模型 ID
            tools: 工具定义列表
            record_usage: 是否自动记录用量（默认 True）
            **kwargs: 额外参数

        Yields:
            ChatStreamChunk: 流式响应块
        """
        # 获取团队授权的模型
        model_config, team_model = await self._get_team_model(
            team_id, model_id, ModelType.CHAT
        )

        # 检查配额（使用已获取的 team_model，避免重复查询）
        try:
            await usage_tracker.check_quota_with_model(team_model)
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=str(model_config.id),
            )

        converted_messages: list[Message] = [
            Message(**m) if isinstance(m, dict) else m for m in messages
        ]

        adapter = self._get_chat_adapter(model_config)

        try:
            async for chunk in adapter.chat_stream(
                converted_messages, tools=tools, **kwargs
            ):
                yield chunk

            # 注意：用量记录需要由调用方在流结束后主动调用 record_stream_usage()
            # 因为如果调用方使用 break 提前退出，这里的代码不会执行
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Team chat stream error: {e}")
            raise self._handle_error(
                e, model_config.provider, model_config.model_id
            ) from e

    async def record_stream_usage(
        self,
        team_id: str,
        model_id: str | None,
        input_text_length: int | None = None,
        output_text_length: int | None = None,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        """Record stream usage from provider totals or a character fallback."""
        from app.llm.token_counter import estimate_tokens_from_chars

        # Resolve the team model for its internal ID even when the caller
        # already has provider-reported token totals.
        model_config, _ = await self._get_team_model(team_id, model_id, ModelType.CHAT)

        if input_tokens is None:
            input_tokens = (
                estimate_tokens_from_chars(input_text_length)
                if input_text_length
                else 0
            )
        if output_tokens is None:
            output_tokens = (
                estimate_tokens_from_chars(output_text_length)
                if output_text_length
                else 0
            )
        assert input_tokens is not None
        assert output_tokens is not None

        total_tokens = input_tokens + output_tokens

        await self._check_and_record_usage(
            team_id=team_id,
            model_id=str(model_config.id),
            tokens_used=total_tokens,
        )
        logger.debug(
            "Recorded stream usage: %s tokens (input=%s, output=%s)",
            total_tokens,
            input_tokens,
            output_tokens,
        )

    async def team_embed(
        self,
        team_id: str,
        texts: list[str],
        model_id: str | None = None,
    ) -> list[list[float]]:
        """
        团队级文本嵌入（带配额检查和用量追踪）

        Args:
            team_id: 团队 ID
            texts: 文本列表
            model_id: 模型 ID

        Returns:
            list[list[float]]: 嵌入向量列表
        """
        # 获取团队授权的模型
        model_config, team_model = await self._get_team_model(
            team_id, model_id, ModelType.EMBEDDING
        )

        # 检查配额（使用已获取的 team_model，避免重复查询）
        try:
            await usage_tracker.check_quota_with_model(team_model)
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=str(model_config.id),
            )
        adapter = create_embedding_adapter(model_config)

        try:
            response = await adapter.embed(texts)
            reported_tokens = (
                response.usage.total_tokens
                if response.usage and response.usage.total_tokens
                else None
            )

            if reported_tokens:
                total_tokens = reported_tokens
            else:
                # 使用 tiktoken 进行准确的 token 计数兜底
                from app.llm.token_counter import count_tokens

                total_tokens = sum(
                    count_tokens(t, model_config.model_id, model_config.provider)
                    for t in texts
                )
                total_tokens = max(total_tokens, 1)

            # 记录用量
            await self._check_and_record_usage(
                team_id=team_id,
                model_id=str(model_config.id),
                tokens_used=total_tokens,
            )

            return response.embeddings
        except LLMQuotaExceededError:
            raise
        except Exception as e:
            logger.exception(f"Team embedding error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def team_rerank(
        self,
        team_id: str,
        query: str,
        documents: list[str],
        model_id: str | None = None,
        top_n: int | None = None,
        **kwargs: Any,
    ) -> RerankResponse:
        """
        团队级文档重排序（带配额检查和用量追踪）
        """
        model_config, team_model = await self._get_team_model(
            team_id, model_id, ModelType.RERANK
        )

        try:
            await usage_tracker.check_quota_with_model(team_model)
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=str(model_config.id),
            )

        adapter = create_rerank_adapter(model_config)

        try:
            result = await adapter.rerank(query, documents, top_n=top_n, **kwargs)

            total_tokens = result.usage.total_tokens if result.usage else 0
            if total_tokens <= 0:
                from app.llm.token_counter import count_tokens

                total_tokens = count_tokens(
                    query, model_config.model_id, model_config.provider
                )
                total_tokens += sum(
                    count_tokens(doc, model_config.model_id, model_config.provider)
                    for doc in documents
                )
                total_tokens = max(total_tokens, 1)

            await self._check_and_record_usage(
                team_id=team_id,
                model_id=str(model_config.id),
                tokens_used=total_tokens,
            )

            return result
        except Exception as e:
            logger.exception(f"Team rerank error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def team_decide(
        self,
        team_id: str,
        request: DecisionRequest | dict[str, Any],
        model_id: str | None = None,
        **kwargs: Any,
    ) -> DecisionResponse:
        """
        团队级决策求值（带配额检查和用量追踪）
        """
        if isinstance(request, dict):
            request = DecisionRequest(**request)

        model_config, team_model = await self._get_team_model(
            team_id, model_id, ModelType.DECISION
        )

        try:
            await usage_tracker.check_quota_with_model(team_model)
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=str(model_config.id),
            )

        adapter = create_decision_adapter(model_config)

        try:
            result = await adapter.decide(request, **kwargs)

            total_tokens = result.usage.total_tokens if result.usage else 0
            if total_tokens <= 0:
                from app.llm.token_counter import count_tokens

                total_tokens = count_tokens(
                    json.dumps(
                        request.model_dump(exclude_none=True), ensure_ascii=False
                    ),
                    model_config.model_id,
                    model_config.provider,
                )
                total_tokens = max(total_tokens, 1)

            await self._check_and_record_usage(
                team_id=team_id,
                model_id=str(model_config.id),
                tokens_used=total_tokens,
            )

            return result
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Team decision error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)

    async def team_ocr(
        self,
        team_id: str,
        request: OCRRequest | dict[str, Any],
        model_id: str | None = None,
        **kwargs: Any,
    ) -> OCRResponse:
        """
        团队级文字识别（带配额检查和用量追踪）
        """
        if isinstance(request, dict):
            request = OCRRequest(**request)

        model_config, team_model = await self._get_team_model(
            team_id, model_id, ModelType.OCR
        )

        try:
            await usage_tracker.check_quota_with_model(team_model)
        except QuotaExceededError as e:
            raise LLMQuotaExceededError(
                message=str(e),
                quota_type=e.quota_type,
                team_id=team_id,
                model=str(model_config.id),
            )

        adapter = create_ocr_adapter(model_config)

        try:
            result = await adapter.recognize(request, **kwargs)

            total_tokens = result.usage.total_tokens if result.usage else 0
            if total_tokens <= 0:
                # Convert billed pages into the token units quota accounting uses.
                page_count = result.pages_processed or max(len(result.pages), 1)
                total_tokens = page_count * _OCR_TOKENS_PER_PAGE

            await self._check_and_record_usage(
                team_id=team_id,
                model_id=str(model_config.id),
                tokens_used=total_tokens,
            )

            return result
        except LLMError:
            raise
        except Exception as e:
            logger.exception(f"Team OCR error: {e}")
            raise self._handle_error(e, model_config.provider, model_config.model_id)


# 全局单例
model_manager = ModelManager()
