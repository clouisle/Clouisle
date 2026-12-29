import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from tortoise import Tortoise
from tortoise.transactions import in_transaction

from app.models.user import Role, Permission, TeamMember
from app.models.site_setting import init_default_settings
from app.core.permissions import SystemPermissions

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# System role name constant
SUPER_ADMIN_ROLE = "Super Admin"
STARTUP_MIGRATION_LOCK_TIMEOUT = "2s"
STARTUP_MIGRATION_QUERY_TIMEOUT_SECONDS = 3
# Concurrent index maintenance cannot use the short column-DDL deadline: it
# waits for in-flight transactions instead of blocking writers.
CONCURRENT_INDEX_TIMEOUT_SECONDS = 120


async def _existing_tables(conn: Any, *table_names: str) -> set[str]:
    """Return which of ``table_names`` exist in the public schema.

    Startup migrations use this to skip tables that schema generation has not
    created yet (a fresh database) instead of catching every SQL error. Real
    DDL failures stay visible and abort the bootstrap revision.
    """
    quoted = ", ".join(f"'{name}'" for name in table_names)
    _, rows = await conn.execute_query(
        "SELECT table_name FROM information_schema.tables "
        f"WHERE table_schema = 'public' AND table_name IN ({quoted})"
    )
    return {
        row
        if isinstance(row, str)
        else row[0]
        if isinstance(row, (tuple, list))
        else row["table_name"]
        for row in rows
    }


async def migrate_model_input_modalities() -> None:
    """Migrate legacy model vision booleans to canonical input modalities."""
    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query(
        "SELECT table_name FROM information_schema.tables WHERE table_name = 'models' AND table_schema = 'public'"
    )
    if not tables:
        return
    await conn.execute_query(
        """UPDATE models SET capabilities = jsonb_set(
            COALESCE(capabilities::jsonb, '{}'::jsonb), '{input_modalities}',
            CASE WHEN COALESCE((capabilities::jsonb ->> 'vision')::boolean, FALSE)
                 THEN '[\"text\",\"image\"]'::jsonb ELSE '[\"text\"]'::jsonb END,
            true) WHERE capabilities IS NULL OR NOT (capabilities::jsonb ? 'input_modalities')"""
    )
    await conn.execute_query(
        "UPDATE models SET capabilities = capabilities::jsonb - 'vision' WHERE capabilities::jsonb ? 'vision'"
    )


async def init_model_endpoint_allowlist() -> None:
    """Seed endpoint origins and update an untouched revision-24 allowlist."""
    from app.core.model_endpoint_policy import (
        CURRENT_PROVIDER_ORIGINS,
        DEFAULT_MODEL_ENDPOINT_ALLOWLIST,
        MODEL_ENDPOINT_ALLOWLIST_MAX_ENTRIES,
        MODEL_ENDPOINT_ALLOWLIST_SETTING,
        ModelEndpointPolicyError,
        normalize_model_endpoint_origin,
    )
    from app.models.model import Model
    from app.models.site_setting import SiteSetting

    existing = await SiteSetting.filter(key=MODEL_ENDPOINT_ALLOWLIST_SETTING).first()
    if existing:
        if existing.value_type == "json":
            previous_default = [
                origin
                for origin in DEFAULT_MODEL_ENDPOINT_ALLOWLIST
                if origin not in CURRENT_PROVIDER_ORIGINS
            ]
            try:
                stored = json.loads(existing.value)
            except (TypeError, ValueError):
                stored = None
            if (
                isinstance(stored, list)
                and stored[: len(previous_default)] == previous_default
            ):
                merged = list(DEFAULT_MODEL_ENDPOINT_ALLOWLIST)
                for origin in stored[len(previous_default) :]:
                    if origin not in merged:
                        merged.append(origin)
                merged = merged[:MODEL_ENDPOINT_ALLOWLIST_MAX_ENTRIES]
                if merged != stored:
                    # Match the old value so a concurrent administrator edit wins.
                    await SiteSetting.filter(
                        id=existing.id, value=existing.value
                    ).update(value=json.dumps(merged))
        return

    allowlist = list(DEFAULT_MODEL_ENDPOINT_ALLOWLIST)
    seen = set(allowlist)
    model_origins: set[str] = set()
    for model in await Model.all():
        base_url = model.get_effective_base_url()
        if not base_url:
            continue
        try:
            origin = normalize_model_endpoint_origin(base_url)
        except ModelEndpointPolicyError:
            logger.warning(
                "Skipping invalid existing model Base URL while seeding allowlist: model=%s",
                model.id,
            )
            continue
        if origin not in seen:
            model_origins.add(origin)

    remaining_slots = max(MODEL_ENDPOINT_ALLOWLIST_MAX_ENTRIES - len(allowlist), 0)
    allowlist.extend(sorted(model_origins)[:remaining_slots])

    await SiteSetting.set_value(
        key=MODEL_ENDPOINT_ALLOWLIST_SETTING,
        value=allowlist,
        value_type="json",
        category="security",
        description="model_endpoint_allowlist_description",
        is_public=False,
    )


class _SessionConnection:
    """Run statements on one acquired connection.

    Tortoise checks a pooled connection out for every ``execute_query`` call,
    so a session-level ``SET`` can land on a different connection than the
    statement it has to constrain, and the ``RESET`` can land elsewhere again.
    Startup statements that change the session therefore reuse a single
    connection and mirror Tortoise's ``(rows_affected, rows)`` result shape.
    """

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    async def execute_query(self, query: str) -> tuple[int, list[Any]]:
        normalized = query.lstrip().upper()
        if normalized.startswith(("UPDATE", "DELETE", "INSERT")):
            status = await self._connection.execute(query)
            try:
                return int(status.split(" ")[1]), []
            except (IndexError, ValueError):
                return 0, []
        rows = await self._connection.fetch(query)
        return len(rows), rows


@asynccontextmanager
async def _startup_session(conn: Any):
    """Yield an executor pinned to a single connection for session settings.

    Only the Postgres asyncpg client pins, because the pinned executor uses
    asyncpg's ``fetch``/``execute``. Test doubles expose only
    ``execute_query``; those keep the per-call behavior because there is no
    pool to pin.
    """
    acquire_connection = getattr(conn, "acquire_connection", None)
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres" or acquire_connection is None:
        yield conn
        return
    async with acquire_connection() as connection:
        yield _SessionConnection(connection)


async def _reset_lock_timeout(
    session: Any, timeout_seconds: float, subject: str
) -> None:
    """Reset the session lock limit without masking the statement's error.

    A hung or broken session must not turn a DDL failure into a reset failure,
    so cleanup logs instead of raising.
    """
    try:
        await asyncio.wait_for(
            session.execute_query("RESET lock_timeout"), timeout=timeout_seconds
        )
    except Exception:
        logger.warning(
            "Could not reset lock_timeout after %s; the connection keeps the "
            "startup limit until it is recycled",
            subject,
            exc_info=True,
        )


async def execute_startup_migration_query(
    conn,
    query: str,
    timeout_seconds: float = STARTUP_MIGRATION_QUERY_TIMEOUT_SECONDS,
):
    async with _startup_session(conn) as session:
        await asyncio.wait_for(
            session.execute_query(
                f"SET lock_timeout = '{STARTUP_MIGRATION_LOCK_TIMEOUT}'"
            ),
            timeout=timeout_seconds,
        )
        try:
            return await asyncio.wait_for(
                session.execute_query(query), timeout=timeout_seconds
            )
        finally:
            await _reset_lock_timeout(session, timeout_seconds, "a startup migration")


async def ensure_concurrent_index(
    conn: Any,
    index_name: str,
    create_statement: str,
    *,
    timeout_seconds: float = CONCURRENT_INDEX_TIMEOUT_SECONDS,
) -> None:
    """Create a performance-only index without holding up startup.

    A full-table ``CREATE INDEX`` on a populated table can exceed the short
    column-DDL deadline and blocks writes for the whole build. ``CONCURRENTLY``
    avoids the write lock. Both the rebuild and the drop of an invalid leftover
    are bounded by the same deadline, applied as the session ``lock_timeout``
    as well as a client-side timeout: otherwise a conflicting transaction can
    make either statement wait indefinitely while bootstrap keeps its advisory
    lock. Failure only costs query performance, so callers log it instead of
    aborting bootstrap. An interrupted concurrent build leaves an invalid
    index behind; it is dropped before rebuilding. ``CONCURRENTLY`` cannot run
    inside a transaction block, so no statement here opens one. All statements
    share one acquired connection, because Tortoise checks a pooled connection
    out per call and the session ``lock_timeout`` would otherwise not apply to
    the build.
    """
    async with _startup_session(conn) as session:
        _, rows = await session.execute_query(
            f"""
            SELECT i.indisvalid
            FROM pg_class c
            JOIN pg_index i ON i.indexrelid = c.oid
            WHERE c.relname = '{index_name}'
              AND c.relnamespace = 'public'::regnamespace
            """
        )
        if rows and rows[0]["indisvalid"]:
            return
        lock_timeout_ms = max(1, int(timeout_seconds * 1000))
        await asyncio.wait_for(
            session.execute_query(f"SET lock_timeout = '{lock_timeout_ms}ms'"),
            timeout=timeout_seconds,
        )
        try:
            if rows:
                logger.warning("Dropping invalid %s before rebuilding", index_name)
                await asyncio.wait_for(
                    session.execute_query(
                        f"DROP INDEX CONCURRENTLY IF EXISTS {index_name}"
                    ),
                    timeout=timeout_seconds,
                )
            await asyncio.wait_for(
                session.execute_query(create_statement), timeout=timeout_seconds
            )
        finally:
            await _reset_lock_timeout(
                session, timeout_seconds, f"the {index_name} rebuild"
            )
    logger.info("Created index %s", index_name)


# Performance-only indexes whose definition lives here so bootstrap and the
# startup repair path cannot drift apart. Repair runs on every startup instead
# of with the schema revision, because a failed concurrent build is nonfatal
# and would otherwise be recorded as part of a completed revision.
AGENT_RUN_CONVERSATION_INDEX = "idx_agent_runs_conversation_submitted"
AGENT_RUN_CONVERSATION_INDEX_DDL = """
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_agent_runs_conversation_submitted
ON agent_runs (conversation_id, submitted_at)
"""
MESSAGE_AGENT_RUN_INDEX = "idx_messages_agent_run_id"
MESSAGE_AGENT_RUN_INDEX_DDL = """
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_messages_agent_run_id
ON messages (agent_run_id)
"""

STARTUP_PERFORMANCE_INDEXES = (
    (AGENT_RUN_CONVERSATION_INDEX, "agent_runs", AGENT_RUN_CONVERSATION_INDEX_DDL),
    (MESSAGE_AGENT_RUN_INDEX, "messages", MESSAGE_AGENT_RUN_INDEX_DDL),
)


async def missing_startup_performance_indexes() -> list[str]:
    """Return startup performance indexes that are absent or invalid.

    This is the cheap pre-check that runs on every startup, including ones
    whose schema revision is already current: a single catalog query, no
    advisory lock and no DDL. Indexes whose table does not exist yet are not
    reported, because schema generation creates the table later.
    """
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        return []
    wanted = ", ".join(
        f"('{index_name}', '{table_name}')"
        for index_name, table_name, _ in STARTUP_PERFORMANCE_INDEXES
    )
    _, rows = await conn.execute_query(
        f"""
        SELECT wanted.index_name,
               i.indisvalid,
               t.oid IS NOT NULL AS table_exists
        FROM (VALUES {wanted}) AS wanted(index_name, table_name)
        LEFT JOIN pg_class t
          ON t.relname = wanted.table_name
         AND t.relnamespace = 'public'::regnamespace
        LEFT JOIN pg_class c
          ON c.relname = wanted.index_name
         AND c.relnamespace = 'public'::regnamespace
        LEFT JOIN pg_index i ON i.indexrelid = c.oid
        """
    )
    return [
        row["index_name"]
        for row in rows
        if row["table_exists"] and row["indisvalid"] is not True
    ]


async def build_startup_performance_indexes(index_names: list[str]) -> None:
    """Build the named startup indexes, logging each failure instead of raising.

    The caller holds the bootstrap advisory lock. A failed build stays
    nonfatal: the index is performance only and the next startup repairs it.
    """
    conn = Tortoise.get_connection("default")
    for index_name, _table_name, create_statement in STARTUP_PERFORMANCE_INDEXES:
        if index_name not in index_names:
            continue
        try:
            await ensure_concurrent_index(conn, index_name, create_statement)
        except Exception:
            logger.warning(
                "Could not create %s; the next startup retries the repair",
                index_name,
                exc_info=True,
            )


async def _execute_ddl(conn: Any, query: str) -> None:
    """Execute DDL script, using execute_script on real PostgreSQL/asyncpg connections

    to support multiple commands without prepared-statement errors, while falling
    back to execute_query when execute_script is not available or for mocked connections.
    """
    if hasattr(conn, "execute_script"):
        dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
        if dialect != "sqlite":
            await conn.execute_script(query)
            return
    await conn.execute_query(query)


async def init_postgres_lexical_search() -> None:
    """Create and validate pg_search objects on first startup."""
    conn = Tortoise.get_connection("default")
    preload_rows = await conn.execute_query_dict(
        "SELECT current_setting('shared_preload_libraries') AS libraries"
    )
    preloaded = {
        value.strip() for value in str(preload_rows[0]["libraries"]).split(",")
    }
    required = {"pg_search", "pg_stat_statements"}
    missing = sorted(required - preloaded)
    if missing:
        raise RuntimeError(
            "PostgreSQL is missing required shared preload libraries: "
            + ", ".join(missing)
        )

    await conn.execute_query("CREATE EXTENSION IF NOT EXISTS pg_search CASCADE")
    version_rows = await conn.execute_query_dict(
        "SELECT extversion FROM pg_extension WHERE extname = 'pg_search'"
    )
    if not version_rows or version_rows[0]["extversion"] != "0.24.3":
        installed = version_rows[0]["extversion"] if version_rows else "missing"
        raise RuntimeError(
            f"pg_search 0.24.3 is required; installed version is {installed}"
        )

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE document_chunks
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        UPDATE document_chunks
        SET updated_at = created_at
        WHERE updated_at IS NULL
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE document_chunks
            ALTER COLUMN updated_at SET DEFAULT NOW(),
            ALTER COLUMN updated_at SET NOT NULL
        """,
    )
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS knowledge_lexical_chunks (
            chunk_id UUID PRIMARY KEY REFERENCES document_chunks(id) ON DELETE CASCADE,
            document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            kb_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            name TEXT NOT NULL,
            content TEXT NOT NULL,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            chunk_index INTEGER NOT NULL,
            update_version BIGINT NOT NULL,
            language TEXT,
            section TEXT,
            title TEXT NOT NULL,
            identifiers TEXT[] NOT NULL DEFAULT ARRAY[]::text[]
        )
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS knowledge_lexical_chunks_bm25_idx
        ON knowledge_lexical_chunks
        USING bm25 (
            chunk_id, team_id, kb_id, document_id, status,
            (content::pdb.jieba), (title::pdb.jieba), (name::pdb.jieba),
            (section::pdb.jieba), identifiers, chunk_index, update_version
        )
        WITH (key_field = 'chunk_id')
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS knowledge_lexical_chunks_team_kb_idx
        ON knowledge_lexical_chunks (team_id, kb_id)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS knowledge_lexical_chunks_team_document_idx
        ON knowledge_lexical_chunks (team_id, document_id)
    """)


