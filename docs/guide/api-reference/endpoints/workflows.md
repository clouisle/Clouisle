# Workflows API

This document describes the API endpoints for managing and executing workflows.

## Overview

The Workflows API allows you to:

- **List workflows**: Get all available workflows
- **Get workflow details**: Retrieve workflow information
- **Create workflows**: Create new workflows
- **Update workflows**: Modify workflow configuration
- **Delete workflows**: Remove workflows
- **Execute workflows**: Run workflows with inputs
- **Get execution status**: Check workflow run status
- **List executions**: View workflow execution history

**Base URL**: `/api/v1/workflows`

## Authentication

Workflow management and user-initiated run/status routes require an authenticated JWT user session; API-key authentication is not accepted by those routes. The webhook trigger is the exception: `POST /api/v1/workflows/webhook/{webhook_token}` requires a `clou_` API key in its `Authorization` header.

**Required scopes:**
- `workflow:read` - List and view workflows
- `workflow:create` - Create workflows
- `workflow:update` - Update workflows
- `workflow:delete` - Delete workflows
- `workflow:run` - Execute workflows

## List Workflows

Get a list of all workflows you have access to.

### Endpoint

```
GET /api/v1/workflows
```

### Query Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `page` | integer | No | 1 | Page number |
| `page_size` | integer | No | 20 | Items per page |
| `team_id` | string | No | - | Filter by team ID |
| `status` | string | No | - | Filter by status: `draft`, `published`, `archived` |
| `trigger_type` | string | No | - | Filter by trigger type: `manual`, `cron`, `webhook` |
| `visibility` | string | No | - | Filter by visibility: `private`, `team`, `public` |
| `keyword` | string | No | - | Search by name or description |
| `own_only` | boolean | No | false | Only show workflows created by the current user |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/workflows?page=1&page_size=20" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "items": [
      {
        "id": "550e8400-e29b-41d4-a716-446655440000",
        "name": "Document Summarizer",
        "description": "Summarizes documents automatically",
        "icon": "📄",
        "status": "published",
        "visibility": "team",
        "trigger_type": "manual",
        "run_count": 156,
        "success_count": 147,
        "fail_count": 9,
        "created_by_id": "user-001",
        "created_by_name": "alice",
        "created_at": "2026-02-11T10:00:00Z",
        "updated_at": "2026-02-11T15:30:00Z"
      }
    ],
    "total": 42,
    "page": 1,
    "page_size": 20
  },
  "msg": "success"
}
```

## Get Workflow

Get details of a specific workflow.

### Endpoint

```
GET /api/v1/workflows/{workflow_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/workflows/550e8400-e29b-41d4-a716-446655440000" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "team_id": "team-123",
    "name": "Document Summarizer",
    "description": "Summarizes documents automatically",
    "icon": "📄",
    "definition": {
      "nodes": [
        {
          "id": "node-1",
          "type": "start",
          "position": {"x": 100, "y": 100}
        },
        {
          "id": "node-2",
          "type": "http_request",
          "config": {
            "url": "{{input.document_url}}",
            "method": "GET"
          },
          "position": {"x": 300, "y": 100}
        }
      ],
      "edges": [
        {
          "id": "edge-1",
          "source": "node-1",
          "target": "node-2"
        }
      ]
    },
    "variables": [],
    "status": "published",
    "visibility": "team",
    "version": 2,
    "trigger_type": "manual",
    "trigger_config": {},
    "webhook_token": "wh_abc123...",
    "embed_config": {},
    "run_page_config": {
      "presentation_mode": "simple"
    },
    "run_count": 156,
    "success_count": 147,
    "fail_count": 9,
    "created_by_id": "user-001",
    "created_at": "2026-02-11T10:00:00Z",
    "updated_at": "2026-02-11T15:30:00Z"
  },
  "msg": "success"
}
```

## Create Workflow

Create a new workflow.

### Endpoint

```
POST /api/v1/workflows
```

### Request Body

```json
{
  "team_id": "team-123",
  "name": "Document Summarizer",
  "description": "Summarizes documents automatically",
  "icon": "📄",
  "visibility": "private"
}
```

### Request Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `team_id` | string | Yes | Team UUID |
| `name` | string | Yes | Workflow name (max 100 chars) |
| `description` | string | No | Workflow description |
| `icon` | string | No | Icon |
| `visibility` | string | No | `private`, `team`, or `public` (default: `private`) |

**Note:** The workflow definition and variables are added later via `PUT /api/v1/workflows/{workflow_id}` and the versions endpoints.

### Request Example

```bash
curl -X POST "https://your-domain.com/api/v1/workflows" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "team_id": "team-123",
    "name": "Document Summarizer",
    "description": "Summarizes documents automatically",
    "visibility": "private"
  }'
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "team_id": "team-123",
    "name": "Document Summarizer",
    "description": "Summarizes documents automatically",
    "icon": null,
    "definition": {
      "nodes": [{"id": "user_input-1", "type": "user_input"}],
      "edges": [],
      "viewport": {"x": 0, "y": 0, "zoom": 1}
    },
    "variables": [],
    "status": "draft",
    "visibility": "private",
    "version": 1,
    "trigger_type": "manual",
    "trigger_config": {},
    "webhook_token": null,
    "embed_config": {},
    "run_page_config": {
      "presentation_mode": "simple"
    },
    "run_count": 0,
    "success_count": 0,
    "fail_count": 0,
    "created_by_id": "user-001",
    "created_at": "2026-02-11T10:00:00Z",
    "updated_at": "2026-02-11T10:00:00Z"
  },
  "msg": "Workflow created successfully"
}
```

## Update Workflow

Update an existing workflow.

### Endpoint

```
PUT /api/v1/workflows/{workflow_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID |

### Request Body

All fields are optional. Only include fields you want to update.

```json
{
  "name": "Updated Workflow Name",
  "description": "Updated description",
  "icon": "📄",
  "definition": {},
  "variables": [],
  "trigger_type": "manual",
  "trigger_config": {},
  "visibility": "team",
  "embed_config": {},
  "run_page_config": {
    "presentation_mode": "simple"
  }
}
```

### Request Example

```bash
curl -X PUT "https://your-domain.com/api/v1/workflows/550e8400-e29b-41d4-a716-446655440000" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Updated Workflow Name",
    "description": "Updated description"
  }'
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "name": "Updated Workflow Name",
    "description": "Updated description",
    "status": "draft",
    "visibility": "private",
    "version": 2,
    "trigger_type": "manual",
    "updated_at": "2026-02-11T16:00:00Z"
  },
  "msg": "Workflow updated successfully"
}
```

## Delete Workflow

Delete a workflow permanently.

### Endpoint

```
DELETE /api/v1/workflows/{workflow_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID |

### Request Example

```bash
curl -X DELETE "https://your-domain.com/api/v1/workflows/550e8400-e29b-41d4-a716-446655440000" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": null,
  "msg": "Workflow deleted successfully"
}
```

## Execute Workflow

Run a workflow with input parameters.

### Endpoint

```
POST /api/v1/workflows/{workflow_id}/run
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID |

