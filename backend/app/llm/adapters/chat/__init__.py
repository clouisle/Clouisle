"""
Chat 适配器
"""

from .base import BaseChatAdapter
from .azure_openai_adapter import AzureOpenAIAdapter
from .baichuan_adapter import BaichuanAdapter
from .openai_adapter import OpenAIAdapter
from .openai_responses_adapter import OpenAIResponsesAdapter
from .deepseek_adapter import DeepSeekAdapter
from .moonshot_adapter import MoonshotAdapter
from .ollama_adapter import OllamaAdapter
from .anthropic_adapter import AnthropicAdapter
from .gemini_adapter import GeminiAdapter
from .xai_adapter import XAIAdapter, create_xai_chat_adapter
from .zhipu_adapter import ZhipuAdapter
from .openai_compatible_adapter import OpenAICompatibleAdapter
from .thinking import ThinkingExtractor, ContentExtractor
from .tool_call_accumulator import ToolCallAccumulator, extract_tool_calls_from_content

__all__ = [
    "BaseChatAdapter",
    "AzureOpenAIAdapter",
    "BaichuanAdapter",
    "OpenAIAdapter",
    "OpenAIResponsesAdapter",
    "DeepSeekAdapter",
    "MoonshotAdapter",
    "OllamaAdapter",
    "AnthropicAdapter",
    "GeminiAdapter",
    "XAIAdapter",
    "create_xai_chat_adapter",
    "ZhipuAdapter",
    "OpenAICompatibleAdapter",
    "ThinkingExtractor",
    "ContentExtractor",
    "ToolCallAccumulator",
    "extract_tool_calls_from_content",
]
