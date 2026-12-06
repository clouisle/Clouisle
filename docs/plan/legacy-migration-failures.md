# Legacy Migration Failure Handling Design Document

## Background & Goals
Startup schema revisions must not be recorded as successful after a required legacy migration fails. Preserve automatic initialization for both fresh and existing databases without suppressing real database errors.

## High-Level Design
Keep the existing serialized initialization order and explicitly distinguish expected absent legacy tables from failures. Required schema/data migrations propagate exceptions to startup; explicitly optional non-migration integration behavior is documented. Bump the schema revision so installations already marked at the preceding revision re-run the corrected sequence automatically.

## Implementation Plan

### Stage 1: Initialization orchestration
- **Files modified**: `backend/app/core/db_bootstrap.py`, relevant startup tests.
- **Specific logic**: propagate failures from required migration helpers without reordering initialization. Keep genuinely optional operations separate and justified.
- **Validation**: inject migration failures in the real initialization path and confirm startup fails without recording a schema revision.

### Stage 2: Legacy helper internals
- **Files modified**: `backend/app/core/init_data.py`, relevant helper tests.
- **Specific logic**: remove suppression of required migration SQL errors; handle missing pre-schema tables by explicit existence checks, not broad catches. Preserve optional unrelated behavior.
- **Validation**: verify a failed DDL/data mutation propagates and a genuinely missing fresh-database table is handled intentionally.

### Stage 3: Revision and verification
- **Files modified**: `backend/app/core/runtime_schema.py`, `backend/app/core/celery.py`, startup tests, `docs/dev/backend/migrations-and-init-data.md`, `CHANGELOG.md`.
- **Specific logic**: advance schema revision so previously recorded installations retry legacy migrations under the existing lock; stop Celery child processes on initialization failure because Celery signal dispatch catches ordinary exceptions; update guidance and document operational risks.
- **Validation**: targeted tests for success, failure, retry, prior revision and concurrency; lint and formatting checks without starting services or browsers.

## Testing Strategy
Cover fresh and existing database initialization, a failed schema migration, a failed data migration, revision not advancing on failure, retry after failure, and intentionally optional/absent-table paths.

## Risks & Mitigation
Past startup swallowed failures and may have recorded an incorrect revision. Retrying all legacy migrations can expose old data inconsistencies, lock timeouts, and non-idempotent destructive operations; failure must be visible rather than marked successful. Preserve order, audit fresh-db absent-table behavior, and retain database backups and rolling-version compatibility. PostgreSQL-specific migration behavior requires integration verification; SQLite unit tests alone do not prove production DDL behavior.
