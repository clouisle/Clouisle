# Environment Variables

This document provides a complete reference of environment variables used in Clouisle.

## Overview

Environment variables configure:

- **Application settings**: URLs, timezone, CORS
- **Database connections**: PostgreSQL, Redis, Qdrant
- **Security**: Secret key, JWT algorithm, token lifetime
- **Internal services**: API URLs, internal tokens, upload storage mode
- **Retrieval & streaming**: Hybrid retrieval switches, stream timeouts
- **Sandbox runtime**: Sandbox worker configuration
- **External APIs**: Tavily search key

## Configuration System

Clouisle's configuration is not env-only. Values are resolved from three layers:

1. **Backend environment variables** — the variables in the Backend Settings section are read by `backend/app/core/config.py` (Pydantic `Settings`, loaded from `.env` at the project root or the deployment directory). The frontend build/runtime variables documented later are handled by Next.js instead and are not backend `Settings` fields.
2. **Database `SiteSetting` model** — runtime settings that admins manage through the admin UI and are stored in PostgreSQL (`backend/app/models/site_setting.py`). These include SMTP/email, registration, SSO, upload size limits, session timeout, default language, and more. They are **not** environment variables.
3. **LLM provider models** — LLM API keys, base URLs, and model configurations are stored in database models (admin-managed per provider), **not** in environment variables.

Deployment files (`deploy/docker-compose.yml`, Helm values, `deploy/k8s/clouisle.yaml`) set the container-relevant backend values explicitly (e.g. `POSTGRES_SERVER=db`, `API_BASE_URL=http://api:8000`), overriding `.env` defaults. `API_BASE_URL` and `API_INTERNAL_BASE_URL` stay on the private container network; use `PUBLIC_API_URL`, `FRONTEND_URL`, and `BACKEND_CORS_ORIGINS` for browser-facing origins.

## Configuration File

### .env File

**Location**: Root directory of the project for local development; `<installation-directory>/.env` for Docker Compose deployments (see `deploy/.env.example`).

**Format**:
```bash
# Comments start with #
VARIABLE_NAME=value
ANOTHER_VARIABLE=another_value
```

**Example .env file**:
```bash
# Application
PROJECT_NAME=Clouisle
SECRET_KEY=changethis-to-a-secure-random-secret-key
TIMEZONE=Asia/Shanghai

# Internal service URLs; keep these on the private container network.
API_BASE_URL=http://api:8000
API_INTERNAL_BASE_URL=http://api:8000

# Public/browser origins
PUBLIC_API_URL=
FRONTEND_URL=http://localhost:3000
BACKEND_CORS_ORIGINS=["http://localhost:3000"]

# Database
POSTGRES_SERVER=db
POSTGRES_PORT=5432
POSTGRES_DB=clouisle
POSTGRES_USER=postgres
POSTGRES_PASSWORD=secure_password

# Redis
REDIS_HOST=redis
REDIS_PORT=6379
REDIS_PASSWORD=secure_password

# Qdrant
VECTOR_BACKEND=qdrant
QDRANT_URL=http://qdrant:6333
QDRANT_API_KEY=

# Internal service authentication (required)
INTERNAL_API_TOKEN=generate-a-secure-random-token

UPLOAD_STORAGE_MODE=remote
```

## Backend Settings Variables

The variables in this section are read by the backend Pydantic `Settings` class (`backend/app/core/config.py`). They are distinct from the frontend build-time and runtime variables documented near the end of this page; `NEXT_PUBLIC_*`, `BACKEND_INTERNAL_URL`, and `DEV_ALLOWED_ORIGINS` are not backend `Settings` fields.

### PROJECT_NAME

**Description**: Display name of the application

**Required**: No

**Default**: `Clouisle`

**Example**:
```bash
PROJECT_NAME=Clouisle
```

### API_V1_STR

**Description**: URL path prefix under which the backend mounts all API routers (`app.include_router(api_router, prefix=settings.API_V1_STR)` in `backend/app/main.py`). It must match the frontend build arg `NEXT_PUBLIC_API_URL` (default `/api/v1` in `deploy/dockerfiles/frontend.Dockerfile`) and the ingress/proxy paths that forward `/api/v1` to the backend.

**Required**: No

**Default**: `/api/v1`

**Example**:
```bash
API_V1_STR=/api/v1
```

### API_BASE_URL

**Description**: Internal API URL used by services (file access, sandbox artifact upload, internal calls). Put public domains in `PUBLIC_API_URL` / `FRONTEND_URL` / `BACKEND_CORS_ORIGINS`.

**Required**: Yes in deployments

**Default**: `http://localhost:8000`

**Example**:
```bash
API_BASE_URL=http://api:8000
```

### PUBLIC_API_URL

**Description**: Public API origin used when workflow file URLs must be absolute (browser-visible links)

**Required**: No

**Default**: *(empty)*

**Example**:
```bash
PUBLIC_API_URL=https://example.com
```

### FRONTEND_URL

**Description**: Frontend URL, used for SSO redirect URIs

**Required**: Yes in deployments

**Default**: `http://localhost:3000`

**Example**:
```bash
FRONTEND_URL=https://clouisle.example.com
```

### TIMEZONE

**Description**: Server timezone (affects scheduled tasks)

**Required**: No

