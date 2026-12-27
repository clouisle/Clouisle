"""Unit tests for small branch helpers in app.services.system_prompt."""

from types import SimpleNamespace

from app.services.system_prompt import (
    append_prompt_section,
    build_system_prompt,
    build_system_prompt_with_language,
    get_language_instruction,
)


def test_build_system_prompt_with_language_branches():
    instr = get_language_instruction("en")
    assert build_system_prompt_with_language(None, "en") == instr
    assert build_system_prompt_with_language(f"Hi\n{instr}", "en") == f"Hi\n{instr}"
    assert build_system_prompt_with_language("Hi", "en") == f"Hi\n\n{instr}"


def test_append_prompt_section_branches():
    assert append_prompt_section("base", "   ") == "base"
    assert append_prompt_section("", "extra") == "extra"
    assert append_prompt_section("base", "extra") == "base\n\nextra"


def test_build_system_prompt_artifact_link_instruction_respects_visibility():
    visible_agent = SimpleNamespace(
        id="a1",
        system_prompt="Base",
        tools_config=[{"type": "builtin", "name": "artifact"}],
        hide_artifact_list=False,
        hide_tool_calls=True,
    )
    hidden_agent = SimpleNamespace(
        id="a2",
        system_prompt="Base",
        tools_config=[{"type": "builtin", "name": "artifact"}],
        hide_artifact_list=True,
        hide_tool_calls=True,
    )
    visible_prompt = build_system_prompt(visible_agent, user_locale="en")
    hidden_prompt = build_system_prompt(hidden_agent, user_locale="en")
    assert "do not include Markdown links or download URLs" in visible_prompt
    assert "include every newest Markdown download link" in hidden_prompt
