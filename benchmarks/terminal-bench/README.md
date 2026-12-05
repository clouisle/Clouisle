# Terminal-Bench 2.0 subset (Clouisle harness)

A **resource-fixed compliance subset**, not an official full-registry score.
Pinned source and revision live in `tb2/selection.toml`; only the three
allowlisted task directories are ever staged. Every reported task keeps the
official instruction, tests and environment files byte-for-byte, with one
intentional difference: `[agent] network_mode` (plus `allowed_hosts` for the
control CLIs).

| Profile | Agent | Network |
| --- | --- | --- |
| `standalone` | `tb2.standalone:StandaloneAgent` (bundled harness + OpenAI adapter) | `no-network` |
| `product` | `tb2.product:ClouisleAgent` (isolated Clouisle deployment) | `no-network` |
| `codex` | Harbor `codex` | `allowlist` → `api.openai.com` |
| `claude-code` | Harbor `claude-code` | `allowlist` → `api.anthropic.com` |

## Prepare

```bash
cd benchmarks/terminal-bench
python -m tb2.prepare --source "$TB2_ROOT" --output "$OUT/standalone" --profile standalone
python -m tb2.prepare --source "$TB2_ROOT" --output "$OUT/product"    --profile product
python -m tb2.prepare --source "$TB2_ROOT" --output "$OUT/codex"      --profile codex
```

`prepare` fails on a revision mismatch, an uncommitted task change, an existing
output directory, an unknown task or an existing `network_mode` override. It
writes `selection.json` with original instruction/test hashes and staged tree
checksums.

## Run (one independent job per trial)

Standalone needs a model id and the official agent time limit (seconds):

```bash
TB2_AGENT_TIMEOUT_SECONDS=$(python -c 'import json;print(...)')  # from task.toml
uv run --locked harbor run -p "$OUT/standalone/log-summary-date-ranges" \
  -a tb2.standalone:StandaloneAgent -m "openai/$TB2_OPENAI_MODEL" \
  --ak agent_timeout_seconds="$TB2_AGENT_TIMEOUT_SECONDS" \
  -o "$OUT/jobs" -n 1 -k 1 -r 0
```

Product needs an isolated deployment, a dedicated Agent with the three bridge
tools bound, and these runner-process variables (never inside the task
container):

```bash
export CLOUISLE_BENCH_URL=https://eval.example.internal
export CLOUISLE_BENCH_AGENT_ID=...
export CLOUISLE_BENCH_API_KEY=...
export CLOUISLE_BENCH_BRIDGE_NONCE=...   # fresh per trial
export CLOUISLE_BENCH_BRIDGE_TOKEN=...   # fresh per trial
export CLOUISLE_BENCH_BRIDGE_HOST=127.0.0.1
export CLOUISLE_BENCH_BRIDGE_PORT=8765
uv run --locked harbor run -p "$OUT/product/log-summary-date-ranges" \
  -a tb2.product:ClouisleAgent -m "openai/$TB2_OPENAI_MODEL" \
  --ak agent_timeout_seconds="$TB2_AGENT_TIMEOUT_SECONDS" \
  -o "$OUT/jobs" -n 1 -k 1 -r 0
```

The bridge URL path is `/mcp/<nonce>`; the tool connection stores
`Authorization: Bearer {{benchmark_token}}` and resolves the secret from the
per-trial tool connection. Each trial gets a fresh nonce and token, revoked
before the next trial starts. Runs that wait for a human are stopped through
`POST .../runs/{run_id}/inputs` with `delivery: stop`.

The default `openai` adapter supports text and function tools only; media
requests fail before the provider call.

## Report

```bash
python -m tb2.report --manifest manifest.csv --output "$OUT/report" \
  --selection "$OUT/standalone/selection.json"
```

`manifest.csv` has `profile,task,repeat,trial_dir` and must cover every
requested trial. Classification order is infrastructure (bridge/client,
`submission_unknown`, `workspace_quiescence_unknown`), agent timeout, then the
original verifier's single binary reward. Only `valid == expected` produces
`passed / expected`. Product token usage is `null` when the deployment does not
expose it.

## Offline verification

```bash
uv run --locked python -m unittest discover -s tests
```

These tests use fake environments and an in-memory HTTP transport; they do not
build images, start services or call a model.
