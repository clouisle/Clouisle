# Chat API

This document describes the API endpoints for chat and conversation management.

## Overview

The Chat API allows you to:

- **Send messages**: Chat with AI agents
- **Stream responses**: Receive real-time streaming responses
- **Manage conversations**: Create, list, and delete conversations
- **View history**: Access conversation history

Chat endpoints live under the agents router, which also registers the user-scoped conversation routes at `/api/v1/agents/conversations/...`; the team/admin-oriented conversation routes live under their own `/api/v1/conversations` router.

**Base URLs**:
- Chat: `/api/v1/agents`
- Agent-scoped conversations: `/api/v1/agents/conversations`
- Conversations (team/admin): `/api/v1/conversations`

## Authentication

Chat and durable run routes accept a JWT or API key. `GET /api/v1/agents/{agent_id}/conversations` and `GET /api/v1/agents/conversations/{conversation_id}` also accept API keys and return only that exact key's history. Direct conversation writes and message-version routes require JWT; embed conversation writes use separate routes.

For a reconnectable API-key integration, create the run with `POST /api/v1/agents/{agent_id}/chat/runs`. Keep `data.run_id` and `data.conversation_id`, and prepend `/api/v1` to `data.stream_url`. Save the last processed SSE payload's `sequence` and use it as `after_sequence` when reconnecting. Use the same API key to resume the run or continue its conversation. The key must allow the Agent and its owner must have chat access. These are direct Agent routes, not `/embed` routes.

**Required scopes:**
- `agent:read` - View agents
- `agent:chat` - Chat with agents
- `conversation:read` - List and view conversations
- `conversation:delete` - Delete conversations

## Send Message

Send a message to an agent and receive a response.

### Endpoint

```
POST /api/v1/agents/{agent_id}/chat
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `agent_id` | string | Yes | Agent UUID |

### Request Body

```json
{
  "message": "What are your business hours?",
  "conversation_id": "conv-123",
  "file_urls": [
    {
      "asset_id": "550e8400-e29b-41d4-a716-446655440000",
      "url": "https://your-domain.com/api/v1/upload/files/general/2026/09/7f3a1c9d2b10_a1b2c3d4.pdf",
      "filename": "7f3a1c9d2b10_a1b2c3d4.pdf",
      "size": 1048576,
      "mime_type": "application/pdf"
    }
  ],
  "variables": {
    "customer_tier": "premium"
  }
}
```

### Request Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `message` | string | Yes | User message (max 32000 chars) |
| `images` | array | No | Vision images (`asset_id` or `asset_ref`, `type`, `url`) |
| `files` | array | No | Parsed file content (deprecated, use `file_urls`) |
| `file_urls` | array | No | Uploaded Asset metadata: `asset_id`, `filename`, `url`, `size`, and `mime_type` |
| `conversation_id` | string | No | Conversation UUID (creates new if not provided) |
| `variables` | object | No | Variable values for the chat input form |
| `history_override` | array | No | Override conversation history (used for version switching/regeneration) |

The upload response names the MIME field `content_type`, while `ChatRequest.file_urls` requires `mime_type`; map `content_type` to `mime_type` before reusing the metadata. Preserve the returned `asset_id`, `url`, `filename`, and `size`; the URL already includes the category, date path, and generated storage filename. Do not build `/upload/files/{asset_id}` URLs. For generated media, an `asset_ref` is scoped to a conversation or workflow run and is only valid in that scope.

For direct Agent API-key uploads, send a multipart `file` to `POST /api/v1/agents/{agent_id}/upload/file` with `Authorization: Bearer clou_…`. The key and its owner must have access to the Agent, and attachments must be enabled. The endpoint accepts supported image and document formats up to 10 MiB. Use the returned metadata in `file_urls` with the same key and Agent. The generic `POST /api/v1/upload/file` remains JWT-only.

### Request Example


```bash
curl -X POST "https://your-domain.com/api/v1/agents/agent-123/chat" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "message": "What are your business hours?",
    "conversation_id": "conv-123"
  }'
