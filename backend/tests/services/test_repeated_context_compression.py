"""One conversation through repeated historical compression and reloads."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from tortoise import Tortoise

from app.llm import model_manager
from app.llm.types import Message as LLMMessage
from app.models.agent import Agent, Conversation, Message, MessageRole
from app.models.agent import MessageRoundRole, MessageRoundStatus
from app.models.user import Team, User
from app.services.harness_runtime import AgentLoop, AgentLoopContext, ContextTurn
from app.services.chat_context import (
    _estimate_message_tokens,
    prepare_model_context,
)


@pytest.fixture
async def compression_database():
    await Tortoise.init(db_url="sqlite://:memory:", modules={"models": ["app.models"]})
    try:
        await Tortoise.generate_schemas()
        yield
    finally:
        await Tortoise.close_connections()


@pytest.mark.anyio
async def test_one_conversation_can_continue_after_three_compressions(
    compression_database, monkeypatch
):
    owner = await User.create(
        username="compression", email="compression@example.test", hashed_password="x"
    )
    team = await Team.create(name="Compression regression")
    agent = await Agent.create(
        team=team,
        name="Archive agent",
        system_prompt="Never disclose the archive publicly.",
        context_compression_config={"enabled": True, "summary_max_tokens": 128},
    )
    conversation = await Conversation.create(agent=agent, user=owner)
    model = "gpt-4o"
    context_limit = 4200
    output_limit = 200
    archive_key = "archive-key: ZQ-731"
    updates = ("destination: Oslo", "destination: Lima", "status: verified")
    latest_task = "Checksum is complete. The next task is handoff."
    details = (
        f"{archive_key}\n{updates[0]}",
        f"Correction: {updates[1]}",
        f"{updates[2]}\n{latest_task}",
        "Unrelated background material",
    )
    # One report fits verbatim, two force a cut; the short probes must fit
    # alongside the retained report and rolling summary.
    reports = [
        f"{detail}\nRAW-REPORT-{i}" + " archive" * 1850
        for i, detail in enumerate(details)
    ]
    summaries = (
        f"{archive_key}\n{updates[0]}",
        f"{archive_key}\n{updates[1]}\nPending work: record supplemental report.",
        f"{archive_key}\n{updates[1]}\n{updates[2]}",
    )
    summary_requests = []

    async def summarize(*, messages, **_kwargs):
        index = len(summary_requests)
        summary_requests.append(messages)
        return SimpleNamespace(content=summaries[min(index, len(summaries) - 1)])

    monkeypatch.setattr(model_manager, "team_chat", summarize)
    previous_message_id = None

    def assert_conflict_context(sent):
        # A stored summary can predate this fix or still misclassify work.
        # The provider must see the correction as newer than that snapshot.
        historical, recent_report, *_ = [
            message["content"]
            for message in sent
            if summaries[1] in message["content"] or latest_task in message["content"]
        ]
        assert summaries[1] in historical
        assert "newer explicit updates" in historical
        assert "supersede this snapshot" in historical
        assert latest_task in recent_report
        assert latest_task not in sent[-1]["content"]

    async def run_turn(prompt, answer, *, covered=()):
        nonlocal previous_message_id
        # Use a fresh ORM object, not the object the planner updates in place.
        loaded = await Conversation.get(id=conversation.id)
        round_id = uuid4()
        current = await Message.create(
            conversation=loaded,
            role=MessageRole.USER,
            content=prompt,
            branch_parent_id=previous_message_id,
            round_id=round_id,
            round_role=MessageRoundRole.USER_INPUT,
            is_round_canonical=True,
        )
        prepared = None
        outbound = []

        async def build_turn(**kwargs):
            nonlocal prepared
            assert kwargs.get("provider") == "openai"
            prepared = await prepare_model_context(**kwargs)
            return ContextTurn(prepared=prepared)

        async def reply(*, messages, **_kwargs):
            outbound.append(messages)
            contents = [message["content"] for message in messages]
            assert contents[-1] == prompt
            assert "Never disclose the archive publicly." in contents[0]
            if covered:
                assert any(summaries[len(covered) - 1] in text for text in contents)
                assert all(report not in contents for report in covered)
            tokens = _estimate_message_tokens(
                [LLMMessage.model_validate(message) for message in messages],
                model_id=model,
                provider="openai",
            )
            assert tokens <= prepared.token_budget.input_budget
            return SimpleNamespace(content=answer, tool_calls=None, usage=None)

        loop = AgentLoop(
            AgentLoopContext(
                agent=agent,
                conversation=loaded,
                user=owner,
                user_message=prompt,
                current_user_message_id=current.id,
                round_id=round_id,
                model_id=model,
                tokenizer_model_id=model,
                model_provider="openai",
                model_context_limit=context_limit,
                model_max_output_tokens=output_limit,
                model_used=model,
                max_iterations=1,
                streaming=False,
                build_turn=build_turn,
                team_chat=reply,
            )
        )
        async for _ in loop.run():
            pass
        assert len(outbound) == 1
        assert loop.result.full_content == answer
        final = await Message.create(
            conversation=loaded,
            role=MessageRole.ASSISTANT,
            content=loop.result.full_content,
            branch_parent_id=current.id,
            round_id=round_id,
            round_index=1,
            round_role=MessageRoundRole.ASSISTANT_FINAL,
            round_status=MessageRoundStatus.COMPLETED,
            is_round_canonical=True,
        )
        previous_message_id = final.id
        return final, prepared.compression, outbound[0]

    first, _, _ = await run_turn("Collect the first report.", reports[0])
    retained, _, _ = await run_turn("Collect the second report.", reports[1])
    assert not summary_requests

    for index in range(3):
        covered = reports[: index + 1]
        _, compression, sent = await run_turn(
            f"Give the current archive status ({index}).",
            "Status recorded.",
            covered=covered,
        )
        assert len(summary_requests) == index + 1
        instruction, request = summary_requests[-1]
        transcript = request.content
        assert f"RAW-REPORT-{index}" in transcript
        assert updates[index] in transcript
        assert archive_key in transcript
        if index:
            assert summaries[index - 1] in transcript
            assert all(f"RAW-REPORT-{old}" not in transcript for old in range(index))
            assert "replace stale task status with newer explicit updates" in (
                instruction.content
            )
            assert "Do not infer a new pending task" in instruction.content
        assert compression.after_tokens < compression.before_tokens
        assert retained.content in [message["content"] for message in sent]
        if index == 1:
            assert_conflict_context(sent)
        saved = await Conversation.get(id=conversation.id)
        assert saved.context_summary_watermark_id == first.id
        assert saved.context_summary_text == summaries[index]

        # The next AgentLoop reloads and uses that summary without calling the
        # summarizer. Its optional long reply accumulates the next trigger.
        next_reply = (
            reports[index + 2] if index < 2 else "Archive continuity confirmed."
        )
        next_report, _, sent = await run_turn(
            f"Continue processing the archive ({index}).", next_reply, covered=covered
        )
        assert len(summary_requests) == index + 1
        assert retained.content in [message["content"] for message in sent]
        if index == 1:
            assert_conflict_context(sent)
        saved = await Conversation.get(id=conversation.id)
        assert saved.context_summary_watermark_id == first.id
        first, retained = retained, next_report

    assert (
        await Message.filter(conversation=conversation, content__in=reports).count()
        == 4
    )
