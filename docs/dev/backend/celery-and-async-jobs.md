# Celery and Async Job Guide

This document covers backend conventions for Celery task modules, long-running jobs, and large payload handling.

## Registering a new Celery task module

When adding a new task module, update `app/core/celery.py`.

### 1. Include the module

```python
celery_app = Celery(
    "clouisle",
    broker=f"{REDIS_URL}/0",
    backend=f"{REDIS_URL}/1",
    include=[
        "app.tasks.knowledge_base",
        "app.tasks.your_new_module",
    ],
)
```

### 2. Configure routing if needed

```python
celery_app.conf.task_routes = {
    "app.tasks.your_new_module.*": {"queue": "default"},
}
```

### 3. Restart workers

New task modules are not picked up until the worker is restarted.

## Task function rules

Celery task functions must be synchronous.

If task logic is async, wrap it with `asyncio.run()`:

```python
@celery_app.task(bind=True, name="your_task_name")
def your_task(self, param1, param2):
    async def _async_work():
        result = await some_async_function()
        return result

    return asyncio.run(_async_work())
```

## Large payload handling

Use `StorageService` for large files or large task payloads.

### Flow

```text
API endpoint -> StorageService -> Local / Redis / S3 backend
Celery task  -> StorageService -> read file and metadata
```

### Typical usage

```python
from app.services.storage_service import StorageService

file_content = await file.read()
await StorageService.save_import_file(file_content, task_id, file.filename)
await StorageService.save_team_info(task_id, str(team_id))

file_content, filename = await StorageService.get_import_file(task_id)
team_id = await StorageService.get_team_info(task_id)

await StorageService.delete_import_file(task_id)
```

### Backend choices

- Local filesystem: default, simple, single-node deployments
- Redis: distributed, smaller files, memory-backed
- S3/MinIO: future direction for distributed large-file storage

## Progress updates

### Backend task progress

```python
self.update_state(
    state="PROGRESS",
    meta={"progress": 50, "status": "Processing data"}
)
```

### Frontend polling pattern

The frontend should keep polling until a task reaches `completed` or `failed`, rather than treating task creation as completion.

## Sandbox worker

Stateless sandbox jobs use the shared `sandbox` Celery queue. Session jobs, workspace preparation, and lifecycle tasks use the owning worker's `sandbox.worker.<sha256(worker_id)>` queue; each sandbox worker consumes the shared queue plus its own affinity queue. A session is dispatched only after a ready worker registers its local disk and prepares the workspace. Worker-side binding checks reject stale or misrouted messages instead of forwarding them.

Start the worker directly when running everything on the host:

```bash
python main.py sandbox-worker -c 1
```

For local development with container isolation, build current code into a temporary image and run the worker in a container:

```bash
python main.py sandbox-worker --local-dev -c 1
```

The local dev mode uses `deploy/dockerfiles/sandbox-worker.Dockerfile` with the repository root Docker context, so `.dockerignore` excludes local `.venv`, `node_modules`, caches, `.env` files, and other local artifacts. It does not bind mount the project directory; code changes require rebuilding by rerunning the command. The `-c/--concurrency` value is passed through to the Celery worker inside the container.

The container sets `UPLOAD_STORAGE_MODE=remote`: it reads authorized attachments through the API instead of mounting `uploads`. Set `INTERNAL_API_TOKEN` in the root `.env`; `API_INTERNAL_BASE_URL` defaults to the local API through `host.docker.internal` and localhost URLs are rewritten for the container.

The container image installs Bubblewrap and enables `SANDBOX_FILESYSTEM_ISOLATION_ENABLED=true` with `SANDBOX_FILESYSTEM_ISOLATION_BINARY=/usr/bin/bwrap`. Each executable task receives its current workspace as a real `/workspace` bind mount. Direct host execution keeps isolation disabled unless both variables are set explicitly on a Linux host with working unprivileged user namespaces.

Docker and Kubernetes must allow the namespace and mount syscalls used by Bubblewrap. Supplied deployments run the worker as root with `CAP_SYS_ADMIN` and `CAP_SETFCAP` for namespace setup, plus `CAP_NET_ADMIN` so the trusted egress bridge can enable loopback inside each isolated network namespace. The bridge sets `no-new-privileges` and clears its capabilities before launching task payloads; direct tasks use Bubblewrap `--cap-drop ALL`. Keep privilege escalation disabled and use a worker-specific unconfined seccomp profile. Use an equivalent Localhost profile when cluster policy prohibits `Unconfined`.

Production compose includes a `sandbox-worker` service. Set `SANDBOX_WORKER_CONCURRENCY` to tune its Celery concurrency.

## Colsland Bot events

The schedule sweep records each due occurrence in `bot_scheduled_deliveries` in the same database transaction that advances the schedule. The sweep leases pending deliveries and retries failures or expired leases. Reminders reuse the occurrence ID as the message ID. Scheduled background tasks commit the activity and its underlying run before publishing to the broker. A retry publishes the same prepared run.

The agent worker enqueues question mediation after releasing its conversation lock. An expired mediation lease can be reclaimed, and the activity watchdog requeues stalled questions. Escalation commits the question and the activity state together, then publishes the timeline update. Consuming an answer and updating the Bot activity share a transaction that commits before the next worker is dispatched. The run payload records the queued generation so the watchdog can republish unclaimed Bot runs. The agent worker claims a matching queued generation once and ignores duplicate or stale deliveries.

Terminal activity callbacks use `app.tasks.bot_activity.deliver_bot_activity_callback` on `bot_callback` so worker versions can share the queue during a rolling upgrade.

## Common issues

### Task is queued but worker does not execute it

Check:
1. the task module is listed in `include`
2. the worker listens to the correct queue
3. the worker has been restarted after registration

### UI shows success before processing is actually done

Fix by:
1. opening a progress dialog immediately after task creation
2. polling task status until completion
3. showing the final result only when the task finishes

## Related docs

- `./api-conventions.md`
- `../design/app-platform/WORKFLOW_ENGINE_ARCHITECTURE.md`
- `../status/WORKFLOW_BACKEND_SPEC.md`
