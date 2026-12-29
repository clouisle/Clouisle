from unittest.mock import Mock

import pytest

from app.llm import token_counter


class Encoding:
    def encode(self, text):
        return list(text)


def test_get_encoding_caches_tiktoken_lookup(monkeypatch):
    get_encoding = Mock(return_value=Encoding())
    token_counter.get_encoding.cache_clear()
    monkeypatch.setattr(token_counter.tiktoken, "get_encoding", get_encoding)

    assert token_counter.get_encoding("test") is token_counter.get_encoding("test")
    get_encoding.assert_called_once_with("test")


def test_get_encoding_for_model_prefers_model_then_provider_defaults(monkeypatch):
    get_encoding = Mock(return_value=Encoding())
    monkeypatch.setattr(token_counter, "get_encoding", get_encoding)

    assert token_counter.get_encoding_for_model("text-embedding-3-small")
    get_encoding.assert_called_once_with("cl100k_base")

    get_encoding.reset_mock()
    assert token_counter.get_encoding_for_model("unknown", "openai")
    get_encoding.assert_called_once_with("cl100k_base")

    get_encoding.reset_mock()
    assert token_counter.get_encoding_for_model("unknown")
    get_encoding.assert_called_once_with("cl100k_base")


def test_count_tokens_handles_empty_text_and_encoding_failure(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(side_effect=RuntimeError)
    )

    assert token_counter.count_tokens("") == 0
    assert token_counter.count_tokens("abcde") == 1
    assert token_counter.count_tokens("abcdefghi") == 2
    assert token_counter.estimate_tokens_from_chars(8) == 2
    assert token_counter.estimate_tokens_from_chars(0) == 1


def test_count_message_tokens_handles_text_names_and_vision_content(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )

    result = token_counter.count_message_tokens(
        [
            {"role": "user", "content": "hi", "name": "alice", "ignored": None},
            {
                "role": "assistant",
                "content": [{"type": "text", "text": "go"}, {"type": "image"}],
            },
        ]
    )

    assert result == 32 + token_counter.IMAGE_TOKEN_ESTIMATE


def test_count_message_tokens_falls_back_to_text_content(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(side_effect=RuntimeError)
    )

    assert (
        token_counter.count_message_tokens(
            [{"content": "abcd"}, {"content": [{"type": "text", "text": "ef"}]}]
        )
        == 1
    )


def test_assistant_provider_parts_replace_normalized_payload(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )
    provider_parts = [
        {"type": "text", "text": "answer"},
        {"type": "thinking", "thinking": "plan", "signature": "signed"},
        {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "lookup",
            "input": {"query": "x"},
        },
    ]

    native = token_counter.count_message_tokens(
        [{"role": "assistant", "provider_parts": provider_parts}],
        provider="anthropic",
        include_tool_calls=True,
    )
    duplicated = token_counter.count_message_tokens(
        [
            {
                "role": "assistant",
                "content": "answer",
                "reasoning_content": "plan",
                "tool_calls": [
                    {
                        "id": "toolu_1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": '{"query":"x"}'},
                    }
                ],
                "provider_parts": provider_parts,
            }
        ],
        provider="anthropic",
        include_tool_calls=True,
    )

    assert duplicated == native
    assert (
        token_counter.count_message_tokens(
            [{"role": "assistant", "provider_parts": provider_parts[:2]}],
            provider="anthropic",
            include_tool_calls=True,
        )
        < native
    )


def test_provider_parts_count_large_tool_input_and_signature(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )

    def count(tool_input: str, signature: str) -> int:
        return token_counter.count_message_tokens(
            [
                {
                    "role": "assistant",
                    "provider_parts": [
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "lookup",
                            "input": {"query": tool_input},
                        },
                        {
                            "type": "thinking",
                            "thinking": "plan",
                            "signature": signature,
                        },
                    ],
                }
            ],
            provider="anthropic",
        )

    small = count("x" * 4, "a" * 4)

    assert count("x" * 4000, "a" * 4) - small == 4000 - 4
    assert count("x" * 4, "a" * 4000) - small == 4000 - 4


def test_gemini_provider_parts_count_function_args_and_thought_signature(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )

    def count(signature: str, query: str) -> int:
        return token_counter.count_message_tokens(
            [
                {
                    "role": "assistant",
                    "content": "answer",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        }
                    ],
                    "provider_parts": [
                        {"text": "answer", "thought_signature": signature},
                        {
                            "function_call": {
                                "name": "lookup",
                                "args": {"query": query},
                            }
                        },
                    ],
                }
            ],
            provider="google",
            include_tool_calls=True,
        )

    small = count("s" * 4, "x" * 4)

    assert count("s" * 4000, "x" * 4) - small == 4000 - 4
    assert count("s" * 4, "x" * 4000) - small == 4000 - 4


