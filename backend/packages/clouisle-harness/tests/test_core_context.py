"""Context strategy contract: budget arithmetic and whole-turn trimming."""

from __future__ import annotations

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
from clouisle_harness.types import ContextRequest, Message, ToolSpec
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


if __name__ == "__main__":
    unittest.main()