**Default**: `Asia/Shanghai`

**Example**:
```bash
TIMEZONE=Asia/Shanghai
```

### BACKEND_CORS_ORIGINS

**Description**: Allowed CORS origins. Accepts a JSON array or a comma-separated list.

**Required**: No

**Default**: `["http://localhost:3000"]`

**Example**:
```bash
BACKEND_CORS_ORIGINS=["https://clouisle.example.com","https://app.example.com"]
```

**Production**: Always specify exact origins, never `*`.

## Security Settings

### SECRET_KEY

**Description**: Application secret key used for JWT signing

**Required**: Yes

**Default**: `changethis-to-a-secure-random-secret-key`

**Example**:
```bash
SECRET_KEY=your-very-secure-random-key-here
```

**Generate**:
```bash
openssl rand -base64 32
```

**Security**:
- Must be random and unique
- Never commit to git
- Change if compromised (changing it invalidates all existing sessions)

### ALGORITHM

**Description**: JWT signing algorithm

**Required**: No

**Default**: `HS256`

**Values**: `HS256`, `HS384`, `HS512`

**Example**:
```bash
ALGORITHM=HS256
```

### TOOL_SECRET_KEYS

**Description**: Envelope keyring for tool-domain secrets (tool connections, tool execution parameters, OAuth client secrets/PKCE verifiers, tool interaction responses). One or more `key_id:fernet_key` entries, comma separated. Ciphertext embeds the key id (`enc:tool:v1:<key_id>:<token>`), so old keys remain decryptable during rotation.

**Required**: No at first boot; **yes for production** once rotation is used. When unset, the deployment derives a single fallback key from `SECRET_KEY` (key id `secret_key`) so upgrades keep working; that fallback is runtime-only, not a production keyring.

**Example**:
```bash
TOOL_SECRET_KEYS=2026-10:zX7...base64url...,2026-01:Qm3...base64url...
```

**Generate a key**:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Security**:
- Fernet keys are urlsafe-base64 32-byte values; store them in the deployment secret manager, never in git.
- Do not reuse `SECRET_KEY` as a tool key in production; inject dedicated keys.
- Unprefixed legacy ciphertext (created before the keyring existed) is still decrypted through `SECRET_KEY` until rotated, then can be forgotten.

### TOOL_SECRET_PRIMARY_KEY_ID

**Description**: Key id used for every new tool-domain encryption. Must exist in `TOOL_SECRET_KEYS`.

**Required**: When `TOOL_SECRET_KEYS` contains more than one key.

**Example**:
```bash
TOOL_SECRET_PRIMARY_KEY_ID=2026-10
```

#### Rotating tool secret keys

1. Add the new key to `TOOL_SECRET_KEYS` alongside the current one; deploy with the **old** primary id.
2. Switch `TOOL_SECRET_PRIMARY_KEY_ID` to the new id and roll every API/worker process. New writes use the new key; old ciphertext still decrypts.
3. Dry-run the rewrap:
   ```bash
   cd backend
   python -m app.core.tool_secret_rotation --dry-run
   ```
   Review `source_key_ids` (which key ids still have rows), `failed` (undecryptable rows, row ids only), and `conflicts`.
4. Run the real rotation (compare-and-swap per row; concurrent token/approval writes are reported as conflicts, not overwritten):
   ```bash
   python -m app.core.tool_secret_rotation
   ```
   Re-run until `failed=0` and `source_key_ids` only show the primary id (resolve conflicts by re-running). The command exits non-zero if any value cannot be decrypted.
5. Verify backups/restore are valid, then remove the retired key from `TOOL_SECRET_KEYS`. Never remove a key while `source_key_ids` still lists it.

   Waiting Agent runs can also contain encrypted, unstarted tool calls. The rotation command does not rewrap these run payloads; keep old keys until all waiting or queued Agent runs using them have finished or been stopped.

   Deploy this version to all Agent workers before relying on multi-tool approval continuation. Before rolling back to a version without this support, finish or stop runs waiting on multi-tool approvals; older workers cannot resume their saved calls.

The command never prints plaintext or key material; failures are reported by row UUID/key id only.

### ACCESS_TOKEN_EXPIRE_MINUTES

**Description**: JWT access token lifetime in minutes — the config fallback used by `create_access_token` when no explicit expiry is passed. Actual session duration is controlled by the database `session_timeout_days` site setting (admin-configurable, default **30 days**), which login/SSO flows pass as an explicit expiry; this env only kicks in when no explicit expiry is provided.

**Required**: No

**Default**: `11520` (8 days) — JWT fallback only; effective session default is the `session_timeout_days` site setting (30 days)

**Example**:
```bash
ACCESS_TOKEN_EXPIRE_MINUTES=11520
```

## Database Configuration

### PostgreSQL

#### POSTGRES_SERVER

**Description**: PostgreSQL server hostname

**Required**: Yes

**Default**: `localhost`

**Example**:
```bash
POSTGRES_SERVER=db
```

#### POSTGRES_PORT

**Description**: PostgreSQL server port

**Required**: No

**Default**: `5432`

**Example**:
```bash
POSTGRES_PORT=5432
```

#### POSTGRES_DB

**Description**: Database name

**Required**: Yes

**Default**: `clouisle`

