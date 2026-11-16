# System Architecture

This document provides an overview of Clouisle's system architecture, explaining how different components work together to deliver a multi-agent collaboration platform and workflow engine with sandboxed execution, hybrid RAG, and enterprise-grade security.

## Architecture Overview

Clouisle uses a modern, scalable architecture with clear separation between frontend, backend, and infrastructure layers.

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend (Next.js 16)                    │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐ │
│  │  Admin   │  │  Platform│  │   Chat   │  │  Auth (SSO/Login)│ │
│  │Dashboard │  │   UI     │  │Interface │  │                  │ │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                        Backend (FastAPI)                         │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐ │
│  │  Agent   │  │ Workflow │  │Knowledge │  │   User & Team    │ │
│  │  Engine  │  │  Engine  │  │   Base   │  │   Management     │ │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘ │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐ │
│  │   LLM    │  │   Tool   │  │  Audit   │  │   Notification   │ │
│  │ Adapters │  │  System  │  │   Logs   │  │    Service       │ │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
                                  │
                    ┌─────────────┼─────────────┐
                    ▼             ▼             ▼
             ┌──────────┐  ┌──────────┐  ┌──────────┐
             │PostgreSQL│  │  Redis   │  │  Qdrant  │
             │(Database)│  │ (Cache)  │  │ (Vector) │
             └──────────┘  └──────────┘  └──────────┘
```

## Technology Stack

### Frontend Layer

**Framework**: Next.js 16 with App Router
- **Development/build tooling**: Bun 1.0+
- **Production runtime**: Node.js 22 running the Next.js standalone server (`node server.js`)
- **Language**: TypeScript
- **State Management**: React hooks + Context API
- **API Client**: Axios with custom interceptors

**Key Features**:
- Server-side rendering (SSR) for optimal performance
- Multiple route groups for different user experiences
- Real-time updates via Server-Sent Events (SSE)
- Internationalization (i18n) support

### Backend Layer

**Framework**: FastAPI (Python 3.13)
- **ORM**: Tortoise ORM with AsyncPG
- **Task Queue**: Celery + Redis
- **Vector Database**: Qdrant
- **LLM Framework**: LangChain-based adapters for chat, embeddings, and text splitting
- **Workflow Engine**: Self-built `WorkflowOrchestrator` (LangGraph is a declared dependency but is not used at runtime)
- **Document Processing**: MarkItDown

**Key Features**:
- Async/await throughout for high concurrency
- Unified response format for all endpoints
- Comprehensive error handling with i18n
- Audit logging for selected security-relevant and mutating operations
- Multi-channel notification system

### Infrastructure Layer

**Database**: PostgreSQL 17 (with `pg_search` for full-text search)
- Stores all application data (users, teams, agents, workflows, etc.)
- ACID compliance for data integrity
- Full-text search capabilities via the `pg_search` extension

**Cache & Queue**: Redis 7
- JWT authentication is primary; Redis stores token-blacklist entries and supports optional single-session enforcement
- Celery task broker and result backend
- Rate limiting counters
- Temporary data caching

**Vector Database**: Qdrant
- Stores document embeddings for the vector leg of retrieval
- Collection names use the configured prefix plus embedding dimension (for example, `<prefix>_1536`)
- A knowledge base records its embedding dimension; all documents in that KB must use the same dimension
- Efficient vector operations

## Component Interactions

### Request Flow

#### 1. User Request Flow

```
Browser → (optional external reverse proxy / Ingress) → Next.js SSR (node server.js) → API Request → FastAPI Backend
                                                              ↓
                                                         PostgreSQL
                                                              ↓
                                                         Response
```

#### 2. Chat Request Flow & Asynchronous AgentRun Lifecycle

Clouisle implements a durable, decoupled `AgentRun` execution model for conversational agents:

```
User Message ──► FastAPI (POST /api/v1/agents/{agent_id}/chat/runs) ──► Redis Queue (Celery agent queue)
                       │ (202 Accepted, run_id)                           │
                       ▼                                                  ▼
                  SSE Stream                                  Celery Worker (run_agent_task)
     (GET /api/v1/agents/{agent_id}/chat/runs/{id}/stream)                │
                       ▲                                         Acquires Conversation Lock
                       │                                                  │
              Redis Event Buffer ◄──────────────── AgentLoop ReAct Cycle
              (SSE Event Pub/Sub)                         │
                                               ┌──────────┴──────────┐
                                               ▼                     ▼
                                        Tool Calling /      Context Compaction
                                        RAG Retrieval       (Micro & Macro)
                                               │                     │
                                               ▼                     ▼
                                        [ask_user pause]    Watermarked Summary
                                        (Status: WAITING)   (Tokens kept in budget)
