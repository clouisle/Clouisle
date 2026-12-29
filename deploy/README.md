# Clouisle Deployment Guide

## Architecture

Clouisle uses **3 Docker images** that run as **6 application services**:

| Image | Service(s) | Description |
|-------|------------|-------------|
| `clouisle-backend` | `api`, `worker`, `bot-worker`, `beat` | FastAPI API server, general Celery worker, Bot Celery worker, and Celery beat scheduler |
| `clouisle-sandbox-worker` | `sandbox-worker` | Sandbox task execution and artifact collection |
| `clouisle-frontend` | `frontend` | Static React app served by Nginx |

The ordinary `worker` consumes `default,agent,knowledge,workflow`. The dedicated `bot-worker` runs `python main.py bot -c 4` to consume `bot_coordinator` and `bot_callback`; `bot_coordinator` is selected dynamically for Colsland Bot coordinator runs, while `bot_callback` is the static route for `app.tasks.bot_activity.*`. Both Bot queues share that single 4-process worker pool.

WeChat polling tasks run on the `default` queue consumed by the ordinary `worker`; they share its configured Celery concurrency slots with other default-queue tasks. This requires no additional worker process or queue. Existing `WECHAT_POLL_BATCH_SIZE`, `WECHAT_POLL_CONCURRENCY`, and `WECHAT_POLL_MAX_BATCHES` settings still bound the polling work.

Infrastructure dependencies are **PostgreSQL 17 with pg_search 0.24.3**, **Redis 7**, and **Qdrant 1.18.3**. `registry.cn-shanghai.aliyuncs.com/clouisle/clouisle-postgres-pg-search:0.24.3-pg17-alpine1` is the canonical built-in PostgreSQL image. It is built from `deploy/postgres/Dockerfile` and maintained by Clouisle as an Alpine/musl port.

The API service is named `api` in deployment files. Older docs and scripts may refer to it as `backend`; update those commands to use `api`.

### Request Routing

The frontend container serves the static app on port 3000. Nginx forwards `/api/*` and `/chat/<agent-id>` to FastAPI. Anonymous chat links keep the generic preview, so they never expose Agent details. All other page URLs, including deep links, load the browser app. If using an external reverse proxy or Ingress:

- `/api/*` → `api:8000`
- `/` → `frontend:3000`

Keep the frontend and backend images on the same release. Leave `/chat/<agent-id>` routed to the frontend gateway unless the external proxy also routes it to FastAPI. FastAPI reads the static HTML shell from the frontend service at `FRONTEND_INTERNAL_URL` (default `http://frontend:3000`).

---

## Building Images

### CI/CD

Push a `v*` tag to trigger `.github/workflows/build-images.yml`:

```bash
git tag v0.1.0
git push origin v0.1.0
```

Images are pushed to:

```text
registry.cn-shanghai.aliyuncs.com/clouisle/clouisle-backend:latest
registry.cn-shanghai.aliyuncs.com/clouisle/clouisle-sandbox-worker:latest
registry.cn-shanghai.aliyuncs.com/clouisle/clouisle-frontend:latest
```

Required GitHub Secrets: `ACR_REGISTRY`, `ACR_NAMESPACE`, `ACR_USERNAME`, `ACR_PASSWORD`.

### Local Build

From the project root:

```bash
docker build -f deploy/postgres/Dockerfile -t registry.cn-shanghai.aliyuncs.com/clouisle/clouisle-postgres-pg-search:0.24.3-pg17-alpine1 .
docker build -f deploy/dockerfiles/backend.Dockerfile -t clouisle-backend .
docker build -f deploy/dockerfiles/sandbox-worker.Dockerfile -t clouisle-sandbox-worker .
docker build -f deploy/dockerfiles/frontend.Dockerfile -t clouisle-frontend .
```

---

## Docker Compose Deployment

### Guided One-Command Install

```bash
curl -fsSL https://raw.githubusercontent.com/clouisle/Clouisle/main/deploy/install.sh | bash
```

