# Backend Migrations and Init Data

This project does not use Alembic or Aerich. The API and Celery workers automatically check the runtime schema at startup and invoke the serialized initialization sequence in `app/core/db_bootstrap.py` when required; operators do not run a separate migration command.

## When to add a migration helper

Add an init-data migration when you:
- add a new database field
- change a field that requires schema adjustment
- need one-time bootstrap data during backend startup

## Required implementation

### 1. Add a migration function in `app/core/init_data.py`

Use the pattern below:

```python
async def init_<feature_name>():
    """Add <field_name> field to <table_name> table."""
    logger.info("Initializing <feature_name>...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = '<table_name>' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("<table_name> table does not exist yet, skipping migration")
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = '<table_name>' AND column_name = '<field_name>'
    """)

    if rows:
        logger.info("<field_name> field already exists, skipping")
        return

    logger.info("Adding <field_name> field to <table_name> table...")

    await conn.execute_query("""
        ALTER TABLE <table_name>
        ADD COLUMN IF NOT EXISTS <field_name> <TYPE> NOT NULL DEFAULT <default_value>
    """)

    logger.info("<field_name> field added successfully")
```

### 2. Integrate with automatic startup initialization

Register the helper in `run_bootstrap_steps()` in `app/core/db_bootstrap.py` at the appropriate point in the existing migration and schema-generation order. API lifespan and Celery worker startup call `ensure_runtime_schema()`; it takes a database advisory lock before initialization so concurrent processes do not execute the sequence simultaneously.

Increment `SCHEMA_REVISION` in `app/core/runtime_schema.py` whenever adding a schema or data migration, including column-only changes. Existing databases without a revision run the initialization sequence once; future upgrades rerun it when the declared revision increases. Initialization and the revision write are serialized under the database lock, and the revision is recorded only after initialization and required-table validation succeed. Older binaries never downgrade a newer recorded revision. New critical migration helpers must propagate failures rather than log and ignore them. Keep changes compatible with concurrently running older versions during rolling upgrades.

Required legacy schema and data migrations also propagate errors: a failed revision remains unapplied and is retried at the next startup. Helpers that need tables created by schema generation are deferred and retried afterward; unexpected missing prerequisites or migration errors must not be treated as success. Historical performance-only indexes may remain best-effort only where their absence does not change correctness and is explicitly documented in code.

Test automatic initialization on both fresh and existing schemas, repeat startup for idempotence, exercise concurrent initialization, and verify that a critical failure blocks startup. No operator-run migration or bootstrap command should be required; if automation is unsafe or impossible, explain the risk and obtain explicit approval before introducing a manual step.

## Rules

- Always check table existence before altering it.
- Always check whether the target column already exists.
- Make startup migrations idempotent.
- Keep migrations focused on the exact schema/bootstrap change being introduced.
- When a model change needs database support, do not rely on `generate_schemas()` alone.

## Agent and Workflow history isolation

Deploy this change with a **coordinated cutover**: stop the old API and task workers before starting the new version. Old processes can write conversations and runs without their credential binding; do not run mixed versions during the cutover or roll back to an old binary while relying on these access boundaries.

The startup migration records API key UUIDs on Agent conversations and Workflow runs. The UUID is not a foreign key: deleting or rotating a key must not make old records visible in personal history or transferable to a new key.

Records written before these columns existed become **the owner's own history**: `api_key_id` stays `NULL`, so they are served exactly like a web-login record and appear in the owner's personal history. A historical API call is deliberately **not** reconstructed as a separate origin — the migration does not guess which key created an old conversation or run, and it never splits or deletes a record. Only records written from now on carry a credential, and those stay bound to that exact key (another key of the same owner, a browser session, or another user cannot read, continue or replay them).

The `api_key_origin_unknown` column is added by the same statement because the access filters read it, but this migration never sets it. It stays in place so a database that already ran the earlier, evidence-based classification keeps those rows out of personal history; no new quarantine state is produced.

The backfill (now removed) used to classify rows once; the current migration only adds columns, so a record written by an old binary after the migration stays `api_key_id = NULL` and is served as the owner's own history. That is the intended outcome, not a leak: a historical API call is treated as ordinary user history. The coordinated cutover is still required because an old process also cannot write the key binding that *new* key-created records need.

## Agent run multi-round message linkage

`SCHEMA_REVISION = 15` adds nullable `agent_run_id` (`UUID`, indexed) on
`messages` via `init_message_agent_run_field()` so multiple user and assistant
rounds executed within a single `AgentRun` stay associated with their run
during history reconstruction and `round_id` / `run_id` payload hydration without
breaking rolling upgrades.

## Durable AgentRun event log

`SCHEMA_REVISION = 17` adds `stream_epoch`, `stream_sequence`,
`worker_generation`, and `active_projection` to `agent_runs`, plus the
`agent_run_events` table. Existing runs receive a fresh event epoch. The
`agent_run_events` primary key is `(run_id, sequence)`, and deleting a run
cascades to its events. The table is the replay source for run SSE, while Redis
is only a wake-up channel. Startup also installs the partial index used by the
Chat sidebar's active-run snapshot query.

Deployment must restart API and worker processes together after this revision.
The event log protocol requires every process that can claim, stop, resume, or
publish for a run to use the revision-17 schema. No operator-run migration is
required. Startup repairs the conversation-feed trigger before backfilling
`stream_epoch`, because that UPDATE fires the trigger on existing deployments.

## Related docs

- `./api-conventions.md`
- `../api/BACKEND_API.md`


## Pending workflow approval cards

At API startup, after schema and settings initialization, pending workflow
caller gates that have not expired receive a card in their execution team's
message center. The backfill pages through eligible requests and reuses the
same notification ID as live delivery for each request and recipient. Repeated
startup does not duplicate those cards or replay external notifications. The
backfill leaves approval decisions and deadlines unchanged.