async def sync_role_permissions(
    role: Role, target_permissions: list[str], role_name: str
):
    target_permission_set = set(target_permissions)

    for perm_code in target_permissions:
        perm = await Permission.filter(code=perm_code).first()
        if not perm:
            logger.warning(
                f"Permission {perm_code} not found while syncing {role_name} role"
            )
            continue

        existing = await role.permissions.filter(id=perm.id).exists()
        if not existing:
            await role.permissions.add(perm)
            logger.info(f"Added permission {perm_code} to {role_name} role")

    current_permissions = await role.permissions.all()
    for permission in current_permissions:
        if permission.code not in target_permission_set:
            await role.permissions.remove(permission)
            logger.info(f"Removed permission {permission.code} from {role_name} role")


async def migrate_auto_notification_types():
    """Merge newly introduced auto notification types into persisted configs.

    init_default_settings only writes defaults when the key is absent, so an
    existing deployment keeps its persisted enabled_types and never sees new
    types (e.g. workflow.pause_pending). Merge them in explicitly, preserving
    the admin's current choices.
    """
    from app.models.site_setting import SiteSetting

    current = await SiteSetting.get_value("auto_notification_config", None)
    if not isinstance(current, dict):
        return
    enabled = current.get("enabled_types")
    if not isinstance(enabled, list):
        return
    missing = [t for t in NEW_AUTO_NOTIFICATION_TYPES if t not in enabled]
    if not missing:
        return
    current["enabled_types"] = enabled + missing
    await SiteSetting.set_value(
        key="auto_notification_config",
        value=current,
        value_type="json",
        category="notification",
        description="Auto notification configuration",
        is_public=False,
    )
    logger.info("Migrated auto notification enabled_types: %s", missing)


NEW_AUTO_NOTIFICATION_TYPES = [
    "workflow.pause_pending",
    "tool.approval_pending",
]


async def init_workflow_tables():
    """
    Initialize workflow-related tables if they don't exist.
    This handles the migration for the new workflow feature.
    """
    logger.info("Initializing workflow tables...")

    conn = Tortoise.get_connection("default")

    # Check if workflows table exists
    _, rows = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables 
        WHERE table_schema = 'public' AND table_name = 'workflows'
    """)

    if rows:
        logger.info("Workflow tables already exist, skipping creation")
        return

    existing = await _existing_tables(conn, "users", "teams")
    if not {"users", "teams"} <= existing:
        logger.info(
            "Core tables are not created yet, deferring workflow tables to schema generation"
        )
        return

    logger.info("Creating workflow tables...")

    # Create workflows table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS workflows (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            name VARCHAR(100) NOT NULL,
            description TEXT,
            icon VARCHAR(50),
            definition JSONB NOT NULL DEFAULT '{"nodes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}',
            variables JSONB NOT NULL DEFAULT '[]',
            status VARCHAR(20) NOT NULL DEFAULT 'draft',
            version INT NOT NULL DEFAULT 1,
            trigger_type VARCHAR(20) NOT NULL DEFAULT 'manual',
            trigger_config JSONB NOT NULL DEFAULT '{}',
            webhook_token VARCHAR(64),
            run_count INT NOT NULL DEFAULT 0,
            success_count INT NOT NULL DEFAULT 0,
            fail_count INT NOT NULL DEFAULT 0,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    logger.info("Created workflows table")

    # Create workflow_runs table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            workflow_id UUID REFERENCES workflows(id) ON DELETE SET NULL,
            trigger_type VARCHAR(20) NOT NULL DEFAULT 'manual',
            triggered_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            is_debug BOOLEAN NOT NULL DEFAULT FALSE,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            inputs JSONB NOT NULL DEFAULT '{}',
            outputs JSONB,
            parent_run_id UUID REFERENCES workflow_runs(id) ON DELETE CASCADE,
            root_run_id UUID REFERENCES workflow_runs(id) ON DELETE CASCADE,
            depth INT NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            total_nodes INT NOT NULL DEFAULT 0,
            executed_nodes INT NOT NULL DEFAULT 0,
            failed_nodes INT NOT NULL DEFAULT 0,
            skipped_nodes INT NOT NULL DEFAULT 0,
            total_duration_ms INT,
            total_token_usage JSONB NOT NULL DEFAULT '{}',
            error_message TEXT,
            error_node_id VARCHAR(100)
        )
    """)
    logger.info("Created workflow_runs table")

    # Create node_executions table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS node_executions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
            node_id VARCHAR(100) NOT NULL,
            node_type VARCHAR(50) NOT NULL,
            node_name VARCHAR(100) NOT NULL,
            execution_order INT NOT NULL DEFAULT 0,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            queued_at TIMESTAMPTZ,
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            queue_duration_ms INT,
            execution_duration_ms INT,
            inputs JSONB,
            inputs_storage_key VARCHAR(255),
            outputs JSONB,
            outputs_storage_key VARCHAR(255),
            config_snapshot JSONB,
            model_used VARCHAR(100),
            prompt_tokens INT,
            completion_tokens INT,
            total_tokens INT,
            sub_run_id UUID REFERENCES workflow_runs(id) ON DELETE SET NULL,
            error_message TEXT,
            error_type VARCHAR(100),
            retry_count INT NOT NULL DEFAULT 0
        )
    """)
    logger.info("Created node_executions table")

    # Create indexes for better query performance
    await _execute_ddl(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_workflows_team_id ON workflows(team_id);
        CREATE INDEX IF NOT EXISTS idx_workflows_status ON workflows(status);
        CREATE INDEX IF NOT EXISTS idx_workflows_created_by ON workflows(created_by_id);
        CREATE INDEX IF NOT EXISTS idx_workflow_runs_workflow_id ON workflow_runs(workflow_id);
        CREATE INDEX IF NOT EXISTS idx_workflow_runs_status ON workflow_runs(status);
        CREATE INDEX IF NOT EXISTS idx_workflow_runs_parent_run_id ON workflow_runs(parent_run_id);
        CREATE INDEX IF NOT EXISTS idx_workflow_runs_root_run_id ON workflow_runs(root_run_id);
        CREATE INDEX IF NOT EXISTS idx_node_executions_run_id ON node_executions(run_id);
        CREATE INDEX IF NOT EXISTS idx_node_executions_node_id ON node_executions(node_id);
        CREATE INDEX IF NOT EXISTS idx_node_executions_status ON node_executions(status);
    """,
    )
    logger.info("Created workflow indexes")

    logger.info("Workflow tables initialization complete")


async def init_workflow_pause_requests_table():
    """Create the workflow_pause_requests table if it does not exist."""
    logger.info("Initializing workflow pause requests table...")
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        # The DDL below (JSONB, gen_random_uuid, TIMESTAMPTZ) is Postgres-only.
        # Workflow tables themselves are Postgres-only (init_workflow_tables
        # fails first on other backends), so this is defensive.
        logger.info(
            "Skipping workflow pause requests table for non-PostgreSQL database"
        )
        return
    if "workflow_runs" not in await _existing_tables(conn, "workflow_runs"):
        # A fresh database gets both workflow_runs and workflow_pause_requests
        # from schema generation, including the columns below.
        logger.info(
            "workflow_runs is not created yet, deferring pause requests "
            "migration to schema generation"
        )
        return
    # Existing workflow tables predate WorkflowRun.context_snapshot. Pause
    # resume pins the first-pass definition here, so older installations must
    # gain the column before a pause request can be created.
    await conn.execute_query(
        """
        ALTER TABLE workflow_runs
        ADD COLUMN IF NOT EXISTS context_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb
        """
    )

    await conn.execute_query(
        """
        CREATE TABLE IF NOT EXISTS workflow_pause_requests (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
            node_execution_id UUID REFERENCES workflow_node_executions(id) ON DELETE CASCADE,
            workflow_id UUID REFERENCES workflows(id) ON DELETE SET NULL,
            node_id VARCHAR(100) NOT NULL,
            node_name VARCHAR(200) NOT NULL DEFAULT '',
            mode VARCHAR(20) NOT NULL DEFAULT 'variables',
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            values JSONB,
            comment TEXT,
            description TEXT,
            approvals JSONB,
            submitted_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            submitted_at TIMESTAMPTZ
        )
        """
    )
    # Older deployments already have the table without these columns; the
    # generated table already contains them, so both ALTERs are no-ops there.
    await conn.execute_query(
        """
        ALTER TABLE workflow_pause_requests
        ADD COLUMN IF NOT EXISTS description TEXT
        """
    )
    await conn.execute_query(
        """
        ALTER TABLE workflow_pause_requests
        ADD COLUMN IF NOT EXISTS approvals JSONB
        """
    )
    await conn.execute_query(
        """
        CREATE INDEX IF NOT EXISTS idx_workflow_pause_requests_run_id
        ON workflow_pause_requests(run_id)
        """
    )
    await conn.execute_query(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_pause_requests_run_node
        ON workflow_pause_requests(run_id, node_id)
        """
    )
    logger.info("Workflow pause requests table ready")


async def migrate_team_admin_roles(member_role: Role, team_admin_role: Role) -> None:
    """Make legacy team administrators explicit Team Admin users."""
    memberships = await TeamMember.filter(role__in=["owner", "admin"]).prefetch_related(
        "user"
    )
    migrated_user_ids = set()
    for membership in memberships:
        if membership.user.id in migrated_user_ids:
            continue
        await membership.user.roles.add(team_admin_role)
        migrated_user_ids.add(membership.user.id)
    conn = Tortoise.get_connection("default")
    await execute_startup_migration_query(
        conn,
        """
        DELETE FROM scoped_role_assignments
        WHERE scope_type = 'team'
          AND source IN ('system', 'migration')
        """,
    )
    logger.info(
        "Migrated %s users with team administrator memberships to visible roles",
        len(migrated_user_ids),
    )


async def init_user_locale_field():
    """
    Add locale field to users table if it doesn't exist.
    This handles the migration for the user language preference feature.
    """
    logger.info("Checking user locale field...")

    conn = Tortoise.get_connection("default")

    # Check if users table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'users' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("Users table does not exist yet, skipping locale migration")
        return

    # Check if locale column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'users' AND column_name = 'locale'
    """)

    if not rows:
        logger.info("Adding locale column to users table...")
        try:
            await conn.execute_query("""
                ALTER TABLE users
                ADD COLUMN locale VARCHAR(10) DEFAULT 'en'
            """)
            logger.info("Added locale column to users table")
        except Exception as e:
            logger.error(f"Could not add locale column: {e}")
            raise
    else:
        logger.info("locale column already exists")

    logger.info("User locale migration complete")


async def init_agent_attachment_fields() -> None:
    """Replace legacy agent vision and file-upload fields with attachments."""
    logger.info("Initializing agent attachment fields...")
    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
        """
    )
    if not tables:
        logger.info("Agents table does not exist yet, skipping attachment migration")
        return

    _, rows = await conn.execute_query(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agents' AND table_schema = 'public'
        """
    )
    columns = {row["column_name"] for row in rows}

    if "enable_attachments" not in columns:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE agents
            ADD COLUMN enable_attachments BOOLEAN NOT NULL DEFAULT FALSE
            """,
        )

    if "attachment_config" not in columns:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE agents
            ADD COLUMN attachment_config JSONB NOT NULL DEFAULT '{}'::jsonb
            """,
        )

    if {"enable_vision", "enable_file_upload"} & columns:
        vision = (
            "COALESCE(enable_vision, FALSE)" if "enable_vision" in columns else "FALSE"
        )
        uploads = (
            "COALESCE(enable_file_upload, FALSE)"
            if "enable_file_upload" in columns
            else "FALSE"
        )
        await execute_startup_migration_query(
            conn,
            f"""
            UPDATE agents
            SET enable_attachments = {vision} OR {uploads}
            """,
        )

    if "file_upload_config" in columns:
        await execute_startup_migration_query(
            conn,
            """
            UPDATE agents
            SET attachment_config = COALESCE(file_upload_config, '{}'::jsonb) - 'parser'
            """,
        )

    await execute_startup_migration_query(
        conn,
        """
        UPDATE agents
        SET attachment_config = attachment_config - 'parser'
        WHERE attachment_config ? 'parser'
        """,
    )

    legacy_columns = [
        column
        for column in ("enable_vision", "enable_file_upload", "file_upload_config")
        if column in columns
    ]
    if legacy_columns:
        await execute_startup_migration_query(
            conn,
            f"ALTER TABLE agents DROP COLUMN {', DROP COLUMN '.join(legacy_columns)}",
        )

    logger.info("Agent attachment fields migration complete")


async def init_agent_tools_credentials():
    """
    Initialize tools_credentials field for existing agents.
    This handles the migration for the new tools_credentials feature.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking agent tools_credentials field...")

    conn = Tortoise.get_connection("default")

    # Check if agents table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping tools_credentials migration"
        )
        return

    # Check if tools_credentials column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agents' AND column_name = 'tools_credentials'
    """)

    if not rows:
        logger.info("Adding tools_credentials column to agents table...")
        try:
            await execute_startup_migration_query(
                conn,
                """
                ALTER TABLE agents
                ADD COLUMN tools_credentials JSONB NOT NULL DEFAULT '{}'::jsonb
                """,
            )
            logger.info("Added tools_credentials column to agents table")
        except Exception as e:
            logger.error(f"Could not add tools_credentials column: {e}")
            raise
    else:
        logger.info("tools_credentials column already exists")

    # Update existing agents with NULL tools_credentials (shouldn't happen with DEFAULT, but just in case)
    _, rows = await execute_startup_migration_query(
        conn,
        """
        SELECT COUNT(*) AS null_count
        FROM agents
        WHERE tools_credentials IS NULL
        """,
    )
    null_count = rows[0]["null_count"] if rows else 0
    if null_count:
        await execute_startup_migration_query(
            conn,
            """
            UPDATE agents
            SET tools_credentials = '{}'::jsonb
            WHERE tools_credentials IS NULL
            """,
        )
        logger.info("Updated existing agents with default tools_credentials")
    else:
        logger.info("No agents require tools_credentials backfill")

    logger.info("Agent tools_credentials migration complete")