The installer offers Docker Compose, Kubernetes with Helm, or secure single-file Kubernetes manifest generation. Docker mode prompts for an installation directory (`/opt/clouisle` by default), downloads deployment files, generates strong secrets, validates the Compose configuration, pulls published images, and starts services. Existing `.env` files are preserved during upgrades.

### Manual Docker Compose Install

```bash
cd deploy
cp .env.example .env
# Generate the shared API-to-worker gateway token before starting Compose.
internal_api_token="$(openssl rand -hex 32)"
sed -i.bak "s/^INTERNAL_API_TOKEN=.*/INTERNAL_API_TOKEN=${internal_api_token}/" .env
rm .env.bak
unset internal_api_token
# Edit .env when custom domains or external API keys are required.
docker compose pull
docker compose up -d
```

Compose pulls the published `latest` images listed above by default.

### Services

| Service | Port | Description |
|---------|------|-------------|
| `frontend` | 3000 | Nginx static frontend and same-origin proxy |
| `api` | 8000 | FastAPI API server |
| `worker` | — | Celery worker for `default,agent,knowledge,workflow` queues; WeChat polling uses `default` and shares worker slots |
| `bot-worker` | — | Celery worker (`python main.py bot -c 4`) for `bot_coordinator,bot_callback` queues |
| `sandbox-worker` | — | Celery worker for stateless `sandbox` tasks and its own session-affinity queue |
| `beat` | — | Celery beat scheduler; keep exactly one replica |
| `db` | 5432 | ParadeDB PostgreSQL 17 with pg_search 0.24.3 |
| `redis` | 6379 | Redis 7 |
| `qdrant` | 6333 | Qdrant 1.18.3 vector database |

The ordinary worker consumes `default,agent,knowledge,workflow`. WeChat poll tasks use `default` and share that worker's concurrency slots; retain the `WECHAT_POLL_*` settings to bound poll batches, task concurrency and per-tick batches.

When upgrading from the dedicated `wechat_poll` queue, temporarily keep the old poll worker running until its queue is drained. Then stop that worker and deploy the new version, which routes polling tasks to `default`; do not add or keep a compatibility consumer on the old queue. This avoids leaving old queued tasks stranded while preserving the existing bounded polling behavior.


### Important Internal URLs

Containerized services should use internal service names:

```env
POSTGRES_SERVER=db
REDIS_HOST=redis
QDRANT_URL=http://qdrant:6333
```

`sandbox-worker` uploads artifacts to `/api/v1/upload/sandbox-artifact`. Keep `SANDBOX_ARTIFACT_UPLOAD_BASE_URL` on an internal API address; do not point it at `localhost` inside containers.

Sandbox sessions use worker affinity, not a shared filesystem. Each sandbox worker consumes `sandbox` plus its dedicated queue. New sessions bind only to a registered ready worker; subsequent jobs carry its instance and binding generation. Obsolete queued jobs are rejected rather than forwarded or replayed. Stateless jobs continue to use the shared `sandbox` queue.

