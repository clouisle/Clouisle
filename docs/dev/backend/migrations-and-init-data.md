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

## Related docs

- `./api-conventions.md`
- `../api/BACKEND_API.md`