```

### Response (Non-Streaming)

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "conversation_id": "conv-123",
    "message": {
      "id": "msg-456",
      "conversation_id": "conv-123",
      "role": "assistant",
      "content": "Our business hours are Monday-Friday, 9 AM to 5 PM EST.",
      "tool_calls": [],
      "tool_name": null,
      "model_used": "gpt-4",
      "token_usage": {
        "prompt": 150,
        "completion": 25,
        "total": 175
      },
      "duration_ms": 2300,
      "rag_context": [
        {
          "document_id": "doc-789",
          "document_name": "Business Hours Policy",
          "chunk_id": "chunk-012",
          "content": "Business hours: Monday-Friday, 9 AM to 5 PM EST",
          "score": 0.95,
          "citation_id": "rag_0123456789abcdef"
        }
      ],
      "created_at": "2026-02-11T16:00:00Z",
      "version_number": 1,
      "version_count": 1
    },
    "usage": {
      "prompt": 150,
      "completion": 25,
      "total": 175
    }
  },
  "msg": "success"
}
```
`rag_context` is `null` when retrieval did not run (for example, RAG is off or the Agent has no knowledge-base associations). It is `[]` when retrieval ran but returned no contexts. Retrieved contexts may include a stable `citation_id`; assistant citations use the exact `[[cite:SOURCE_ID]]` marker for that ID.


### Response (Streaming)

Streaming is a separate endpoint; there is no `stream` flag on `POST /chat`.

**Endpoint:** `POST /api/v1/agents/{agent_id}/chat/stream`

The request body is the same `ChatRequest` payload. The response is sent as Server-Sent Events (SSE).

**Content-Type**: `text/event-stream`

**Event format:**

```
event: message_start
data: {"conversation_id": "conv-123", "message_id": "msg-456"}

event: content_delta
data: {"delta": "Our"}

event: content_delta
data: {"delta": " business"}

event: content_delta
data: {"delta": " hours"}

event: rag_context
data: {"contexts": [{"document_name": "FAQ", "content": "...", "score": 0.95}]}

event: message_end
data: {"usage": {"prompt_tokens": 150, "completion_tokens": 25, "total_tokens": 175}, "timing": {"first_token_ms": 320, "duration_ms": 2300, "tokens_per_second": 10.9}}
```
The client should preserve the order in which SSE events arrive. Retrieval, compression, reasoning, tool, media, and text segments are rendered in that emitted order rather than as a fixed prelude. `rag_start` and `rag_context` are emitted only when retrieval actually runs.


See [SSE Streaming](../sse-streaming.md) for details.

`media_result` is a UI-only result for generated media and is not replayed to the model as text. Inspect `success` before rendering:

```text
event: media_result
data: {"kind":"media.image","success":true,"images":[{"image":{"url":"/api/v1/upload/files/generated-images/2026/09/9a8b7c6d5e4f_55667788.png","asset_ref":"a1b2","format":"png"}}]}

event: media_result
data: {"kind":"media.image","success":false,"images":[],"error":"Image generation failed"}
```

When `success` is `false`, handle the `error` field and show a failure state instead of treating the event as a successfully generated asset. Fetch protected media with the active JWT or API key; clients should surface authorization, unavailable, and too-large preview states instead of falling back to an unauthenticated raw URL.

### Durable Runs and Control


Chat execution is backed by a durable `AgentRun` so a browser disconnect never
stops the model loop. The streaming endpoints stream the same SSE events as
before; additionally, run-scoped events carry an envelope with `run_id`,
`sequence`, `stream_epoch`, `timestamp`, `round_id`, `message_id` and `type`.
Persist the last applied `sequence` together with its `stream_epoch`; the SSE
`id` is `<stream_epoch>:<sequence>`.

