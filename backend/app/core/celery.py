"""
Celery application configuration for Clouisle backend.
"""

import logging
import os
import sys

from celery import Celery
from celery.schedules import crontab
from celery.signals import (
    worker_process_init,
    worker_process_shutdown,
    worker_ready,
    worker_shutting_down,
    worker_shutdown,
)

from app.core.config import settings
from app.services.sandbox.worker_heartbeat import (
    start_worker_heartbeat,
    stop_worker_heartbeat,
)
from app.services.integration_receivers import (
    start_integration_receivers,
    stop_integration_receivers,
)

logger = logging.getLogger(__name__)

worker_ready.connect(start_worker_heartbeat, weak=False)
worker_shutting_down.connect(stop_worker_heartbeat, weak=False)
worker_shutdown.connect(stop_worker_heartbeat, weak=False)
worker_ready.connect(start_integration_receivers, weak=False)
worker_shutting_down.connect(stop_integration_receivers, weak=False)
worker_shutdown.connect(stop_integration_receivers, weak=False)

# Redis URL for Celery broker and result backend
if settings.REDIS_PASSWORD:
    REDIS_URL = f"redis://:{settings.REDIS_PASSWORD}@{settings.REDIS_HOST}:{settings.REDIS_PORT}"
else:
    REDIS_URL = f"redis://{settings.REDIS_HOST}:{settings.REDIS_PORT}"

# Create Celery app
celery_app = Celery(
    "clouisle",
    broker=f"{REDIS_URL}/0",
    backend=f"{REDIS_URL}/1",
    include=[
        "app.tasks.knowledge_base",
        "app.tasks.feishu_knowledge",
        "app.tasks.wechat_knowledge",
        "app.tasks.wechat_agent",
        "app.tasks.wechat_poll",
        "app.tasks.feishu_agent",
        "app.tasks.usage",
        "app.tasks.workflow",
        "app.tasks.audit_log",
        "app.tasks.notification",
        "app.tasks.api_key",
        "app.tasks.password_expiration",
        "app.tasks.sandbox",
        "app.tasks.agent",
        "app.tasks.bot_activity",
        "app.tasks.memory",
        "app.tasks.tool_approval",
        "app.tasks.tool_oauth",
        "app.tasks.im",
        "app.tasks.document_history",
        "app.tasks.document_mentions",
        "app.tasks.document_videos",
    ],
)

# Celery configuration
celery_app.conf.update(
    # Task settings
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone=settings.TIMEZONE,
    enable_utc=True,
    beat_scheduler="app.core.integration_scheduler:IntegrationScheduler",
    task_default_queue="default",
    # Task execution settings
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_track_started=True,
    # Result settings
    result_expires=3600 * 24,  # 24 hours
    # Worker settings
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=100,
    # Retry settings
    broker_connection_retry_on_startup=True,
    broker_transport_options={
        "visibility_timeout": settings.CELERY_VISIBILITY_TIMEOUT_SECONDS,
    },
    result_backend_transport_options={
        "visibility_timeout": settings.CELERY_VISIBILITY_TIMEOUT_SECONDS,
    },
    visibility_timeout=settings.CELERY_VISIBILITY_TIMEOUT_SECONDS,
)