### Request Body

```json
{
  "inputs": {
    "document_url": "https://example.com/document.pdf",
    "summary_length": "short"
  }
}
```

### Request Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `inputs` | object | No | Input variables for the workflow (default: `{}`) |

### Request Example

```bash
curl -X POST "https://your-domain.com/api/v1/workflows/550e8400-e29b-41d4-a716-446655440000/run" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "inputs": {
      "document_url": "https://example.com/document.pdf",
      "summary_length": "short"
    }
  }'
```

### Response

Execution is always asynchronous: the run is submitted to Celery and the endpoint returns immediately with the run ID and stream URL. The workflow must be published (`status: published`) before it can be run.

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "run_id": "run-789",
    "stream_url": "/api/v1/workflows/runs/run-789/stream"
  },
  "msg": "Workflow run started"
}
```


## Duplicate Workflow

Duplicate an existing workflow within its team, creating a draft copy of its nodes, edges, configs, and variables.

### Endpoint

```
POST /api/v1/workflows/{workflow_id}/duplicate
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID to duplicate |

### Response

Returns the duplicated `WorkflowOut` object (`200 OK`) in `draft` status.

## Upload files for an embedded workflow

Use the same API key to upload and run a published workflow that has embedding enabled. The workflow's embed settings, allowed origins, key scope and run policy apply to both requests. Direct `POST /api/v1/workflows/{workflow_id}/run` still requires JWT.