**Example**:
```bash
POSTGRES_DB=clouisle
```

#### POSTGRES_USER

**Description**: Database username

**Required**: Yes

**Default**: `postgres`

**Example**:
```bash
POSTGRES_USER=postgres
```

#### POSTGRES_PASSWORD

**Description**: Database password

**Required**: Yes (Compose refuses to start without it)

**Default**: `password` (config default; `deploy/.env.example` leaves it empty)

**Example**:
```bash
POSTGRES_PASSWORD=secure_password_here
```

**Security**: Use strong password, never commit to git

#### DATABASE_URL

**Description**: Complete database connection URL. If set, overrides the individual `POSTGRES_*` variables.

**Required**: No

**Format**: `postgres://user:password@host:port/database`

**Example**:
```bash
DATABASE_URL=postgres://clouisle:password@db:5432/clouisle
```

### Redis

#### REDIS_HOST

**Description**: Redis server hostname

**Required**: Yes

**Default**: `localhost`

**Example**:
```bash
REDIS_HOST=redis
```

#### REDIS_PORT

**Description**: Redis server port

**Required**: No

**Default**: `6379`

**Example**:
```bash
REDIS_PORT=6379
```

#### REDIS_PASSWORD

**Description**: Redis password

**Required**: No (but recommended)

**Default**: None

**Example**:
```bash
REDIS_PASSWORD=secure_password_here
```

## Collaboration

Colsland document collaboration runs inside the API workers. Rooms are synchronized between workers through Redis, so no separate service or port is required.

#### COLLAB_MENTIONS_ENABLED

**Description**: Permit new document mention intents and expose the mention menu. Defaults to `false`. Deploy all API workers and schema-aware clients first; enable only after old workers have stopped. Restart all API workers consistently when changing it. In the Helm chart set `extraEnv.COLLAB_MENTIONS_ENABLED: "true"`; the value is not part of the default `config` map. During the rollout, route both ticket requests and WebSocket upgrades to upgraded instances only: a ticket issued by an old instance carries no mention capability and is rejected with HTTP `403` by an upgraded instance when the document contains mentions. Existing mentions remain readable, and already committed intents may be replayed when disabled. This setting does not make old workers safe to run against documents containing mentions; do not roll back to an incompatible editor or server without a maintenance-window migration.

**Default**: `false`

```bash
COLLAB_MENTIONS_ENABLED=true
```

#### COLLAB_MENTION_IDLE_SECONDS

**Default**: `20`. Inactivity period before a committed mention becomes eligible for delivery. Block edits extend the deadline; leaving the block can release it sooner. The periodic delivery sweep runs every minute, so fallback delivery can occur later than this interval.

#### COLLAB_MENTION_MAX_WAIT_SECONDS

**Default**: `600`. Maximum time continuous editing can defer a mention notification.

#### COLLAB_MENTION_BARRIER_TTL_SECONDS

**Default**: `60`. Lifetime of the same-WebSocket persistence barrier used before an early release. Expired barriers must be obtained again.

The delayed-delivery semantics require the schema bootstrap and **all API and Celery workers** to be upgraded before enabling mentions. Older workers can deliver an insertion-time excerpt even after a mention is deleted.

#### COLLAB_TICKET_TTL_SECONDS

**Description**: Lifetime of a document collaboration ticket (the JWT sent as the WebSocket subprotocol)

**Required**: No

**Default**: `120`

**Example**:
```bash
COLLAB_TICKET_TTL_SECONDS=120
```

#### COLLAB_BOOTSTRAP_CLAIM_SECONDS

**Description**: Lease granted to the first editor converting a legacy JSON snapshot into Yjs state. Other clients receive `409` until the lease is consumed, released or expires. Keep it short: a client that claims and then closes the tab recovers within this window.

**Required**: No

**Default**: `5`

**Example**:
```bash
COLLAB_BOOTSTRAP_CLAIM_SECONDS=5
```

#### COLLAB_CHECKPOINT_EVERY_UPDATES

**Description**: Number of new Yjs updates after which a replay checkpoint is written. Checkpoints are derived indexes; they never delete operation-log rows. Retention and archiving are configured in **Admin → Storage settings** (`document_history_retention_days`, `document_history_archive_enabled`).

**Required**: No

**Default**: `500`

**Example**:
```bash
COLLAB_CHECKPOINT_EVERY_UPDATES=500
```

#### COLLAB_CHECKPOINT_INTERVAL_SECONDS

**Description**: Maximum interval between replay checkpoints for an open room with new updates.

**Required**: No

**Default**: `300`

**Example**:
```bash
COLLAB_CHECKPOINT_INTERVAL_SECONDS=300
```

#### COLLAB_MAX_UPDATE_BYTES

**Description**: Largest single Yjs update accepted from a client. Larger messages close the socket with `4409`.

**Required**: No

**Default**: `1048576` (1 MiB)

**Example**:
```bash
COLLAB_MAX_UPDATE_BYTES=1048576
```

#### COLLAB_MAX_AWARENESS_BYTES

**Description**: Largest awareness (presence/cursor) message accepted from a client

**Required**: No

**Default**: `65536` (64 KiB)

**Example**:
```bash
COLLAB_MAX_AWARENESS_BYTES=65536
```

#### COLLAB_MAX_STATE_BYTES