# Optional: Configure task routes
celery_app.conf.task_routes = {
    "app.tasks.knowledge_base.*": {"queue": "knowledge"},
    "app.tasks.feishu_knowledge.*": {"queue": "knowledge"},
    "app.tasks.wechat_knowledge.*": {"queue": "knowledge"},
    "app.tasks.wechat_agent.*": {"queue": "agent"},
    "app.tasks.wechat_poll.*": {"queue": "default"},
    "app.tasks.feishu_agent.*": {"queue": "agent"},
    "app.tasks.usage.*": {"queue": "default"},
    "app.tasks.workflow.*": {"queue": "workflow"},
    "app.tasks.notification.*": {"queue": "default"},
    "app.tasks.audit_log.*": {"queue": "default"},
    "app.tasks.api_key.*": {"queue": "default"},
    "app.tasks.password_expiration.*": {"queue": "default"},
    "app.tasks.sandbox.*": {"queue": "sandbox"},
    "app.tasks.agent.*": {"queue": "agent"},
    "app.tasks.bot_activity.sweep_due_bot_triggers": {"queue": "default"},
    "app.tasks.bot_activity.*": {"queue": "bot_callback"},
    "app.tasks.memory.*": {"queue": "default"},
    "app.tasks.tool_approval.*": {"queue": "default"},
    "app.tasks.tool_oauth.*": {"queue": "default"},
    "app.tasks.im.*": {"queue": "default"},
    "app.tasks.document_mentions.*": {"queue": "default"},
    "tasks.cleanup_expired_sandbox_sessions": {"queue": "sandbox"},
    "tasks.sweep_lost_agent_runs": {"queue": "default"},
    "tasks.deliver_document_mention_notifications": {"queue": "default"},
    "tasks.cleanup_orphan_im_assets": {"queue": "default"},
    "tasks.fanout_global_notification": {"queue": "default"},
    "tasks.recover_pending_document_videos": {"queue": "default"},
    "tasks.expire_tool_approvals": {"queue": "default"},
    "tasks.archive_old_audit_logs": {"queue": "default"},
    "tasks.archive_document_history": {"queue": "default"},
    "tasks.check_api_key_expiration": {"queue": "default"},
    "tasks.check_password_expiration": {"queue": "default"},
    "tasks.reset_daily_usage": {"queue": "default"},
    "tasks.reset_monthly_usage": {"queue": "default"},
    "send_notification_email": {"queue": "default"},
    "send_notification_webhook": {"queue": "default"},
}

# Beat schedule for periodic tasks
celery_app.conf.beat_schedule = {
    # Reset daily usage every day at 00:00
    "reset-daily-usage": {
        "task": "tasks.reset_daily_usage",
        "schedule": crontab(hour=0, minute=0),
    },
    # Reset monthly usage on the 1st of each month at 00:05
    "reset-monthly-usage": {
        "task": "tasks.reset_monthly_usage",
        "schedule": crontab(hour=0, minute=5, day_of_month=1),
    },
    # Check API key expiration every day at 09:00
    "check-api-key-expiration": {
        "task": "tasks.check_api_key_expiration",
        "schedule": crontab(hour=9, minute=0),
    },
    # Check password expiration every day at 08:00
    "check-password-expiration": {
        "task": "tasks.check_password_expiration",
        "schedule": crontab(hour=8, minute=0),
    },
    "cleanup-expired-sandbox-sessions": {
        "task": "tasks.cleanup_expired_sandbox_sessions",
        "schedule": crontab(minute="*/15"),
        "options": {"queue": "sandbox"},
    },
    "archive-document-history": {
        "task": "tasks.archive_document_history",
        "schedule": crontab(hour=3, minute=0),
    },
    # Turn committed document mentions into notifications/IM messages. The
    # event row is the durable queue; a crashed worker's lease expires and the
    # next run reclaims it.
    "deliver-document-mention-notifications": {
        "task": "tasks.deliver_document_mention_notifications",
        "schedule": crontab(minute="*"),
        "options": {"queue": "default"},
    },
    # Provider video tasks persisted before inline polling. The row lease and
    # next_poll_at schedule make this safe with several beat/worker processes.
    "recover-pending-document-videos": {
        "task": "tasks.recover_pending_document_videos",
        "schedule": crontab(minute="*"),
        "options": {"queue": "default"},
    },
    # Detect AgentRuns whose worker died and mark them INTERRUPTED. The run
    # lease is 60s, so sweeping every 2 minutes bounds how long a crash stays
    # reported as in-flight. This is the only producer of INTERRUPTED.
    "sweep-lost-agent-runs": {
        "task": "tasks.sweep_lost_agent_runs",
        "schedule": crontab(minute="*/2"),
        "options": {"queue": "default"},
    },
    # Expire overdue tool approval requests and resume their parked run with
    # a tool-error result (or leave stopped runs stopped).
    "expire-tool-approvals": {
        "task": "tasks.expire_tool_approvals",
        "schedule": crontab(minute="*/5"),
        "options": {"queue": "default"},
    },
    # Delete expired/consumed OAuth authorization flows after retention.
    "cleanup-expired-tool-oauth-flows": {
        "task": "tasks.cleanup_expired_tool_oauth_flows",
        "schedule": crontab(minute="*/30"),
        "options": {"queue": "default"},
    },
    # Reclaim IM attachments uploaded but never referenced by a message.
    "cleanup-orphan-im-assets": {
        "task": "tasks.cleanup_orphan_im_assets",
        "schedule": crontab(minute=17),
        "options": {"queue": "default"},
    },
    # Sweep persistent one-shot and recurring Colsland Bot scheduled events.
    "sweep-due-bot-scheduled-events": {
        "task": "app.tasks.bot_activity.sweep_due_bot_scheduled_events",
        "schedule": 30.0,
        "options": {"queue": "bot_callback"},
    },
    # Sweep deterministic rule-based Colsland Bot watch triggers on the general
    # worker pool so long script sweeps never starve interactive Bot replies.
    "sweep-due-bot-triggers": {
        "task": "app.tasks.bot_activity.sweep_due_bot_triggers",
        "schedule": 30.0,
        "options": {"queue": "default", "expires": 25},
    },
}


