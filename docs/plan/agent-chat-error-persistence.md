# Agent Chat Error Persistence Design Document

## Background & Goals

- Problem: when an Agent chat run fails (provider error, quota, context overflow, tool-loop failure, etc.),
  the error is streamed live and rendered as an immediate assistant error bubble. The worker never records
  the terminal error on the canonical assistant `Message`, so reloading the conversation drops the error
  entirely: the user only sees their own message and no explanation.
- Root cause: the pre-`AgentLoop` streaming endpoint called `persist_partial_round_error` on every error
  branch (`chat.py`). The durable-worker refactor moved execution to `agent_run_worker.run_agent_round`;
  the helper remained but has no production caller. The worker's `except` branch only transitions the
  `AgentRun` to `failed`, publishes `error`/`run_end`, and never finalizes the canonical message.
- Success criteria:
  - After a page refresh, an errored Agent round still renders an error bubble in the conversation.
  - Partial text/reasoning produced before the failure remains visible.
  - The exact provider/business error text is readable after refresh, not just a generic marker.
  - Completed, manually stopped, and max-iteration rounds keep their existing terminal state.

## High-Level Design

1. **Worker terminal persistence** (`agent_run_worker.py`): when the run transitions to `failed` and this
   worker wins the transition, finalize the canonical assistant message with
   `round_status=error`. Preserve `loop.result` partial content/reasoning; use the error text as
   `content` only when the round produced no text, reasoning, or persisted tool trace (avoids duplicating
   the error note in the UI). If the failure happens before the placeholder exists (context rebuild /
   model resolution), create it from the persisted user message so reload still shows the error.
2. **Error text serialization** (`chat.py`, `schemas/agent.py`): `MessageOut` gains an optional
   `error_message`. `build_message_round_payloads` already queries the run rows for compression events;
   extend that query to attach the newest failed run's `error_message` to errored canonical messages.
   No database migration is needed because `AgentRun.error_message` already exists.
3. **Frontend rendering** (`message-converter.ts`, `api/agents.ts`): the converter prefers the backend
   `error_message` over `content` when reconstructing `metadata.errorMessage`, so persisted errors show
   the real reason even when partial content was preserved.

Data flow after a failure:

```
run_agent_round except
  -> _finalize_failed(canonical)          # round_status=error, partial content kept
  -> transition AgentRun -> failed        # error_message stored on the run
  -> publish error/run_end
GET conversation detail
  -> build_message_round_payloads         # errored canonical gets run.error_message
  -> convertBackendMessage                # metadata.isError + metadata.errorMessage
  -> Message component renders red error note
```

## Implementation Plan

### Stage 1: Persist terminal error state in the worker

- **Files modified**: `backend/app/services/agent_run_worker.py`
- **Specific logic**:
  - Add `_finalize_failed(canonical, result, model_used, error_message)`: skip when the message already
    has a raced terminal success/stop status; keep partial content/reasoning; fall back to the error text
    only when there is no progress (text, reasoning, or persisted non-canonical trace); set duration,
    first-token time, round index and token usage from `AgentLoopResult`; save with `round_status=error`.
  - Add `_failure_canonical_message(...)`: reuse the in-scope canonical, else load
    `run.canonical_message_id`, else create the placeholder from `payload["user_message_id"]` and link it
    back on the run.
  - Pre-declare `loop_context` and `canonical` so the exception handler can use them; call the
    persistence best-effort (log and continue) before publishing `error`/`run_end`.
- **Validation**: unit tests cover partial-progress preservation, empty-round fallback, early-failure
  placeholder creation, and no overwrite after a completed finalization.

### Stage 2: Serialize the run error for errored messages

- **Files modified**: `backend/app/api/v1/endpoints/chat.py`, `backend/app/schemas/agent.py`
- **Specific logic**: extend the existing `_AgentRunModel` values query in
  `build_message_round_payloads` with `status`, `error_message`, `finished_at`; keep the newest failed
  run per canonical message; attach it to `msg_data["error_message"]` only when the message's
  `round_status` is `error`. Add `error_message: str | None` to `MessageOut`.
- **Validation**: payload unit test asserts the newest failed run wins, non-failed runs are ignored, and
  non-errored messages never receive the field.

### Stage 3: Frontend rendering from persisted error

- **Files modified**: `frontend/lib/utils/message-converter.ts`, `frontend/lib/api/agents.ts`
- **Specific logic**: add optional `error_message` to the backend message types; set
  `metadata.errorMessage = message.error_message || message.content || undefined` for errored rounds.
- **Validation**: converter test asserts the persisted run error wins over partial content; existing
  fallback tests keep passing.

## Testing Strategy

- Happy path: loop failure with partial content persists `round_status=error` and keeps the partial text;
  reload payload attaches the failed run's error text; converter surfaces it as `metadata.errorMessage`.
- Error path (negative):
  - failure before the canonical placeholder exists still creates one and persists the error;
  - an already completed/stopped canonical is not overwritten;
  - a failed transition race (another actor won) does not write error state;
  - persistence failure is logged without masking the failed run response.
- Regression scope: completed/stopped/max-iteration finalization, in-place regenerate retry
  (`round_status==error` reset), conversation detail/agent/embed/admin serializations, chat RAG history
  which stops at errored assistant messages, and frontend error-bubble rendering.

## Risks & Mitigation

- **Duplicate UI error text**: when partial content exists it stays in `content` and the error text only
  lives in `metadata.errorMessage` (run-backed); the fallback-error-in-content path is used only when no
  progress exists. Tests pin both branches.
- **Race with stop/completion**: `_finalize_failed` runs only after this worker wins the `failed`
  transition and refuses to overwrite an already persisted terminal state.
- **Extra query cost**: reuse of the existing run query; no new round trip.
- **Rollback**: revert the commit; persisted `round_status=error` messages render correctly on the old
  frontend (already supported by `convertBackendMessage`), and `error_message` is additive to the schema.