**Description**: Largest total Yjs state for one document. A room that grows past this is closed and later connections are rejected with `4409`; the snapshot API keeps its own 8 MiB limit.

**Required**: No

**Default**: `8388608` (8 MiB)

**Example**:
```bash
COLLAB_MAX_STATE_BYTES=8388608
```

#### COLLAB_AUTH_RECHECK_SECONDS

**Description**: Interval at which open collaboration sockets re-check project access. Removed members and demoted roles are disconnected within this window.

**Required**: No

**Default**: `60`

**Example**:
```bash
COLLAB_AUTH_RECHECK_SECONDS=60
```

#### COLLAB_DB_CONCURRENCY

**Description**: Maximum concurrent collaboration database operations per API worker. Keeps document persistence from starving HTTP requests on the shared connection pool.

**Required**: No

**Default**: `2`

**Example**:
```bash
COLLAB_DB_CONCURRENCY=2
```

#### COLLAB_MEDIA_URL_TTL_SECONDS

**Description**: Lifetime of signed URLs minted for protected project media (`image/audio/video/file` blocks)

**Required**: No

**Default**: `1800`

**Example**:
```bash
COLLAB_MEDIA_URL_TTL_SECONDS=1800
```

#### COLLAB_SEND_TIMEOUT_SECONDS

**Description**: Per-client timeout when relaying awareness messages; a client that cannot accept a frame within this window is dropped.

**Required**: No

**Default**: `5`

**Example**:
```bash
COLLAB_SEND_TIMEOUT_SECONDS=5
```

The Celery broker and result backend are derived from `REDIS_HOST`/`REDIS_PORT`/`REDIS_PASSWORD` (`redis://.../0` broker, `redis://.../1` backend) in `backend/app/core/celery.py`. There are no separate `REDIS_URL`/`CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND` variables.

### Qdrant (Vector Database)

#### VECTOR_BACKEND

**Description**: Vector database backend

**Required**: No

**Default**: `qdrant`

**Example**:
```bash
VECTOR_BACKEND=qdrant
```

#### QDRANT_URL

**Description**: Complete Qdrant connection URL

**Required**: Yes

**Format**: `http://host:port`

**Example**:
```bash
QDRANT_URL=http://qdrant:6333
```

#### QDRANT_API_KEY

**Description**: Qdrant API key (if authentication enabled)

**Required**: No

**Default**: None

**Example**:
```bash
QDRANT_API_KEY=your-api-key-here
```

#### QDRANT_COLLECTION_PREFIX

**Description**: Qdrant collection name prefix

**Required**: No

**Default**: `kb_dim`

**Example**:
```bash
QDRANT_COLLECTION_PREFIX=kb_dim
```

#### QDRANT_DISTANCE

**Description**: Vector distance metric

**Required**: No

**Default**: `Cosine`

**Example**:
```bash
QDRANT_DISTANCE=Cosine
```

## Internal Service Configuration

### INTERNAL_API_TOKEN / INTERNAL_API_TOKEN_FILE

**Description**: Shared secret token that authenticates worker → API requests on the internal upload gateway (`/internal/uploads/...` in `backend/app/api/v1/endpoints/internal_uploads.py`). `INTERNAL_API_TOKEN_FILE` points at a file containing the token (used in Kubernetes); the file takes precedence when set.

**Required**: Yes for Compose (`docker-compose.yml` fails fast if unset) and Kubernetes

**Default**: *(empty)*

**Example**:
```bash
INTERNAL_API_TOKEN=generate-a-secure-random-token
# or
INTERNAL_API_TOKEN_FILE=/var/run/secrets/clouisle/internal-api-token
```

**Generate**:
```bash
openssl rand -hex 32
```

### API_INTERNAL_BASE_URL

**Description**: Internal base URL used by the worker process to reach the API for the upload gateway when `UPLOAD_STORAGE_MODE=remote`.

**Required**: No

**Default**: *(empty; Compose sets it to `http://api:8000`)*

**Example**:
```bash
API_INTERNAL_BASE_URL=http://api:8000
```

### UPLOAD_STORAGE_MODE

**Description**: How worker processes access uploaded files: `local` (api process only) or `remote` (worker reaches files through the authenticated API gateway).

**Required**: No

**Default**: `local`

**Values**: `local`, `remote`

**Example**:
```bash
UPLOAD_STORAGE_MODE=remote
```

In the supplied Compose/K8s deployments the `worker` and `sandbox-worker` services set `remote` — they have **no** uploads volume mount.

## Retrieval Configuration

### RETRIEVAL_HYBRID_KILL_SWITCH

**Description**: Emergency environment override that forces vector-only retrieval (disables the hybrid lexical/vector path). Lexical search uses pg_search in PostgreSQL; Qdrant remains the vector backend.

**Required**: No

**Default**: `false`

**Values**: `true`, `false`

**Example**:
```bash
RETRIEVAL_HYBRID_KILL_SWITCH=false
```

### RETRIEVAL_SHADOW_ENABLED

**Description**: Run hybrid retrieval in shadow mode for rollout-excluded teams; stores IDs, ranks, versions, and latency only.

**Required**: No

**Default**: `false`

**Values**: `true`, `false`

