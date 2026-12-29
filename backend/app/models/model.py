"""
AI Model management models.
Supports various model types: chat, embedding, text-to-image, text-to-video, etc.
"""

from enum import Enum
from typing import TYPE_CHECKING
from uuid import UUID

from tortoise import fields, models

if TYPE_CHECKING:
    from .user import Team


class ModelProvider(str, Enum):
    """Supported model providers"""

    # General LLM providers
    OPENAI = "openai"
    OPENAI_RESPONSES = "openai_responses"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    AZURE_OPENAI = "azure_openai"
    DEEPSEEK = "deepseek"
    MOONSHOT = "moonshot"
    ZHIPU = "zhipu"
    QWEN = "qwen"
    BAICHUAN = "baichuan"
    MINIMAX = "minimax"
    VOLCENGINE = "volcengine"  # 火山引擎 (豆包)
    SILICONFLOW = "siliconflow"
    XAI = "xai"  # Grok
    MISTRAL = "mistral"

    # Local deployment
    OLLAMA = "ollama"

    # Video generation
    RUNWAY = "runway"
    PIKA = "pika"
    LUMA = "luma"
    KLING = "kling"

    # Image generation
    STABILITY = "stability"
    MIDJOURNEY = "midjourney"

    # Decision models (non-generative typed decisions)
    TYPESAFE = "typesafe"

    # Custom provider
    CUSTOM = "custom"


class ModelType(str, Enum):
    """Model type classification"""

    CHAT = "chat"  # Chat/completion models
    EMBEDDING = "embedding"  # Text embedding models
    RERANK = "rerank"  # Reranking models
    TTS = "tts"  # Text-to-speech
    STT = "stt"  # Speech-to-text
    AUDIO_GENERATION = "audio_generation"  # Prompt-to-audio generation
    TEXT_TO_IMAGE = "text_to_image"  # Text-to-image generation
    TEXT_TO_VIDEO = "text_to_video"  # Text-to-video generation
    DECISION = "decision"  # Typed decision models (choice/score/yes-no)
    OCR = "ocr"  # Text recognition over images and documents


# Provider default configurations (base URLs, etc.)
PROVIDER_DEFAULTS: dict[ModelProvider, dict[str, str | None]] = {
    ModelProvider.OPENAI: {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "icon": "openai",
    },
    ModelProvider.OPENAI_RESPONSES: {
        "name": "OpenAI Responses",
        "base_url": "https://api.openai.com/v1",
        "icon": "openai",
    },
    ModelProvider.ANTHROPIC: {
        "name": "Anthropic",
        "base_url": "https://api.anthropic.com",
        "icon": "anthropic",
    },
    ModelProvider.GOOGLE: {
        "name": "Google AI",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "icon": "google",
    },
    ModelProvider.AZURE_OPENAI: {
        "name": "Azure OpenAI",
        "base_url": None,  # User must configure
        "icon": "azure",
    },
    ModelProvider.DEEPSEEK: {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "icon": "deepseek",
    },
    ModelProvider.MOONSHOT: {
        "name": "Moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "icon": "moonshot",
    },
    ModelProvider.ZHIPU: {
        "name": "Zhipu AI",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "icon": "zhipu",
    },
    ModelProvider.QWEN: {
        "name": "Qwen",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "icon": "qwen",
    },
    ModelProvider.BAICHUAN: {
        "name": "Baichuan",
        "base_url": "https://api.baichuan-ai.com/v1",
        "icon": "baichuan",
    },
    ModelProvider.MINIMAX: {
        "name": "MiniMax",
        "base_url": "https://api.minimax.cn/v1",
        "icon": "minimax",
    },
    ModelProvider.VOLCENGINE: {
        "name": "Volcengine",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "icon": "volcengine",
    },
    ModelProvider.SILICONFLOW: {
        "name": "SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "icon": "siliconflow",
    },
    ModelProvider.XAI: {
        "name": "xAI (Grok)",
        "base_url": "https://api.grok.com/v1",
        "icon": "xai",
    },
    ModelProvider.MISTRAL: {
        "name": "Mistral AI",
        "base_url": "https://api.mistral.ai/v1",
        "icon": "mistral",
    },
    ModelProvider.OLLAMA: {
        "name": "Ollama",
        "base_url": "http://localhost:11434",
        "icon": "ollama",
    },
    ModelProvider.RUNWAY: {
        "name": "Runway",
        "base_url": "https://api.dev.runwayml.com",
        "icon": "runway",
    },
    ModelProvider.PIKA: {
        "name": "Pika",
        "base_url": "https://api.dev.pika.art/v1",
        "icon": "pika",
    },
    ModelProvider.LUMA: {
        "name": "Luma AI",
        "base_url": "https://api.lumalabs.ai/dream-machine/v1",
        "icon": "luma",
    },
    ModelProvider.KLING: {
        "name": "Kling",
        "base_url": "https://api-singapore.klingai.com",
        "icon": "kling",
    },
    ModelProvider.STABILITY: {
        "name": "Stability AI",
        "base_url": "https://api.stability.ai",
        "icon": "stability",
    },
    ModelProvider.MIDJOURNEY: {
        "name": "Midjourney",
        "base_url": None,  # Proxy required
        "icon": "midjourney",
    },
    ModelProvider.TYPESAFE: {
        "name": "TypeSafe AI",
        "base_url": "https://api.typesafe.ai/v1",
        "icon": "typesafe",
    },
    ModelProvider.CUSTOM: {
        "name": "OpenAI Compatible",
        "base_url": None,
        "icon": "custom",
    },
}