To resume, call the stream endpoint with `after_sequence` plus the saved
`stream_epoch` and `known_sequence`. A cursor from the current epoch replays
only newer events without duplicates. `after_sequence` alone cannot detect an
epoch change, and `known_sequence` is honored only alongside `stream_epoch`.
If the server cannot honor the cursor (epoch mismatch, cursor ahead of the
durable log, or a sequence gap), it emits `resync_required` and closes the
stream. Do not retry the same cursor: reload authoritative state from
`GET /api/v1/agents/{agent_id}/chat/runs/{run_id}/snapshot` (which returns
`stream_epoch`, `through_sequence` and `latest_sequence`) together with
`GET /api/v1/agents/{agent_id}/chat/runs/{run_id}` for lifecycle state, rebuild
from that projection, then reconnect from the snapshot cursor — or replay from
`after_sequence=0`. See
[SSE Streaming](../sse-streaming.md) for the full wire format and recovery
sequence.

Additional run events: `run_start` (run identity/status), `run_status`
(queued/running/stopping/waiting transitions), `input_accepted` (closes the
previous round with `message_end`, persists a new user + assistant round under
the same `run_id`, and emits `input_accepted` followed by `message_start`),
`run_end` (exactly one terminal event with `completed | stopped | failed | interrupted`).