def test_provider_parts_do_not_tokenize_base64_media(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )

    def count(data: str) -> int:
        return token_counter.count_message_tokens(
            [
                {
                    "role": "assistant",
                    "provider_parts": [
                        {
                            "inline_data": {
                                "mime_type": "image/png",
                                "data": data,
                            }
                        }
                    ],
                }
            ],
            provider="google",
        )

    assert count("A") == count("A" * 100_000)
    assert count("A") < token_counter.NON_IMAGE_MEDIA_TOKEN_ESTIMATE + 100


def test_message_fallback_uses_provider_parts_instead_of_normalized_payload(
    monkeypatch,
):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(side_effect=RuntimeError)
    )
    provider_parts = [
        {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "lookup",
            "input": {"query": "x" * 4000},
        }
    ]

    native = token_counter.count_message_tokens(
        [{"role": "assistant", "provider_parts": provider_parts}],
        provider="anthropic",
        include_tool_calls=True,
    )

    assert (
        token_counter.count_message_tokens(
            [
                {
                    "role": "assistant",
                    "content": "ignored answer",
                    "tool_calls": [
                        {
                            "id": "toolu_1",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": "{}"},
                        }
                    ],
                    "provider_parts": provider_parts,
                }
            ],
            provider="anthropic",
            include_tool_calls=True,
        )
        == native
    )


def test_non_replaying_provider_counts_normalized_payload(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )
    normalized = {
        "role": "assistant",
        "content": "normalized answer",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "lookup", "arguments": '{"query":"x"}'},
            }
        ],
    }
    with_parts = {
        **normalized,
        "provider_parts": [
            {"type": "text", "text": "native answer"},
            {"type": "thinking", "thinking": "plan", "signature": "signed"},
        ],
    }

    for provider in ("openai", "azure_openai", "deepseek", "custom"):
        assert token_counter.count_message_tokens(
            [with_parts], provider=provider, include_tool_calls=True
        ) == token_counter.count_message_tokens(
            [normalized], provider=provider, include_tool_calls=True
        )


def test_cross_provider_parts_fall_back_to_normalized_payload(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )
    normalized = {
        "role": "assistant",
        "content": "normalized answer",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "lookup", "arguments": '{"query":"x"}'},
            }
        ],
    }
    anthropic_parts = [{"type": "text", "text": "native answer"}]
    gemini_parts = [{"text": "native answer", "thought_signature": "signed"}]

    # Gemini parts are rejected by the Anthropic adapter; Anthropic typed
    # blocks are rejected by the Gemini adapter.
    for provider, parts in (
        ("anthropic", gemini_parts),
        ("google", anthropic_parts),
    ):
        with_parts = {**normalized, "provider_parts": parts}
        assert token_counter.count_message_tokens(
            [with_parts], provider=provider, include_tool_calls=True
        ) == token_counter.count_message_tokens(
            [normalized], provider=provider, include_tool_calls=True
        )


@pytest.mark.parametrize("provider", ["openai_responses", "xai"])
def test_responses_provider_parts_are_conservatively_counted(monkeypatch, provider):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )

    def message(encrypted: str) -> dict:
        return {
            "role": "assistant",
            "provider_parts": [
                {
                    "type": "responses_output",
                    "scope": ["openai_responses", "cfg", "gpt-test", "digest"],
                    "item": {
                        "type": "reasoning",
                        "id": "rs_1",
                        "summary": [],
                        "encrypted_content": encrypted,
                    },
                }
            ],
        }

    assert token_counter._provider_parts_mode(message("x"), provider) == "conservative"
    small = token_counter.count_message_tokens([message("x" * 4)], provider=provider)
    large = token_counter.count_message_tokens(
        [message("x" * 4000)], provider=provider
    )
    assert large - small == 4000 - 4
    normalized = token_counter.count_message_tokens(
        [{"role": "assistant", "content": "answer"}], provider=provider
    )
    assert small > normalized


def test_unknown_provider_uses_larger_of_native_and_normalized(monkeypatch):
    monkeypatch.setattr(
        token_counter, "get_encoding_for_model", Mock(return_value=Encoding())
    )
    normalized = {
        "role": "assistant",
        "content": "answer",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "lookup", "arguments": '{"query":"x"}'},
            }
        ],
    }

    large_signature_parts = [{"text": "answer", "thought_signature": "s" * 4000}]
    small_parts = [{"text": "answer", "thought_signature": "s"}]
    large_tool_calls = {
        **normalized,
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "lookup", "arguments": "x" * 4000},
            }
        ],
    }

    def count(message: dict, provider: str | None) -> int:
        return token_counter.count_message_tokens(
            [message], provider=provider, include_tool_calls=True
        )

    native_wins = {**normalized, "provider_parts": large_signature_parts}
    assert count(native_wins, None) == max(
        count({"role": "assistant", "provider_parts": large_signature_parts}, "google"),
        count(normalized, "openai"),
    )

    normalized_wins = {**large_tool_calls, "provider_parts": small_parts}
    assert count(normalized_wins, None) == max(
        count({"role": "assistant", "provider_parts": small_parts}, "google"),
        count(large_tool_calls, "openai"),
    )
    assert count(normalized_wins, None) > count(
        {"role": "assistant", "provider_parts": small_parts}, "google"
    )