# Initialize Tortoise ORM when worker process starts
@worker_process_init.connect
def init_tortoise(**kwargs):
    """Initialize Tortoise ORM for each worker process."""
    # httpx2's macOS system trust verification invokes Objective-C after
    # fork, which can abort the worker. Match httpx's verified certifi default
    # unless an operator has explicitly selected a CA file or directory.
    if sys.platform == "darwin" and not (
        os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR")
    ):
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()

    import asyncio
    from tortoise import Tortoise
    from app.llm.tools.builtin import register_all_builtin_tools

    async def _init():
        await Tortoise.init(
            db_url=settings.DATABASE_URL,
            modules={"models": ["app.models"]},
            _enable_global_fallback=True,  # Enable global state for compatibility
        )
        # A worker may be the first process on a fresh volume. Validate the
        # schema and bootstrap it automatically (advisory-lock serialized)
        # instead of requiring a separate deployment step.
        from app.core.runtime_schema import ensure_runtime_schema

        await ensure_runtime_schema()

    async def _recover_processing_documents():
        from datetime import datetime, timedelta, timezone
        from uuid import uuid4

        from app.core.redis import get_redis
        from app.models.knowledge_base import Document, DocumentStatus

        try:
            redis = await get_redis()
            lock_acquired = await redis.set(
                "kb:processing-recovery:lock",
                "1",
                ex=settings.KB_PROCESSING_RECOVERY_AFTER_SECONDS,
                nx=True,
            )
        except Exception as e:
            logger.warning("KB document task recovery skipped: %s", e)
            return

        if not lock_acquired:
            return

        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=settings.KB_PROCESSING_RECOVERY_AFTER_SECONDS
        )
        documents = await Document.filter(
            status=DocumentStatus.PROCESSING.value,
            updated_at__lt=cutoff,
        ).limit(100)

        for document in documents:
            metadata = document.metadata or {}
            task_name = metadata.get("task_name")
            task_args = metadata.get("task_args")
            if not task_name or not isinstance(task_args, list):
                continue

            task_id = str(uuid4())
            metadata["task_id"] = task_id
            document.metadata = metadata
            await document.save(update_fields=["metadata"])
            celery_app.send_task(task_name, args=task_args, task_id=task_id)
            logger.warning(
                "Recovered stale KB document task: document_id=%s task_name=%s task_id=%s",
                document.id,
                task_name,
                task_id,
            )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_init())
    except Exception as exc:
        # Celery catches ordinary signal-handler exceptions and would otherwise
        # let this worker consume tasks with an incompatible database schema.
        logger.exception("Database initialization failed; stopping worker process")
        raise SystemExit(1) from exc
    loop.run_until_complete(_recover_processing_documents())
    register_all_builtin_tools()


# Close Tortoise ORM when worker process shuts down
@worker_process_shutdown.connect
def close_tortoise(**kwargs):
    """Close Tortoise ORM connections when worker shuts down."""
    import asyncio
    from tortoise import Tortoise

    async def _close():
        await Tortoise.close_connections()

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(_close())
        else:
            loop.run_until_complete(_close())
    except Exception:
        pass