MODEL_TYPE_PROVIDER_DEFAULT_BASE_URLS: dict[tuple[ModelProvider, ModelType], str] = {
    (
        ModelProvider.QWEN,
        ModelType.TEXT_TO_VIDEO,
    ): "https://dashscope.aliyuncs.com/api/v1",
    (
        ModelProvider.VOLCENGINE,
        ModelType.TTS,
    ): "https://openspeech.bytedance.com/api/v3/tts/unidirectional/sse",
    (
        ModelProvider.VOLCENGINE,
        ModelType.AUDIO_GENERATION,
    ): "https://openspeech.bytedance.com/api/v3/tts/create",
    (
        ModelProvider.TYPESAFE,
        ModelType.DECISION,
    ): "https://api.typesafe.ai/v1",
}


def is_minimax_h3_model_id(model_id: str | None) -> bool:
    """Return whether a MiniMax video model uses the H3 v2 API family."""
    identifier = (model_id or "").strip().lower()
    if not identifier:
        return False
    if identifier == "minimax-h3" or identifier.startswith("minimax-h3-"):
        return True
    return any(
        identifier == prefix or identifier.startswith(f"{prefix}-")
        for prefix in ("h3-max", "h3-max-turbo", "h3-mg", "h3-nc")
    )


def get_effective_model_base_url(
    provider: ModelProvider | str,
    model_type: ModelType | str | None,
    base_url: str | None,
    model_id: str | None = None,
) -> str | None:
    """Resolve the endpoint that the runtime adapter will actually use."""
    if base_url and base_url.strip():
        return base_url.strip()

    try:
        provider_enum = ModelProvider(provider)
    except ValueError:
        return None

    if model_type is not None:
        try:
            model_type_enum = ModelType(model_type)
        except ValueError:
            model_type_enum = None
        if model_type_enum is not None:
            identifier = (model_id or "").strip().lower()
            if (
                provider_enum == ModelProvider.PIKA
                and model_type_enum == ModelType.TEXT_TO_VIDEO
                and identifier.startswith(("pika-v1", "pika-1."))
            ):
                return "https://api.pika.art/v1"
            if (
                provider_enum == ModelProvider.VOLCENGINE
                and model_type_enum == ModelType.TTS
                and identifier == "doubao-seed-tts-3.0"
            ):
                return "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming"
            if (
                provider_enum == ModelProvider.VOLCENGINE
                and model_type_enum == ModelType.AUDIO_GENERATION
                and identifier.startswith("doubao-seed-audio-1-5")
            ):
                return "https://ark.cn-beijing.volces.com/api/v3/contents/generations"
            if (
                provider_enum == ModelProvider.LUMA
                and model_type_enum
                in {ModelType.TEXT_TO_IMAGE, ModelType.TEXT_TO_VIDEO}
                and identifier in {"uni-1", "uni-1-max", "ray-3.2"}
            ):
                return "https://agents.lumalabs.ai/v1"
            if (
                provider_enum == ModelProvider.MINIMAX
                and model_type_enum == ModelType.TEXT_TO_VIDEO
                and is_minimax_h3_model_id(identifier)
            ):
                return "https://api.minimax.io/v2"
            endpoint = MODEL_TYPE_PROVIDER_DEFAULT_BASE_URLS.get(
                (provider_enum, model_type_enum)
            )
            if endpoint:
                return endpoint

    default_base_url = (PROVIDER_DEFAULTS.get(provider_enum) or {}).get("base_url")
    return default_base_url if isinstance(default_base_url, str) else None