```

**Key Lifecycle Components:**
1. **Durable AgentRun**: Starting a run dispatches a Celery task and immediately returns `202 Accepted` with a `run_id`. The client establishes an SSE stream (`/chat/runs/{run_id}/stream`) and can disconnect or reconnect (`from_sequence`) without interrupting background tool execution.
2. **AgentLoop ReAct Engine**: Manages the iterative reasoning and tool-calling cycle (`max_iterations`, timeouts, tool credential injection).
3. **Three-Level Context Compaction**:
   - **Micro Compaction**: Automatically truncates and summarizes oversized tool output payloads and raw base64 data to preserve token budgets.
   - **Macro Compaction**: When conversation tokens cross the configured `trigger_budget`, the engine computes safe turn boundaries (`_round_is_complete`), runs an LLM summarization turn over older messages, inserts a `context_summary` message with watermark tracking, and retains recent turns in verbatim form.
   - **Preflight & Recovery Guards**: Token headroom reservations and automatic retries on context-length provider errors.
4. **Human-in-the-Loop (`ask_user`) Suspension & Resumption**: When `ask_user` is called, `AgentLoop` enters `AgentRunStatus.WAITING` with pending question metadata. Submitting answers via `POST /chat/runs/{run_id}/answers` takes an ORM row lock (`select_for_update()`), validates payloads, and resumes the active run seamlessly.

#### 3. Workflow Engine Execution Flow

```
Trigger Event / User Input ──► FastAPI (POST /workflows/{id}/runs) ──► Celery Queue (workflow)
                                                                              │
                                                                              ▼
                                                                   WorkflowOrchestrator
                                                                              │
                                                                   Parse Graph Definition
                                                                              │
                                                                   Topological ExecutionPlan
                                                                   (Filter canvas comments)
                                                                              │
                                                                   Execute Node Pipeline
                                                                   (LLM, Code, Condition,
                                                                    Iteration, Pause...)
                                                                              │
                                                      ┌───────────────────────┴───────────────────────┐
                                                      ▼                                               ▼
                                               Node Execution                                  Pause Request
                                            (ExecutionContext Flow)                          (Status: WAITING)
                                                      │                                               │
                                                      ▼                                               ▼
                                               Completed Result                              Resume with Feedback