async def init_agent_powered_by_text():
    """
    Add powered_by_text column to existing agents tables.
    Handles the migration for the agent-level chat footer config feature.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking agent powered_by_text field...")

    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    is_sqlite = dialect == "sqlite" or "sqlite" in conn.__class__.__name__.lower()

    # Check if agents table exists first
    if is_sqlite:
        _, tables = await conn.execute_query(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name = 'agents'
            """
        )
    else:
        _, tables = await conn.execute_query(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'agents' AND table_schema = 'public'
            """
        )
    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping powered_by_text migration"
        )
        return

    # Check if powered_by_text column exists
    if is_sqlite:
        _, columns = await conn.execute_query("PRAGMA table_info(agents)")
        column_exists = any(
            (column.get("name") if isinstance(column, dict) else column[1])
            == "powered_by_text"
            for column in columns
        )
        if column_exists:
            logger.info("powered_by_text column already exists")
            return
    else:
        _, rows = await conn.execute_query(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'agents' AND column_name = 'powered_by_text'
            """
        )
        if rows:
            logger.info("powered_by_text column already exists")
            return

    logger.info("Adding powered_by_text column to agents table...")
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN powered_by_text TEXT
        """,
    )
    logger.info("Added powered_by_text column to agents table")
    logger.info("Agent powered_by_text migration complete")


async def init_agent_visibility_values():
    """
    Normalize legacy agent visibility values.
    Convert deprecated public visibility to team.
    """
    logger.info("Normalizing agent visibility values...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping visibility normalization"
        )
        return

    try:
        _, rows = await execute_startup_migration_query(
            conn,
            """
            SELECT COUNT(*) AS public_count
            FROM agents
            WHERE visibility = 'public'
            """,
        )
        public_count = rows[0]["public_count"] if rows else 0
        if public_count:
            await execute_startup_migration_query(
                conn,
                """
                UPDATE agents
                SET visibility = 'team'
                WHERE visibility = 'public'
                """,
            )
            logger.info("Normalized legacy public agent visibility to team")
        else:
            logger.info("No legacy public agent visibility values found")
    except Exception as e:
        logger.error(f"Could not normalize agent visibility values: {e}")
        raise


async def init_workflow_visibility_field():
    """
    Add visibility field to workflows table if it doesn't exist.
    This handles the migration for the workflow visibility feature.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking workflow visibility field...")

    conn = Tortoise.get_connection("default")

    # Check if workflows table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'workflows' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("Workflows table does not exist yet, skipping visibility migration")
        return

    # Check if visibility column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'workflows' AND column_name = 'visibility'
    """)

    if not rows:
        logger.info("Adding visibility column to workflows table...")
        try:
            await conn.execute_query("""
                ALTER TABLE workflows
                ADD COLUMN visibility VARCHAR(10) NOT NULL DEFAULT 'private'
            """)
            logger.info("Added visibility column to workflows table")
        except Exception as e:
            logger.error(f"Could not add visibility column: {e}")
            raise
    else:
        logger.info("visibility column already exists")

    logger.info("Workflow visibility migration complete")


async def init_retired_workflow_policy_defaults() -> None:
    """Keep inserts working on old PostgreSQL schemas without ORM policy fields."""
    async with in_transaction() as connection:
        if connection.capabilities.dialect != "postgres":
            return
        await connection.execute_query("SET LOCAL lock_timeout = '5s'")
        await connection.execute_query(
            "SELECT pg_advisory_xact_lock(hashtext('workflow-access-policy'))"
        )
        # The old startup migration added defaults to existing tables, but ORM
        # schema generation on a fresh database did not. Preserve all values.
        columns = await connection.execute_query_dict("""
            SELECT column_name, data_type FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'workflows'
              AND column_name IN ('access_policy', 'access_policy_version')
              AND column_default IS NULL
              AND is_generated = 'NEVER' AND is_identity = 'NO'
        """)
        defaults = {
            "access_policy": ("jsonb", "'{}'::jsonb"),
            "access_policy_version": ("integer", "1"),
        }
        for column in columns:
            name = column["column_name"]
            expected_type, default = defaults[name]
            if column["data_type"] != expected_type:
                raise RuntimeError(f"Unexpected type for public.workflows.{name}")
            await connection.execute_query(
                f"ALTER TABLE public.workflows ALTER COLUMN {name} SET DEFAULT {default}"
            )


async def init_agent_streaming_config():
    """
    Add streaming_config field to agents table if it doesn't exist.
    This handles the migration for the streaming configuration feature.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking agent streaming_config field...")

    conn = Tortoise.get_connection("default")

    # Check if agents table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping streaming_config migration"
        )
        return

    # Check if streaming_config column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agents' AND column_name = 'streaming_config'
    """)

    if not rows:
        logger.info("Adding streaming_config column to agents table...")
        try:
            await execute_startup_migration_query(
                conn,
                """
                ALTER TABLE agents
                ADD COLUMN streaming_config JSONB NOT NULL DEFAULT '{}'::jsonb
                """,
            )
            logger.info("Added streaming_config column to agents table")
        except Exception as e:
            logger.error(f"Could not add streaming_config column: {e}")
            raise
    else:
        logger.info("streaming_config column already exists")

    logger.info("Agent streaming_config migration complete")


async def init_agent_context_compression_config():
    """
    Add context_compression_config field to agents table if it doesn't exist.
    This handles the migration for the context compression configuration feature.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking agent context_compression_config field...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping context_compression_config migration"
        )
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agents' AND column_name = 'context_compression_config'
    """)

    if not rows:
        logger.info("Adding context_compression_config column to agents table...")
        try:
            await execute_startup_migration_query(
                conn,
                """
                ALTER TABLE agents
                ADD COLUMN context_compression_config JSONB NOT NULL DEFAULT '{}'::jsonb
                """,
            )
            logger.info("Added context_compression_config column to agents table")
        except Exception as e:
            logger.error(f"Could not add context_compression_config column: {e}")
            raise
    else:
        logger.info("context_compression_config column already exists")

    logger.info("Agent context_compression_config migration complete")


async def init_message_manual_stop_field():
    """
    Add is_manually_stopped field to messages table if it doesn't exist.
    This handles the migration for persisted manual stop state on assistant messages.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking message is_manually_stopped field...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'messages' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Messages table does not exist yet, skipping is_manually_stopped migration"
        )
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'messages' AND column_name = 'is_manually_stopped'
    """)

    if not rows:
        logger.info("Adding is_manually_stopped column to messages table...")
        try:
            await conn.execute_query("""
                ALTER TABLE messages
                ADD COLUMN is_manually_stopped BOOLEAN NOT NULL DEFAULT FALSE
            """)
            logger.info("Added is_manually_stopped column to messages table")
        except Exception as e:
            logger.error(f"Could not add is_manually_stopped column: {e}")
            raise
    else:
        logger.info("is_manually_stopped column already exists")

    logger.info("Message manual stop migration complete")


async def init_message_first_token_field():
    """Add first_token_ms field to messages table if it does not exist."""
    logger.info("Checking message first_token_ms field...")

    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info("Skipping first_token_ms migration for non-PostgreSQL database")
        return

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'messages' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Messages table does not exist yet, skipping first_token_ms migration"
        )
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'messages' AND column_name = 'first_token_ms'
    """)

    if rows:
        logger.info("first_token_ms column already exists")
        return

    logger.info("Adding first_token_ms column to messages table...")
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE messages
        ADD COLUMN first_token_ms INT NULL
        """,
    )
    logger.info("Message first_token_ms migration complete")


async def init_message_agent_run_field():
    """Add agent_run_id field and index to messages table if it does not exist."""
    logger.info("Checking message agent_run_id field...")

    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    is_sqlite = dialect == "sqlite" or "sqlite" in conn.__class__.__name__.lower()

    if is_sqlite:
        _, tables = await conn.execute_query("""
            SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'messages'
        """)
    else:
        _, tables = await conn.execute_query("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'messages' AND table_schema = 'public'
        """)

    if not tables:
        logger.info(
            "Messages table does not exist yet, skipping agent_run_id migration"
        )
        return

    if is_sqlite:
        _, columns = await conn.execute_query("PRAGMA table_info(messages)")
        column_exists = any(
            (column.get("name") if isinstance(column, dict) else column[1])
            == "agent_run_id"
            for column in columns
        )
        if not column_exists:
            await conn.execute_query("""
                ALTER TABLE messages
                ADD COLUMN agent_run_id CHAR(36) NULL
            """)
        await conn.execute_query("""
            CREATE INDEX IF NOT EXISTS idx_messages_agent_run_id
            ON messages (agent_run_id)
        """)
    else:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE messages
            ADD COLUMN IF NOT EXISTS agent_run_id UUID NULL
            """,
        )
        try:
            await ensure_concurrent_index(
                conn,
                MESSAGE_AGENT_RUN_INDEX,
                MESSAGE_AGENT_RUN_INDEX_DDL,
            )
        except Exception:
            logger.warning(
                "Could not create %s; run lookups keep scanning messages until "
                "it exists",
                MESSAGE_AGENT_RUN_INDEX,
                exc_info=True,
            )
    logger.info("Message agent_run_id migration complete")


async def init_message_round_fields():
    """
    Add round-aware metadata fields to messages table.
    This handles the migration for first-class round tracking.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Initializing message round metadata fields...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'messages' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Messages table does not exist yet, skipping round metadata migration"
        )
        return

    await conn.execute_query("""
        ALTER TABLE messages
        ADD COLUMN IF NOT EXISTS round_id UUID NULL
    """)
    await conn.execute_query("""
        ALTER TABLE messages
        ADD COLUMN IF NOT EXISTS round_index INT NOT NULL DEFAULT 0
    """)
    await conn.execute_query("""
        ALTER TABLE messages
        ADD COLUMN IF NOT EXISTS round_role VARCHAR(32) NULL
    """)
    await conn.execute_query("""
        ALTER TABLE messages
        ADD COLUMN IF NOT EXISTS is_round_canonical BOOLEAN NOT NULL DEFAULT FALSE
    """)
    await conn.execute_query("""
        ALTER TABLE messages
        ADD COLUMN IF NOT EXISTS iteration_index INT NULL
    """)
    await conn.execute_query("""
        ALTER TABLE messages
        ADD COLUMN IF NOT EXISTS round_status VARCHAR(32) NULL
    """)

    logger.info("Message round metadata migration complete")


async def init_message_provider_parts_field():
    """Add exact provider parts for opaque signature replay to messages."""
    logger.info("Initializing message provider parts field...")
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    is_sqlite = dialect == "sqlite" or "sqlite" in conn.__class__.__name__.lower()

    if is_sqlite:
        _, tables = await conn.execute_query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'messages'"
        )
    else:
        _, tables = await conn.execute_query(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'messages' AND table_schema = 'public'
            """
        )
    if not tables:
        logger.info("Messages table does not exist yet, skipping provider parts")
        return

    if is_sqlite:
        _, columns = await conn.execute_query("PRAGMA table_info(messages)")
        column_exists = any(
            (column.get("name") if isinstance(column, dict) else column[1])
            == "provider_parts"
            for column in columns
        )
        if not column_exists:
            await conn.execute_query(
                "ALTER TABLE messages ADD COLUMN provider_parts JSON NULL"
            )
    else:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE messages
            ADD COLUMN IF NOT EXISTS provider_parts JSONB
            """,
        )
    logger.info("Message provider parts migration complete")


async def init_message_branch_parent_field():
    """
    Add branch_parent_id to messages and backfill a best-effort visible branch.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Initializing message branch parent field...")

    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    is_sqlite = dialect == "sqlite" or "sqlite" in conn.__class__.__name__.lower()

    if is_sqlite:
        _, tables = await conn.execute_query("""
            SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'messages'
        """)
    else:
        _, tables = await conn.execute_query("""
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'messages' AND table_schema = 'public'
        """)

    if not tables:
        logger.info(
            "Messages table does not exist yet, skipping branch parent migration"
        )
        return

    if is_sqlite:
        _, columns = await conn.execute_query("PRAGMA table_info(messages)")
        column_exists = any(
            (column.get("name") if isinstance(column, dict) else column[1])
            == "branch_parent_id"
            for column in columns
        )
        if not column_exists:
            await conn.execute_query("""
                ALTER TABLE messages
                ADD COLUMN branch_parent_id CHAR(36) NULL
            """)
    else:
        await conn.execute_query("""
            ALTER TABLE messages
            ADD COLUMN IF NOT EXISTS branch_parent_id UUID NULL
        """)

    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_messages_conversation_branch_parent
        ON messages (conversation_id, branch_parent_id)
    """)

    await conn.execute_query("""
        WITH active_canonical AS (
            SELECT
                id,
                LAG(id) OVER (PARTITION BY conversation_id ORDER BY created_at, id) AS previous_id
            FROM messages
            WHERE is_active = TRUE
              AND (round_id IS NULL OR is_round_canonical = TRUE)
        )
        UPDATE messages AS m
        SET branch_parent_id = active_canonical.previous_id
        FROM active_canonical
        WHERE m.id = active_canonical.id
          AND m.branch_parent_id IS NULL
    """)

    await conn.execute_query("""
        UPDATE messages AS m
        SET branch_parent_id = root.branch_parent_id
        FROM messages AS root
        WHERE m.parent_id = root.id
          AND m.branch_parent_id IS NULL
    """)

    await conn.execute_query("""
        WITH round_canonical AS (
            SELECT
                conversation_id,
                round_id,
                id AS canonical_id,
                ROW_NUMBER() OVER (
                    PARTITION BY conversation_id, round_id
                    ORDER BY created_at, id
                ) AS rn
            FROM messages
            WHERE round_id IS NOT NULL
              AND is_round_canonical = TRUE
        )
        UPDATE messages AS m
        SET branch_parent_id = round_canonical.canonical_id
        FROM round_canonical
        WHERE m.conversation_id = round_canonical.conversation_id
          AND m.round_id = round_canonical.round_id
          AND round_canonical.rn = 1
          AND m.is_round_canonical = FALSE
          AND m.branch_parent_id IS NULL
    """)

    logger.info("Message branch parent migration complete")


