"""Context strategy contract: budget arithmetic and whole-turn trimming."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from clouisle_harness.context import (
    CONTEXT_OVERFLOW_OMISSION_NOTICE,
    BudgetedContextStrategy,
    TokenBudget,
    build_token_budget,
    estimate_tokens,
)
from clouisle_harness.errors import ContextBudgetExceeded
from clouisle_harness.types import ContextRequest, Message, ToolCall, ToolSpec
from support import call, user  # noqa: F401 - shared fixture module


def _request(messages, *, budget: int, tools=(), estimator=None) -> ContextRequest:
    return ContextRequest(
        messages=messages,
        tools=list(tools),
        input_budget=budget,
        retry=0,
        estimate_tokens=estimator or estimate_tokens,
        model=object(),
    )


def _char_estimator(messages, _tools=()) -> int:
    return sum(len(m.content or "") for m in messages if isinstance(m.content, str))


class BudgetTests(unittest.TestCase):
    def test_defaults_match_the_product_arithmetic(self) -> None:
        budget = build_token_budget(context_limit=None, model_max_output_tokens=None)
        self.assertIsInstance(budget, TokenBudget)
        self.assertEqual(budget.context_limit, 32000)
        self.assertEqual(budget.output_reserve, 4000)
        self.assertEqual(budget.safety_margin, 1000)
        self.assertEqual(budget.input_budget, 32000 - 4000 - 1000)

    def test_output_reserve_is_capped_by_model_and_a_third_of_the_window(self) -> None:
        self.assertEqual(
            build_token_budget(
                context_limit=9000, model_max_output_tokens=1000
            ).output_reserve,
            1000,
        )
        self.assertEqual(
            build_token_budget(
                context_limit=6000, model_max_output_tokens=None
            ).output_reserve,
            2000,
        )
        self.assertEqual(
            build_token_budget(
                context_limit=1, model_max_output_tokens=None
            ).input_budget,
            1,
        )

    def test_provider_call_metadata_counts_toward_the_estimate(self) -> None:
        # provider_id/thought_signature are replayed to the provider, so the
        # conservative estimate must not shrink when they are present.
        plain = Message(
            role="assistant", content="", tool_calls=[ToolCall(id="c", name="read")]
        )
        tagged = Message(
            role="assistant",
            content="",
            tool_calls=[
                ToolCall(
                    id="c",
                    name="read",
                    provider_id="provider-call-id",
                    thought_signature="opaque-signature",
                )
            ],
        )
        self.assertGreater(estimate_tokens([tagged], []), estimate_tokens([plain], []))


class BudgetedStrategyTests(unittest.IsolatedAsyncioTestCase):
    async def test_view_fitting_the_budget_is_unchanged(self) -> None:
        messages = [Message(role="system", content="rules"), user("hello")]
        strategy = BudgetedContextStrategy()
        preparation = await strategy.prepare(_request(messages, budget=10_000))
        prepared = await preparation.finalize()
        self.assertEqual([m.content for m in prepared.messages], ["rules", "hello"])
        self.assertFalse(preparation.will_summarize)
        self.assertFalse(preparation.staged)
        self.assertEqual(prepared.protected_indexes, frozenset({0, 1}))

    async def test_oldest_complete_turns_are_dropped_with_a_notice(self) -> None:
        big = "old detail " * 200
        messages = [
            Message(role="system", content="rules"),
            user(f"{big} first question"),
            Message(role="assistant", content=f"{big} first answer"),
            user(f"{big} second question"),
            Message(role="assistant", content=f"{big} second answer"),
            user("current instruction"),
        ]
        strategy = BudgetedContextStrategy()
        preparation = await strategy.prepare(_request(messages, budget=2_000))
        prepared = await preparation.finalize()
        contents = [m.content for m in prepared.messages]
        self.assertEqual(contents[0], "rules")
        self.assertEqual(contents[1], CONTEXT_OVERFLOW_OMISSION_NOTICE)
        self.assertEqual(contents[-1], "current instruction")
        # The input list is never mutated.
        self.assertEqual(len(messages), 6)

    async def test_protected_payload_over_budget_raises(self) -> None:
        messages = [Message(role="system", content="rules"), user("current")]
        strategy = BudgetedContextStrategy()
        with self.assertRaises(ContextBudgetExceeded):
            await strategy.prepare(_request(messages, budget=1, estimator=lambda *_: 5))

    async def test_tool_exchanges_compact_without_dropping_the_latest(self) -> None:
        messages = [Message(role="system", content="rules"), user("do it")]
        for index in range(10):
            messages.append(
                Message(
                    role="assistant",
                    content="",
                    tool_calls=[call(f"c{index}", "read_file", '{"path": "x"}')],
                )
            )
            messages.append(
                Message(
                    role="tool",
                    content="x" * 20_000,
                    tool_call_id=f"c{index}",
                    name="read_file",
                )
            )
        prepared = await (
            await BudgetedContextStrategy().prepare(_request(messages, budget=8_000))
        ).finalize()
        contents = [m.content for m in prepared.messages]
        self.assertEqual(contents[0], "rules")
        self.assertEqual(contents[1], "do it")
        self.assertEqual(contents[2], CONTEXT_OVERFLOW_OMISSION_NOTICE)
        self.assertEqual(len(prepared.messages), 5)
        self.assertEqual(prepared.messages[-2].tool_calls[0].id, "c9")
        self.assertEqual(prepared.messages[-1].tool_call_id, "c9")
        self.assertLessEqual(estimate_tokens(prepared.messages, []), 8_000)

    async def test_oversized_latest_tool_text_is_truncated_with_pairing(
        self,
    ) -> None:
        messages = [
            Message(role="system", content="rules"),
            user("do it"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("c1", "read_file", '{"path": "x"}')],
            ),
            Message(
                role="tool",
                content="y" * 200_000,
                tool_call_id="c1",
                name="read_file",
            ),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(_request(messages, budget=1_000))
        ).finalize()
        self.assertEqual(prepared.messages[-2].tool_calls[0].id, "c1")
        self.assertEqual(prepared.messages[-1].tool_call_id, "c1")
        self.assertIn("context truncated", prepared.messages[-1].content)
        self.assertLessEqual(estimate_tokens(prepared.messages, []), 1_000)

    async def test_tool_schemas_count_against_the_budget(self) -> None:
        tools = [
            ToolSpec(
                name="tool",
                description="d",
                parameters={"type": "object", "properties": {"a": {"type": "string"}}},
            )
        ]
        bare = estimate_tokens([user("hi")], [])
        with_tools = estimate_tokens([user("hi")], tools)
        self.assertGreater(with_tools, bare)

    async def test_compaction_includes_system_prefix_in_budget_checks(self) -> None:
        # Budget=1000, system=200, instruction=10, tool_result=800 -> tail alone
        # is 810 (fits), complete view is 1010 (exceeds), so truncation must run.
        def char_estimator(messages, _tools):
            return sum(
                len(m.content or "") for m in messages if isinstance(m.content, str)
            )

        messages = [
            Message(role="system", content="s" * 200),
            user("u" * 10),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("c1", "read_file", '{"p":"x"}')],
            ),
            Message(
                role="tool", content="t" * 800, tool_call_id="c1", name="read_file"
            ),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=1000, estimator=char_estimator)
            )
        ).finalize()
        self.assertLessEqual(char_estimator(prepared.messages, ()), 1000)
        self.assertEqual(prepared.messages[0].content, "s" * 200)
        self.assertEqual(prepared.messages[1].content, "u" * 10)
        self.assertIn("context truncated", prepared.messages[-1].content)

    async def test_older_plain_assistant_replies_are_unprotected_for_retry(
        self,
    ) -> None:
        messages = [
            Message(role="system", content="rules"),
            user("first question"),
            Message(role="assistant", content="first answer"),
            user("second question"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("c1", "read_file", "{}")],
            ),
            Message(role="tool", content="ok", tool_call_id="c1", name="read_file"),
            user("current"),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(_request(messages, budget=10_000))
        ).finalize()
        self.assertIn(0, prepared.protected_indexes)  # system
        self.assertIn(1, prepared.protected_indexes)  # old user
        self.assertNotIn(2, prepared.protected_indexes)  # old plain assistant
        self.assertIn(4, prepared.protected_indexes)  # old tool exchange
        self.assertIn(5, prepared.protected_indexes)
        self.assertIn(6, prepared.protected_indexes)  # current turn

    async def test_truncation_targets_the_largest_tool_call_arguments(self) -> None:
        def char_estimator(messages, _tools):
            total = 0
            for m in messages:
                if isinstance(m.content, str):
                    total += len(m.content)
                for tc in m.tool_calls or ():
                    total += len(tc.arguments)
            return total

        messages = [
            user("go"),
            Message(
                role="assistant",
                content="",
                tool_calls=[
                    call("c1", "small", "{}"),
                    call("c2", "huge", '{"data": "' + ("z" * 500) + '"}'),
                ],
            ),
            Message(role="tool", content="ok", tool_call_id="c1", name="small"),
            Message(role="tool", content="ok", tool_call_id="c2", name="huge"),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=120, estimator=char_estimator)
            )
        ).finalize()
        calls = prepared.messages[1].tool_calls
        self.assertEqual(calls[0].arguments, "{}")
        parsed_args = json.loads(calls[1].arguments)
        self.assertIsInstance(parsed_args, dict)
        self.assertIn("context truncated", json.dumps(parsed_args))

    async def test_omission_notice_is_included_when_selecting_candidates(self) -> None:
        def unit_estimator(messages, _tools):
            costs = {
                "turn1": 3,
                "turn2": 4,
                "current": 4,
                CONTEXT_OVERFLOW_OMISSION_NOTICE: 2,
            }
            return sum(costs.get(m.content, 1) for m in messages)

        messages = [
            user("turn1"),
            user("turn2"),
            user("current"),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=8, estimator=unit_estimator)
            )
        ).finalize()
        self.assertEqual(
            [m.content for m in prepared.messages],
            [CONTEXT_OVERFLOW_OMISSION_NOTICE, "current"],
        )

    async def test_turn_starts_keeps_question_and_answer_together(self) -> None:
        def unit_estimator(messages, _tools):
            costs = {
                "q1": 100,
                "a1": 2,
                "current": 2,
                CONTEXT_OVERFLOW_OMISSION_NOTICE: 1,
            }
            return sum(costs.get(m.content, 1) for m in messages)

        messages = [
            user("q1"),
            Message(role="assistant", content="a1"),
            user("current"),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=10, estimator=unit_estimator)
            )
        ).finalize()
        self.assertEqual(
            [m.content for m in prepared.messages],
            [CONTEXT_OVERFLOW_OMISSION_NOTICE, "current"],
        )

    async def test_no_user_history_preserves_trailing_tool_exchange(self) -> None:
        def char_estimator(messages, _tools):
            return sum(
                len(m.content or "") for m in messages if isinstance(m.content, str)
            )

        messages = [
            Message(role="system", content="sys"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("c1", "read_file", "{}")],
            ),
            Message(
                role="tool",
                content="x" * 400,
                tool_call_id="c1",
                name="read_file",
            ),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=120, estimator=char_estimator)
            )
        ).finalize()
        self.assertEqual(prepared.messages[1].tool_calls[0].id, "c1")
        self.assertEqual(prepared.messages[2].tool_call_id, "c1")
        self.assertIn("context truncated", prepared.messages[2].content)

        # Multiple tool results in trailing exchange & trailing assistant(tool_calls)
        multi = [
            Message(role="system", content="sys"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("a", "r"), call("b", "r")],
            ),
            Message(role="tool", content="ok", tool_call_id="a", name="r"),
            Message(role="tool", content="ok", tool_call_id="b", name="r"),
        ]
        prepared_multi = await (
            await BudgetedContextStrategy().prepare(
                _request(multi, budget=1000, estimator=char_estimator)
            )
        ).finalize()
        self.assertEqual(len(prepared_multi.messages), 4)

        trailing_call = [
            Message(role="system", content="sys"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("a", "r")],
            ),
        ]
        prepared_call = await (
            await BudgetedContextStrategy().prepare(
                _request(trailing_call, budget=1000, estimator=char_estimator)
            )
        ).finalize()
        self.assertEqual(len(prepared_call.messages), 2)

    async def test_no_user_history_truncates_every_tool_result(self) -> None:
        # A live tool exchange with no user turn: both oversized results are
        # shortened, every call/result pair survives, and no history notice is
        # injected because there is no older history to omit.
        messages = [
            Message(role="system", content="sys"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("a", "read", "{}"), call("b", "read", "{}")],
            ),
            Message(role="tool", content="A" * 1000, tool_call_id="a", name="read"),
            Message(role="tool", content="B" * 1000, tool_call_id="b", name="read"),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=1000, estimator=_char_estimator)
            )
        ).finalize()
        self.assertEqual(len(prepared.messages), 4)
        self.assertEqual(
            [m.role for m in prepared.messages], ["system", "assistant", "tool", "tool"]
        )
        self.assertEqual([tc.id for tc in prepared.messages[1].tool_calls], ["a", "b"])
        self.assertEqual(prepared.messages[2].tool_call_id, "a")
        self.assertEqual(prepared.messages[3].tool_call_id, "b")
        for message in prepared.messages[2:]:
            self.assertIn("context truncated", message.content)
        self.assertLessEqual(_char_estimator(prepared.messages), 1000)
        self.assertNotIn(
            CONTEXT_OVERFLOW_OMISSION_NOTICE,
            [m.content for m in prepared.messages],
        )

    async def test_orphan_trailing_tool_result_is_omitted_with_notice(self) -> None:
        # Without a user turn, a trailing tool result whose call message is
        # missing cannot be paired; it is dropped as history with the notice
        # rather than being kept as a protected exchange or raising.
        messages = [
            Message(role="system", content="sys"),
            Message(role="assistant", content="progress note"),
            Message(
                role="tool",
                content="x" * 400,
                tool_call_id="lost-call",
                name="read",
            ),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=120, estimator=_char_estimator)
            )
        ).finalize()
        self.assertEqual(
            [m.content for m in prepared.messages],
            ["sys", CONTEXT_OVERFLOW_OMISSION_NOTICE],
        )
        self.assertEqual(len(messages), 3)

    async def test_plain_assistant_unit_in_current_turn_can_be_omitted(self) -> None:
        # The current turn may contain a plain assistant note before the tool
        # exchange; that note is droppable as a whole unit, with the notice,
        # while the exchange stays paired.
        messages = [
            Message(role="system", content="s" * 10),
            user("go"),
            Message(role="assistant", content="p" * 300),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("c1", "read", "{}")],
            ),
            Message(role="tool", content="ok", tool_call_id="c1", name="read"),
        ]
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=200, estimator=_char_estimator)
            )
        ).finalize()
        self.assertEqual(
            [m.content for m in prepared.messages],
            ["s" * 10, "go", CONTEXT_OVERFLOW_OMISSION_NOTICE, "", "ok"],
        )
        self.assertEqual(prepared.messages[-2].tool_calls[0].id, "c1")
        self.assertEqual(prepared.messages[-1].tool_call_id, "c1")

    async def test_surviving_tool_exchange_is_truncated_after_all_history_drops(
        self,
    ) -> None:
        # Dropping every older exchange still leaves the newest exchange over
        # budget, so it is truncated in place instead of being dropped.
        messages = [
            Message(role="system", content="s" * 20),
            user("go"),
            Message(role="assistant", content="", tool_calls=[call("c1", "read")]),
            Message(role="tool", content="A" * 200, tool_call_id="c1", name="read"),
            Message(role="assistant", content="", tool_calls=[call("c2", "read")]),
            Message(role="tool", content="B" * 400, tool_call_id="c2", name="read"),
        ]
        protected_view = [
            messages[0],
            messages[1],
            user(CONTEXT_OVERFLOW_OMISSION_NOTICE),
            messages[4],
            messages[5],
        ]
        budget = _char_estimator(protected_view) - 25
        prepared = await (
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=budget, estimator=_char_estimator)
            )
        ).finalize()
        contents = [m.content for m in prepared.messages]
        self.assertEqual(
            contents[:3], ["s" * 20, "go", CONTEXT_OVERFLOW_OMISSION_NOTICE]
        )
        self.assertEqual(prepared.messages[-2].tool_calls[0].id, "c2")
        self.assertEqual(prepared.messages[-1].tool_call_id, "c2")
        self.assertIn("context truncated", prepared.messages[-1].content)
        self.assertLessEqual(_char_estimator(prepared.messages), budget)

    async def test_protected_tool_schemas_cannot_be_shed(self) -> None:
        # Tool schemas are part of the protected request; fitting the messages
        # alone is not enough, so preparation raises instead of dropping them.
        def schema_estimator(messages, tools):
            return _char_estimator(messages) + (100 if tools else 0)

        tools = [ToolSpec(name="read", description="d", parameters={"type": "object"})]
        with self.assertRaises(ContextBudgetExceeded):
            await BudgetedContextStrategy().prepare(
                _request(
                    [user("hi")],
                    budget=10,
                    tools=tools,
                    estimator=schema_estimator,
                )
            )

        # A single oversized user instruction is protected too: it raises
        # rather than being halved away.
        with self.assertRaises(ContextBudgetExceeded):
            await BudgetedContextStrategy().prepare(
                _request([user("x" * 500)], budget=10, estimator=_char_estimator)
            )

    async def test_unshrinkable_and_notice_overflow_branches_raise(self) -> None:
        # Empty history returns empty view cleanly.
        empty = await (
            await BudgetedContextStrategy().prepare(_request([], budget=100))
        ).finalize()
        self.assertEqual(empty.messages, ())

        # Protected + omission notice exceeds budget -> raises ContextBudgetExceeded.
        def fixed_estimator(messages, _tools):
            if any(m.content == CONTEXT_OVERFLOW_OMISSION_NOTICE for m in messages):
                return 20
            if len(messages) == 1:
                return 5
            return 20

        with self.assertRaises(ContextBudgetExceeded):
            await BudgetedContextStrategy().prepare(
                _request(
                    [user("old"), user("current")], budget=10, estimator=fixed_estimator
                )
            )

        # Unshrinkable tail (cannot shrink below marker) raises ContextBudgetExceeded.
        messages = [
            user("u"),
            Message(
                role="assistant",
                content="",
                tool_calls=[call("c1", "n", "{}")],
            ),
            Message(role="tool", content="x", tool_call_id="c1", name="n"),
        ]
        with self.assertRaises(ContextBudgetExceeded):
            await BudgetedContextStrategy().prepare(
                _request(messages, budget=1, estimator=lambda *_: 50)
            )

        # Two exchanges in current turn where dropping the first fits with notice.
        def two_exchange_estimator(messages, _tools):
            return sum(
                len(m.content or "") if isinstance(m.content, str) else 0
                for m in messages
            )

        two = [
            user("go"),
            Message(role="assistant", content="", tool_calls=[call("a", "r")]),
            Message(role="tool", content="A" * 200, tool_call_id="a", name="r"),
            Message(role="assistant", content="", tool_calls=[call("b", "r")]),
            Message(role="tool", content="B" * 20, tool_call_id="b", name="r"),
        ]
        compacted = await (
            await BudgetedContextStrategy().prepare(
                _request(two, budget=140, estimator=two_exchange_estimator)
            )
        ).finalize()
        self.assertEqual(
            compacted.messages[1].content, CONTEXT_OVERFLOW_OMISSION_NOTICE
        )
        self.assertEqual(compacted.messages[-1].tool_call_id, "b")


if __name__ == "__main__":
    unittest.main()