```

**Key Engine Components:**
1. **Graph Topological Planner (`ExecutionPlan`)**: Validates DAG dependencies, resolves parallel executable batches, and strips non-executable canvas documentation nodes (`NON_EXECUTABLE_NODE_TYPES = {"comment"}`).
2. **Node Executors**: Modular executors for `llm`, `condition`, `code` (Sandbox), `iteration`/`loop`, `template`, `variable_aggregator`, `knowledge_retrieval`, `tool`, `agent`, and `sub_workflow`.
3. **Pause & Resume Handlers**: Nodes requiring human review (`pause`) persist a `WorkflowPauseRequest` and suspend execution until approved or filled via `/runs/{id}/pause-requests/{req_id}/submit`.
## Scalability Considerations

### Horizontal Scaling

**Frontend**:
- Stateless Next.js standalone instances
- Can scale to multiple replicas
- Load balancer distributes traffic

**Backend**:
- Stateless FastAPI instances
- Can scale to multiple replicas
- JWT requests are validated independently; Redis is used for blacklist/single-session state when configured

**Celery Workers**:
- Can scale to multiple workers
- Queue-based task distribution
- Separate queues for different task types

**Celery Beat**:
- **Must run exactly 1 instance** (scheduled tasks)
- Runs as a bare scheduler without a database lock — keep a single instance to avoid duplicate schedules

### Vertical Scaling

**PostgreSQL**:
- Increase CPU/RAM for better query performance
- Connection pooling for efficiency

**Redis**:
- Increase memory for larger cache
- Persistence for durability

**Qdrant**:
- Increase memory for larger vector collections
- SSD for faster disk I/O

### Authentication & Authorization

**Multi-layer Security**:
1. **Frontend**: Route guards, role-based UI rendering
2. **Backend**: JWT token validation, permission checks, and team-membership checks
3. **Database**: Application-layer filters enforce team and resource authorization; PostgreSQL RLS is not used
**Authentication Methods**:
- Password-based (with bcrypt hashing)
- SSO (OAuth2, OIDC, SAML, CAS)
- API Keys (for programmatic access)

### Data Isolation

**Team-based Multi-tenancy**:
- Most user-created resources are team-scoped; system skills and explicitly shared tools are exceptions
- Users can be members of multiple teams
- Each endpoint applies its own team, ownership, and visibility authorization filters
- Super admins can access all data

### Audit Trail

**Audit Logging**:
- Key authentication, administrative, and mutating operations are logged; coverage is endpoint-specific
- Before/after snapshots are recorded where the endpoint supplies them
- IP address and user-agent data are recorded where available
- Retention is configured through the audit-log settings

## Performance Optimizations

### Caching Strategy

**Caching**:
- JWT access-token lifetime is controlled by the `session_timeout_days` security setting (seeded to 30 days; the login endpoint uses a 7-day fallback if the setting is absent); Redis stores blacklist entries and optional single-session state, not primary sessions
- Site settings (no cache — read directly from the database on each lookup)
- Rate limit and lockout counters are stored in Redis with mechanism-specific windows: bulk-email per-sender counters expire after 1 hour, per-recipient email counters after 24 hours, IP login-attempt counters after 1 hour, and TOTP verification attempts after a 5-minute window (lockout 15 minutes)

**Database Indexing**:
- Primary keys (UUID)
- Foreign keys
- Frequently queried fields (email, username, team_id)

### Async Operations

**Background Tasks**:
- Document processing (Celery)
- Email sending (Celery)
- Workflow execution (Celery)
- Notification delivery (Celery)

**Real-time Updates**:
- SSE for chat responses
- SSE for workflow execution
- WebSocket support is not currently provided
## Deployment Architecture

### Docker Compose (Development/Small Production)

```
┌─────────────────────────────────────────────────────────────┐
│                      Docker Host                             │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │
│  │ Frontend │  │ Backend  │  │  Worker  │  │   Beat   │   │
│  │  :3000   │  │  :8000   │  │          │  │          │   │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌────────────┐ │
│  │PostgreSQL│  │  Redis   │  │  Qdrant  │  │Sandbox     │ │
│  │  :5432   │  │  :6379   │  │  :6333   │  │worker      │ │
│  └──────────┘  └──────────┘  └──────────┘  └────────────┘ │
└─────────────────────────────────────────────────────────────┘
```

The worker consumes the `default`, `agent`, `knowledge`, and `workflow` queues; durable AgentRun tasks use the dedicated `agent` queue. Stateless sandbox jobs use the shared `sandbox` queue, while session jobs use a worker-specific affinity queue selected after a ready worker prepares the session workspace.

### Kubernetes (Large Production)

```
┌─────────────────────────────────────────────────────────────┐
│                    Kubernetes Cluster                        │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  Ingress (Nginx)                                     │   │
│  │    ├── /api/* → Backend Service                      │   │
│  │    └── /*     → Frontend Service                     │   │
│  └──────────────────────────────────────────────────────┘   │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐   │
│  │ Frontend │  │ Backend  │  │  Worker  │  │   Beat   │   │
│  │ (2 pods) │  │ (2 pods) │  │ (2 pods) │  │ (1 pod)  │   │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘   │
│  ┌──────────┐                                             │
│  │ Sandbox  │                                             │
│  │ worker   │                                             │
│  │ (1 pod)  │                                             │
│  └──────────┘                                             │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐                 │
│  │PostgreSQL│  │  Redis   │  │  Qdrant  │                 │
│  │(StatefulSet)│(Deployment)│(StatefulSet)│               │
│  └──────────┘  └──────────┘  └──────────┘                 │
└─────────────────────────────────────────────────────────────┘
```

## Monitoring & Observability

### Logging

**Application Logs**:
- Structured JSON logging
- Log levels (DEBUG, INFO, WARNING, ERROR)
- Request/response logging
- Error stack traces

**Access Logs**:
- Next.js standalone server logs (frontend; the container runs `node server.js` and does **not** include Nginx — `deploy/nginx/default.conf` is an optional external reverse-proxy example, not part of the image)
- Gunicorn access logs (backend; production mode runs Gunicorn + `uvicorn.workers.UvicornWorker` via `python main.py server --no-reload`). Schema compatibility migrations, table creation and default seeding run once before Gunicorn forks (`bootstrap-db`, serialized by a PostgreSQL advisory lock); API workers only initialize connections and runtime tasks.
- API endpoint usage

### Metrics

**Key Metrics to Monitor**:
- Request rate (requests/second)
- Response time (p50, p95, p99)
- Error rate (4xx, 5xx)
- Database query time
- Celery task queue length
- Celery task execution time
- Memory usage
- CPU usage

### Health Checks

**Endpoints**:
- `/api/v1/health` — public basic health check; Compose probes it with Python `urllib.request`, while Helm/Kubernetes uses HTTP probes
- `/api/v1/admin/observability/system/health` — admin observability health (CPU/memory/disk/database/Redis/worker), requires `admin:dashboard:access`

## Future Architecture Considerations

### Planned Enhancements

**Microservices**:
- Split monolithic backend into services
- Agent service, Workflow service, KB service
- Service mesh for inter-service communication

**Event-Driven Architecture**:
- Event bus (Kafka/RabbitMQ)
- Event sourcing for audit trail
- CQRS pattern for read/write separation

**Advanced Caching**:
- CDN for static assets
- Edge caching for API responses
- Distributed caching (Redis Cluster)

**High Availability**:
- Multi-region deployment
- Database replication
- Automatic failover

## Related Documentation

- [Multi-Tenancy Model](./multi-tenancy.md) - Team and resource authorization
- [RAG Explained](./rag-explained.md) - Retrieval-Augmented Generation
- [Agent vs Workflow](./agent-vs-workflow.md) - Comparison guide
- [Vector Embeddings](./vector-embeddings.md) - Vector search concepts
- [Deployment Guide](../deployment/DEPLOYMENT.md) - Deployment instructions
