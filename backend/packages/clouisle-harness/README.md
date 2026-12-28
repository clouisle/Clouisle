# clouisle-harness

The agent runtime extracted from Clouisle. It owns one state machine for model
turns, tool batches, durable pauses, stop/deadline/iteration limits and bounded
input-overflow recovery, and it exposes five small contracts:

| Contract | Purpose |
| --- | --- |
| `ModelAdapter` | one provider request, streamed or complete |
| `ToolProvider` | visible tool directory plus one authorized execution |
| `ContextStrategy` | the exact model view for one request |
| `RunObserver` | read-only ordered event sink |
| `CheckpointStore` | durable wait state with atomic consumption |

The core, the bundled CLI and the default OpenAI adapter do not import
LangChain, Pydantic, Harbor or Clouisle.

## Install

Install from a local checkout or built wheel while the package is internal, or
from the package index once published:

```bash
# From this repository checkout (core only / with the official OpenAI adapter)
pip install ./backend/packages/clouisle-harness
pip install "./backend/packages/clouisle-harness[openai]"

# Or from a built wheel
pip install dist/clouisle_harness-0.1.0-py3-none-any.whl
pip install "clouisle-harness[openai] @ file://$PWD/dist/clouisle_harness-0.1.0-py3-none-any.whl"

# Once published to your package index
pip install clouisle-harness
pip install "clouisle-harness[openai]"
```

## Run

```bash
export OPENAI_API_KEY=...
cat > harness.toml <<'TOML'
[model]
name = "openai"

[model.config]
model = "gpt-4.1-mini"
# reasoning_effort = "high"  # For models that support this Chat Completions setting.

[context]
name = "budgeted"

[[tools]]
name = "local_workspace"

[tools.config]
# The CLI already takes --workspace; this component only uses it.

[limits]
max_iterations = 16
deadline_seconds = 120
TOML

mkdir -p ./work
printf 'hello harness\n' > ./work/source.txt

clouisle-harness run --config harness.toml --workspace ./work \
  --checkpoint-dir .harness \
  --prompt "Read source.txt, write it uppercase to result.txt."
```

`run` prints only the final text on stdout. Errors and the waiting run/call IDs
go to stderr. Exit codes: `0` completed, `2` usage/configuration, `3` waiting
for a user result, `1` failed/stopped/limited, `130` interrupted.

## Resume a pause

Pass the same `--checkpoint-dir` on both `run` and `resume` so the waiting
state is persisted and can be claimed in a new process:

```bash
clouisle-harness resume --config harness.toml --workspace ./work \
  --checkpoint-dir .harness --run-id "$RUN_ID" --tool-call-id "$CALL_ID" \
  --result-json result.json
```

`result.json` accepts exactly `{"model_content": "...", "is_error": false}`.
`is_error` may be omitted. A tool that already executed is never replayed: the
checkpoint is consumed atomically before the next tool I/O. The standalone CLI
does not promise exactly-once for arbitrary tools after a crash.

## Plugins

Components are discovered through entry points in the groups
`clouisle_harness.models`, `clouisle_harness.tools`,
`clouisle_harness.contexts`, `clouisle_harness.observers` and
`clouisle_harness.checkpoints`. Each must return a
`Plugin(api_version=1, factory=...)`. Only the names listed in the config are
loaded, and a configured name that collides with a built-in or another
distribution is an error. Third-party entry points are trusted Python code;
this is not a sandbox.

The SDK accepts component instances directly; entry points are only needed for
the CLI or cross-process resume. A stored checkpoint resumed by another process
requires stable component identities: pass them as `RunRequest.plugin_ids`.
Without them only the same `Harness` instance's pending wait can resume.

## License

GPL-3.0-only. See `LICENSE`.