```bash
endpoint="$BASE_URL/api/v1/embed/workflows/$WORKFLOW_ID"
uploaded=$(curl --fail-with-body -sS "$endpoint/upload/file" \
  -H "Authorization: Bearer $API_KEY" -F 'file=@./report.pdf') || exit 1

printf '%s' "$uploaded" | jq '{inputs: {report: .data.url}}' | \
  curl --fail-with-body -sS "$endpoint/run" \
    -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' -d @-
```

Replace `report` with the start parameter name. Pass one returned `url` for `file` or `image`, and an array of URLs for `files` or `images`. The multipart `file` accepts supported images and documents up to 10 MiB per upload. An uploaded file belongs to the uploading key and workflow. The run response includes `run_id` and `stream_url` for following execution.

## Workflow Run Statistics & Trends

### Overall Runs Statistics

Retrieve aggregated run statistics across accessible workflows:

```http
GET /api/v1/workflows/runs/stats?team_id={team_id}&period=7d HTTP/1.1
Authorization: Bearer <token>
```

### Single Workflow Overview & Trends

```http
GET /api/v1/workflows/{workflow_id}/stats HTTP/1.1
GET /api/v1/workflows/{workflow_id}/stats/trends?period=7d HTTP/1.1
Authorization: Bearer <token>
```

## Human-in-the-Loop Pause Requests

When a workflow hits a human approval or user input pause node during execution:

### Get Pending Pause Request

```http
GET /api/v1/workflows/{workflow_id}/runs/{run_id}/pause-request HTTP/1.1
Authorization: Bearer <token>
```

### Submit Pause Request Response

```http
POST /api/v1/workflows/{workflow_id}/runs/{run_id}/pause-requests/{pause_request_id}/submit HTTP/1.1
Authorization: Bearer <token>
Content-Type: application/json

{
  "values": {
    "user_input": "Approved with minor changes",
    "priority": "high"
  },
  "comment": "Reviewed and looks good to proceed"
}
```
Progress is available via `GET /api/v1/workflows/runs/{run_id}/stream` (SSE, optional `from_sequence` query parameter). Replay an API-triggered run with the exact key that started it, not a login token or another key from the same account. The key must still have access to the workflow. A webhook token or stream URL does not authorize replay.

## Get Execution Status

Check the status of a workflow run.

### Endpoint

```
GET /api/v1/workflows/runs/{run_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `run_id` | string | Yes | Run UUID |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/workflows/runs/run-789" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "id": "run-789",
    "workflow_id": "550e8400-e29b-41d4-a716-446655440000",
    "trigger_type": "manual",
    "triggered_by_id": "user-001",
    "is_debug": false,
    "status": "success",
    "inputs": {
      "document_url": "https://example.com/document.pdf",
      "summary_length": "short"
    },
    "outputs": {
      "summary": "The document discusses...",
      "word_count": 1234,
      "key_points": ["Point 1", "Point 2", "Point 3"]
    },
    "parent_run_id": null,
    "root_run_id": "run-789",
    "depth": 0,
    "created_at": "2026-02-11T14:30:00Z",
    "started_at": "2026-02-11T14:30:00Z",
    "finished_at": "2026-02-11T14:31:23Z",
    "total_nodes": 6,
    "executed_nodes": 6,
    "failed_nodes": 0,
    "skipped_nodes": 0,
    "total_duration_ms": 83000,
    "total_token_usage": {},
    "error_message": null,
    "error_node_id": null
  },
  "msg": "success"
}
```

