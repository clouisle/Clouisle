# PR 535 review fixes

## Goal and acceptance

Adjudicate the nine review findings against current code. Preserve valid provider request and replay protocols, prevent incomplete streams from dispatching tools, and keep compression estimates aligned with the payload sent. Failed summary attempts must not advance the history watermark.

## Data flow and stages

1. Anthropic adapter and workflow response formats: verify saved JSON mode and thinking/sampling combinations; verify complete and interrupted SDK-shaped streams.
2. Durable and standalone tool histories: keep parallel call declarations and results together across pause/resume and synthetic asset views; use native parts only with their originating provider. Verify provider switches, real user boundaries, and pause turns.
3. Context compression and token counter: retain exact signed provider parts and count their actual arguments; retry analysis-only summaries. Verify compaction, retry exhaustion and watermark behavior.
4. Run focused adapter, harness, context and caller regressions; reply to each review thread with evidence and resolve only completed findings.

## Risks and rollback

Provider-native signed content cannot safely be rewritten. Keep its original payload and count it rather than claiming argument savings. Historical provider parts have no separate provider tag, so conversion must distinguish native shapes without changing stored data. Roll back the fix commit if needed; no database migration is planned. Real provider calls require credentials and are not assumed.

Anthropic structured outputs cannot express arbitrary JSON objects: its schema transformation closes objects. Historical `json_object` workflow settings use a JSON-only instruction followed by application validation. The workflow rejects invalid or non-object responses; streaming JSON is buffered until validated. Explicit `json_schema` requests retain constrained output.