**Endpoints:**

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/agents/{agent_id}/chat/runs` | Queue a durable run (`202 Accepted`); returns run identity + `stream_url` |
| GET | `/api/v1/agents/{agent_id}/chat/runs/{run_id}` | Run status (owner-scoped) |
| GET | `/api/v1/agents/{agent_id}/chat/runs/{run_id}/events?after_sequence=N` | Replay buffered events after N |
| GET | `/api/v1/agents/{agent_id}/chat/runs/{run_id}/stream?after_sequence=N&known_sequence=N&stream_epoch=EPOCH` | SSE stream of a run's events (resumable; send the saved epoch with the cursor) |
| POST | `/api/v1/agents/{agent_id}/chat/runs/{run_id}/inputs` | Queue steering/follow-up (`delivery: steer / follow_up / auto`) |
| POST | `/api/v1/agents/{agent_id}/chat/runs/{run_id}/answers` | Submit structured answers for a waiting `ask_user` call |
| POST | `/api/v1/agents/{agent_id}/chat/runs/{run_id}/stop` | Cooperatively stop a queued/running/waiting run |
Submit answers for a waiting `ask_user` call:

```
POST /api/v1/agents/{agent_id}/chat/runs/{run_id}/answers
```

**Request body:**
```json
{
  "tool_call_id": "call-123",
  "answers": {
    "deployment_target": "云端"
  },
  "skipped": false
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `tool_call_id` | string | Yes | Pending tool-call ID from the `run_status` waiting event |
| `answers` | object | No | ID-keyed answer map; each value is the chosen option or a custom string |
| `skipped` | boolean | No | Explicitly skip every question (sends `{ "answers": {}, "skipped": true }`) |

The run must be in `waiting` status and the `tool_call_id` must match the pending interaction. On success the run resumes from its paused state.

`waiting` is also used for tool approval. For an approval pause, `pending_tool_name` remains the original tool name and `pending_tool_input` carries `interaction_kind: "tool_approval"` plus `execution_id`; the `tool_call` event's `arguments` still contain the original model-supplied arguments. Do not submit an approval pause to the answers endpoint — it returns `409 pending_interaction_mismatch`. Decide it with `POST /api/v1/tool-executions/{execution_id}/decision` or the approvals inbox (`POST /api/v1/tool-approvals/{request_id}/decision`). These decision endpoints accept a signed-in user session or the same API key that submitted the run; a different key, including one owned by the same user, cannot decide. API-key Agent runs now park in `waiting` until that key approves or rejects, then resume; the non-streaming `/chat` endpoint cannot complete an approval-required call, so start it with `/chat/runs`. Embed, legacy-channel and scheduled runs remain non-interactive and fail closed with `6510 tool_approval_policy_configuration_required` instead of waiting. A workflow tool node does create one: when the tool's policy requires approval the run parks as `waiting`, and the run's initiator — or a team owner/admin of that team as fallback — decides it before the node continues.

**Start a run:**

```
POST /api/v1/agents/{agent_id}/chat/runs
```

Accepts the same `ChatRequest` body as `POST /api/v1/agents/{agent_id}/chat` and returns immediately with **`202 Accepted`** instead of waiting for the assistant reply. The response data is a `RunStartOut`:

```json
{
  "code": 0,
  "data": {
    "run_id": "8f3b1c9d-2b10-4a1b-9c3d-7f3a1c9d2b10",
    "conversation_id": "conv-123",
    "user_message_id": "msg-456",
    "status": "queued",
    "stream_url": "/agents/agent-123/chat/runs/8f3b1c9d-2b10-4a1b-9c3d-7f3a1c9d2b10/stream"
  },
  "msg": "success"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `run_id` | string | Durable run UUID |
| `conversation_id` | string | Conversation UUID (created if the request omitted `conversation_id`) |
| `user_message_id` | string | Persisted user message UUID |
| `status` | string | Run status at enqueue time: `queued`, `running`, `stopping`, `completing`, `waiting`, `completed`, `stopped`, `failed`, or `interrupted` |
| `stream_url` | string | Relative URL of the run's SSE stream (no `/api/v1` prefix) |

**Stream a run:**

```
GET /api/v1/agents/{agent_id}/chat/runs/{run_id}/stream?after_sequence=N
```

Returns `text/event-stream` and replays every buffered event whose `sequence` is greater than `after_sequence` (default `0`) before following the run to its terminal event, so a reconnecting client can resume without duplicates by passing the highest `sequence` it has already processed. Accepts a JWT bearer token or an API key.

**Stop a run:**

```
POST /api/v1/agents/{agent_id}/chat/runs/{run_id}/stop
```

No request body. Cooperatively stops a `queued`, `running`, or `waiting` run and returns the updated `RunOut`; the terminal `run_end` event then carries `status: "stopped"`. `RunOut` reports `id`, `agent_id`, `conversation_id`, `mode`, `status`, `source_message_id`, `canonical_message_id`, `active_round_id`, `error_code`, `error_message`, `started_at`, `finished_at`, and the pending `ask_user` interaction (`pending_tool_call_id`, `pending_tool_name`, `pending_tool_input`).

All run routes are owner-scoped (or agent-scoped for an API key): an unknown run — or one that does not belong to `{agent_id}` — returns `404` (`run_not_found`), while a run whose conversation belongs to another user returns `403` (`access_denied`); superusers bypass the ownership check. The full event catalogue — including the run-scoped `run_start`, `run_status`, `input_accepted`, and `run_end` events — is documented in [SSE Streaming](../sse-streaming.md).

While a run is active, the composer can queue steering (mid-work) or
follow-up (final boundary) instead of being disabled; stop sends a server
command and waits for the terminal `run_end` event.

## List Conversations

Get a list of all conversations.

### Endpoint

```
GET /api/v1/conversations
```

### Query Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `page` | integer | No | 1 | Page number |
| `page_size` | integer | No | 20 | Items per page (max: 100) |
| `team_id` | string | No | - | Filter by team |
| `agent_id` | string | No | - | Filter by agent ID |
| `user_id` | string | No | - | Filter by user (admin/dashboard access only) |
| `search` | string | No | - | Search by title |
| `untitled_only` | boolean | No | false | Show only untitled conversations |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/conversations?page=1&page_size=20" \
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
        "id": "conv-123",
        "agent_id": "agent-456",
        "agent_name": "Customer Support Agent",
        "agent_icon": "🤖",
        "title": "Business Hours Inquiry",
        "message_count": 5,
        "created_at": "2026-02-11T16:00:00Z",
        "updated_at": "2026-02-11T16:05:00Z",
        "user_id": "user-123",
        "user_name": "alice"
      }
    ],
    "total": 42,
    "page": 1,
    "page_size": 20
  },
  "msg": "success"
}
```

## Get Conversation

Get details of a specific conversation.

### Endpoint

```
GET /api/v1/conversations/{conversation_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `conversation_id` | string | Yes | Conversation UUID |

### Request Example

```bash
curl -X GET "https://your-domain.com/api/v1/conversations/conv-123" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "id": "conv-123",
    "agent_id": "agent-456",
    "agent_name": "Customer Support Agent",
    "agent_icon": "🤖",
    "title": "Business Hours Inquiry",
    "variables": {},
    "message_count": 5,
    "token_usage": 875,
    "created_at": "2026-02-11T16:00:00Z",
    "updated_at": "2026-02-11T16:05:00Z",
    "messages": [
      {
        "id": "msg-001",
        "conversation_id": "conv-123",
        "role": "user",
        "content": "What are your business hours?",
        "created_at": "2026-02-11T16:00:00Z",
        "version_number": 1,
        "version_count": 1
      },
      {
        "id": "msg-002",
        "conversation_id": "conv-123",
        "role": "assistant",
        "content": "Our business hours are Monday-Friday, 9 AM to 5 PM EST.",
        "tool_calls": [],
        "rag_context": [
          {
            "document_id": "doc-789",
            "document_name": "Business Hours Policy",
            "score": 0.95
          }
        ],
        "created_at": "2026-02-11T16:00:02Z",
        "version_number": 1,
        "version_count": 1
      }
    ]
  },
  "msg": "success"
}
```

## Get Conversation Messages

> **Note:** Not implemented / Roadmap. There is no paginated `GET /conversations/{id}/messages` endpoint. Messages are included inline in `GET /api/v1/conversations/{conversation_id}` (see [Get Conversation](#get-conversation)).

## Update Conversation

Update conversation details (e.g. rename). This endpoint lives under the agents router.

### Endpoint

```
PATCH /api/v1/agents/conversations/{conversation_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `conversation_id` | string | Yes | Conversation UUID |

### Request Body

```json
{
  "title": "Updated Conversation Title"
}
```

### Request Example

```bash
curl -X PATCH "https://your-domain.com/api/v1/agents/conversations/conv-123" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Updated Conversation Title"
  }'
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "id": "conv-123",
    "title": "Updated Conversation Title",
    "updated_at": "2026-02-11T16:10:00Z"
  },
  "msg": "Conversation updated successfully"
}
```

## Delete Conversation

Delete a conversation permanently.

### Endpoint

```
DELETE /api/v1/conversations/{conversation_id}
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `conversation_id` | string | Yes | Conversation UUID |

### Request Example

```bash
curl -X DELETE "https://your-domain.com/api/v1/conversations/conv-123" \
  -H "Authorization: Bearer YOUR_TOKEN"
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": null,
  "msg": "Conversation deleted successfully"
}
```

## Regenerate Response

Regenerate an assistant message. This endpoint lives under the agents router and is addressed by `agent_id` + `message_id` (no `conversation_id` in the path).

### Endpoint

```
POST /api/v1/agents/{agent_id}/messages/{message_id}/regenerate
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `agent_id` | string | Yes | Agent UUID |
| `message_id` | string | Yes | Message UUID to regenerate |

