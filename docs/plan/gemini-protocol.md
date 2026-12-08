# Gemini GenerateContent protocol repair

## Goal and acceptance

Gemini tool calls round-trip their original function name, provider ID and thought signature, including parallel calls and durable question/approval resumes. Streaming and non-streaming handle terminal reasons, blocked prompts, nullable usage, JSON outputs and structured output consistently. Requests preserve system instructions and do not silently mislabel unsupported media.

## Data flow and phases

1. Extend tool-call metadata through app and harness types, message conversion, persistence, checkpoints and recovery. Verify serialization and resumed calls, including multiple calls and legacy records.
2. Correct Gemini adapter request and response conversion, error mapping, usage and client lifetime. Verify SDK-compatible tool schemas, function results of all JSON shapes, signatures, streamed terminal and blocked responses, structured schemas and media handling.
3. Run focused adapter, harness, checkpoint and caller tests; update release notes. No live provider credentials are assumed.

All phases implemented. Local verification covers SDK-shaped streaming and non-streaming responses, parallel calls and durable pause/resume, public metadata filtering, and startup schema migration. A live Gemini service and production rollout are not verified.

## Risks and rollback

Provider metadata is opaque and must not be exposed in public messages or tool arguments. Existing stored calls without metadata remain readable; old Gemini 3 calls missing signatures cannot be reconstructed. Rolling back drops metadata from newly processed calls, so finish or restart waiting Gemini runs before rollback. The startup schema revision adds nullable `messages.provider_parts` to retain signed non-function parts; API and workers must upgrade together. Rollback leaves the nullable column in place.