async def init_message_history_index():
    """
    Create the composite index backing the conversation-history query
    (WHERE conversation_id = ? AND is_active = ? ORDER BY created_at).
    Without it, large conversations sort in memory on every history load.
    Idempotent; safe on every startup.
    """
    logger.info("Checking messages history index...")

    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    is_sqlite = dialect == "sqlite" or "sqlite" in conn.__class__.__name__.lower()

    if is_sqlite:
        _, tables = await conn.execute_query(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name = 'messages'
            """
        )
    else:
        _, tables = await conn.execute_query(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_name = 'messages' AND table_schema = 'public'
            """
        )
    if not tables:
        logger.info(
            "Messages table does not exist yet, skipping history index migration"
        )
        return

    if is_sqlite:
        _, indexes = await conn.execute_query(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'index'
              AND tbl_name = 'messages'
              AND name = 'idx_messages_conversation_active_created_at'
            """
        )
    else:
        _, indexes = await conn.execute_query(
            """
            SELECT indexname FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename = 'messages'
              AND indexname = 'idx_messages_conversation_active_created_at'
            """
        )
    if indexes:
        logger.info("Messages history index already exists")
        return

    await execute_startup_migration_query(
        conn,
        """
        CREATE INDEX idx_messages_conversation_active_created_at
        ON messages (conversation_id, is_active, created_at)
        """,
    )
    logger.info("Created messages history index")


async def init_agent_run_conversation_index() -> None:
    """Create the per-conversation run lookup index used by Chat history.

    ``external_conversation_ids`` asks for the earliest run per conversation
    and for runs missing ``submitted_at``. Without this index PostgreSQL scans
    the whole ``agent_runs`` heap, whose historical ``worker_payload`` churn
    makes the scan cost seconds even for a few hundred rows.

    This index is performance-only: its absence never changes authorization or
    results, so a failed concurrent build logs and retries on a later startup
    instead of aborting boot. An interrupted concurrent build leaves an invalid
    index behind; it is dropped before rebuilding.
    """
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        return
    try:
        await ensure_concurrent_index(
            conn,
            AGENT_RUN_CONVERSATION_INDEX,
            AGENT_RUN_CONVERSATION_INDEX_DDL,
        )
    except Exception:
        logger.warning(
            "Could not create %s; Chat history filtering keeps scanning "
            "agent_runs until it exists",
            AGENT_RUN_CONVERSATION_INDEX,
            exc_info=True,
        )


async def init_conversation_context_summary_columns() -> None:
    """Add persistent context summary columns to conversations."""
    logger.info("Initializing conversation context summary columns...")

    conn = Tortoise.get_connection("default")
    if "conversations" not in await _existing_tables(conn, "conversations"):
        # Fresh databases get these columns from schema generation, which runs
        # after this pre-generation pass.
        logger.info(
            "Conversations table does not exist yet, skipping context summary migration"
        )
        return
    await execute_startup_migration_query(
        conn,
        "ALTER TABLE conversations ADD COLUMN IF NOT EXISTS context_summary_text TEXT",
    )
    await execute_startup_migration_query(
        conn,
        "ALTER TABLE conversations "
        "ADD COLUMN IF NOT EXISTS context_summary_watermark_id UUID",
    )
    logger.info("Conversation context summary columns initialized")


async def init_conversation_memory_watermark_column() -> None:
    """Add memory extraction watermark column to conversations."""
    logger.info("Initializing conversation memory watermark column...")
    conn = Tortoise.get_connection("default")
    if "conversations" not in await _existing_tables(conn, "conversations"):
        logger.info(
            "Conversations table does not exist yet, skipping memory watermark migration"
        )
        return
    await execute_startup_migration_query(
        conn,
        "ALTER TABLE conversations "
        "ADD COLUMN IF NOT EXISTS memory_extracted_watermark_id UUID",
    )
    logger.info("Conversation memory watermark column initialized")


async def init_assets_tables() -> None:
    """Create durable Asset metadata and scoped reference tables."""
    logger.info("Initializing Asset tables...")
    conn = Tortoise.get_connection("default")

    existing = await _existing_tables(conn, "users", "teams", "messages")
    if not {"users", "teams", "messages"} <= existing:
        # Fresh databases get these tables from schema generation, which runs
        # after this pre-generation pass; creating them here would fail on the
        # missing foreign-key targets.
        logger.info(
            "Core tables are not created yet, deferring asset tables to schema generation"
        )
        return

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS assets (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID REFERENCES teams(id) ON DELETE CASCADE,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            parent_id UUID REFERENCES assets(id) ON DELETE SET NULL,
            storage_key VARCHAR(1000) NOT NULL UNIQUE,
            representation_key VARCHAR(200) UNIQUE,
            original_filename VARCHAR(500) NOT NULL,
            display_filename VARCHAR(500) NOT NULL,
            content_type VARCHAR(255) NOT NULL,
            size BIGINT NOT NULL CHECK (size >= 0),
            checksum VARCHAR(64) NOT NULL,
            source VARCHAR(32) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'available',
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            expires_at TIMESTAMPTZ,
            deleted_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_assets_team_status_created
        ON assets(team_id, status, created_at)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_assets_checksum ON assets(checksum)
    """)
    # Durable identity for private derived document representations. Existing
    # installations predate the column; ordinary Assets keep it NULL. Fresh
    # tables already declare the column UNIQUE above, so only older databases
    # need the additive DDL (avoiding a duplicate unique index).
    _, rows = await execute_startup_migration_query(
        conn,
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'assets'
          AND table_schema = 'public'
          AND column_name = 'representation_key'
        """,
    )
    if not rows:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE assets
            ADD COLUMN representation_key VARCHAR(200)
            """,
        )
    # Check the index independently: a startup that added the column but failed
    # while creating the index must retry it on the next run. Fresh tables
    # already have a UNIQUE constraint index covering the column.
    _, indexes = await execute_startup_migration_query(
        conn,
        """
        SELECT indexname FROM pg_indexes
        WHERE schemaname = 'public'
          AND tablename = 'assets'
          AND indexdef LIKE '%(representation_key)%'
        LIMIT 1
        """,
    )
    if not indexes:
        await execute_startup_migration_query(
            conn,
            """
            CREATE UNIQUE INDEX uq_assets_representation_key
            ON assets(representation_key)
            WHERE representation_key IS NOT NULL
            """,
        )
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS message_assets (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            message_id UUID NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            asset_id UUID NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            role VARCHAR(30) NOT NULL DEFAULT 'attachment',
            position INT NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(message_id, asset_id, role)
        )
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_message_assets_message_position
        ON message_assets(message_id, position, created_at)
    """)
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS asset_scope_refs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            scope_type VARCHAR(32) NOT NULL,
            scope_id UUID NOT NULL,
            asset_id UUID NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            ref VARCHAR(4) NOT NULL CHECK (ref ~ '^[0-9a-f]{4}$'),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(scope_type, scope_id, asset_id),
            UNIQUE(scope_type, scope_id, ref)
        )
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_asset_scope_refs_scope
        ON asset_scope_refs(scope_type, scope_id)
    """)
    # The column was sized from the longest enum value at table-creation time
    # ("workflow_run" = 12). Widening is metadata-only in PostgreSQL, so adding
    # enum members never needs a manual migration. Only issue the ALTER when
    # the column is still narrow: it takes ACCESS EXCLUSIVE and runs on every
    # startup otherwise.
    _, col_info = await execute_startup_migration_query(
        conn,
        """
        SELECT character_maximum_length
        FROM information_schema.columns
        WHERE table_name = 'asset_scope_refs'
          AND table_schema = 'public'
          AND column_name = 'scope_type'
        """,
    )
    scope_type_width = col_info[0]["character_maximum_length"] if col_info else None
    if scope_type_width is not None and scope_type_width < 32:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE asset_scope_refs
                ALTER COLUMN scope_type TYPE VARCHAR(32)
            """,
        )
    logger.info("Asset table initialization complete")


async def init_colsland_project_icon_width() -> None:
    """Allow uploaded image URLs in existing project icons."""
    conn = Tortoise.get_connection("default")
    await execute_startup_migration_query(
        conn,
        """
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'projects'
                  AND column_name = 'icon' AND character_maximum_length = 50
            ) THEN
                ALTER TABLE projects ALTER COLUMN icon TYPE VARCHAR(500);
            END IF;
        END $$;
        """,
    )


async def init_colsland_project_custom_properties() -> None:
    """Add custom_properties JSONB column for flexible project metadata."""
    conn = Tortoise.get_connection("default")
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE projects
            ADD COLUMN IF NOT EXISTS custom_properties JSONB NOT NULL DEFAULT '[]'::jsonb
        """,
    )


async def init_colsland_trash_fields() -> None:
    """Add soft-delete columns for project folders and assets."""
    conn = Tortoise.get_connection("default")
    for table in ("project_asset_folders", "project_assets"):
        await execute_startup_migration_query(
            conn,
            f"""
            ALTER TABLE {table}
                ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ
            """,
        )
        await execute_startup_migration_query(
            conn,
            f"""
            ALTER TABLE {table}
                ADD COLUMN IF NOT EXISTS deleted_by_id UUID
                REFERENCES users(id) ON DELETE SET NULL
            """,
        )
    # Trashed folder names must not block creating a new folder with the same
    # name. Active-name uniqueness is enforced by the API instead.
    await execute_startup_migration_query(
        conn,
        """
        DO $$
        DECLARE constraint_name text;
        BEGIN
            FOR constraint_name IN
                SELECT conname
                FROM pg_constraint
                WHERE conrelid = 'project_asset_folders'::regclass
                  AND contype = 'u'
                  AND pg_get_constraintdef(oid) LIKE '%(project_id, parent_id, name)%'
            LOOP
                EXECUTE format(
                    'ALTER TABLE project_asset_folders DROP CONSTRAINT %I',
                    constraint_name
                );
            END LOOP;
        END $$;
        """,
    )
    logger.info("Colsland trash fields initialization complete")


async def init_colsland_document_folder_field() -> None:
    """Add the document folder link to existing Colsland project databases."""
    conn = Tortoise.get_connection("default")
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE project_documents
            ADD COLUMN IF NOT EXISTS folder_id UUID
            REFERENCES project_asset_folders(id) ON DELETE SET NULL
        """,
    )
    logger.info("Colsland document folder column initialization complete")


async def init_colsland_history_fields() -> None:
    """Add operation-log attribution columns for existing Colsland databases.

    Checkpoint, named-version, client-binding, update-actor and operation-group
    tables are created by Tortoise's schema generation; only columns on the
    pre-existing update table need ALTERs. Schema generation runs before this
    function, so a new column must not be referenced by a Meta index here: the
    column does not exist on an upgraded database yet.
    """
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info("Skipping Colsland history migration for non-PostgreSQL database")
        return
    required_tables = {
        "project_document_y_updates",
        "project_document_operation_groups",
        "project_document_checkpoints",
        "project_document_update_archives",
    }
    existing = await _existing_tables(conn, *required_tables)
    missing_tables = required_tables - existing
    if missing_tables:
        # This runs after generate_schemas; a missing model table means schema
        # generation did not complete and continuing would hide a broken
        # migration.
        raise RuntimeError(
            "Colsland history migration requires generated tables: "
            + ", ".join(sorted(missing_tables))
        )
    statements = (
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS author_id UUID
            REFERENCES users(id) ON DELETE SET NULL
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS client_id BIGINT
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS byte_size INTEGER NOT NULL DEFAULT 0
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS source VARCHAR(32)
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS client_ids JSONB NOT NULL DEFAULT '[]'::jsonb
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS update_hash VARCHAR(64)
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS operation_id UUID
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS operation_conflict BOOLEAN NOT NULL DEFAULT false
        """,
        """
        ALTER TABLE project_document_y_updates
            ADD COLUMN IF NOT EXISTS operation_group_id UUID
        """,
        """
        ALTER TABLE project_document_operation_groups
            ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ
        """,
        """
        ALTER TABLE project_document_operation_groups
            ADD COLUMN IF NOT EXISTS ended_update_id BIGINT
        """,
        """
        ALTER TABLE project_document_checkpoints
            ADD COLUMN IF NOT EXISTS editor_ids JSONB NOT NULL DEFAULT '[]'::jsonb
        """,
        """
        ALTER TABLE project_document_update_archives
            ADD COLUMN IF NOT EXISTS row_count INTEGER
        """,
    )
    for statement in statements:
        await execute_startup_migration_query(conn, statement)

    # Both indexes serve the same history log. They are required: without them
    # per-group lookups scan the whole document log, so a failure is fatal and
    # the revision retries on the next startup.
    await execute_startup_migration_query(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_project_y_updates_document_hash
            ON project_document_y_updates (document_id, update_hash)
            WHERE update_hash IS NOT NULL
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_project_y_updates_document_group
            ON project_document_y_updates (document_id, operation_group_id, id)
            WHERE operation_group_id IS NOT NULL
        """,
    )
    logger.info("Colsland history fields initialization complete")
    await init_colsland_mention_event_fields()
    await init_colsland_agent_task_fields()


async def init_colsland_todo_personal_scope() -> None:
    """Allow team-less personal todos and detach project-less tasks.

    A task with no project is personal: it belongs to its creator and must
    not remain visible to a team admin through a stale team binding. This
    upgrade keeps every row, subtask and status event; it only makes the team
    column nullable and clears the binding on project-less rows. Project
    bound tasks keep their team. Both statements are idempotent, so a restart
    or a concurrent bootstrap cannot corrupt the data.
    """
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info(
            "Skipping Colsland todo personal scope migration for non-PostgreSQL database"
        )
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE todos
            ALTER COLUMN team_id DROP NOT NULL
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        UPDATE todos
        SET team_id = NULL
        WHERE project_id IS NULL AND team_id IS NOT NULL
        """,
    )
    logger.info("Colsland todo personal scope initialization complete")


async def init_colsland_todo_optional_assignee() -> None:
    """Allow unassigned todos without rewriting existing assignments.

    The creator owns a task and the assignee is optional, so the API no longer
    requires an assignee at creation. This upgrade only drops the column's NOT
    NULL constraint: every existing assignee is preserved exactly, including
    personal tasks that were implicitly assigned to their creator. An older
    release that assumes a non-null assignee must not be rolled back onto this
    schema without restoring or backfilling those values.
    """
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info(
            "Skipping Colsland todo optional assignee migration for "
            "non-PostgreSQL database"
        )
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE todos
            ALTER COLUMN assignee_id DROP NOT NULL
        """,
    )
    logger.info("Colsland todo optional assignee initialization complete")


async def init_colsland_bot_fields() -> None:
    """Allow team-less Colsland Bot agents and add the marker column.

    Existing agent rows stay team-bound with ``is_colsland_bot = FALSE``.
    Dropping NOT NULL on ``agents.team_id`` and adding ``is_colsland_bot`` are
    both idempotent so restarts and concurrent bootstraps are safe.
    """
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info(
            "Skipping Colsland bot agent fields migration for non-PostgreSQL database"
        )
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
            ALTER COLUMN team_id DROP NOT NULL
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
            ADD COLUMN IF NOT EXISTS is_colsland_bot BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_agents_is_colsland_bot
            ON agents (is_colsland_bot)
        """,
    )
    logger.info("Colsland bot agent fields initialization complete")


async def enable_colsland_bot_memory_and_attachments() -> None:
    """Turn on long-term memory and attachment uploads for existing Colsland Bots.

    Idempotent across restarts and concurrent startups. Only touches managed
    personal Bot rows (``is_colsland_bot = TRUE``).
    """
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    sql = """
        UPDATE agents
        SET enable_memory = TRUE,
            enable_attachments = TRUE
        WHERE is_colsland_bot = TRUE
          AND (enable_memory = FALSE OR enable_attachments = FALSE)
    """
    if dialect == "postgres":
        await execute_startup_migration_query(conn, sql)
    else:
        await conn.execute_query(sql)
    logger.info("Colsland bot memory and attachment backfill complete")


async def init_colsland_mention_event_fields() -> None:
    """Backfill additive schema for the document mention delivery queue.

    ``Tortoise.generate_schemas()`` creates the table on a fresh database but
    never alters an existing one, so upgraded deployments need the new delivery
    statements, uniqueness guards and due/lease indexes added explicitly. Every
    statement is additive and isolated: one locked or absent table must not
    skip the rest, and no statement drops data.

    The barrier/release columns are nullable additions and the release marker
    keeps ``status='pending'``. A worker from the previous release therefore
    keeps claiming released rows instead of stranding them behind an unknown
    status. However such a worker still quotes the insertion-time excerpt and
    does not re-check the latest body, so the new delivery semantics are only
    guaranteed once every worker runs this release. Publish document mentions
    with a full stop-and-restart rather than a rolling update.
    """
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info(
            "Skipping Colsland mention event migration for non-PostgreSQL database"
        )
        return
    if "project_document_mention_events" not in await _existing_tables(
        conn, "project_document_mention_events"
    ):
        raise RuntimeError(
            "Colsland mention event migration requires the generated "
            "project_document_mention_events table"
        )
    statements = (
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS document_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS project_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS team_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS mention_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS operation_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS operation_group_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS update_hash VARCHAR(64)
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS excerpt VARCHAR(280)
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS barrier_update_id BIGINT
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS barrier_at TIMESTAMPTZ
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS release_requested_at TIMESTAMPTZ
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS actor_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS recipient_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS through_update_id BIGINT
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'pending'
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS notification_id UUID
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        """,
        """
        ALTER TABLE project_document_mention_events
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        """,
    )
    for statement in statements:
        await execute_startup_migration_query(conn, statement)

    # A partially rolled-out table may have nullable delivery columns; the
    # queue query requires non-null state.
    for statement in (
        """
        UPDATE project_document_mention_events
            SET status = 'pending'
            WHERE status IS NULL
        """,
        """
        UPDATE project_document_mention_events
            SET attempts = 0
            WHERE attempts IS NULL
        """,
        """
        UPDATE project_document_mention_events
            SET next_attempt_at = NOW()
            WHERE next_attempt_at IS NULL
        """,
    ):
        await execute_startup_migration_query(conn, statement)

    indexes = (
        # Uniqueness is the durable idempotency boundary for delivery. The
        # generated table already has these constraints; upgraded tables need
        # explicit unique indexes.
        """
        CREATE UNIQUE INDEX IF NOT EXISTS
            uidx_project_document_mention_events_document_mention
            ON project_document_mention_events (document_id, mention_id)
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS
            uidx_project_document_mention_events_document_operation
            ON project_document_mention_events (document_id, operation_id)
        """,
        """
        CREATE INDEX IF NOT EXISTS
            idx_project_document_mention_events_status_due
            ON project_document_mention_events (status, next_attempt_at)
        """,
        """
        CREATE INDEX IF NOT EXISTS
            idx_project_document_mention_events_status_lease
            ON project_document_mention_events (status, lease_expires_at)
        """,
    )
    for statement in indexes:
        await execute_startup_migration_query(conn, statement)


async def init_colsland_agent_task_fields() -> None:
    """Backfill additive schema for document agent task follow-ups."""
    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    if dialect != "postgres":
        logger.info(
            "Skipping Colsland agent task migration for non-PostgreSQL database"
        )
        return
    if "project_document_agent_tasks" not in await _existing_tables(
        conn, "project_document_agent_tasks"
    ):
        raise RuntimeError(
            "Colsland agent task migration requires the generated "
            "project_document_agent_tasks table"
        )
    statement = """
        ALTER TABLE project_document_agent_tasks
            ADD COLUMN IF NOT EXISTS parent_task_id UUID
    """
    await execute_startup_migration_query(conn, statement)
    logger.info("Colsland mention event fields initialization complete")


async def init_im_rich_media_columns() -> None:
    """Add the IM attachment reference column and normalize message types.

    Must run after Tortoise.generate_schemas() so im_messages exists on fresh
    databases; generate_schemas does not ALTER existing tables. Legacy rows
    written while images had their own message type are folded into the single
    attachment type, since rendering now follows Asset.content_type.
    """
    conn = Tortoise.get_connection("default")
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE im_messages
            ADD COLUMN IF NOT EXISTS asset_id UUID
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        UPDATE im_messages SET msg_type = 'file' WHERE msg_type = 'image'
        """,
    )
    logger.info("IM rich-media columns initialization complete")


