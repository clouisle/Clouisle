# Agent Prompt Generator Options and Standard

## Background & Goals

The Agent orchestration editor offers an AI prompt generator. Its style options mixed tone with length, buried useful controls under "Advanced Options", and the generation template lacked an explicit output standard.

Success:

- The dialog exposes a task type plus a coherent tone / detail model, with no duplicate or misleading choices.
- Generated prompts follow a stable section standard and a quality bar, adapted by task type and detail level.
- Existing saved prompts and the SSE generation/optimization contracts remain unchanged.

## High-Level Design

- Extend `PromptStyle` with `task_type` and `verbosity`; keep the existing `focus`, `include_cot` and `include_constraints` fields. Legacy `tone` values (`concise`, `detailed`) remain accepted by the backend and map to their own concise/detailed descriptions; only unknown tone values fall back to professional.
- Add a "Generated Prompt Standard" block to both meta-prompts and task/verbosity guidance lines.
- The editor sends the new fields; no new endpoint, database field or runtime behavior is introduced.

## Implementation Plan

### Stage 1: Backend generation standard

- **Files**: `backend/app/api/v1/endpoints/prompt_generator.py`.
- **Logic**:
  - Add `task_type` (`general`, `support`, `knowledge`, `automation`, `creative`, `analysis`) and `verbosity` (`concise`, `standard`, `detailed`) to `PromptStyle`.
  - Add bilingual task/verbosity descriptions and include them in the generation style block.
  - Add a canonical section order and quality bar to both meta-prompts: role/objective, scope, workflow, tools/knowledge, clarification/confirmation, output format, boundaries; no invented tools or variables, no duplicated principles, no platform-protocol repetition.
- **Validation**: helper tests for defaults, legacy tone mapping and unknown values; assembled request contains the new guidance.

### Stage 2: Dialog options

- **Files**: `frontend/lib/api/prompts.ts`, `frontend/components/ai-elements/prompt-generate-dialog.tsx`, i18n catalogs.
- **Logic**:
  - Visible task-type selector; advanced options keep tone (professional, friendly, direct, empathetic), detail level (concise, standard, detailed), focus, CoT and constraints.
  - Send `task_type` and `verbosity` in `style`; preserve existing behavior when the dialog is reused without context.
- **Validation**: component tests for option changes and request payload.

### Stage 3: Documentation and delivery

- **Files**: `docs/guide/api-reference/endpoints/prompts.md`, `docs/guide/user-guide/agents/agent-configuration.md`, `CHANGELOG.md`, `docs/IMPLEMENTATION_PLAN.md`, this plan.
- **Validation**: focused backend/frontend tests, Ruff, ESLint, TypeScript, i18n lint. No live model quality claim.

## Testing Strategy

- Backend: `backend/tests/api/test_prompt_generator.py` covers style helpers and template assembly with fake chat models.
- Frontend: `prompt-generate-dialog*.test.tsx` covers options, payload, streaming and copy/apply paths; orchestration form tests cover existing behavior.
- Regression: existing SSE generate/optimize, prompt API client and orchestration i18n tests.

## Risks & Mitigation

- Generated output remains probabilistic; the standard narrows structure but does not guarantee wording quality.
- Changing tone values could affect old clients. The backend keeps legacy values as accepted fallbacks.
- Rollback: revert the isolated template/UI changes; no database migration or saved-prompt rewrite.

## Verification Status

- Backend generator suite: 14 passed (`--no-cov`), covering style helpers and template assembly.
- Frontend dialog and orchestration suites: 15 passed with `--isolate`.
- `tsc --noEmit`, ESLint for changed files, i18n lint, and Ruff check/format passed.
- No live model call, browser session or service was started; generated-prompt wording remains probabilistic and was not evaluated.