**Personal run history:** `GET /api/v1/workflows/{workflow_id}/runs/mine` lists published-workflow runs for the current credential. Append `/{run_id}` for details or `/{run_id}/nodes` for node executions. A login token requires `workflow:run` and excludes API-key runs. An API key only returns runs started by that exact key for a workflow it can still access. The orchestration log is separate. The platform log page requests `GET /api/v1/workflows/{workflow_id}/runs?own_only=true` to show the signed-in user's runs from all sources, including API-key calls. Authorized team-wide log queries can omit `own_only`.

**Run status values:** `pending`, `running`, `success`, `waiting`, `failed`, `cancelled`, `timeout`.

## List Executions

Get execution history for a workflow.

### Endpoint

```
GET /api/v1/workflows/{workflow_id}/runs
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID |

### Query Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `page` | integer | No | 1 | Page number |
| `page_size` | integer | No | 20 | Items per page (maximum 100) |
| `status` | string | No | - | Filter by status: `pending`, `running`, `success`, `waiting`, `failed`, `cancelled`, `timeout` |
| `is_debug` | boolean | No | - | Filter by debug runs |
| `search` | string | No | - | Search runs |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/workflows/550e8400-e29b-41d4-a716-446655440000/runs?page=1&page_size=20&status=success" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "items": [
      {
        "id": "run-789",
        "workflow_id": "550e8400-e29b-41d4-a716-446655440000",
        "trigger_type": "manual",
        "triggered_by_id": "user-001",
        "is_debug": false,
        "status": "success",
        "inputs": {},
        "outputs": {},
        "parent_run_id": null,
        "root_run_id": "run-789",
        "depth": 0,
        "created_at": "2026-02-11T14:30:00Z",
        "started_at": "2026-02-11T14:30:00Z",
        "finished_at": "2026-02-11T14:31:23Z",
        "total_nodes": 6,
        "executed_nodes": 6,
        "failed_nodes": 0,
        "skipped_nodes": 0,
        "total_duration_ms": 83000,
        "total_token_usage": {},
        "error_message": null,
        "error_node_id": null,
        "execution_duration_ms": 83000,
        "config_snapshot": null,
        "model_used": null
      }
    ],
    "total": 156,
    "page": 1,
    "page_size": 20
  },
  "msg": "success"
}
```

## Cancel Execution

Cancel a running workflow execution.

### Endpoint

```
POST /api/v1/workflows/runs/{run_id}/cancel
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `run_id` | string | Yes | Run UUID |

### Request Example

```bash
curl -X POST "https://your-domain.com/api/v1/workflows/runs/run-789/cancel" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "run_id": "run-789",
    "status": "cancelled"
  },
  "msg": "Workflow execution cancelled"
}
```

## Upload a file for a Webhook run

`POST /api/v1/workflows/webhook/{webhook_token}/upload/file`

Use the same Webhook token and `Authorization: Bearer clou_…` API key for upload and execution. The workflow must be published, have its Webhook trigger enabled, and allow the key to run it. Send one file per request in the `multipart/form-data` field `file`. Standard upload size and file-type restrictions apply.

### 1. Upload a local file

Set `WEBHOOK_URL` to the full trigger URL shown on the workflow's API page, without `/upload/file`. Set `API_KEY` to an API key that can run the workflow. `curl -F` sets the multipart boundary for you.

```bash
curl --fail-with-body -sS "$WEBHOOK_URL/upload/file" \
  -H "Authorization: Bearer $API_KEY" -F 'file=@./report.pdf'
```

### 2. Read the upload response

When `code` is `0`, keep `data.url` exactly as returned, even if it is a relative path. Do not substitute `data.asset_id` or the local filename. The response also includes the stored `filename`, `original_name`, `size` in bytes, and `content_type`.

### 3. Trigger the workflow with the returned URL

Replace `/api/v1/upload/files/workflow-attachments/2026/12/report.pdf` with the actual `data.url`, and `report` with the configured input name. Include any other required inputs.

```bash
curl --fail-with-body -sS "$WEBHOOK_URL" \
  -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"report":"/api/v1/upload/files/workflow-attachments/2026/12/report.pdf"}'