async def init_permission_is_system_field():
    """
    Add is_system field to permissions table if it doesn't exist.
    This handles the migration for the system permission protection feature.
    Must be called BEFORE Tortoise.generate_schemas() to avoid schema mismatch.
    """
    logger.info("Checking permission is_system field...")

    conn = Tortoise.get_connection("default")

    # Check if permissions table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'permissions' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Permissions table does not exist yet, skipping is_system migration"
        )
        return

    # Check if is_system column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'permissions' AND column_name = 'is_system'
    """)

    if not rows:
        logger.info("Adding is_system column to permissions table...")
        try:
            await conn.execute_query("""
                ALTER TABLE permissions
                ADD COLUMN is_system BOOLEAN NOT NULL DEFAULT TRUE
            """)
            logger.info("Added is_system column to permissions table")
        except Exception as e:
            logger.error(f"Could not add is_system column: {e}")
            raise
    else:
        logger.info("is_system column already exists")

    logger.info("Permission is_system migration complete")


async def init_agent_run_fields():
    """Add durable worker and user-interaction fields to AgentRun."""
    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agent_runs' AND table_schema = 'public'
        """
    )
    if not tables:
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agent_runs
            ADD COLUMN IF NOT EXISTS worker_payload JSONB,
            ADD COLUMN IF NOT EXISTS pending_tool_call_id VARCHAR(200),
            ADD COLUMN IF NOT EXISTS pending_tool_name VARCHAR(200),
            ADD COLUMN IF NOT EXISTS pending_tool_input JSONB,
            ADD COLUMN IF NOT EXISTS pending_tool_round_id UUID,
            ADD COLUMN IF NOT EXISTS pending_tool_round_index INTEGER,
            ADD COLUMN IF NOT EXISTS pending_tool_iteration_index INTEGER,
            ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS message_started_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS first_token_ms INTEGER
        """,
    )


async def init_agent_run_event_log_fields():
    """Add the stable event epoch and worker generation to durable runs."""
    conn = Tortoise.get_connection("default")
    dialect = conn.capabilities.dialect
    if dialect == "sqlite":
        _, tables = await conn.execute_query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='agent_runs'"
        )
        if not tables:
            return
        _, columns = await conn.execute_query("PRAGMA table_info(agent_runs)")
        existing = {row["name"] for row in columns}
        statements = (
            ("stream_epoch", "TEXT"),
            ("stream_sequence", "BIGINT NOT NULL DEFAULT 0"),
            ("worker_generation", "BIGINT NOT NULL DEFAULT 0"),
            ("active_projection", "JSON"),
        )
        for column, definition in statements:
            if column not in existing:
                await conn.execute_query(
                    f"ALTER TABLE agent_runs ADD COLUMN {column} {definition}"
                )
        await conn.execute_query(
            "UPDATE agent_runs SET stream_epoch = lower(hex(randomblob(16))) "
            "WHERE stream_epoch IS NULL"
        )
        return
    if dialect != "postgres":
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agent_runs
            ADD COLUMN IF NOT EXISTS stream_epoch UUID,
            ADD COLUMN IF NOT EXISTS stream_sequence BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS worker_generation BIGINT NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS active_projection JSONB
        """,
    )
    await conn.execute_query(
        "UPDATE agent_runs SET stream_epoch = gen_random_uuid() WHERE stream_epoch IS NULL"
    )
    await conn.execute_query(
        "ALTER TABLE agent_runs ALTER COLUMN stream_epoch SET DEFAULT gen_random_uuid()"
    )
    await conn.execute_query(
        "ALTER TABLE agent_runs ALTER COLUMN stream_epoch SET NOT NULL"
    )
    await conn.execute_query(
        """
        CREATE TABLE IF NOT EXISTS agent_run_events (
            run_id UUID NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
            sequence BIGINT NOT NULL,
            stream_epoch UUID NOT NULL,
            event_type VARCHAR(64) NOT NULL,
            envelope JSONB NOT NULL DEFAULT '{}'::jsonb,
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (run_id, sequence)
        )
        """
    )
    await conn.execute_query(
        "CREATE INDEX IF NOT EXISTS idx_agent_run_events_created_at "
        "ON agent_run_events (created_at)"
    )


async def init_observability_tool_payload_table() -> None:
    """Create the on-demand tool payload table on existing installations."""
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        return
    await conn.execute_query(
        """
        CREATE TABLE IF NOT EXISTS observability_tool_payloads (
            id UUID PRIMARY KEY,
            run_id UUID NOT NULL,
            conversation_id UUID,
            tool_call_id VARCHAR(100) NOT NULL,
            tool_name VARCHAR(100) NOT NULL,
            display_text TEXT,
            model_text TEXT,
            display_bytes INTEGER NOT NULL DEFAULT 0,
            model_bytes INTEGER NOT NULL DEFAULT 0,
            model_sha256 VARCHAR(64),
            renderer VARCHAR(64),
            eof BOOLEAN,
            has_cursor BOOLEAN NOT NULL DEFAULT FALSE,
            partial BOOLEAN NOT NULL DEFAULT FALSE,
            error VARCHAR(200),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (run_id, tool_call_id)
        )
        """
    )
    await conn.execute_query(
        """
        CREATE INDEX IF NOT EXISTS idx_observability_tool_payloads_run_created
        ON observability_tool_payloads (run_id, created_at)
        """
    )


async def init_observability_trajectory_table() -> None:
    """Create the bounded execution-trajectory table on existing installs."""
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        return
    await conn.execute_query(
        """
        CREATE TABLE IF NOT EXISTS observability_trajectory_entries (
            id UUID PRIMARY KEY,
            run_id UUID NOT NULL,
            conversation_id UUID,
            parent_id UUID,
            sequence BIGINT NOT NULL,
            kind VARCHAR(32) NOT NULL,
            name VARCHAR(200) NOT NULL,
            status VARCHAR(32) NOT NULL,
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            duration_ms INTEGER,
            model VARCHAR(200),
            token_usage JSONB,
            tool_call_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            payload_state VARCHAR(16) NOT NULL DEFAULT 'unrecorded',
            preview VARCHAR(300),
            input_text TEXT,
            output_text TEXT,
            input_bytes INTEGER NOT NULL DEFAULT 0,
            output_bytes INTEGER NOT NULL DEFAULT 0,
            partial BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    await conn.execute_query(
        """
        CREATE INDEX IF NOT EXISTS idx_observability_trajectory_run_sequence
        ON observability_trajectory_entries (run_id, sequence)
        """
    )
    await conn.execute_query(
        """
        CREATE INDEX IF NOT EXISTS idx_observability_trajectory_created
        ON observability_trajectory_entries (created_at)
        """
    )


async def init_observability_run_fields():
    """Add diagnostics fields required by existing run-summary tables."""
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        return
    _, tables = await conn.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'observability_runs' AND table_schema = 'public'
        """
    )
    if not tables:
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE observability_runs
            ADD COLUMN IF NOT EXISTS model_name VARCHAR(200),
            ADD COLUMN IF NOT EXISTS message_started_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS dependency_metrics JSONB NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN IF NOT EXISTS dependency_metrics_truncated BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )


async def init_observability_run_error_index():
    """Add the diagnostics error filter index on existing observability tables."""
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        return
    _, tables = await conn.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'observability_runs' AND table_schema = 'public'
        """
    )
    if not tables:
        return
    _, indexes = await conn.execute_query(
        """
        SELECT indexname FROM pg_indexes
        WHERE schemaname = 'public' AND tablename = 'observability_runs'
          AND indexdef LIKE '%(error_category, submitted_at, id)%'
        LIMIT 1
        """
    )
    if indexes:
        return
    await execute_startup_migration_query(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_observability_runs_error_category_submitted
        ON observability_runs (error_category, submitted_at, id)
        """,
    )