**Example**:
```bash
RETRIEVAL_SHADOW_ENABLED=false
```

### RAG_QUERY_CONTEXTUALIZATION_ENABLED

**Description**: Enable best-effort standalone query rewrite for conversational AUTO retrieval.

**Required**: No

**Default**: `false`

**Values**: `true`, `false`

**Example**:
```bash
RAG_QUERY_CONTEXTUALIZATION_ENABLED=false
```

### RAG_QUERY_CONTEXTUALIZATION_TIMEOUT_SECONDS

**Description**: Timeout (seconds) for the contextualization LLM call.

**Required**: No

**Default**: `2.0`

**Example**:
```bash
RAG_QUERY_CONTEXTUALIZATION_TIMEOUT_SECONDS=2.0
```

## Streaming Timeouts

Streaming behavior defaults (seconds), all configurable in `config.py`:

| Variable | Default | Description |
|---|---|---|
| `STREAM_GLOBAL_TIMEOUT` | `3600` | Global cap for a streaming response (60 minutes) |
| `STREAM_GLOBAL_TIMEOUT_WITH_TOOLS` | `5400` | Global cap when the agent has a tool runtime (90 minutes) |
| `STREAM_HEARTBEAT_INTERVAL` | `15` | Heartbeat interval sent to the client |
| `STREAM_IDLE_TIMEOUT` | `180` | Max seconds between model stream chunks |
| `STREAM_HTTP_CONNECT_TIMEOUT` | `10` | LLM HTTP client connect timeout |
| `STREAM_HTTP_READ_TIMEOUT` | `200` | LLM HTTP client read timeout |
| `STREAM_HTTP_REASONING_READ_TIMEOUT` | `300` | LLM HTTP read timeout for reasoning models |
| `STREAM_HTTP_WRITE_TIMEOUT` | `10` | LLM HTTP client write timeout |
| `STREAM_TOOL_TIMEOUT_HTTP` | `30` | Tool execution timeout for HTTP tools |
| `STREAM_TOOL_TIMEOUT_CODE` | `60` | Tool execution timeout for code tools |
| `STREAM_TOOL_TIMEOUT_MCP` | `60` | Tool execution timeout for MCP tools |
| `STREAM_TOOL_TIMEOUT_DOWNLOAD` | `60` | Tool execution timeout for downloads |

## Celery / Background Tasks

### CELERY_VISIBILITY_TIMEOUT_SECONDS

**Description**: Celery broker visibility timeout (how long an unacked task stays reserved).

**Required**: No

**Default**: `3600`

**Example**:
```bash
CELERY_VISIBILITY_TIMEOUT_SECONDS=3600
```

### KB_PROCESSING_RECOVERY_AFTER_SECONDS

**Description**: Delay before knowledge-base processing tasks that died mid-flight are recovered and requeued.

**Required**: No

**Default**: `600`

**Example**:
```bash
KB_PROCESSING_RECOVERY_AFTER_SECONDS=600
```

### WeChat polling limits

Set the same limits on ordinary worker replicas. Polling uses their existing `default` queue; `python main.py worker` consumes it by default. No dedicated polling worker is required. Polling and other tasks share worker slots.

| Variable | Default | Allowed range | Meaning |
| --- | --- | --- | --- |
| `WECHAT_POLL_BATCH_SIZE` | `64` | `1–512` | Maximum bindings claimed in one finite polling batch |
| `WECHAT_POLL_CONCURRENCY` | `16` | `1–128` | Maximum simultaneous requests in each executing batch; also caps its shared HTTP connection pool |
| `WECHAT_POLL_MAX_BATCHES` | `8` | `1–128` | Deployment-wide bound on claimed queued/running batches, not a per-worker multiplier |

The dispatcher runs every three seconds while a platform WeChat feature is enabled. It claims oldest-due bindings in PostgreSQL and publishes only identifiers and an ownership token. Batch work is cancelled after 30 seconds; Celery enforces 40-second soft and 45-second hard limits, below the 90-second claim lease. A crashed or unpublished batch becomes eligible again after lease expiry; stale deliveries cannot execute a replacement claim. Increasing replicas increases execution capacity only up to the global in-flight batch cap. No upstream throughput or fixed user-capacity guarantee is implied.

## External API Keys

### TAVILY_API_KEY

**Description**: Legacy Tavily bootstrap credential. On the first site-search migration it is imported only when no global Tavily credential exists; subsequent runtime searches do not read this variable. Rotate keys in the administrator's Web Search configuration instead. Existing Agent/team keys are never promoted to site scope.

**Required**: No

**Default**: None

**Example**:
```bash
TAVILY_API_KEY=tvly-xxxxxxxx
```

> **Note**: LLM provider keys (OpenAI-compatible, Anthropic, etc.) are **not** environment variables — they are configured per provider in database models and managed through the admin UI.

## Sandbox Runtime

