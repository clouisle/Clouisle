# Agent Prompt Generator Options, Standard and Tool Recommendations

## Background & Goals

The Agent orchestration editor offers an AI prompt generator. Today its style options mix tone with length, bury useful controls under "Advanced Options", and provide no help choosing the team's tools; the generation template also lacks an explicit output standard.

Success:

- The dialog exposes a task type plus a coherent tone / detail model, with no duplicate or misleading choices.
- Generated prompts follow a stable section standard and a quality bar, adapted by task type and detail level.
- After generation, the dialog recommends up to five relevant tools from the team's available catalog (excluding tools already configured) with a one-line reason, and lets the user add them.
- Existing saved prompts, SSE generation/optimization contracts, and agent runtime behavior remain unchanged.

## High-Level Design

- Extend `PromptStyle` with `task_type` and `verbosity`; keep the existing `focus`, `include_cot` and `include_constraints` fields. Legacy `tone` values (`concise`, `detailed`) remain accepted by the backend and map to a professional tone.
- Add a "Generated Prompt Standard" block to both meta-prompts and task/verbosity guidance lines.
- Add `POST /api/v1/prompts/recommend-tools`: authenticated, non-streaming, model-backed selection from a caller-supplied catalog. The response is strict, validated JSON; invalid or unknown keys are dropped, and failures return an empty list rather than blocking prompt generation.
- The dialog calls the recommendation endpoint after a successful generation, renders reasons and an add action, and reports the selected catalog item back to the orchestration form, which reuses its existing tool-config construction.

## Implementation Plan

### Stage 1: Backend generation standard

- **Files**: `backend/app/api/v1/endpoints/prompt_generator.py`.
- **Logic**:
  - Add `task_type` (`general`, `support`, `knowledge`, `automation`, `creative`, `analysis`) and `verbosity` (`concise`, `standard`, `detailed`) to `PromptStyle`.
  - Add bilingual task/verbosity descriptions and include them in the generation style block.
  - Add a canonical section order and quality bar to both meta-prompts: role/objective, scope, workflow, tools/knowledge, clarification/confirmation, output format, boundaries; no invented tools or variables, no duplicated principles, no platform-protocol repetition.
- **Validation**: helper tests for defaults, legacy tone mapping and unknown values; assembled request contains the new guidance.

### Stage 2: Tool recommendation endpoint

- **Files**: `backend/app/api/v1/endpoints/prompt_generator.py`.
- **Logic**:
  - Request: `description`, optional `generated_prompt`, `available_tools` catalog (`key`, `name`, `display_name`, `description`, `type`, `category`), `language`. Cap catalog size and description length.
  - Use the enabled global default chat model, as `/generate` does. Prompt asks for strict `{"tools":[{"key","reason"}]}`, at most five entries.
  - Parse code fences defensively, validate keys against the submitted catalog, dedupe, cap reasons, and return `{"tools":[]}` on provider/model/parse failure while logging the cause.
  - Audit action `recommend_prompt_tools` with catalog size and result count only.
- **Validation**: happy path, unknown keys, duplicates, invalid JSON, missing model, provider error.

### Stage 3: Dialog options and standard UI

- **Files**: `frontend/lib/api/prompts.ts`, `frontend/components/ai-elements/prompt-generate-dialog.tsx`, i18n catalogs.
- **Logic**:
  - Visible task-type selector; advanced options keep tone (professional, friendly, direct, empathetic), detail level (concise, standard, detailed), focus, CoT and constraints.
  - Send `task_type` and `verbosity` in `style`; preserve existing behavior when the dialog is reused without context.
- **Validation**: component tests for option changes and request payload.

### Stage 4: Recommended tools UI and form wiring

- **Files**: dialog, `agent-orchestration-form.tsx`, tests.
- **Logic**:
  - Dialog props: available catalog, selected keys, optional add callback.
  - After successful generation, request recommendations. Render only unseen recommendations; each shows name, type, reason and an add button. Adding updates the form's `toolsConfig` through the existing construction logic and disables the row locally.
  - Recommendation failure is silent in the UI (logged) and never blocks Apply.
- **Validation**: recommendation render/add test, form callback test, existing dialog regressions.

### Stage 5: Documentation and delivery

- **Files**: `docs/guide/api-reference/endpoints/prompts.md`, `CHANGELOG.md`, `docs/IMPLEMENTATION_PLAN.md`, this plan.
- **Validation**: focused backend/frontend tests, Ruff, ESLint, TypeScript, i18n lint. No live model quality claim.

## Testing Strategy

- Backend: `backend/tests/api/test_prompt_generator.py` covers style helpers, template assembly, recommendation parsing/filtering and endpoint failure modes with fake chat models.
- Frontend: `prompt-generate-dialog*.test.tsx` covers options, payload, streaming, recommendations and add behavior; orchestration form tests cover the add-tool callback and read-only behavior.
- Regression: existing SSE generate/optimize, prompt API client, orchestration i18n and tool selector tests.

## Risks & Mitigation

- Model recommendation quality is probabilistic; the catalog is authoritative, unknown keys are dropped, and the user explicitly adds tools.
- A second model call adds cost/latency. It runs only after a successful generation, uses a capped catalog and a short response, and failures are non-blocking.
- Tool descriptions are untrusted text. They are treated as data, never executed, and suggestions cannot grant access; adding a tool still goes through existing agent update validation.
- Changing tone values could affect old clients. The backend keeps legacy values as accepted fallbacks.
- Rollback: revert the isolated endpoint/UI changes; no database migration or saved-prompt rewrite.

## Verification Status

- Backend generator and recommendation suite: 18 passed (`--no-cov`), including style helpers, template assembly, code-fence JSON parsing, unknown/duplicate filtering, the five-item cap, missing-model and provider-error degradation, and the empty-catalog short circuit.
- Frontend dialog and orchestration suites: 16 passed with `--isolate`, including option changes, the new style payload, recommendation rendering and the add callback.
- `tsc --noEmit`, ESLint for changed files, i18n lint, and Ruff check/format passed.
- No live model call, browser session, or service was started; real recommendation quality and generated-prompt wording remain probabilistic and were not evaluated.