Worker and storage identities are generated once on the retained sandbox disk, not from container/pod hostnames. Compose and local-dev Docker use isolated named volumes; Kubernetes/Helm use per-node DaemonSet host paths. Process/pod reconstruction on the same disk retains files; node/disk loss can produce an explicitly reported fresh-workspace reset after the bounded original-owner recovery window. See [Sandbox local persistence and recovery](#sandbox-local-persistence-and-recovery) for eligibility, isolation and data-loss tradeoffs.

Session metadata validation does not read the API/Agent worker's local sandbox directory. Skill package files and session cleanup run on the owning sandbox worker. Supplied Compose and Kubernetes deployments give API, Agent workers and sandbox workers the same virtual `SANDBOX_WORKSPACE_ROOT=/var/lib/clouisle/sandbox/jobs` and checkpoint path; **only sandbox workers mount the retained physical data directory**. Compose explicitly overrides `.env` paths on all three services so callers cannot embed a different path into commands. Helm uses `config.SANDBOX_WORKSPACE_ROOT` as the single source for every service and the sandbox mount location; change it there, not in `extraEnv`. Local-dev Docker preserves the host caller's configured virtual root and mounts its parent as an isolated named volume. Matching paths do not require a shared disk.

Drain sessions created by the old unversioned binding implementation while their original workers remain available. Their filesystem location and execution instance cannot be inferred safely. Upgrade all sandbox consumers before resuming session jobs; mixed old/new consumers cannot enforce recovery fencing.

### Volumes

| Volume | Purpose |
|--------|---------|
| `postgres_data` | PostgreSQL data |
| `redis_data` | Redis persistence |
| `qdrant_data` | Qdrant vector storage |
| `uploads_data` | User uploads and sandbox artifacts |
| `sandbox_data` | Worker disk identity, workspaces, checkpoints, locks and caches |

### Common Operations

```bash
# View logs
docker compose logs -f api
docker compose logs -f worker
docker compose logs -f bot-worker
docker compose logs -f sandbox-worker
docker compose logs -f beat
docker compose logs -f frontend

# Restart a single service
docker compose restart api

# Scale ordinary worker capacity, including shared WeChat poll work
docker compose up -d --scale worker=4
# Scale Bot queue capacity independently (each replica runs 4 processes)
docker compose up -d --scale bot-worker=2
# Add a separately named sandbox service + volume for additional sandbox capacity.

# Stop everything
docker compose down

# Stop and remove volumes (DESTROYS DATA)
docker compose down -v
```

---

## Kubernetes Deployment

### Prerequisites

- Kubernetes cluster 1.25+
- `kubectl` configured to apply either Kubernetes option
- Helm 3.x only for the Helm chart option
- Ingress controller, such as ingress-nginx
- Container images pushed to a registry accessible by the cluster
- A `ReadWriteMany` capable StorageClass for multiple API replicas using local upload storage; otherwise use one API replica or object storage

### Option A: Helm Chart (recommended)

For public Ingress, set `config.FRONTEND_URL` to the public origin before the first start. Leave it empty for a local demo without public links.

```bash
helm lint deploy/helm/clouisle \
  --set-string secrets.values.INTERNAL_API_TOKEN=lint-only-token
helm upgrade --install clouisle deploy/helm/clouisle \
  --namespace clouisle \
  --create-namespace \
  --set-string secrets.values.INTERNAL_API_TOKEN="$(openssl rand -hex 32)"

```

For production, create a Secret and use `values-production.yaml`:

```bash
kubectl create namespace clouisle
kubectl -n clouisle create secret generic clouisle-secret \
  --from-literal=SECRET_KEY='replace-with-strong-random-key' \
  --from-literal=POSTGRES_PASSWORD='replace-with-postgres-password' \
  --from-literal=REDIS_PASSWORD='replace-with-redis-password' \
  --from-literal=QDRANT_API_KEY='replace-with-qdrant-api-key' \
  --from-literal=SANDBOX_ARTIFACT_UPLOAD_API_KEY='replace-with-sandbox-artifact-key' \
  --from-literal=INTERNAL_API_TOKEN='replace-with-internal-upload-gateway-token'

helm upgrade --install clouisle deploy/helm/clouisle \
  --namespace clouisle \
  --create-namespace \
  -f deploy/helm/clouisle/values-production.yaml
```

See `deploy/helm/clouisle/README.md` for external PostgreSQL, Redis, and Qdrant examples.

### Option B: Generated single-file manifest

Generate a separate manifest with strong values for all required application secrets. The source
template is not changed, the output is mode `0600`, and the installer does **not** apply it.

```bash
curl -fsSL https://raw.githubusercontent.com/clouisle/Clouisle/main/deploy/install.sh | \
  CLOUISLE_DEPLOYMENT=k8s \
  CLOUISLE_K8S_MANIFEST="$PWD/clouisle-k8s.yaml" \
  CLOUISLE_YES=1 bash

# Review image, domain, and storage settings before applying.
kubectl apply -f ./clouisle-k8s.yaml
```

The generated document contains base64-encoded secrets; store it securely and do not commit it.
It contains `SECRET_KEY`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `QDRANT_API_KEY`,
`SANDBOX_ARTIFACT_UPLOAD_API_KEY`, and `INTERNAL_API_TOKEN`. The raw backend workloads wait in
their `wait-for-postgres` init containers until PostgreSQL accepts connections, preventing a
database startup race from turning into application restart loops.

### Option C: Manual single-file template

`deploy/k8s/clouisle.yaml` remains available for debugging or environments that need a manually
edited template.

```bash
# 1. Replace base64 Secret placeholders and set image/domain/storage values.
vi deploy/k8s/clouisle.yaml

# 2. Apply everything. Backend workloads wait for PostgreSQL automatically.
kubectl apply -f deploy/k8s/clouisle.yaml

# 3. Observe infrastructure readiness when diagnosing a cluster deployment.
kubectl -n clouisle wait --for=condition=ready pod -l app=postgres --timeout=120s
kubectl -n clouisle wait --for=condition=ready pod -l app=redis --timeout=120s
kubectl -n clouisle wait --for=condition=ready pod -l app=qdrant --timeout=120s
```

### Manifest Sections

| # | Resource | Notes |
|---|----------|-------|
| 1 | Namespace | `clouisle` |
| 2 | ConfigMap | Non-sensitive configuration |
| 3 | Secret | Passwords and keys |
| 4 | PostgreSQL | ParadeDB PG17 StatefulSet + headless Service + PVC |
| 5 | Redis | Deployment + Service |
| 6 | Qdrant | StatefulSet + headless Service + PVC |
| 7 | Uploads | Shared `uploads-data` PVC |
| 8 | API | Deployment + Service :8000 |
| 9 | Worker | Deployment, no Service |
| 10 | Bot Worker | Deployment, no Service (`bot_coordinator,bot_callback`) |
| 11 | Sandbox Worker | DaemonSet, one node-local worker per eligible node, no Service |
| 12 | Beat | Deployment, 1 replica, Recreate |
| 13 | Frontend | Deployment + Service :3000 |
| 14 | Ingress | `/api` → `api`, `/` → `frontend` |
The raw Kubernetes and Helm workers consume the same `default,agent,knowledge,workflow` queues, while the `bot-worker` Deployment consumes `bot_coordinator,bot_callback`. WeChat poll tasks use `default` and share the ordinary worker's configured concurrency slots, with existing `WECHAT_POLL_*` settings preserving bounded polling.

For existing deployments using the dedicated `wechat_poll` queue, temporarily keep the old poll worker running until that queue is drained. Stop it before applying the new deployment; the new version routes polls to `default`. Do not add a compatibility consumer for the old queue.

### Scaling

```bash
kubectl -n clouisle scale deployment worker --replicas=4
kubectl -n clouisle scale deployment bot-worker --replicas=2
kubectl -n clouisle scale deployment api --replicas=3
```

Keep `beat` at exactly one replica.

`uploads-data` is mounted only by `api`; workers and sandbox-worker read authorized attachments/documents through the authenticated internal upload gateway, while sandbox artifacts are uploaded through the API. Local upload storage needs `ReadWriteMany` only when scaling `api` beyond one replica. With `ReadWriteOnce`, keep `api` at one replica; normal workers scale independently, while sandbox capacity scales with eligible DaemonSet nodes.

### Sandbox local persistence and recovery

Compose retains the entire sandbox data directory in the `sandbox_data` named volume. Do not use `docker compose --scale sandbox-worker=...`: that would share one worker disk. Add a separately named service and volume for each additional worker. Removing the named volume (including `docker compose down -v`) destroys its workspaces and disk identity.

Kubernetes and Helm run one sandbox worker per eligible node using a **DaemonSet**, not a replicated Deployment. A pod replacement on the same node reopens its hostPath disk; the child supervisor restarts an exited Celery process without recreating the pod. A busy solo worker is not restarted merely because a task runs for a long time. Each Celery child gets a fresh instance ID; worker and storage IDs are retained in the disk sentinel, independently of pod names. `SANDBOX_NODE_ID` comes from `spec.nodeName`. Do not set one global `SANDBOX_WORKER_ID` for multiple worker disks.

By default all schedulable nodes are eligible. For a single sandbox node, label only that node; for multi-node capacity, apply the label to each intended node:

```bash
kubectl label node <node-name> clouisle-sandbox=true
helm upgrade --install clouisle deploy/helm/clouisle \
  --namespace clouisle \
  --set-string sandboxWorker.nodeSelector.clouisle-sandbox=true
```

For raw manifests, set `spec.template.spec.nodeSelector: {clouisle-sandbox: "true"}` on the sandbox-worker DaemonSet. Helm merges `sandboxWorker.nodeSelector` with the global selector and accepts additional `sandboxWorker.tolerations`. Existing Deployment installations must remove the old sandbox-worker Deployment before applying the DaemonSet; do not let both controllers mount the same disk.

The raw manifest stores data under `/var/lib/clouisle/clouisle/sandbox` on each node. Helm defaults to `/var/lib/clouisle/<namespace>/<release>/sandbox`; override `sandboxWorker.localDataPath` only with an exclusive path for this worker installation. The complete parent of `SANDBOX_WORKSPACE_ROOT` is mounted, retaining workspaces, checkpoints, locks, caches and identities. Host paths must be writable by the configured worker UID (root by default); restricted Pod Security policies may reject hostPath, `SYS_ADMIN`, `SETFCAP`, `NET_ADMIN` or the unconfined seccomp profile needed by Bubblewrap and the isolated egress bridge. Grant those permissions only to trusted sandbox nodes and keep distinct installations on separate paths.

This is **node-local storage, not shared or distributed storage**. Node/disk loss does not preserve old workspace contents. During a bounded recovery window, the runtime prefers a healthy instance with the original disk; afterward it can bind a prepared fresh workspace on a healthy worker and explicitly report workspace loss. A node replacement with an empty disk generates a different storage/worker identity and cannot masquerade as the old disk. Losing the only eligible node leaves no ready capacity until another eligible node is available. Redis outages do not authorize a reset.

### Logs

```bash
kubectl -n clouisle logs -f deployment/api
kubectl -n clouisle logs -f deployment/worker
kubectl -n clouisle logs -f deployment/bot-worker
kubectl -n clouisle logs -f daemonset/sandbox-worker
kubectl -n clouisle logs -f deployment/beat
kubectl -n clouisle logs -f deployment/frontend
```

---

## Environment Variables

| Variable | Required | Compose default | Description |
|----------|----------|-----------------|-------------|
| `SECRET_KEY` | Yes | placeholder | JWT signing key and default sandbox upload signing basis |
| `API_BASE_URL` | Set by Compose | `http://api:8000` | Internal API address; not a Compose `.env` setting |
| `SANDBOX_ARTIFACT_UPLOAD_BASE_URL` | No | Inherits `API_BASE_URL` | Optional override for sandbox artifact uploads |
| `FRONTEND_URL` | Yes | `http://localhost:3000` | Public site origin used to seed `site_url` |
| `BACKEND_CORS_ORIGINS` | Yes | `["http://localhost:3000"]` | JSON array of allowed frontend origins |
| `POSTGRES_SERVER` | Yes | `db` | PostgreSQL host |
| `POSTGRES_PASSWORD` | Yes | empty | PostgreSQL password |
| `REDIS_HOST` | Yes | `redis` | Redis host |
| `REDIS_PASSWORD` | Recommended | empty | Redis password |
| `QDRANT_URL` | Yes | `http://qdrant:6333` | Qdrant URL |
| `QDRANT_API_KEY` | Recommended | empty | Qdrant API key |
| `RETRIEVAL_HYBRID_KILL_SWITCH` | No | `false` | Emergency environment override that forces vector-only retrieval |
| `RETRIEVAL_SHADOW_ENABLED` | No | `false` | Run hybrid retrieval in shadow for rollout-excluded teams; stores IDs, ranks, versions, and latency only |
| `SANDBOX_WORKER_CONCURRENCY` | No | `1` | Sandbox worker concurrency |
| `SANDBOX_WORKSPACE_ROOT` | No | `/var/lib/clouisle/sandbox/jobs` | Common virtual workspace root for API/Agent/sandbox; retained physical disk is mounted only by sandbox |
| `SANDBOX_WORKER_HEARTBEAT_SECONDS` | No | `5` | Independent readiness refresh interval |
| `SANDBOX_WORKER_HEARTBEAT_TTL_SECONDS` | No | `20` | Readiness lease TTL; must exceed refresh interval |
| `SANDBOX_WORKER_RECOVERY_SECONDS` | No | `30` | Bounded original-disk recovery window |
| `SANDBOX_SESSION_MAX_RESETS` | No | `1` | Maximum fresh-workspace replacements per logical session |
| `SANDBOX_SUPERVISOR_MAX_RESTARTS` | No | `3` | Same-node child restart limit before container restart |
| `TAVILY_API_KEY` | No | empty | Legacy one-time site search import only; use the admin UI for new configurations |

---

## Troubleshooting

**API can't connect to database**
- Check `docker compose ps db` or `kubectl -n clouisle get pods -l app=postgres`.
- Verify `POSTGRES_SERVER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB`.

**Frontend cannot reach API**
- Confirm your external proxy or Ingress sends `/api/*` to `api:8000`.
- In Compose, verify `docker compose logs -f api` and `curl http://localhost:8000/api/v1/health`.

**Sandbox artifacts are not uploaded**
- Verify `API_BASE_URL` (or the optional `SANDBOX_ARTIFACT_UPLOAD_BASE_URL` override) points to the internal API.
- Check `docker compose logs -f sandbox-worker` or `kubectl -n clouisle logs -f daemonset/sandbox-worker`.
- Ensure `SECRET_KEY` is the same for `api` and `sandbox-worker`, unless `SANDBOX_ARTIFACT_UPLOAD_API_KEY` is configured.

**Worker not processing tasks**
- Check `worker` logs for general queues and `bot-worker` logs for `bot_coordinator`/`bot_callback` tasks, including Redis connection or auth errors.
- Verify `REDIS_HOST` and `REDIS_PASSWORD`.

**PostgreSQL and lexical search prerequisites**
- Compose, raw Kubernetes, and Helm use `registry.cn-shanghai.aliyuncs.com/clouisle/clouisle-postgres-pg-search:0.24.3-pg17-alpine1` by default. This Clouisle-maintained Alpine/musl image requires full amd64 and arm64 qualification whenever Alpine, PostgreSQL, Rust, pgrx, or pg_search changes.
- Built-in deployments start with `shared_preload_libraries=pg_search,pg_stat_statements` plus `pg_stat_statements.track=all`.
- External PostgreSQL must be PostgreSQL 17 or newer with pg_search 0.24.3 installed and `pg_search,pg_stat_statements` preloaded. Confirm your organization has approved pg_search's AGPL or commercial license before deployment.
- Restart PostgreSQL after changing `shared_preload_libraries`; ensure the application database user can create the required extensions or have the database administrator create them.
- Existing PostgreSQL 16 volumes cannot be mounted directly by PostgreSQL 17. Migrate with `pg_dump`/restore or `pg_upgrade` during a planned maintenance window before switching images.

**Beat running duplicate schedules**
- Ensure only one `beat` replica is running.

**Old backend commands no longer work**
- Replace `backend` service references with `api`, for example `docker compose logs -f api`.