| Variable | Generic Default | Deployment Default | Description |
|---|---|---|---|
| `SANDBOX_RUNTIME_ENABLED` | `true` | `true` | Route code, Bash, skill, and workflow execution through the sandbox runtime |
| `SANDBOX_FILESYSTEM_ISOLATION_ENABLED` | `true` | `true` | Launch executable payloads in a Bubblewrap mount namespace |
| `SANDBOX_FILESYSTEM_ISOLATION_BINARY` | `bwrap` | `/usr/bin/bwrap` | Bubblewrap executable name or absolute path |
| `SANDBOX_WORKER_CONCURRENCY` | `1` | `1` | Sandbox Celery worker concurrency |
| `SANDBOX_WORKER_ID` | Empty; generated and persisted on the worker disk | Leave unset for generated per-disk identity | Optional explicit identity; a retained disk keeps its worker/storage IDs, and an explicit value must match its on-disk sentinel |
| `SANDBOX_NODE_ID` | Empty; hostname | Kubernetes sets `spec.nodeName`; Compose sets `compose-local` | Node identity used to prefer the original node during bounded recovery |
| `SANDBOX_WORKER_INSTANCE_ID` | Empty; generated per process | Supervisor assigns a fresh ID per Celery child | Process incarnation; do not reuse across worker restarts |
| `SANDBOX_WORKER_HEARTBEAT_SECONDS` | `5` | `5` | Interval for the independent sandbox-worker readiness heartbeat |
| `SANDBOX_WORKER_HEARTBEAT_TTL_SECONDS` | `20` | `20` | Redis readiness lease lifetime; must exceed the heartbeat interval |
| `SANDBOX_WORKER_RECOVERY_SECONDS` | `30` | `30` | Positive upper bound for a recovery attempt, further capped by the original job deadline; `0` is invalid |
| `SANDBOX_RECOVERY_POLL_SECONDS` | `0.5` | `0.5` | Polling interval while waiting for a worker lease or physical preparation |
| `SANDBOX_SESSION_MAX_RESETS` | `1` | `1` | Maximum fresh-workspace generation replacements per session |
| `SANDBOX_SUPERVISOR_RESTART_SECONDS` | `1` | `1` | Delay before restarting an exited supervised Celery child on the retained disk |
| `SANDBOX_SUPERVISOR_MAX_RESTARTS` | `3` | `3` | Maximum child-process restarts before the sandbox-worker container exits |
| `SANDBOX_WORKSPACE_ROOT` | `/tmp/clouisle-sandbox/jobs` | Same | Root directory for job and session workspaces |
| `SANDBOX_CHECKPOINT_ROOT` | Empty | Empty | Local full-tree checkpoints; defaults to a `checkpoints` sibling of `SANDBOX_WORKSPACE_ROOT` |
| `SANDBOX_WORKSPACE_IDLE_SECONDS` | `900` | `900` | Idle time before an inactive session workspace is checkpointed and evicted |
| `SANDBOX_CHECKPOINT_TIMEOUT_SECONDS` | `120` | `120` | Maximum wait for an owning worker to acknowledge a round checkpoint |
| `SANDBOX_MAX_DISK_MB` | `8192` | Same | Maximum workspace disk limit accepted by policy |
| `SANDBOX_PACKAGE_INSTALL_TIMEOUT_SECONDS` | `300` | Same | Maximum time allowed for Python/Node dependency installation; timed-out installs are terminated and not cached |
| `SANDBOX_TASK_MEMORY_MB` | `1024` | Same | Per-process address-space limit set by `prlimit`; aggregate memory remains bounded by worker container/Pod limits |
| `SANDBOX_TASK_MAX_FILE_SIZE_MB` | `1024` | Same | Per-file size limit; does not impose a total workspace quota |
| `SANDBOX_TASK_MAX_OPEN_FILES` | `256` | Same | File-descriptor limit inherited by sandbox child processes |
| `SANDBOX_TASK_MAX_CPU_SECONDS` | `600` | Same | Maximum CPU seconds per process launch; the task timeout can lower this value |
| `SANDBOX_SESSION_TTL_HOURS` | `24` | Same | Session lifetime before cleanup |
| `SANDBOX_RESULT_TTL_SECONDS` | `86400` | Same | Redis result retention period |

Each sandbox worker consumes the shared `sandbox` queue plus its own dedicated affinity queue. Redis records the session's worker, instance, node, storage and workspace generation; a session is marked ready only after that worker acknowledges physical workspace preparation. Deployments give API, Agent workers and sandbox workers the same virtual workspace/checkpoint paths, but **only sandbox workers mount the physical data volume**. Keep each worker's workspace, checkpoint, identity, lock and cache directories together on its own retained local disk; they are not replicated or shared across nodes. Compose caps the sandbox worker at 2 CPU, 2 GiB and 512 processes; Kubernetes caps CPU/memory in the Pod and requires the cluster's kubelet `podPidsLimit` setting to cap process count.

When a Celery child restarts on the same retained disk, it receives a new instance ID and the runtime can restore its session from that disk's checkpoint. If the original storage remains unavailable through the bounded recovery window, the runtime can prepare a fresh workspace on a healthy worker and atomically advance the session generation, subject to `SANDBOX_SESSION_MAX_RESETS`. AgentRun receives a `WORKSPACE_RESET` notice and must replan: old workspace paths, edit snapshots and process state are gone. Queued messages from an older generation are rejected. If a running command's completion is uncertain, it is reported as uncertain and is never automatically replayed. These settings do not protect against permanent loss of unreplicated files on the old node.

