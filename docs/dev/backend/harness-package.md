# Agent harness package

`backend/packages/clouisle-harness` is the agent runtime extracted from the
backend. The production worker uses it as the only agent state machine; there
is no second loop and no runtime switch.

```
backend/app/services/harness_runtime.py   product adapter (ORM, provider DTOs, SSE, tool authorization)
backend/packages/clouisle-harness/
  src/clouisle_harness/types.py           plain-data contracts
  src/clouisle_harness/ports.py           ModelAdapter / ToolProvider / ContextStrategy / RunObserver / CheckpointStore
  src/clouisle_harness/engine.py          state machine + Harness SDK
  src/clouisle_harness/context.py         token budget + default budgeted strategy
  src/clouisle_harness/runtime.py         local file checkpoint store
  src/clouisle_harness/plugins.py         entry-point discovery and validation
  src/clouisle_harness/adapters/openai.py official OpenAI Chat Completions adapter
  src/clouisle_harness/tools/local.py     workspace-confined file tools
  src/clouisle_harness/cli.py             standalone run/resume CLI
```

## Boundary rules

- The core never imports the product (`app`), LangChain, Pydantic or Harbor.
  `Harness`, the CLI and the bundled adapters must stay usable in a bare
  Python 3.13 environment.
- Product effects stay in `harness_runtime.py`: tool authorization and
  approvals, tool identity, MCP sessions, sandbox resets, asset references,
  persisted result envelopes, SSE construction, observability and history
  encoding.
- The core only emits semantic events. The worker's `_RunFormatter`,
  `MicroBatchingCollector` and `AgentRunStream` keep owning SSE names,
  sequences and replay. When mid-run inputs (`steer` or `follow_up`) arrive,
  `EngineHost` exposes an optional `begin_input_round(...)` hook so the product
  adapter can close the active round cleanly, open a new user + assistant
  round, rebuild model context from persisted history, and resume without
  coupling the core package to ORM models.
- `CheckpointStore` consumers are atomic: a resumed call is imported once. The
  product keeps its existing `worker_payload` shape and performs no database
  migration.

## Packaging and CI

- The wheel is built with hatchling and contains only `src/clouisle_harness`.
  `dependencies = []`; `openai` is an extra at the pinned backend version.
- `backend/pyproject.toml` depends on `clouisle-harness==0.1.0` via a path
  source; Docker builders copy the package before `uv sync --frozen`.
- CI builds the wheel, installs it with `--no-deps` into a bare environment and
  runs the `test_core_*` suite there. Backend coverage includes
  `clouisle_harness`.
- The coverage gate is per source: product (`app`) keeps 95% line and branch;
  `clouisle_harness` is enforced at 90%. A single union gate would require
  near-total coverage of adapter/CLI error branches and could hide product
  regressions behind a larger denominator, so both gates run separately in
  `scripts/check_coverage.py`.
- `license-policy.yml` carries a first-party exception for
  `clouisle-harness==0.1.0` under `GPL-3.0-only`; dependency policy is
  otherwise unchanged.

## Verification

```bash
cd backend
uv run --locked pytest tests/services/test_harness_cutover.py \
  tests/services/test_agent_loop_behavioral_smoke.py \
  tests/services/test_agent_loop_context_overflow_retry.py \
  tests/services/test_tool_batch_scheduler.py
```

The cutover fixture (`tests/services/test_harness_cutover.py`) drives the real
worker, store and stream: an approval pause must not execute the deferred call,
the pending suffix must resume once and in order, and rejection must not
perform the side effect.

Terminal-Bench adapters live in `benchmarks/terminal-bench`; see its README.

The product and standalone provider boundaries are documented in [Model provider compatibility](model-provider-compatibility.md).