```

For a multi-file or multi-image input, upload each file separately and pass the returned URLs as an array: `{"reports":["<first data.url>","<second data.url>"]}`. Uploading alone does not start a run; the trigger response returns the `run_id` and `stream_url`.

If access is denied, check that both requests use the same API key and Webhook token, that the workflow is still published with Webhook enabled, and that the key can run it. A file uploaded under a different key or workflow must be uploaded again with the intended credentials.

## Webhook Trigger

Trigger a workflow via webhook. The webhook token is in the URL path, and the request must additionally authenticate with an API key via the `Authorization` header (`Bearer clou_...`). The workflow must be published and its trigger type must be `webhook`. The API key must be allowed to access the workflow. The token and stream URL are not public/no-auth access; workflow access is still enforced.

### Endpoint

```
POST /api/v1/workflows/webhook/{webhook_token}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `webhook_token` | string | Yes | The workflow's webhook token |

### Authentication

```
Authorization: Bearer {api_key}
```

where `{api_key}` is an API key starting with `clou_`. The workflow's webhook token itself is not an authentication credential; the API key authenticates the caller, and the token selects the workflow.

### Request Body

Raw JSON object of workflow inputs:

```json
{
  "document_url": "https://example.com/document.pdf",
  "summary_length": "short"
}
```

For file inputs, [upload each file first](#upload-a-file-for-a-webhook-run) with the same Webhook token and API key. Use the configured input name as the top-level JSON key. For `file` or `image`, pass the returned `data.url` string. For `files` or `images`, pass an array of returned URLs. Do not send multipart data or an asset ID to the trigger endpoint.

```json
{
  "report": "/api/v1/upload/files/workflow-attachments/2026/12/report.pdf",
  "images": ["/api/v1/upload/files/workflow-attachments/2026/12/photo.png"]
}
```

### Request Example

```bash
curl -X POST "https://your-domain.com/api/v1/workflows/webhook/wh_abc123" \
  -H "Authorization: Bearer clou_xxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{
    "document_url": "https://example.com/document.pdf",
    "summary_length": "short"
  }'
```

### Response

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "run_id": "550e8400-e29b-41d4-a716-446655440000",
    "status": "running"
  }
}
```

---

## Human-in-the-Loop: Pause & Resume Endpoints

When a workflow executes a `pause` node in either **variables** mode (requesting human input) or **approval** mode (requesting an explicit approve/reject decision), the workflow run enters `waiting` status and generates a pending pause request.

### 1. Get Pending Pause Request

Retrieve active pause requests for a waiting run.

```http
GET /api/v1/workflows/{workflow_id}/runs/{run_id}/pause-request HTTP/1.1
Authorization: Bearer <token>
```

#### Response (`200 OK`)

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "pause_request": {
      "id": "pr_01j8abcde",
      "run_id": "run_01j8xyz",
      "node_id": "pause_node_1",
      "title": "Manager Approval Required",
      "description": "Please review generated contract before sending",
      "mode": "approval",
      "input_variables": [
        {
          "name": "reviewer_comment",
          "type": "string",
          "required": false
        }
      ],
      "approver_ids": ["usr_123"],
      "approver_names": ["alice"],
      "require_all": false,
      "approvals": [],
      "already_submitted": false,
      "can_submit": true
    }
  }
}
```
> If there is no active pause request for the run, `data.pause_request` is returned as `null`.

### 2. Submit Pause Request Response

Submit human feedback or decision to resume the paused workflow execution.

```http
POST /api/v1/workflows/{workflow_id}/runs/{run_id}/pause-requests/{pause_request_id}/submit HTTP/1.1
Authorization: Bearer <token>
Content-Type: application/json

{
  "values": {
    "decision": "approved",
    "reviewer_comment": "Verified and approved for dispatch"
  },
  "comment": "Approved by the on-call reviewer"
}
```

#### Response (`200 OK`)

