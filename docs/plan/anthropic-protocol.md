# Anthropic Messages protocol repair

## Goal and acceptance

Preserve ordered signed thinking and redacted-thinking blocks through streaming, non-streaming, parallel tools and durable pause/resume. Return tool results in the next user message, with no execution of truncated or invalid calls. Respect model-specific thinking configuration, structured output and stop reasons; avoid leaking opaque blocks to public responses. Preserve existing user changes.

## Data flow and phases

1. Reuse the existing provider-parts transport through AgentRun history, checkpoints and recovery; update the Anthropic adapter and verify exact signed block replay, parallel tools and approval/question pauses.
2. Correct Messages requests and responses: validated thinking options, structured-output schema, terminal/refusal handling, stream interruption, MIME, system prompts and consistent usage. Verify normal and malformed responses in SDK-shaped tests.
3. Run focused adapter and caller tests; update upgrade and release guidance. Live provider access is not assumed.

Implementation covers signed block replay, durable question recovery, terminal and incomplete streams, request validation, structured output, usage and public metadata filtering. Local tests use SDK-shaped responses and mock transport; real Claude requests and production rollout remain unverified.

## Risks and rollback

Older runs do not contain Anthropic thinking signatures and may require a new run if awaiting tools. Complete waiting runs before rollback because earlier workers cannot preserve signed blocks. No schema migration is expected; the existing provider-parts storage is reused. Avoid changes to active user context-compression work.
