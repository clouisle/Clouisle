# Automatic Schema Revisions Design Document

## Background & Goals
Existing startup detection checks a few tables, so upgrades changing only existing columns can skip their migration. Automatically run each new schema revision once per database without requiring an operator command.

## High-Level Design
A durable monotonic database revision records completion of the serialized startup migration sequence. Missing or older revisions trigger the existing initialization sequence under its advisory lock, followed by validation and revision recording. An existing database without the revision table is treated as needing initialization; a newer revision is never overwritten by older code.

## Implementation Plan

### Stage 1: Revision detection and initialization
- **Files modified**: `backend/app/core/runtime_schema.py`, `backend/tests/core/test_db_bootstrap.py`.
- **Specific logic**: add a persistent revision table, fast startup check, locked recheck, initialization, required-schema validation, and only then monotonic revision recording. Propagate migration failures without recording a revision.
- **Validation**: fresh and existing SQLite schemas, changed revision with all required tables present, concurrent startup, failures and newer database revision.

### Stage 2: Documentation and verification
- **Files modified**: `AGENTS.md`, `docs/dev/backend/migrations-and-init-data.md`, `docs/IMPLEMENTATION_PLAN.md`, `CHANGELOG.md`.
- **Specific logic**: require every schema or data migration to bump the schema revision and fail on errors; preserve compatible rolling upgrades. Record checks and limitations.
- **Validation**: targeted startup tests and lint; no service or browser startup.

## Testing Strategy
Test new and existing schema, already-current and newer revisions, migration failure and retry, and concurrent callers. Confirm revision is not recorded if validation fails.

## Risks & Mitigation
- Verification: 8 targeted SQLite startup tests pass, including existing-table column change, concurrent callers, failed migration retry and newer-revision behavior. PostgreSQL and mixed-version rollout were not exercised in this change.
Legacy bootstrap contains historically best-effort migrations; do not treat swallowed errors as verified success for future changes. New migrations must propagate errors and verify their changes. Schema versioning cannot independently infer unregistered migrations; require the revision bump with every schema change. Rolling upgrades require additive migrations compatible with older binaries; never downgrade a newer revision.