async def init_agent_user_input_request():
    """Add the Agent ask_user enablement field when upgrading an existing database."""
    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
        """
    )
    if not tables:
        return

    _, rows = await conn.execute_query(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agents' AND column_name = 'enable_user_input_request'
        """
    )
    if not rows:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE agents
            ADD COLUMN enable_user_input_request BOOLEAN NOT NULL DEFAULT FALSE
            """,
        )


async def init_skills_table():
    """Initialize package-backed Agent Skills tables."""
    logger.info("Initializing skills table...")

    conn = Tortoise.get_connection("default")

    if not {"users", "teams"} <= await _existing_tables(conn, "users", "teams"):
        logger.info(
            "Core tables are not created yet, deferring skills tables to schema generation"
        )
        return

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS skills (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID REFERENCES teams(id) ON DELETE CASCADE,
            name VARCHAR(100) NOT NULL,
            display_name VARCHAR(100) NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            icon VARCHAR(100),
            category VARCHAR(20) NOT NULL DEFAULT 'other',
            version VARCHAR(50) NOT NULL DEFAULT '1.0.0',
            source_type VARCHAR(20) NOT NULL DEFAULT 'legacy',
            source_uri TEXT,
            source_ref VARCHAR(255),
            source_subdir VARCHAR(500),
            package_path VARCHAR(500),
            package_storage_path VARCHAR(1000),
            package_hash VARCHAR(128),
            package_manifest JSONB NOT NULL DEFAULT '{}'::jsonb,
            skill_md TEXT NOT NULL DEFAULT '',
            instructions TEXT NOT NULL DEFAULT '',
            frontmatter JSONB NOT NULL DEFAULT '{}'::jsonb,
            execution_config JSONB NOT NULL DEFAULT '{}'::jsonb,
            import_warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
            input_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
            skill_spec JSONB NOT NULL DEFAULT '{}'::jsonb,
            config_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
            default_config JSONB NOT NULL DEFAULT '{}'::jsonb,
            is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(team_id, name)
        )
    """)

    await conn.execute_query("""
        ALTER TABLE skills
            ADD COLUMN IF NOT EXISTS source_type VARCHAR(20) NOT NULL DEFAULT 'legacy',
            ADD COLUMN IF NOT EXISTS source_uri TEXT,
            ADD COLUMN IF NOT EXISTS source_ref VARCHAR(255),
            ADD COLUMN IF NOT EXISTS source_subdir VARCHAR(500),
            ADD COLUMN IF NOT EXISTS package_path VARCHAR(500),
            ADD COLUMN IF NOT EXISTS package_storage_path VARCHAR(1000),
            ADD COLUMN IF NOT EXISTS package_hash VARCHAR(128),
            ADD COLUMN IF NOT EXISTS package_manifest JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS skill_md TEXT NOT NULL DEFAULT '',
            ADD COLUMN IF NOT EXISTS instructions TEXT NOT NULL DEFAULT '',
            ADD COLUMN IF NOT EXISTS frontmatter JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS execution_config JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS import_warnings JSONB NOT NULL DEFAULT '[]'::jsonb
    """)

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS skill_import_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID REFERENCES teams(id) ON DELETE CASCADE,
            source_type VARCHAR(20) NOT NULL,
            source_uri TEXT,
            source_ref VARCHAR(255),
            source_subdir VARCHAR(500),
            status VARCHAR(20) NOT NULL DEFAULT 'previewed',
            preview JSONB NOT NULL DEFAULT '{}'::jsonb,
            temp_storage_path VARCHAR(1000),
            expires_at TIMESTAMPTZ NOT NULL,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    await _execute_ddl(
        conn,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_skills_system_name
        ON skills(name)
        WHERE team_id IS NULL;
        CREATE INDEX IF NOT EXISTS idx_skills_team_id ON skills(team_id);
        CREATE INDEX IF NOT EXISTS idx_skills_created_by ON skills(created_by_id);
        CREATE INDEX IF NOT EXISTS idx_skills_enabled ON skills(is_enabled);
        CREATE INDEX IF NOT EXISTS idx_skills_source_type ON skills(source_type);
        CREATE INDEX IF NOT EXISTS idx_skill_import_sessions_team_id ON skill_import_sessions(team_id);
        CREATE INDEX IF NOT EXISTS idx_skill_import_sessions_status ON skill_import_sessions(status);
        CREATE INDEX IF NOT EXISTS idx_skill_import_sessions_expires_at ON skill_import_sessions(expires_at);
    """,
    )

    logger.info("skills table initialization complete")


async def init_tool_shares_table():
    """
    Initialize tool_shares table for cross-team tool sharing feature.
    This handles the migration for the new tool sharing functionality.
    """
    logger.info("Initializing tool_shares table...")

    conn = Tortoise.get_connection("default")

    # Always run the IF NOT EXISTS group: a previous startup may have created
    # the table and then failed before creating its indexes.
    logger.info("Ensuring tool_shares table...")

    # Create tool_shares table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS tool_shares (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tool_id UUID NOT NULL REFERENCES tools(id) ON DELETE CASCADE,
            shared_with_team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            permission VARCHAR(20) NOT NULL DEFAULT 'read_only',
            shared_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            shared_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(tool_id, shared_with_team_id)
        )
    """)
    logger.info("Created tool_shares table")

    # Create indexes for better query performance
    await _execute_ddl(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_tool_shares_tool_id ON tool_shares(tool_id);
        CREATE INDEX IF NOT EXISTS idx_tool_shares_team_id ON tool_shares(shared_with_team_id);
        CREATE INDEX IF NOT EXISTS idx_tool_shares_shared_by ON tool_shares(shared_by_id);
    """,
    )
    logger.info("Created tool_shares indexes")

    logger.info("tool_shares table initialization complete")


async def init_knowledge_base_shares_table():
    """
    Initialize knowledge_base_shares table for cross-team knowledge base sharing feature.
    This handles the migration for the new knowledge base sharing functionality.
    """
    logger.info("Initializing knowledge_base_shares table...")

    conn = Tortoise.get_connection("default")

    # Always run the IF NOT EXISTS group: a previous startup may have created
    # the table and then failed before creating its indexes.
    logger.info("Ensuring knowledge_base_shares table...")

    # Create knowledge_base_shares table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS knowledge_base_shares (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
            shared_with_team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            permission VARCHAR(20) NOT NULL DEFAULT 'read_only',
            shared_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            shared_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(knowledge_base_id, shared_with_team_id)
        )
    """)
    logger.info("Created knowledge_base_shares table")

    # Create indexes for better query performance
    await _execute_ddl(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_kb_shares_kb_id ON knowledge_base_shares(knowledge_base_id);
        CREATE INDEX IF NOT EXISTS idx_kb_shares_team_id ON knowledge_base_shares(shared_with_team_id);
        CREATE INDEX IF NOT EXISTS idx_kb_shares_shared_by ON knowledge_base_shares(shared_by_id);
    """,
    )
    logger.info("Created knowledge_base_shares indexes")

    logger.info("knowledge_base_shares table initialization complete")


async def init_notification_tables():
    """
    Initialize notification tables if they don't exist.
    This handles the migration for the notification center feature.
    """
    logger.info("Initializing notification tables...")

    conn = Tortoise.get_connection("default")

    # Always run the IF NOT EXISTS groups. Skipping when the notifications
    # table exists would strand missing read/audit tables or indexes after a
    # partially failed previous startup.
    logger.info("Ensuring notification tables...")

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS notifications (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            scope VARCHAR(20) NOT NULL,
            team_id UUID REFERENCES teams(id) ON DELETE CASCADE,
            user_id UUID REFERENCES users(id) ON DELETE CASCADE,
            type VARCHAR(100) NOT NULL,
            source VARCHAR(20) NOT NULL,
            title VARCHAR(255) NOT NULL,
            content TEXT NOT NULL,
            level VARCHAR(20) NOT NULL,
            data JSONB,
            link_url VARCHAR(500),
            status VARCHAR(20) NOT NULL DEFAULT 'active',
            expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS notification_reads (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            notification_id UUID NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            read_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(notification_id, user_id)
        )
    """)

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS notification_audits (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            notification_id UUID NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
            user_id UUID REFERENCES users(id) ON DELETE SET NULL,
            action VARCHAR(20) NOT NULL,
            meta JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)

    await _execute_ddl(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_notifications_scope_created_at
            ON notifications(scope, created_at);
        CREATE INDEX IF NOT EXISTS idx_notifications_team_id_created_at
            ON notifications(team_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_notifications_user_id_created_at
            ON notifications(user_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_notifications_type_created_at
            ON notifications(type, created_at);

        CREATE INDEX IF NOT EXISTS idx_notification_reads_user_id_read_at
            ON notification_reads(user_id, read_at);
        CREATE INDEX IF NOT EXISTS idx_notification_reads_notification_id_user_id
            ON notification_reads(notification_id, user_id);

        CREATE INDEX IF NOT EXISTS idx_notification_audits_notification_id_created_at
            ON notification_audits(notification_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_notification_audits_user_id_created_at
            ON notification_audits(user_id, created_at);
    """,
    )

    logger.info("Ensuring notification_deliveries table...")

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS notification_deliveries (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            notification_id UUID NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
            channel VARCHAR(20) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            task_id VARCHAR(100),
            error_message TEXT,
            retry_count INT NOT NULL DEFAULT 0,
            sent_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(notification_id, channel)
        )
    """)

    await _execute_ddl(
        conn,
        """
        CREATE INDEX IF NOT EXISTS idx_notification_deliveries_notification_channel
            ON notification_deliveries(notification_id, channel);
        CREATE INDEX IF NOT EXISTS idx_notification_deliveries_status_created
            ON notification_deliveries(status, created_at);
    """,
    )

    logger.info("Notification tables initialization complete")


async def fix_cascade_delete_policies():
    """
    Fix CASCADE delete policies to SET NULL for better data preservation.
    This migration updates foreign key constraints to prevent data loss when users are deleted.
    """
    logger.info("Fixing CASCADE delete policies...")

    conn = Tortoise.get_connection("default")
    existing = await _existing_tables(
        conn,
        "users",
        "agents",
        "workflows",
        "tools",
        "tool_shares",
        "workflow_runs",
        "conversations",
        "teams",
    )
    if not {"users", "agents"} <= existing:
        # A fresh database reaches schema generation after this migration;
        # generate_schemas creates the tables with the correct constraints.
        logger.info(
            "Core tables are not created yet, skipping CASCADE policy migration"
        )
        return

    try:
        await conn.execute_query(
            f"SET lock_timeout = '{STARTUP_MIGRATION_LOCK_TIMEOUT}'"
        )
        # 1. Fix Agent.created_by: CASCADE -> SET NULL
        logger.info("Fixing agents.created_by_id foreign key...")
        await conn.execute_query("""
            DO $$
            BEGIN
                ALTER TABLE agents
                DROP CONSTRAINT IF EXISTS agents_created_by_id_fkey;
                ALTER TABLE agents
                ADD CONSTRAINT agents_created_by_id_fkey
                FOREIGN KEY (created_by_id) REFERENCES users(id) ON DELETE SET NULL;
            END $$;
        """)
        logger.info("Fixed agents.created_by_id")

        # 2. Fix Workflow.created_by: CASCADE -> SET NULL
        if "workflows" in existing:
            logger.info("Fixing workflows.created_by_id foreign key...")
            await conn.execute_query("""
                DO $$
                BEGIN
                    ALTER TABLE workflows
                    DROP CONSTRAINT IF EXISTS workflows_created_by_id_fkey;
                    ALTER TABLE workflows
                    ADD CONSTRAINT workflows_created_by_id_fkey
                    FOREIGN KEY (created_by_id) REFERENCES users(id) ON DELETE SET NULL;
                END $$;
            """)
            logger.info("Fixed workflows.created_by_id")

        # 3. Fix Tool.created_by: CASCADE -> SET NULL
        if "tools" in existing:
            logger.info("Fixing tools.created_by_id foreign key...")
            await conn.execute_query("""
                DO $$
                BEGIN
                    ALTER TABLE tools
                    DROP CONSTRAINT IF EXISTS tools_created_by_id_fkey;
                    ALTER TABLE tools
                    ADD CONSTRAINT tools_created_by_id_fkey
                    FOREIGN KEY (created_by_id) REFERENCES users(id) ON DELETE SET NULL;
                END $$;
            """)
            logger.info("Fixed tools.created_by_id")

        # 4. Fix ToolShare.shared_by: CASCADE -> SET NULL
        if "tool_shares" in existing:
            logger.info("Fixing tool_shares.shared_by_id foreign key...")
            await conn.execute_query("""
                DO $$
                BEGIN
                    ALTER TABLE tool_shares
                    DROP CONSTRAINT IF EXISTS tool_shares_shared_by_id_fkey;
                    ALTER TABLE tool_shares
                    ADD CONSTRAINT tool_shares_shared_by_id_fkey
                    FOREIGN KEY (shared_by_id) REFERENCES users(id) ON DELETE SET NULL;
                END $$;
            """)
            logger.info("Fixed tool_shares.shared_by_id")

        # 5. Fix WorkflowRun.workflow: CASCADE -> SET NULL
        if {"workflow_runs", "workflows"} <= existing:
            logger.info("Fixing workflow_runs.workflow_id foreign key...")
            await conn.execute_query("""
                DO $$
                BEGIN
                    ALTER TABLE workflow_runs
                    DROP CONSTRAINT IF EXISTS workflow_runs_workflow_id_fkey;
                    ALTER TABLE workflow_runs
                    ADD CONSTRAINT workflow_runs_workflow_id_fkey
                    FOREIGN KEY (workflow_id) REFERENCES workflows(id) ON DELETE SET NULL;
                END $$;
            """)
            logger.info("Fixed workflow_runs.workflow_id")

        # 6. Fix Conversation.agent: CASCADE -> SET NULL
        if "conversations" in existing:
            logger.info("Fixing conversations.agent_id foreign key...")
            await conn.execute_query("""
                DO $$
                BEGIN
                    ALTER TABLE conversations
                    DROP CONSTRAINT IF EXISTS conversations_agent_id_fkey;
                    ALTER TABLE conversations
                    ADD CONSTRAINT conversations_agent_id_fkey
                    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE SET NULL;
                END $$;
            """)
            logger.info("Fixed conversations.agent_id")

        # 7. Add soft delete fields to teams table
        if "teams" in existing:
            logger.info("Adding soft delete fields to teams table...")

            # Check if is_deleted column exists
            _, rows = await conn.execute_query("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'teams' AND column_name = 'is_deleted'
            """)

            if not rows:
                await conn.execute_query("""
                    ALTER TABLE teams
                    ADD COLUMN is_deleted BOOLEAN NOT NULL DEFAULT FALSE;
                """)
                logger.info("Added is_deleted column to teams")

            # Check if deleted_at column exists
            _, rows = await conn.execute_query("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'teams' AND column_name = 'deleted_at'
            """)

            if not rows:
                await conn.execute_query("""
                    ALTER TABLE teams
                    ADD COLUMN deleted_at TIMESTAMPTZ NULL;
                """)
                logger.info("Added deleted_at column to teams")

            # Check if deleted_by_id column exists
            _, rows = await conn.execute_query("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'teams' AND column_name = 'deleted_by_id'
            """)

            if not rows:
                await conn.execute_query("""
                    ALTER TABLE teams
                    ADD COLUMN deleted_by_id UUID NULL REFERENCES users(id) ON DELETE SET NULL;
                """)
                logger.info("Added deleted_by_id column to teams")

        # 8. Add cumulative statistics fields
        logger.info("Adding cumulative statistics fields...")

        # Add total_tokens to agents table
        _, rows = await conn.execute_query("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'agents' AND column_name = 'total_tokens'
        """)

        if not rows:
            await conn.execute_query("""
                ALTER TABLE agents
                ADD COLUMN total_tokens BIGINT NOT NULL DEFAULT 0;
            """)
            logger.info("Added total_tokens column to agents")

        # Add total_tokens to workflows table
        if "workflows" in existing:
            _, rows = await conn.execute_query("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'workflows' AND column_name = 'total_tokens'
            """)

            if not rows:
                await conn.execute_query("""
                    ALTER TABLE workflows
                    ADD COLUMN total_tokens BIGINT NOT NULL DEFAULT 0;
                """)
                logger.info("Added total_tokens column to workflows")

        # Add statistics fields to teams table
        if "teams" in existing:
            _, rows = await conn.execute_query("""
                SELECT column_name FROM information_schema.columns
                WHERE table_name = 'teams' AND column_name = 'total_conversations'
            """)

            if not rows:
                await conn.execute_query("""
                    ALTER TABLE teams
                    ADD COLUMN total_conversations INT NOT NULL DEFAULT 0,
                    ADD COLUMN total_messages INT NOT NULL DEFAULT 0,
                    ADD COLUMN total_tokens BIGINT NOT NULL DEFAULT 0;
                """)
                logger.info("Added statistics columns to teams")

        logger.info("CASCADE delete policies fixed successfully")

    finally:
        await conn.execute_query("RESET lock_timeout")


async def migrate_registration_settings_category():
    """
    Migrate registration settings from 'general' category to 'security' category.
    This ensures existing installations have the correct category for registration settings.
    """
    logger.info("Checking registration settings category...")

    from app.models.site_setting import SiteSetting

    # Settings that should be in 'security' category
    registration_keys = [
        "allow_registration",
        "require_approval",
        "email_verification",
        "allow_account_deletion",
    ]

    migrated_count = 0
    for key in registration_keys:
        setting = await SiteSetting.filter(key=key).first()
        if setting and setting.category == "general":
            setting.category = "security"
            await setting.save()
            migrated_count += 1
            logger.info(f"Migrated {key} from 'general' to 'security' category")

    if migrated_count > 0:
        logger.info(
            f"Migrated {migrated_count} registration settings to 'security' category"
        )
    else:
        logger.info("Registration settings already in correct category")


async def migrate_storage_settings_category():
    """
    Migrate audit log settings from 'audit' category to 'storage' category.
    This ensures existing installations have the correct category for storage settings.
    """
    logger.info("Checking storage settings category...")

    from app.models.site_setting import SiteSetting

    # Settings that should be in 'storage' category
    storage_keys = [
        "audit_log_retention_days",
        "audit_log_archive_path",
    ]

    migrated_count = 0
    for key in storage_keys:
        setting = await SiteSetting.filter(key=key).first()
        if setting and setting.category == "audit":
            setting.category = "storage"
            await setting.save()
            migrated_count += 1
            logger.info(f"Migrated {key} from 'audit' to 'storage' category")

    if migrated_count > 0:
        logger.info(f"Migrated {migrated_count} storage settings to 'storage' category")
    else:
        logger.info("Storage settings already in correct category")


async def init_memory_tables():
    """
    Initialize memory-related tables for user memory graph.
    This handles the migration for the memory feature.
    """
    logger.info("Initializing memory tables...")

    conn = Tortoise.get_connection("default")

    # Check if memory_entities table exists
    _, rows = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'memory_entities'
    """)

    if rows:
        logger.info("Memory tables already exist, checking for schema updates...")

        # Migrate embedding_model_id from UUID to VARCHAR(255)
        # Check current column type
        _, col_info = await conn.execute_query("""
            SELECT data_type FROM information_schema.columns
            WHERE table_name = 'memory_entities' AND column_name = 'embedding_model_id'
        """)

        if col_info and col_info[0]["data_type"] == "uuid":
            logger.info("Migrating embedding_model_id from UUID to VARCHAR(255)...")
            await conn.execute_query("""
                ALTER TABLE memory_entities
                ALTER COLUMN embedding_model_id TYPE VARCHAR(255)
                USING embedding_model_id::text
            """)
            logger.info("Successfully migrated embedding_model_id to VARCHAR(255)")

        # Add embedding_dimension if missing
        await conn.execute_query("""
            ALTER TABLE memory_entities
            ADD COLUMN IF NOT EXISTS embedding_dimension INT
        """)
        logger.info("Checked/added embedding_dimension to memory_entities")

    if "users" not in await _existing_tables(conn, "users"):
        if not rows:
            # Fresh databases get the memory tables from schema generation,
            # which runs after this pre-generation pass.
            logger.info(
                "Users table does not exist yet, skipping memory table creation"
            )
            return
        raise RuntimeError("memory_entities exists without the users table")
    # Always ensure the whole table/index group. A previous startup may have
    # created memory_entities and then failed before creating memory_relations
    # or the indexes; the IF NOT EXISTS statements below retry those pieces.
    logger.info("Creating memory tables...")

    # Create memory_entities table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS memory_entities (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name VARCHAR(255) NOT NULL,
            entity_type VARCHAR(20) NOT NULL,
            description TEXT,
            properties JSONB NOT NULL DEFAULT '{}',
            source_conversation_id UUID,
            source_message_id UUID,
            embedding_id VARCHAR(100),
            embedding_model_id VARCHAR(255),
            embedding_dimension INT,
            access_count INT NOT NULL DEFAULT 0,
            last_accessed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(user_id, name, entity_type)
        )
    """)
    logger.info("Created memory_entities table")

    # Create indexes for memory_entities
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_memory_entities_user_type
        ON memory_entities(user_id, entity_type)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_memory_entities_user_name
        ON memory_entities(user_id, name)
    """)
    logger.info("Created indexes for memory_entities")

    # Create memory_relations table
    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS memory_relations (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            source_entity_id UUID NOT NULL REFERENCES memory_entities(id) ON DELETE CASCADE,
            target_entity_id UUID NOT NULL REFERENCES memory_entities(id) ON DELETE CASCADE,
            relation_type VARCHAR(20) NOT NULL,
            description TEXT,
            properties JSONB NOT NULL DEFAULT '{}',
            source_conversation_id UUID,
            source_message_id UUID,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(user_id, source_entity_id, target_entity_id, relation_type)
        )
    """)
    logger.info("Created memory_relations table")

    # Create indexes for memory_relations
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_memory_relations_user_source
        ON memory_relations(user_id, source_entity_id)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_memory_relations_user_target
        ON memory_relations(user_id, target_entity_id)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_memory_relations_user_type
        ON memory_relations(user_id, relation_type)
    """)
    logger.info("Created indexes for memory_relations")

    logger.info("Memory tables initialization complete")