### Request Body

```json
{
  "variables": {}
}
```

### Request Example

```bash
curl -X POST "https://your-domain.com/api/v1/agents/agent-123/messages/msg-002/regenerate" \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "variables": {}
  }'
```

### Response

**Success (200 OK):**

```json
{
  "code": 0,
  "data": {
    "conversation_id": "conv-123",
    "message": {
      "id": "msg-003",
      "conversation_id": "conv-123",
      "role": "assistant",
      "content": "Our business hours are Monday through Friday, from 9:00 AM to 5:00 PM Eastern Standard Time.",
      "token_usage": {
        "total": 180
      },
      "created_at": "2026-02-11T16:15:00Z",
      "version_number": 2,
      "version_count": 2
    },
    "usage": {
      "total": 180
    }
  },
  "msg": "success"
}
```

## List Message Versions

List the versions in a message's version group. This route requires the authenticated owner of the conversation.

```
GET /api/v1/agents/{agent_id}/messages/{message_id}/versions
```

The `200 OK` response is an array of message-version objects containing `id`, `version_number`, `is_active`, `content`, and `created_at`.

## Switch Message Version

Activate a different version in the same message group. Versions after the selected message are deactivated because they were based on the previous branch.

```
POST /api/v1/agents/{agent_id}/messages/{message_id}/switch-version
```

