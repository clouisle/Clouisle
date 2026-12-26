"""Unit tests for small branch helpers in app.services.system_prompt."""

from app.services.system_prompt import (
    append_prompt_section,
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