async def init_agent_hide_tool_calls_field():
    """Add hide_tool_calls field to agents table."""
    logger.info("Initializing agent hide_tool_calls field...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping hide_tool_calls migration"
        )
        return

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS hide_tool_calls BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )

    logger.info("Agent hide_tool_calls field added successfully")


async def init_agent_hide_message_actions_reasoning_fields():
    """Add hide_message_actions and hide_reasoning fields to agents table."""
    logger.info("Initializing agent hide_message_actions and hide_reasoning fields...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping hide_message_actions/hide_reasoning migration"
        )
        return

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS hide_message_actions BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS hide_reasoning BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )

    logger.info(
        "Agent hide_message_actions and hide_reasoning fields added successfully"
    )


async def init_agent_enable_citations_field():
    """Add the Agent citation preference column."""
    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)
    if not tables:
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS enable_citations BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )


async def init_agent_hide_artifact_list_field():
    """Add hide_artifact_list field to agents table."""
    logger.info("Initializing agent hide_artifact_list field...")

    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)
    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping hide_artifact_list migration"
        )
        return

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS hide_artifact_list BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )

    logger.info("Agent hide_artifact_list field added successfully")


async def init_tool_database_config():
    """Add the legacy database_config column.

    Database tools are builtin tools now; the column is retained only as the
    input of ``app.core.database_tool_migration`` (and for rollback safety).
    """
    logger.info("Initializing tool database_config field...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'tools' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Tools table does not exist yet, skipping database_config migration"
        )
        return

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE tools
        ADD COLUMN IF NOT EXISTS database_config JSONB NOT NULL DEFAULT '{}'::jsonb
        """,
    )

    logger.info("Tool database_config migration complete")


async def init_tool_type_field():
    """Widen tools.type column to support 'builtin' and future tool types."""
    logger.info("Initializing tool type field...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'tools' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("Tools table does not exist yet, skipping type migration")
        return

    # ToolType originally held only "custom" (6 chars) and "mcp" (3 chars), so
    # Tortoise sized the column to VARCHAR(6). Adding "builtin" (7 chars)
    # requires widening the column to at least VARCHAR(20) on existing databases.
    _, col_info = await conn.execute_query("""
        SELECT character_maximum_length
        FROM information_schema.columns
        WHERE table_name = 'tools'
          AND column_name = 'type'
          AND table_schema = 'public'
    """)
    if col_info and col_info[0]["character_maximum_length"] < 20:
        await execute_startup_migration_query(
            conn,
            """
            ALTER TABLE tools
            ALTER COLUMN type TYPE VARCHAR(20)
            """,
        )
        logger.info("Widened tools.type to VARCHAR(20)")

    logger.info("Tool type migration complete")


async def init_agent_memory_fields():
    """
    Add enable_memory and memory_config fields to agents table.
    """
    logger.info("Initializing agent memory fields...")

    conn = Tortoise.get_connection("default")

    # Check if enable_memory column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agents' AND column_name = 'enable_memory'
    """)

    if rows:
        logger.info("Agent memory fields already exist, skipping")
        return

    logger.info("Adding enable_memory and memory_config fields to agents table...")

    # Add enable_memory field
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS enable_memory BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )

    # Add memory_config field
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS memory_config JSONB NOT NULL DEFAULT '{}'
        """,
    )

    logger.info("Agent memory fields added successfully")


async def init_agent_media_generation_fields():
    """
    Add media generation module fields to agents table.
    """
    logger.info("Initializing agent media generation fields...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agents' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Agents table does not exist yet, skipping media generation migration"
        )
        return

    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS enable_image_generation BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS image_generation_config JSONB NOT NULL DEFAULT '{}'::jsonb
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS enable_video_generation BOOLEAN NOT NULL DEFAULT FALSE
        """,
    )
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE agents
        ADD COLUMN IF NOT EXISTS video_generation_config JSONB NOT NULL DEFAULT '{}'::jsonb
        """,
    )

    logger.info("Agent media generation fields added successfully")


async def init_password_expiration():
    """
    Add password expiration fields to users table and create password_history table.
    This handles the migration for the password expiration feature.
    """
    logger.info("Initializing password expiration...")

    conn = Tortoise.get_connection("default")

    # Check if users table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'users' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Users table does not exist yet, skipping password expiration migration"
        )
        return

    # Check if password_changed_at column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'users' AND column_name = 'password_changed_at'
    """)

    if not rows:
        logger.info("Adding password expiration fields to users table...")
        await conn.execute_query("""
            ALTER TABLE users
            ADD COLUMN password_changed_at TIMESTAMPTZ NULL,
            ADD COLUMN password_expires_at TIMESTAMPTZ NULL,
            ADD COLUMN force_password_change BOOLEAN NOT NULL DEFAULT FALSE,
            ADD COLUMN password_expiration_exempt BOOLEAN NOT NULL DEFAULT FALSE,
            ADD COLUMN password_expiration_notified_at TIMESTAMPTZ NULL
        """)
        logger.info("Added password expiration fields to users table")
    else:
        logger.info("Password expiration fields already exist")

    # Backfill outside the column-existence branch: if an earlier startup added
    # the columns but failed before this UPDATE, the next startup must retry it
    # instead of silently leaving password_changed_at NULL.
    await conn.execute_query("""
        UPDATE users
        SET password_changed_at = created_at
        WHERE password_changed_at IS NULL AND auth_source = 'local'
    """)
    logger.info("Initialized password_changed_at for existing users")

    # Check if password_history table exists
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'password_history' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("Creating password_history table...")
        await conn.execute_query("""
            CREATE TABLE IF NOT EXISTS password_history (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                hashed_password VARCHAR(255) NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        logger.info("Created password_history table")
    else:
        logger.info("password_history table already exists")

    # Create the index outside the table-existence branch so a startup that
    # created the table but failed here retries it on the next revision.
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_password_history_user_id
        ON password_history(user_id, created_at DESC)
    """)
    logger.info("password_history index ready")

    logger.info("Password expiration migration complete")


async def init_user_approval_status_field():
    """
    Add approval_status field to users table.
    This distinguishes pending approval users from manually inactive users.
    """
    logger.info("Initializing user approval_status field...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'users' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "Users table does not exist yet, skipping approval_status migration"
        )
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'users' AND column_name = 'approval_status'
    """)

    if not rows:
        logger.info("Adding approval_status field to users table...")
        try:
            await conn.execute_query("""
                ALTER TABLE users
                ADD COLUMN approval_status VARCHAR(20) NOT NULL DEFAULT 'approved'
            """)
            logger.info("Added approval_status field to users table")
        except Exception as e:
            logger.error(f"Could not add approval_status field: {e}")
            raise
    else:
        logger.info("approval_status field already exists")

    await conn.execute_query("""
        UPDATE users
        SET approval_status = 'approved'
        WHERE approval_status IS NULL OR approval_status = ''
    """)

    logger.info("User approval_status migration complete")


async def init_totp_fields():
    """
    Add TOTP (Two-Factor Authentication) fields to users table.
    This handles the migration for the TOTP 2FA feature.
    """
    logger.info("Initializing TOTP fields...")

    conn = Tortoise.get_connection("default")

    # Check if users table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'users' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("Users table does not exist yet, skipping TOTP migration")
        return

    # Check if totp_secret column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'users' AND column_name = 'totp_secret'
    """)

    if not rows:
        logger.info("Adding TOTP fields to users table...")
        try:
            await conn.execute_query("""
                ALTER TABLE users
                ADD COLUMN totp_secret VARCHAR(255) NULL,
                ADD COLUMN totp_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                ADD COLUMN totp_enabled_at TIMESTAMPTZ NULL,
                ADD COLUMN totp_backup_codes_hash TEXT NULL
            """)
            logger.info("Added TOTP fields to users table")
        except Exception as e:
            logger.error(f"Could not add TOTP fields: {e}")
            raise
    else:
        logger.info("TOTP fields already exist")

    logger.info("TOTP migration complete")


async def init_agent_kb_search_mode():
    """
    Add search_mode field to agent_knowledge_bases table.
    """
    logger.info("Initializing agent knowledge base search_mode field...")

    conn = Tortoise.get_connection("default")

    # Check if agent_knowledge_bases table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'agent_knowledge_bases' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "agent_knowledge_bases table does not exist yet, skipping search_mode migration"
        )
        return

    # Check if search_mode column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'agent_knowledge_bases' AND column_name = 'search_mode'
    """)

    if rows:
        logger.info("search_mode field already exists, skipping")
        return

    logger.info("Adding search_mode field to agent_knowledge_bases table...")

    # Add search_mode field with default value 'hybrid'
    await conn.execute_query("""
        ALTER TABLE agent_knowledge_bases
        ADD COLUMN IF NOT EXISTS search_mode VARCHAR(20) NOT NULL DEFAULT 'hybrid'
    """)

    logger.info("search_mode field added successfully")


async def init_chunk_status():
    """Add status and error_message fields to document_chunks table."""
    logger.info("Initializing chunk status fields...")

    conn = Tortoise.get_connection("default")

    # Check if document_chunks table exists first
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'document_chunks' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("document_chunks table does not exist yet, skipping migration")
        return

    # Check if status column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'document_chunks' AND column_name = 'status'
    """)

    if not rows:
        logger.info("Adding status field to document_chunks table...")
        # Default to 'embedded' for existing chunks (they were already processed)
        await conn.execute_query("""
            ALTER TABLE document_chunks
            ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'embedded'
        """)
        logger.info("status field added successfully")
    else:
        logger.info("status field already exists, skipping")

    # Retarget the default outside the column-existence branch: if an earlier
    # startup added the column but failed here, new chunks would otherwise keep
    # the legacy 'embedded' default forever.
    await conn.execute_query("""
        ALTER TABLE document_chunks
        ALTER COLUMN status SET DEFAULT 'pending'
    """)

    # Check if error_message column exists
    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'document_chunks' AND column_name = 'error_message'
    """)

    if not rows:
        logger.info("Adding error_message field to document_chunks table...")
        await conn.execute_query("""
            ALTER TABLE document_chunks
            ADD COLUMN IF NOT EXISTS error_message TEXT
        """)
        logger.info("error_message field added successfully")
    else:
        logger.info("error_message field already exists, skipping")

    logger.info("Chunk status migration complete")


async def init_workflow_run_page_config() -> None:
    """Add the workflow run-page presentation configuration field."""
    conn = Tortoise.get_connection("default")
    if "workflows" not in await _existing_tables(conn, "workflows"):
        # Fresh databases get the column from schema generation, which runs
        # later in the bootstrap sequence.
        logger.info(
            "Workflows table does not exist yet, skipping run_page_config migration"
        )
        return
    await execute_startup_migration_query(
        conn,
        """
        ALTER TABLE workflows
            ADD COLUMN IF NOT EXISTS run_page_config JSONB NOT NULL
            DEFAULT '{"presentation_mode": "simple"}'::jsonb
        """,
    )
    logger.info("Workflow run_page_config migration complete")


async def init_embed_config():
    """Add embed_config field to agents and workflows tables."""
    logger.info("Initializing embed_config fields...")

    conn = Tortoise.get_connection("default")

    for table_name in ("agents", "workflows"):
        _, tables = await conn.execute_query(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_name = $1 AND table_schema = 'public'
            """,
            [table_name],
        )

        if not tables:
            logger.info(f"{table_name} table does not exist yet, skipping migration")
            continue

        _, rows = await conn.execute_query(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_name = $1 AND column_name = 'embed_config'
            """,
            [table_name],
        )

        if rows:
            logger.info(f"embed_config field already exists in {table_name}, skipping")
            continue

        logger.info(f"Adding embed_config field to {table_name} table...")
        await conn.execute_query(f"""
            ALTER TABLE {table_name}
            ADD COLUMN IF NOT EXISTS embed_config JSONB NOT NULL DEFAULT '{{}}'::jsonb
        """)
        logger.info(f"embed_config field added to {table_name} successfully")

    logger.info("Embed config migration complete")


async def drop_model_provider_uniqueness():
    """Drop legacy unique constraints on models(provider, model_id[, model_type]).

    The same provider/model_id may be configured multiple times (e.g., different
    API keys or base URLs). Model identity is carried by the primary-key UUID,
    not the provider/model_id pair.
    """
    logger.info("Dropping legacy model provider uniqueness constraints...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'models' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("models table does not exist yet, skipping constraint migration")
        return

    await conn.execute_query("""
        DO $$
        DECLARE constraint_name text;
        BEGIN
            FOR constraint_name IN
                SELECT c.conname
                FROM pg_constraint c
                JOIN pg_class t ON t.oid = c.conrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE t.relname = 'models'
                  AND n.nspname = 'public'
                  AND c.contype = 'u'
                  AND (
                      pg_get_constraintdef(c.oid) = 'UNIQUE (provider, model_id)'
                      OR pg_get_constraintdef(c.oid) =
                          'UNIQUE (provider, model_id, model_type)'
                  )
            LOOP
                EXECUTE format(
                    'ALTER TABLE models DROP CONSTRAINT %I',
                    constraint_name
                );
            END LOOP;
        END $$;
    """)

    logger.info("Model provider uniqueness constraints dropped")


async def init_model_provider_display_name() -> None:
    """Add the optional display-only provider name to existing model tables."""
    logger.info("Adding provider display name field to models table...")

    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'models' AND table_schema = 'public'
    """)
    if not tables:
        logger.info("models table does not exist yet, skipping provider display name")
        return

    await conn.execute_query("""
        ALTER TABLE models
        ADD COLUMN IF NOT EXISTS provider_display_name VARCHAR(100)
    """)
    logger.info("Provider display name field is ready")


async def revert_channel_id_to_model_id():
    """Rename models.channel_id back to models.model_id if needed.

    A previous migration incorrectly renamed the column; this reverses it
    so the ORM model definition (which uses ``model_id``) matches the schema.
    """
    logger.info("Checking for models.channel_id to revert...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'models' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("models table does not exist yet, skipping revert")
        return

    _, channel_col = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'models'
          AND column_name = 'channel_id'
          AND table_schema = 'public'
    """)

    if not channel_col:
        logger.info("models.channel_id not found, no revert needed")
        return

    await conn.execute_query("ALTER TABLE models RENAME COLUMN channel_id TO model_id")
    logger.info("models.channel_id renamed back to model_id")


async def init_kb_rerank_fields():
    """Add rerank model support fields to knowledge_bases table."""
    logger.info("Initializing knowledge base rerank fields...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'knowledge_bases' AND table_schema = 'public'
    """)

    if not tables:
        logger.info("knowledge_bases table does not exist yet, skipping migration")
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'knowledge_bases' AND column_name = 'rerank_model_id'
    """)

    if rows:
        logger.info("rerank_model_id field already exists, skipping")
        return

    await conn.execute_query("""
        ALTER TABLE knowledge_bases
        ADD COLUMN IF NOT EXISTS rerank_model_id UUID NULL
    """)

    logger.info("Knowledge base rerank fields migration complete")


async def init_kb_visibility_fields():
    """Add visibility field to knowledge_bases table."""
    logger.info("Initializing knowledge base visibility fields...")

    conn = Tortoise.get_connection("default")

    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'knowledge_bases' AND table_schema = 'public'
    """)

    if not tables:
        logger.info(
            "knowledge_bases table does not exist yet, skipping visibility migration"
        )
        return

    _, rows = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'knowledge_bases' AND column_name = 'visibility'
    """)

    if rows:
        await conn.execute_query("""
            ALTER TABLE knowledge_bases
            ALTER COLUMN visibility SET DEFAULT 'private'
        """)
        logger.info(
            "knowledge_bases.visibility field already exists; default set to private"
        )
        return

    # Existing knowledge bases were team-visible before visibility existed.  Add
    # the column with that legacy value, then make new rows private by default.
    await conn.execute_query("""
        ALTER TABLE knowledge_bases
        ADD COLUMN IF NOT EXISTS visibility VARCHAR(20) NOT NULL DEFAULT 'team'
    """)
    await conn.execute_query("""
        ALTER TABLE knowledge_bases
        ALTER COLUMN visibility SET DEFAULT 'private'
    """)

    logger.info("Knowledge base visibility fields migration complete")


async def init_tool_visibility_fields():
    """Add tool visibility while preserving legacy team-wide access."""
    logger.info("Initializing tool visibility fields...")

    conn = Tortoise.get_connection("default")
    _, tables = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_name = 'tools' AND table_schema = 'public'
    """)
    if not tables:
        logger.info("tools table does not exist yet, skipping visibility migration")
        return

    _, columns = await conn.execute_query("""
        SELECT column_name FROM information_schema.columns
        WHERE table_name = 'tools'
          AND column_name = 'visibility'
          AND table_schema = 'public'
    """)
    if not columns:
        await conn.execute_query("""
            ALTER TABLE tools
            ADD COLUMN visibility VARCHAR(20) NOT NULL DEFAULT 'team'
        """)

    await conn.execute_query("""
        ALTER TABLE tools
        ALTER COLUMN visibility SET DEFAULT 'private'
    """)
    logger.info("Tool visibility fields migration complete")


