"""
LLM 适配器
"""

from .embedding import create_embedding_adapter
from .image import create_image_adapter
from .audio import (
    create_audio_generation_adapter,
    create_stt_adapter,
    create_tts_adapter,
)
from .rerank import create_rerank_adapter
from .decision import create_decision_adapter
from .ocr import create_ocr_adapter
from .video import create_video_adapter

__all__ = [
    "create_embedding_adapter",
    "create_rerank_adapter",
    "create_decision_adapter",
    "create_ocr_adapter",
    "create_image_adapter",
    "create_video_adapter",
    "create_tts_adapter",
    "create_audio_generation_adapter",
    "create_stt_adapter",
]