```json
{
  "code": 0,
  "data": {
    "pause_request_id": "8f3c1d2e-6a4b-4c7d-9e21-3b5a7c9d1e2f",
    "status": "submitted"
  },
  "msg": "Pause variables submitted"
}
```

**Note:** A new webhook token can be generated with `POST /api/v1/workflows/{workflow_id}/regenerate-webhook-token`.

## Get Workflow Statistics

Get usage statistics for a workflow.

### Endpoint

```
GET /api/v1/workflows/{workflow_id}/stats
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `workflow_id` | string | Yes | Workflow UUID |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/workflows/550e8400-e29b-41d4-a716-446655440000/stats" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "total_runs": 156,
    "success_count": 147,
    "failed_count": 9,
    "timeout_count": 0,
    "avg_duration_ms": 83000,
    "last_run_at": "2026-02-11T14:30:00Z"
  },
  "msg": "success"
}
```

A trends endpoint is also available: `GET /api/v1/workflows/{workflow_id}/stats/trends?period=7d` (period: `7d`, `30d`).

## Workflow Access Policy

A workflow can narrow who may use it. The policy sits on top of the team role and
`workflow:read/update/delete/publish/run` permissions: it can only restrict what
those already allow. An empty policy (the default) inherits the previous rules,
so existing workflows behave exactly as before.

Operations are `view`, `run`, `edit`, `publish`, `delete`. An operation that is
absent from the policy is inherited. A `deny` always wins; an `allow` with gates
requires the caller to match at least one gate (`team_role`, `user`, `api_key`).
Superusers are never locked out. `require_approval` is not supported: a workflow
run starts a worker and a sandbox, so gating it on a person before it starts is a
separate feature rather than a policy value.

Denials are reported as `404` (`workflow_not_found`) for `view` and `run`, so a
workflow the caller may not use is indistinguishable from one that does not
exist. Management operations (`edit`, `publish`, `delete`) return `403` with
`data.reason`.

### 1. Read the Policy

```http
GET /api/v1/workflows/{workflow_id}/access-policy HTTP/1.1
Authorization: Bearer <token>
```

Requires the workflow owner or a team admin. Returns the stored policy, its
version, and `effective`: this caller's answer for every operation (`source` is
`policy` or `inherit`).

### 2. Replace the Policy

```http
PUT /api/v1/workflows/{workflow_id}/access-policy HTTP/1.1
Authorization: Bearer <token>
Content-Type: application/json

{
  "operations": {
    "run":  {"decision": "allow", "gates": [{"kind": "team_role", "roles": ["owner", "admin"]}]},
    "edit": {"decision": "deny"}
  }
}
```

An empty `{"operations": {}}` restores full inheritance. Invalid policies are
rejected with `400` (`workflow_access_policy_invalid`) and nothing is saved. The
change is audited as `update_workflow_access_policy` with field-level before and
after values.

### 3. Preview a Decision

```http
POST /api/v1/workflows/{workflow_id}/access-policy/evaluate?user_id=<uuid>&api_key_id=<uuid> HTTP/1.1
Authorization: Bearer <token>
```

Reports the policy answer for a chosen user (and optionally that key) without
changing anything. Use it in the editor before saving so an administrator can see
whether a change would lock someone out.

## Error Codes

| Code | Message | Description |
|------|---------|-------------|
| `4000` | Not found | Workflow or run does not exist |
| `1004` | Forbidden | Workflow not published / webhook trigger disabled / invalid webhook token |
| `3000` | Permission denied | Insufficient permissions |
| `1001` | Validation failed | Invalid request data |
| `5104` | Duplicate name | Workflow name is taken |

> **Note:** No per-endpoint rate limits are implemented. There is no rate-limit middleware on these endpoints.

## Related Documentation

- [API Overview](../overview.md) - API introduction
- [Authentication](../authentication.md) - Authentication methods
- [Rate Limiting](../rate-limiting.md) - Rate limit details
- [Agents API](./agents.md) - Agents endpoints
- [Workflow User Guide](../../user-guide/workflows/workflow-builder.md) - Building workflows

---

**Last Updated**: 2026-09-26