async def init_clouisle_import_sessions_table():
    """Create short-lived Clouisle package import sessions table."""
    logger.info("Initializing Clouisle import sessions table...")

    conn = Tortoise.get_connection("default")

    _, rows = await conn.execute_query("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'clouisle_import_sessions'
    """)

    if rows:
        await conn.execute_query("""
            ALTER TABLE clouisle_import_sessions
            ADD COLUMN IF NOT EXISTS source VARCHAR(20) NOT NULL DEFAULT 'platform'
        """)
        await conn.execute_query("""
            CREATE INDEX IF NOT EXISTS idx_clouisle_import_sessions_source_status
            ON clouisle_import_sessions(source, status)
        """)
        logger.info("Clouisle import sessions table already exists, ensured columns")
        return

    if not {"users", "teams"} <= await _existing_tables(conn, "users", "teams"):
        logger.info(
            "Core tables are not created yet, deferring import sessions table to schema generation"
        )
        return

    await conn.execute_query("""
        CREATE TABLE IF NOT EXISTS clouisle_import_sessions (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
            resource_type VARCHAR(50) NOT NULL,
            resource_name VARCHAR(255) NOT NULL,
            package_id UUID NOT NULL,
            source VARCHAR(20) NOT NULL DEFAULT 'platform',
            status VARCHAR(20) NOT NULL DEFAULT 'previewed',
            manifest JSONB NOT NULL DEFAULT '{}',
            resource_payload JSONB NOT NULL DEFAULT '{}',
            preview JSONB NOT NULL DEFAULT '{}',
            temp_storage_path VARCHAR(1000),
            package_checksum VARCHAR(128),
            expires_at TIMESTAMPTZ NOT NULL,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_clouisle_import_sessions_team_status
        ON clouisle_import_sessions(team_id, status)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_clouisle_import_sessions_source_status
        ON clouisle_import_sessions(source, status)
    """)
    await conn.execute_query("""
        CREATE INDEX IF NOT EXISTS idx_clouisle_import_sessions_expires_at
        ON clouisle_import_sessions(expires_at)
    """)

    logger.info("Clouisle import sessions table initialization complete")


async def drop_obsolete_retrieval_evaluation_tables():
    """Remove the retired persistent retrieval evaluation schema."""
    conn = Tortoise.get_connection("default")
    if conn.capabilities.dialect != "postgres":
        # The DO block and ALTER TABLE ... IF EXISTS syntax are Postgres-only.
        logger.info("Skipping retrieval evaluation cleanup for non-PostgreSQL database")
        return
    await execute_startup_migration_query(
        conn,
        """
        DO $$
        BEGIN
            ALTER TABLE IF EXISTS evaluation_runs
                DROP COLUMN IF EXISTS sweep_id;
            ALTER TABLE IF EXISTS evaluation_sweeps
                DROP COLUMN IF EXISTS best_run_id,
                DROP COLUMN IF EXISTS verification_run_id;

            DROP TABLE IF EXISTS evaluation_case_results;
            DROP TABLE IF EXISTS evaluation_sweeps;
            DROP TABLE IF EXISTS evaluation_runs;
            DROP TABLE IF EXISTS evaluation_cases;
            DROP TABLE IF EXISTS evaluation_datasets;
        END $$
        """,
    )


FEISHU_PLACEHOLDER_EMAIL_UPDATE_SQL = """
UPDATE users
SET email = REPLACE(email, '{legacy}', '{current}')
WHERE auth_source = 'feishu'
  AND email LIKE '%{legacy}'
"""


async def init_feishu_placeholder_emails() -> None:
    """
    Rewrite Feishu placeholder addresses that used the RFC 2606 `.invalid` domain.

    `.invalid` is rejected by pydantic's ``EmailStr``, so any endpoint serializing such a
    user (for example the admin user list) failed with a ResponseValidationError. The
    rewrite keeps the deterministic local part and only swaps the reserved domain.
    Idempotent; safe on every startup.
    """
    from app.services.feishu_directory import (
        LEGACY_PLACEHOLDER_EMAIL_DOMAIN,
        PLACEHOLDER_EMAIL_DOMAIN,
    )

    conn = Tortoise.get_connection("default")
    dialect = getattr(getattr(conn, "capabilities", None), "dialect", "")
    is_sqlite = dialect == "sqlite" or "sqlite" in conn.__class__.__name__.lower()

    if is_sqlite:
        _, tables = await conn.execute_query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'users'"
        )
    else:
        _, tables = await conn.execute_query(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_name = 'users' AND table_schema = 'public'"
        )
    if not tables:
        logger.info(
            "Users table does not exist yet, skipping Feishu placeholder migration"
        )
        return

    result = await conn.execute_query(
        feishu_placeholder_email_update_sql(
            LEGACY_PLACEHOLDER_EMAIL_DOMAIN, PLACEHOLDER_EMAIL_DOMAIN
        )
    )
    logger.info("Feishu placeholder email migration complete: %s", result)


def feishu_placeholder_email_update_sql(legacy_domain: str, current_domain: str) -> str:
    return FEISHU_PLACEHOLDER_EMAIL_UPDATE_SQL.format(
        legacy=legacy_domain, current=current_domain
    )


async def init_db():
    """
    Initialize database with default permissions and roles.
    The first registered user will be promoted to Super Admin automatically.
    """
    # Schema migrations also run in db_bootstrap.run_bootstrap_steps before
    # schema generation. This pass covers the post-generation upgrade path;
    # every helper skips absent tables explicitly, so a failure here is a real
    # migration failure and must prevent the schema revision from being
    # recorded as complete.
    await init_user_locale_field()
    await init_agent_attachment_fields()
    await init_agent_tools_credentials()
    await init_agent_powered_by_text()

    await migrate_model_input_modalities()
    await init_message_history_index()
    await init_permission_is_system_field()
    await drop_model_provider_uniqueness()
    await init_model_provider_display_name()
    await init_kb_rerank_fields()
    await init_kb_visibility_fields()
    await init_clouisle_import_sessions_table()
    await drop_obsolete_retrieval_evaluation_tables()

    # 1. Initialize Permissions
    logger.info("Initializing permissions from SystemPermissions...")
    permissions_data = SystemPermissions.get_all_definitions()

    logger.info("Initializing permissions...")
    for perm_data in permissions_data:
        await Permission.get_or_create(
            code=perm_data["code"],
            defaults={
                "scope": perm_data["scope"],
                "description": perm_data["description"],
                "is_system": True,
            },
        )
    from app.core.integration_migration import migrate_integration_permissions

    await migrate_integration_permissions()

    # 2. Initialize System Roles
    logger.info("Initializing roles...")

    # Super Admin - has all permissions
    super_admin_role, created = await Role.get_or_create(
        name=SUPER_ADMIN_ROLE,
        defaults={
            "description": "Full system control with all permissions",
            "is_system_role": True,
        },
    )
    # Repair roles created by an interrupted startup as well as new roles.
    all_perm = await Permission.get(code="*")
    await super_admin_role.permissions.add(all_perm)
    if created:
        logger.info(f"Created system role: {SUPER_ADMIN_ROLE}")

    admin_permissions = [
        # Admin permissions (system-wide)
        "admin:dashboard:access",
        "admin:user:read",
        "admin:user:create",
        "admin:user:update",
        "admin:user:delete",
        "admin:role:read",
        "admin:permission:read",
        "admin:team:read",
        "admin:team:create",
        "admin:team:update",
        "admin:team:delete",
        "admin:model:read",
        "admin:model:create",
        "admin:model:update",
        "admin:model:delete",
        "admin:capability:read",
        "admin:capability:create",
        "admin:capability:update",
        "admin:capability:delete",
        "admin:capability:execute",
        "admin:app:read",
        "admin:app:create",
        "admin:app:update",
        "admin:app:delete",
        "admin:app:publish",
        "admin:app:duplicate",
        "admin:knowledge-base:read",
        "admin:knowledge-base:test",
        "admin:knowledge-base:create",
        "admin:knowledge-base:update",
        "admin:knowledge-base:delete",
        "admin:settings:read",
        "admin:integrations:login:read",
        "admin:integrations:settings:read",
        "audit:read",
        "audit:export",
        "admin:conversation:read",
        "admin:conversation:delete",
        "admin:notification:create",
        "admin:notification:delete",
        "admin:memory:read",
        # Platform permissions (team-scoped)
        "team:read",
        "team:create",
        "team:update",
        "team:delete",
        "team:manage",
        "agent:read",
        "agent:create",
        "agent:update",
        "agent:delete",
        "agent:publish",
        "agent:chat",
        "workflow:read",
        "workflow:create",
        "workflow:update",
        "workflow:delete",
        "workflow:publish",
        "workflow:run",
        "workflow:execute",
        "kb:read",
        "kb:test",
        "kb:create",
        "kb:update",
        "kb:delete",
        "project:read",
        "project:create",
        "project:update",
        "project:delete",
        "tool:read",
        "tool:create",
        "tool:update",
        "tool:delete",
        "tool:execute",
        "skill:read",
        "skill:create",
        "skill:update",
        "skill:delete",
        "skill:execute",
        "apikey:read",
        "apikey:create",
        "apikey:update",
        "apikey:delete",
        "conversation:read",
        "conversation:delete",
    ]

    # Admin - dashboard access with system read visibility and team-scoped resource management
    admin_role, created = await Role.get_or_create(
        name="Admin",
        defaults={
            "description": "Admin role with dashboard access, system read access, and team-scoped resource management",
            "is_system_role": True,
        },
    )
    if created:
        logger.info("Created system role: Admin")

    await sync_role_permissions(admin_role, admin_permissions, "Admin")

    member_permissions = [
        "team:read",
        "agent:read",
        "agent:create",
        "agent:update",
        "agent:chat",
        "workflow:read",
        "workflow:create",
        "workflow:update",
        "workflow:run",
        "kb:read",
        "kb:test",
        "kb:create",
        "kb:update",
        "kb:delete",
        "project:read",
        "project:create",
        "project:update",
        "project:delete",
        "tool:read",
        "tool:create",
        "tool:update",
        "tool:delete",
        "tool:execute",
        "skill:read",
        "skill:create",
        "skill:update",
        "skill:delete",
        "skill:execute",
        "apikey:read",
        "apikey:create",
        "apikey:update",
        "apikey:delete",
        "conversation:read",
        "conversation:delete",
    ]

    # Member - collaborative contributor role without dashboard access
    member_role, created = await Role.get_or_create(
        name="Member",
        defaults={
            "description": "Collaborative member role for daily resource creation and editing without dashboard access",
            "is_system_role": True,
        },
    )
    if created:
        logger.info("Created system role: Member")

    await sync_role_permissions(member_role, member_permissions, "Member")

    # Team Admin - contains all Member permissions plus team management capabilities
    team_admin_permissions = sorted(
        set(member_permissions) | {"team:update", "team:manage"}
    )
    team_admin_role, created = await Role.get_or_create(
        name="Team Admin",
        defaults={
            "description": "Team administrator role with all Member permissions plus team settings and member management",
            "is_system_role": True,
        },
    )
    if created:
        logger.info("Created system role: Team Admin")

    await sync_role_permissions(
        team_admin_role,
        team_admin_permissions,
        "Team Admin",
    )

    viewer_permissions = [
        "team:read",
        "agent:read",
        "agent:chat",
        "workflow:read",
        "workflow:run",
        "kb:read",
        "kb:test",
        "project:read",
        "tool:read",
        "tool:execute",
        "skill:read",
        "skill:execute",
        "conversation:read",
    ]

    # Viewer - default read-only role with execute permissions
    viewer_role, created = await Role.get_or_create(
        name="Viewer",
        defaults={
            "description": "Default read-only role with execute permissions",
            "is_system_role": True,
        },
    )
    if created:
        logger.info("Created system role: Viewer")

    await sync_role_permissions(viewer_role, viewer_permissions, "Viewer")

    try:
        await migrate_team_admin_roles(member_role, team_admin_role)
    except Exception:
        logger.exception("Team Admin role migration failed")
        raise

    # 3. Initialize Site Settings
    logger.info("Initializing site settings...")
    await init_model_endpoint_allowlist()
    await init_default_settings()
    await migrate_auto_notification_types()

    # 3.0. Set default_role_id to Viewer if not yet configured
    from app.models.site_setting import SiteSetting

    current_default_role_id = await SiteSetting.get_value("default_role_id", "")
    if not current_default_role_id:
        await SiteSetting.set_value(
            key="default_role_id",
            value=str(viewer_role.id),
            value_type="string",
            category="security",
            description="Default role ID for new users",
            is_public=False,
        )
        logger.info(f"Set default_role_id to Viewer role: {viewer_role.id}")

    # 3.1. Migrate registration settings category
    await migrate_registration_settings_category()

    # 3.2. Migrate storage settings category
    await migrate_storage_settings_category()

    # 4. Initialize workflow tables
    await init_workflow_tables()

    # 5. Initialize notification tables
    await init_notification_tables()

    # 6. agent tools_credentials field already ensured by the migration pass above

    # 7. Initialize tool_shares table
    await init_tool_shares_table()

    # 7.05. Initialize knowledge_base_shares table
    await init_knowledge_base_shares_table()
    # 7.1. Initialize skills table
    await init_skills_table()

    # 8. Fix CASCADE delete policies
    await fix_cascade_delete_policies()

    # 10. Initialize memory tables
    await init_memory_tables()

    # 11. Initialize agent hide_tool_calls field
    await init_agent_hide_tool_calls_field()

    # 11.1 Initialize agent hide_message_actions and hide_reasoning fields
    await init_agent_hide_message_actions_reasoning_fields()

    # 11.2 Initialize agent citation preference
    await init_agent_enable_citations_field()

    # 11.3 Initialize agent hide_artifact_list field
    await init_agent_hide_artifact_list_field()

    # 12. Initialize agent memory fields
    await init_agent_memory_fields()

    # 13. Initialize agent media generation fields
    await init_agent_media_generation_fields()

    logger.info("Database initialization complete.")