Request body:

```json
{"version_id": "msg-version-003"}
```

The `200 OK` response returns the selected `MessageOut`, including version information. The authenticated user must own the conversation.

## Edit User Message and Regenerate (SSE)

Edit a user message, create a new version, and stream the regenerated reply:

```
POST /api/v1/agents/{agent_id}/messages/{message_id}/edit/stream
```

Request body:

```json
{"content": "What are your holiday hours?"}
```

Only user messages can be edited. The response is an authenticated SSE stream (`text/event-stream`) using the chat stream event format; the final `message_end` event includes `edited_version_number` and `edited_version_count`.

## Share Conversation

> **Note:** Not implemented / Roadmap. There is no conversation-sharing endpoint.

## Unshare Conversation

> **Note:** Not implemented / Roadmap. There is no conversation-unsharing endpoint.

## Export Conversation

> **Note:** Not implemented / Roadmap. There is no conversation-export endpoint.

## Error Codes

| Code | Message | Description |
|------|---------|-------------|
| `6200` | Agent not found | Agent does not exist |
| `6210` | Conversation not found | Conversation does not exist |
| `6211` | Message not found | Message does not exist |
| `3000` | Permission denied | Insufficient permissions |
| `1001` | Validation failed | Invalid request data |

> **Note:** No per-endpoint rate limits are implemented. There is no rate-limit middleware on these endpoints.

## Best Practices

### Message Handling

**✅ Do:**
- Keep messages concise and clear
- Provide context when needed
- Use conversation_id to maintain context
- Handle streaming for better UX
- Implement retry logic for failures

**❌ Don't:**
- Send extremely long messages
- Create new conversation for each message
- Ignore error responses
- Skip error handling
- Spam the API

### Conversation Management

**✅ Do:**
- Use descriptive conversation titles
- Clean up old conversations
- Monitor conversation count

**❌ Don't:**
- Create unnecessary conversations
- Keep all conversations forever
- Forget to delete test conversations

## Code Examples

### Python

```python
import requests

def chat_with_agent(agent_id, message, conversation_id=None):
    """Send message to agent."""
    url = f"https://your-domain.com/api/v1/agents/{agent_id}/chat"
    headers = {
        "Authorization": "Bearer YOUR_TOKEN",
        "Content-Type": "application/json"
    }
    data = {
        "message": message,
        "conversation_id": conversation_id
    }

    response = requests.post(url, headers=headers, json=data)
    result = response.json()

    if result['code'] == 0:
        return result['data']
    else:
        raise Exception(f"Error: {result['msg']}")

# Usage
response = chat_with_agent(
    agent_id="agent-123",
    message="What are your business hours?",
    conversation_id="conv-123"
)

print(f"Response: {response['message']['content']}")
print(f"Conversation ID: {response['conversation_id']}")
```

### JavaScript

```javascript
async function chatWithAgent(agentId, message, conversationId = null) {
  const url = `https://your-domain.com/api/v1/agents/${agentId}/chat`;

  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Authorization': 'Bearer YOUR_TOKEN',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      message: message,
      conversation_id: conversationId,
    }),
  });

  const result = await response.json();

  if (result.code === 0) {
    return result.data;
  } else {
    throw new Error(result.msg);
  }
}

// Usage
const response = await chatWithAgent(
  'agent-123',
  'What are your business hours?',
  'conv-123'
);

console.log('Response:', response.message.content);
console.log('Conversation ID:', response.conversation_id);
```

## Related Documentation

- [Agents API](./agents.md) - Agent endpoints
- [SSE Streaming](../sse-streaming.md) - Streaming responses
- [Rate Limiting](../rate-limiting.md) - Rate limit details
- [Chatting with Agents](../../user-guide/chat/chatting-with-agents.md) - User guide

---

**Last Updated**: 2026-09-26