Sandbox external-host access is configured in [Settings → Security → Sandbox Egress Allowlist](../admin-guide/settings/system-settings.md#sandbox-egress-allowlist), not by an environment variable. The policy is reloaded for each sandbox job.

The generic application and supplied sandbox-worker deployments enable filesystem isolation. The generic Bubblewrap binary name is `bwrap`; the supplied sandbox-worker image uses `/usr/bin/bwrap`:

```bash
SANDBOX_FILESYSTEM_ISOLATION_ENABLED=true
SANDBOX_FILESYSTEM_ISOLATION_BINARY=/usr/bin/bwrap
```

When enabled, Bubblewrap must be installed and usable. The supplied sandbox worker retains `no-new-privileges` but uses `seccomp=unconfined`: a Docker smoke run showed the default profile denies Bubblewrap's `pivot_root` with `Operation not permitted`. The worker runs as root with `CAP_SYS_ADMIN` and `CAP_SETFCAP` for namespace setup, plus `CAP_NET_ADMIN` so its trusted egress bridge can enable loopback in an isolated network namespace. The bridge sets `no-new-privileges` and clears its capability sets before starting the payload; direct payloads use Bubblewrap `--cap-drop ALL`. Custom deployments must permit the required namespace/mount syscalls and, if the worker is non-root, the host kernel must allow unprivileged user namespaces. Kubernetes clusters must also configure kubelet `podPidsLimit`; Pod resource limits cap aggregate CPU and memory.

### Sandbox Artifact Upload

| Variable | Default | Description |
|---|---|---|
| `SANDBOX_ARTIFACT_UPLOAD_BASE_URL` | *(empty)* | Internal API base URL used by sandbox workers to upload artifacts (Compose sets `http://api:8000`). Keep it internal, never `localhost` inside containers. |
| `SANDBOX_ARTIFACT_UPLOAD_API_KEY` | *(empty)* | Optional API-key authentication for sandbox artifact uploads |
| `SANDBOX_ARTIFACT_MAX_FILE_SIZE_MB` | `10` | Maximum single artifact file size in MB |
| `SANDBOX_ARTIFACT_MAX_TOTAL_SIZE_MB` | `10` | Maximum total artifact size per job in MB |
| `SANDBOX_SESSION_CLEANUP_BATCH_SIZE` | `100` | Sandbox session cleanup batch size |
| `SANDBOX_DEFAULT_PYTHON_BINARIES` | `/usr/local/bin/python3`, `/usr/bin/python3`, `/bin/python3` | Candidate Python interpreters for sandbox execution (JSON list) |

## Frontend Build & Runtime Variables (Not Backend Settings)

These variables configure the separate Next.js frontend image, not the backend Pydantic `Settings` class. The frontend image is built with `bun run build`; the first three values are baked in as build-time ARGs (see `deploy/dockerfiles/frontend.Dockerfile`):

| Variable | Default | Description |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | `/api/v1` | Browser-visible API base path used by the Next.js client |
| `NEXT_PUBLIC_APP_VERSION` | `0.0.0-dev` | Version string shown in the UI |
| `NEXT_PUBLIC_BUILD_DATE` | `unknown` | Build date string shown in the UI |

Runtime environment variables for the frontend container:

| Variable | Default | Description |
|---|---|---|
| `BACKEND_INTERNAL_URL` | `http://localhost:8000` | Backend URL the Next.js server uses for SSR and its `/api/*` rewrites (Compose sets `http://api:8000`) |
| `DEV_ALLOWED_ORIGINS` | *(empty)* | Comma-separated extra origins allowed for dev-server LAN access (`allowedDevOrigins`); production builds ignore it |

## API Instance Observability

| Variable | Default | Description |
|---|---|---|
| `OBSERVABILITY_INSTANCE_ID` | Empty; uses hostname | Raw API container/Pod identity, hashed for its registry ID. All Gunicorn processes in one instance share it; different instances must not reuse it. |
| `OBSERVABILITY_INSTANCE_NAME` | Empty; uses hostname | Readable instance-card name. It does not change identity or lease ownership. |

API instances sharing the deployment Redis publish current host-resource samples every ten seconds. Hostname defaults normally distinguish Compose containers and Kubernetes Pods; override the ID per instance when deployments share a hostname. Do not assign one fixed ID to every replica through a shared environment file or Helm `extraEnv`. Restart API processes to apply changes. See [Infrastructure observability](../admin-guide/settings/roles-security-observability.md#2-system-observability-dashboardobservability) for metric scope and freshness/retention behavior.

## Advanced & Resilience Settings

The following settings configure concurrency limits, streaming timeouts, and sandbox execution parameters:

### IM ORPHAN ATTACHMENT RECLAMATION

| Variable | Default | Description |
|---|---|---|
| `IM_ORPHAN_ASSET_TTL_HOURS` | `24` | Age threshold before an IM attachment that no message references is reclaimed. Uploads younger than this are always kept, so an in-progress draft is never collected. |
| `IM_ORPHAN_ASSET_CLEANUP_BATCH_SIZE` | `200` | Maximum orphan assets reclaimed per hourly run. |

The `tasks.cleanup_orphan_im_assets` Celery beat job runs hourly on the `default` queue. It deletes the stored bytes first and the `Asset`/`AssetScopeRef` rows second, so a storage failure leaves the row for the next run instead of leaking an unrecoverable file. Files under the `im/` upload category are always served through the protected-file route (JWT/API key + conversation participation + team match).

### DB_AGGREGATE_CONCURRENCY

- **Description**: Maximum concurrency semaphore for fan-out database aggregate queries (e.g. dashboard statistics). Prevents single dashboard requests from exhausting the Tortoise connection pool.
- **Default**: `4` (must be `> 0`)

### CELERY_VISIBILITY_TIMEOUT_SECONDS

- **Description**: Redis broker visibility timeout for Celery async worker tasks.
- **Default**: `3600` (1 hour)

### KB_PROCESSING_RECOVERY_AFTER_SECONDS

- **Description**: Automatic recovery window for stuck knowledge base document indexing tasks.
- **Default**: `600` (10 minutes)

### RETRIEVAL & RAG RESILIENCE FLAGS

- `RETRIEVAL_HYBRID_KILL_SWITCH`: Emergency fallback from hybrid lexical+vector retrieval to dense vector only (default: `False`).
- `RETRIEVAL_SHADOW_ENABLED`: Run shadow lexical search comparisons for telemetry without altering result ranking (default: `False`).
- `RAG_QUERY_CONTEXTUALIZATION_ENABLED`: Contextualize conversational queries before KB retrieval (default: `False`).
- `RAG_QUERY_CONTEXTUALIZATION_TIMEOUT_SECONDS`: Maximum seconds allowed for query contextualization LLM call (default: `2.0`).

### STREAM & TOOL TIMEOUTS

- `STREAM_HTTP_REASONING_READ_TIMEOUT`: Dedicated read timeout for reasoning/Chain-of-Thought thinking models in seconds (default: `300`).
- `STREAM_GLOBAL_TIMEOUT_WITH_TOOLS`: Maximum lifecycle timeout for complex multi-tool agent sessions in seconds (default: `5400` / 90 min).
- `STREAM_TOOL_TIMEOUT_HTTP`: HTTP request tool execution timeout (default: `30`s).
- `STREAM_TOOL_TIMEOUT_CODE`: Sandbox code execution tool timeout (default: `60`s).
- `STREAM_TOOL_TIMEOUT_MCP`: External Model Context Protocol (MCP) tool execution timeout (default: `60`s).
- `STREAM_TOOL_TIMEOUT_DOWNLOAD`: File download tool execution timeout (default: `60`s).

### SANDBOX RUNTIME SETTINGS

- `SANDBOX_MAX_DISK_MB`: Maximum disk workspace allocation per code sandbox job in MB (default: `8192`).
- `SANDBOX_SESSION_TTL_HOURS`: Retained lifetime for interactive sandbox sessions (default: `24`).
- `SANDBOX_RESULT_TTL_SECONDS`: Caching expiration for deterministic code sandbox results (default: `86400` / 24 hours).
- `INTERNAL_API_TOKEN_FILE`: Path to a mounted secret file containing the internal communication API token (alternative to setting `INTERNAL_API_TOKEN` directly in environment).

## Best Practices

### Security

**✅ Do:**
- Use strong, random secrets
- Never commit secrets to git
- Use different secrets per environment
- Rotate secrets regularly
- Use environment-specific values
- Encrypt secrets at rest

**❌ Don't:**
- Use default or weak secrets
- Commit .env to version control
- Share secrets via email/chat
- Use same secrets everywhere
- Hardcode secrets in code

### Organization

**✅ Do:**
- Group related variables
- Use clear, descriptive names
- Document custom variables
- Use .env.example template
- Validate required variables

**❌ Don't:**
- Mix unrelated variables
- Use cryptic names
- Skip documentation
- Forget to update template

### Management

**✅ Do:**
- Use secret management tools
- Backup .env files securely
- Test configuration changes
- Document dependencies
- Version control .env.example

**❌ Don't:**
- Store secrets in plain text
- Forget to backup
- Change without testing
- Skip documentation

## Validation

There is no `app.scripts.check_config` command — `backend/app/scripts/` does not exist. Configuration is validated when the backend starts:

- Pydantic `Settings` fails fast on type errors (e.g. an invalid `BACKEND_CORS_ORIGINS` JSON).
- `docker compose up` fails fast when required values are missing (e.g. `INTERNAL_API_TOKEN`, `POSTGRES_PASSWORD` in the supplied Compose file).
- Runtime config (SMTP, SSO, upload limits, session timeout) is stored in and validated through the database `SiteSetting` model.

### Common Issues

**Missing required variables:**
```
Error: INTERNAL_API_TOKEN is required
```
**Solution**: Generate a token (`openssl rand -hex 32`) and set it in `.env` (or as a Kubernetes Secret).

**Invalid format:**
```
Error: POSTGRES_PORT must be an integer
```
**Solution**: Check variable format

**Connection failed:**
```
Error: Cannot connect to database
```
**Solution**: Verify host, port, credentials; in Compose these are the service names `db`, `redis`, `qdrant`.

## Related Documentation

- [Docker Deployment](./docker-compose.md) - Docker setup
- [Kubernetes Deployment](./kubernetes.md) - K8s setup
- [Deployment Guide](./DEPLOYMENT.md) - Full deployment guide
- [Troubleshooting](./troubleshooting.md) - Common issues

---

**Last Updated**: 2026-09-26