class Model(models.Model):
    """
    AI Model configuration.

    Stores model information including provider, API credentials,
    capabilities, and default inference parameters.
    """

    id = fields.UUIDField(primary_key=True)

    # Basic info
    name = fields.CharField(max_length=100, description="Display name")
    provider = fields.CharField(
        max_length=30, description="Provider identifier (openai, anthropic, etc.)"
    )
    provider_display_name = fields.CharField(
        max_length=100,
        null=True,
        description="Optional user-facing provider or gateway name",
    )
    model_id = fields.CharField(
        max_length=100, description="Model identifier (gpt-4o, claude-3-5-sonnet, etc.)"
    )
    model_type = fields.CharField(
        max_length=20, description="Model type (chat, embedding, text_to_image, etc.)"
    )

    # API configuration
    base_url = fields.CharField(
        max_length=512, null=True, description="Custom API base URL"
    )
    api_key = fields.CharField(
        max_length=1024, null=True, description="Encrypted API key"
    )

    # Model specifications
    context_length = fields.IntField(null=True, description="Maximum context length")
    max_output_tokens = fields.IntField(null=True, description="Maximum output tokens")

    # Pricing (per million tokens)
    input_price = fields.DecimalField(
        max_digits=10,
        decimal_places=6,
        null=True,
        description="Input price per 1M tokens",
    )
    output_price = fields.DecimalField(
        max_digits=10,
        decimal_places=6,
        null=True,
        description="Output price per 1M tokens",
    )

    # JSON fields for flexible configuration
    default_params: dict | None = fields.JSONField(
        null=True,
        description="Default inference parameters (temperature, top_p, etc.)",
    )
    capabilities: dict | None = fields.JSONField(
        null=True,
        description="Input/output modalities and model capabilities",
    )
    config: dict | None = fields.JSONField(
        null=True,
        description="Additional configuration (api_version, deployment_name, etc.)",
    )

    # Status
    is_enabled = fields.BooleanField(
        default=True, description="Whether model is enabled"
    )
    is_default = fields.BooleanField(
        default=False, description="Whether this is the default model for its type"
    )
    sort_order = fields.IntField(default=0, description="Sort order")

    # Timestamps
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "models"
        ordering = ["sort_order", "-created_at"]

    def __str__(self):
        return f"{self.name} ({self.provider}/{self.model_id})"

    @property
    def has_api_key(self) -> bool:
        """Check if API key is configured (without exposing the actual key)"""
        return bool(self.api_key)

    def get_effective_base_url(self) -> str | None:
        """Get the endpoint used by this provider and model type."""
        return get_effective_model_base_url(
            self.provider,
            self.model_type,
            self.base_url,
            self.model_id,
        )


class TeamModel(models.Model):
    """
    团队模型授权表 - 定义团队可使用的模型及配额

    关联 Team 和 Model，支持配额限制和用量追踪。
    """

    id = fields.UUIDField(primary_key=True)

    # 关联关系
    team: fields.ForeignKeyRelation["Team"] = fields.ForeignKeyField(
        "models.Team", related_name="model_authorizations", on_delete=fields.CASCADE
    )
    model: fields.ForeignKeyRelation[Model] = fields.ForeignKeyField(
        "models.Model", related_name="team_authorizations", on_delete=fields.CASCADE
    )

    # Tortoise ORM 自动生成的 FK ID 字段（为 mypy 添加类型注解）
    team_id: UUID
    model_id: UUID

    # 配额设置 (null = 无限制)
    daily_token_limit = fields.BigIntField(
        null=True, description="每日 Token 限额，null 表示无限制"
    )
    monthly_token_limit = fields.BigIntField(
        null=True, description="每月 Token 限额，null 表示无限制"
    )
    daily_request_limit = fields.IntField(
        null=True, description="每日请求次数限额，null 表示无限制"
    )
    monthly_request_limit = fields.IntField(
        null=True, description="每月请求次数限额，null 表示无限制"
    )

    # 当前用量
    daily_tokens_used = fields.BigIntField(default=0, description="当日已使用 Token")
    monthly_tokens_used = fields.BigIntField(default=0, description="当月已使用 Token")
    daily_requests_used = fields.IntField(default=0, description="当日请求次数")
    monthly_requests_used = fields.IntField(default=0, description="当月请求次数")

    # 用量重置时间
    daily_reset_at = fields.DatetimeField(null=True, description="每日用量重置时间")
    monthly_reset_at = fields.DatetimeField(null=True, description="每月用量重置时间")

    # 状态
    is_enabled = fields.BooleanField(default=True, description="是否启用此授权")
    priority = fields.IntField(default=0, description="优先级，用于同类型模型排序")

    # 时间戳
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "team_models"
        unique_together = (("team", "model"),)
        ordering = ["-priority", "created_at"]

    def __str__(self):
        return f"TeamModel({self.team_id} -> {self.model_id})"
