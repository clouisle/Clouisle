# Colsland API

## Personal Todo

Open **Colsland → Todo** (`/colsland/todo`). The page opens on **My tasks**. Switch between board, list, table and swimlanes without losing your filters. View settings control what is shown, not which tasks match. To change a task’s status, drag its card to another board column or use the status field in the task details.

**My tasks** includes visible tasks you created or are assigned to across teams. The creator remains the owner; new top-level tasks are unassigned. A personal task can only be assigned to its creator. The creator or eligible administrators can assign project tasks to members of the project’s team who can access the project. Team administrators cannot see other users’ personal tasks; system administrators can explicitly switch to system-wide scope. Reassigning or clearing an assignee does not change the creator. Subtasks inherit the parent’s assignee.

The authenticated Todo collection is `/api/v1/colsland/todos` (replaces the former team-qualified collection):

| Method | Path relative to the collection | Description |
| --- | --- | --- |
| `GET` | Collection | Return matching tasks, filter options and caller capabilities |
| `POST` | Collection | Create a task with optional `assignee_id` (defaults to `null`); subtasks inherit their parent’s assignment |
| `GET` | `/assignees` | List eligible assignees for a new task; pass optional `project_id` |
| `GET` | `/{id}` | Read a task in the caller’s authorized scope |
| `GET` | `/{id}/status-history` | Read status events, newest first, with the same permissions as task detail |
| `GET` | `/{id}/assignees` | List eligible assignees when authorized to change the assignment |
| `GET` | `/{id}/subtask-candidates` | Search your matching top-level tasks that can be attached as subtasks; optional `q` |
| `POST` | `/{id}/subtasks` | Attach one existing top-level task (`todo_id`) as a subtask |
| `PATCH` | `/{id}` | Update permitted fields; a request with a forbidden field fails as a whole |
| `DELETE` | `/{id}` | Delete a task you created and its subtasks |

List scope defaults to `mine`. Use `scope=team&team_id=<id>` for project tasks in a managed team, or `scope=system` as a system administrator. Add `member=<id>` to narrow an administrative scope to one assignee. Other filters are `q`, repeatable `status`, `priority` and `project_id`, and `due` (`overdue`, `today`, `week`, `none`). For calendar filters, send `today` as the viewer’s local `YYYY-MM-DD`. Use `sort` and `direction` to order results. Subtasks inherit the parent’s assignee and project and cannot themselves have subtasks. To add a subtask, select an existing task from the searchable task picker instead of typing a new title; only your own top-level tasks with the same project, assignee and no children qualify.

Use `priority=none` to filter tasks without a priority. New tasks and subtasks default to `"none"` when `priority` is omitted. Send `"none"` in an update to clear an existing priority.

The task details show a status timeline beneath subtasks. History records the initial status on creation and each subsequent change, whether made in the details or by dragging a card. Each event includes `id`, `previous_status` (`null` for creation), `status`, `actor_name`, and `created_at`. Saving an unchanged status or editing other fields does not add an event. Tasks created before history was introduced only show changes recorded since then.

## Documents

Colsland documents are BlockNote rich-text documents inside a project workspace. The document body is stored twice:

- **Authoritative**: an append-only, author-attributed Yjs update log (`project_document_y_updates`), replicated to editors over a WebSocket channel. Periodic checkpoints index the log for fast time-point replay; they are derived data and never replace it.
- **Derived**: the `content` JSON snapshot on the document row, used by list/export/API consumers. It can lag the live document by up to ten seconds.

`title`, `revision` and `updated_at` on the document row are also derived from the collaboration service, which refreshes them about once per second while someone is editing.

**Base URL**: `/api/v1/colsland/projects/{project_id}`

Permissions follow the project role model: `owner` and `editor` can write, `viewer` is read-only. Team owners/admins act as project owners.

Documents support inline and display math using LaTeX source, rendered with KaTeX. Formula source is retained in the collaborative document; rendering does not provide LaTeX compilation, equation numbering or paper typesetting. Upgrade frontend and backend together: clients without formula-schema support cannot safely edit formula-bearing documents. Import and export of formulas is a separate capability.

## Project logo

In **Project settings → Project logo**, project managers can upload, replace, or remove the image shown on the project card and in the workspace sidebar.

To do this via the API, send `PATCH /api/v1/colsland/projects/{project_id}` with `{"icon": "<uploaded image URL>"}`. The URL can be up to 500 characters. Send `{"icon": null}` to clear it or omit `icon` to keep the current value. Updating requires `project:update` and permission to manage the project.

---

## Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/documents` | List documents (optionally `trash=true`) |
| `POST` | `/documents` | Create a document |
| `GET` | `/documents/{document_id}` | Read one document, including the JSON snapshot |
| `PUT` | `/documents/{document_id}` | Refresh the JSON snapshot (see below) |
| `PATCH` | `/documents/{document_id}/move` | Move to another folder (or the project root) |
| `DELETE` | `/documents/{document_id}` | Move to trash |
| `POST` | `/documents/{document_id}/restore` | Restore from trash |
| `DELETE` | `/trash/documents/{document_id}` | Permanently delete |
| `POST` | `/documents/{document_id}/collab-ticket` | Issue a collaboration WebSocket ticket |
| `GET` | `/documents/{document_id}/mention-candidates` | Search project members eligible for document mentions |
| `GET` | `/documents/{document_id}/history` | List update events with optional editing-session group ids, newest first |
| `GET` | `/documents/{document_id}/history/sessions` | List one record per user editing session, newest first, across hot and archived log rows |
| `POST` | `/documents/{document_id}/history/sessions/{group_id}/end` | Record an explicit normal leave for one editing session |
| `GET` | `/documents/{document_id}/history/state` | Rebuild Yjs state at an update id or timestamp |
| `GET` | `/documents/{document_id}/history/target` | Resolve a timestamp to the newest update id |
| `GET` | `/documents/{document_id}/history/checkpoints` | List replay checkpoints |
| `GET` | `/documents/{document_id}/history/markers` | List named versions |
| `POST` | `/documents/{document_id}/history/markers` | Name a point and pin its checkpoint |
| `PATCH` | `/documents/{document_id}/history/markers/{marker_id}` | Rename a named version |
| `DELETE` | `/documents/{document_id}/history/markers/{marker_id}` | Delete a named version (owner/team admin) |
| `POST` | `/documents/{document_id}/history/restore` | Record a browser-applied restore |
| `POST` | `/assets` | Upload a project asset (image/document/audio/video) |
| `GET` | `/assets/{asset_id}/media-url` | Mint a short-lived signed URL for a project asset (accepts the underlying asset id, or the project-asset link id for older blocks) |
| `GET` | `/assets/{asset_id}/usage` | List documents whose snapshot references the asset (same id compatibility) |
| `POST` | `/assets/import-url` | Download an external media URL into a project asset |

---

## 1. Snapshot write

```http
PUT /api/v1/colsland/projects/{project_id}/documents/{document_id}
Authorization: Bearer <token>
Content-Type: application/json

{
  "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Hello"}]}]
}
```

`content` is optional; `title` is still accepted for backward compatibility. `revision` is accepted and **ignored** — editors no longer send it, because the Yjs log resolves concurrent edits instead of rejecting stale writes. The stored `revision` is now a derived counter incremented when the collaboration service refreshes the title/`updated_at`, not a concurrency version.

- `200`: snapshot stored; the response contains the current document row.
- `404`: document missing, deleted, or inside a trashed folder.
- Content larger than 8 MiB is rejected with `PROJECT_DOCUMENT_TOO_LARGE (6710)`.

A concurrent write can leave the snapshot temporarily older than the live Yjs document. That is expected: the next editor flush replaces it.

---

## 2. Collaboration ticket

```http
POST /api/v1/colsland/projects/{project_id}/documents/{document_id}/collab-ticket
Authorization: Bearer <token>
Content-Type: application/json

{"mention_schema": true}
```

```json
{
  "ticket": "eyJhbGciOi...",
  "room": "c2e0da43-63b5-478e-a318-d4ae7aeac366",
  "can_edit": true,
  "bootstrap_required": false,
  "expires_in": 120
}
```

`ticket` is a 120-second JWT scoped to this user, project and document. It is the only credential the WebSocket accepts; never reuse the long-lived access token there.

`can_edit` mirrors the caller's effective project role at issue time.

`bootstrap_required` is `true` for the first editor of a document that has no Yjs state yet (legacy JSON-only documents). That client must convert the snapshot with BlockNote's `blocksToYDoc` and push it before connecting.

Mentions and Agent result blocks are always available; no ticket flag enables them. See [Collaboration](../../deployment/environment-variables.md#collaboration) for the full stop-and-restart deployment requirement.

Clients that support inline mentions must send `{"mention_schema": true}`. Older clients may omit the body or field while the document contains no mentions; when its authoritative collaborative state (or, before bootstrap, its snapshot) contains a mention, ticket creation fails with HTTP `426` and `data.reason = "client_schema_upgrade_required"`. Refresh to use a schema-compatible client.

`409 PROJECT_DOCUMENT_NOT_READY (6716)` means another client currently holds the one-shot bootstrap claim. Retry after `data.retry_after_ms` (500 ms).

Tickets are audited only by issuance; access is re-checked against the database when the socket connects.

---

## 3. Mention candidates

```http
GET /api/v1/colsland/projects/{project_id}/documents/{document_id}/mention-candidates?query=ali&limit=20
Authorization: Bearer <token>
```

Requires `project:update`, effective write access to the project, and an existing document outside the trash. `query` is an optional username substring (maximum 100 characters); `cursor` is an opaque pagination cursor (maximum 1024 characters); `limit` defaults to 20 and must be between 1 and 50.

The response data contains `items` (`id`, `username`, and nullable `avatar_url`) and `next_cursor` (or `null`). Results are ordered by username and user ID. Candidates must be active, approved members of both the project and its team, and have global `project:read` permission (or be a superuser); the requesting user is excluded. Project viewers can be mentioned if they meet those rules. Team administrators who are not project members are not listed. Email addresses and other user fields are not returned.

An invalid cursor returns HTTP `400`; a missing, deleted, or trashed document returns `404`.

---

## 4. Collaboration WebSocket

```
wss://<host>/api/v1/colsland/collab/{document_id}
Sec-WebSocket-Protocol: <ticket>
```

- Protocol: y-websocket (Yjs sync + awareness). Inline mention intents use a separate local-transaction frame and are acknowledged only after the update and durable mention event are committed.
- Room: the document UUID. Any client without a valid ticket, project access, or a live document is closed before the handshake with `4401` / `4403` / `4404`. A client that does not advertise mention-schema support is closed with `4406` before a mention-bearing update is applied or relayed.
- Awareness carries presence (`user: { id, name, color }`); BlockNote renders remote cursors from it.
- Read-only tickets are accepted for live viewing, but the server drops sync updates from those connections. Viewers can never write, even by speaking the protocol directly.
- The endpoint is served by every API worker. Room state lives in the worker handling the connection, updates are persisted to PostgreSQL, and Redis fans them out to the other workers hosting the same document. Reconnects replay the stored updates, so no sticky sessions are required. A `?ticket=` query parameter is still accepted for older clients; prefer the subprotocol so tickets stay out of URL logs.
- Project access is re-checked every `COLLAB_AUTH_RECHECK_SECONDS` (default 60); removed members and demoted roles are disconnected with `4403`.
- A single update is capped at 1 MiB, awareness at 64 KiB, and total document state at 8 MiB. Violations close the socket with `4409`.
- Documents containing media blocks (`image`, `audio`, `video`, `file`) cannot be bootstrapped into the collaborative editor yet; the UI reports the unsupported block types instead of dropping them.
- If Redis is unavailable, editing continues on the worker that owns each connection and returns to normal after the bus reconnects and rooms replay the persisted log.

The collab channel is the only WebSocket endpoint in Clouisle. Chat and workflow streaming still use SSE.

---

## 5. Media blocks

Documents can contain `image`, `audio`, `video` and `file` blocks. They store only a reference — never bytes, never a signed URL:

```json
{
  "type": "image",
  "props": {
    "url": "/api/v1/upload/files/projects/2026/11/a.png",
    "assetId": "8f3a2f7e-4c2b-4f1e-9b7a-1d2c3b4a5e6f",
    "caption": "diagram",
    "name": "a.png"
  }
}
```

- `url` is the stable protected asset URL; `assetId` is an optional extra prop used to mint short-lived signed URLs.
- Uploads use `POST /assets` (multipart, `max 50 MiB`, images/documents/audio/video) and require `project:update`.
- Rendering:
  - blocks with `assetId` call `GET /assets/{asset_id}/media-url` and load the returned signed URL (`exp`/`sig`, default TTL 30 minutes);
  - legacy blocks with only a protected `url` are fetched with the caller's Bearer token and rendered through a blob URL;
  - external `http(s)` URLs are not loaded. Editors can `POST /assets/import-url` and the block is rewritten to the new asset.
- `GET /assets/{asset_id}/usage` returns the documents whose snapshot references the asset. The file tree warns before trashing a referenced asset. Usage is derived from the periodic JSON snapshot write, so it can lag the live Yjs document by up to the snapshot interval.
- Signed URLs bypass the Bearer requirement but still require the asset to exist and be `available`; they are not bound to a user, so treat them as short-lived bearer links.
- Dropping or pasting **two or more** files inserts a single `mediaRow` block whose items are arranged left-to-right (`props.items` is a JSON string of `{url, name, assetId, mime, kind}` entries). The drop/paste interception runs at the DOM capture phase, so BlockNote's default one-block-per-file handler is bypassed. Each item can be removed individually; removing the last item leaves an empty row block. A single file dropped onto an existing row is appended to that row instead of creating a new block. The document header also exposes an **Upload files** action (multi-select) that always inserts or appends to a media row.
- After an upload from the editor, the client refreshes the project file tree so the new asset appears in the sidebar.
- Document Agent tasks expose generated project artifacts in `result.artifacts` (`asset_id`, `name`, `content_type`, `size`). Generated images, videos and sandbox files exported with the `artifact` tool are copied to the project root and shown in the result block. Project readers access them through the project media authorization; input attachments are not copied. Pending videos appear in `result.pending_videos` and are polled by a periodic Celery task; completed videos replace the pending entry. Provider failures or a six-hour deadline produce a safe failure state. Failed, stopped or interrupted Agent runs do not promote pending videos.
- Clicking a file card, a media-row image, a file block or an image block navigates to the project file detail page (`/colsland/projects/{project_id}/files/{asset}`), exactly like clicking the asset in the sidebar. Video and audio keep their inline playback controls. Right-clicking inside the editor opens the shadcn context menu instead of the browser menu: file/image blocks and media-row items expose View, Download and (for row items) Delete; selected text exposes Copy, Paste, Bold, Italic, Underline and Strikethrough; empty areas expose Paste and Select all. The page resolves either the project-asset link id or the underlying asset id and renders the shared preview panel (image, PDF, DOCX, PPTX, XLSX/CSV, HTML/Markdown/text; unsupported types offer download). The preview loads through the authenticated asset URL, so protected files never become public. Document previews (image/PDF/Office/text) are capped at 20 MiB; video and audio previews bypass that cap by streaming a short-lived signed URL in the browser, so they are limited only by the 50 MiB asset upload limit.

## 6. History and named versions

The update log is the history. Local transactions may store the authenticated sender and Yjs client IDs; sync messages and legacy rows may have unknown authors. Viewers can list history but cannot write.

- `GET /documents/{document_id}/history?before_id=&limit=` returns `{items, total, page, page_size}` ordered newest first. New local transactions include `operation_group_id`; one page visit is one group, so typing pauses, reconnects and retransmissions never split it, while naming a version or restoring one starts a new group. A retransmitted local transaction is stored once per author (the durable operation id/actor check also survives archival), so replay and session ranges are never duplicated. Raw updates remain individually persisted for realtime collaboration and replay; legacy or unattributed updates have no group id.
- `GET /documents/{document_id}/history/sessions?before_id=&through_update_id=&limit=` returns `{items, has_more, next_before_id, total_sessions, through_update_id, latest_update_id}`. Each item is one verified author's editing session (`operation_group_id` plus author), with `start_update_id`, `end_update_id` (use it to load the state), `update_count`, `byte_size`, timestamps, `part`/`parts` and `boundaries`. A named version splits a session at its `through_update_id`; no item straddles a marker. Rows without a trustworthy group boundary (legacy history, ambiguous byte-identical operations) degrade to author-scoped five-minute buckets with `legacy: true` and are never folded into another user's session. Sync handshake payloads (`sync_content`, every client that sends its state on (re)connect) stay in the update log for replay but never form a record: they repeat content the document already has, so listing them would add an unknown editor for each page load. `before_id` is an exclusive cursor on `end_update_id`; pass the returned `through_update_id` back on later pages to keep a concurrent write from shifting sessions between pages. Sessions are merged across hot rows and archives; an unreadable archive segment fails the request with `6719` instead of returning a short list.
- `POST /documents/{document_id}/history/sessions/{group_id}/end` records an explicit normal leave for the caller's editing session and returns `{group_id, ended_at, ended_update_id}`. It is authenticated, requires write access, and rejects another user's or an unknown group with `6720`. The client should send it with `fetch(..., {keepalive: true})` when the user really leaves (page unload or closing the editor), not on a reconnect, tab switch or network error. `navigator.sendBeacon` cannot attach the bearer header and must not be used. A crash, a dropped socket or an unload request that never arrives leaves `ended_at` NULL: history then keeps the session `unknown` and never pretends it finished. The close event is idempotent; any row persisted after `ended_update_id` (reconnect retransmit, delayed offline flush) means the session resumed and it is no longer reported closed.
- `status` reflects only durable evidence: `closed` when the row range is covered by an explicit end event or by a later session of the same author, `open` when the session holds the newest retained edit row (trailing sync handshakes move the document forward but do not change that), `unknown` otherwise. `status_known` is false for `unknown`; leaving is never inferred from a WebSocket disconnect or idle time.
- `GET /documents/{document_id}/history/state?at=<update_id|ISO timestamp>` returns the reconstructed Yjs state (`application/octet-stream`) with `ETag` and `X-History-Update-Id`. Omitting `at` returns the latest state. Replay picks the newest checkpoint at or before the target and applies the remaining log rows; archived rows are read back transparently.
- `GET /documents/{document_id}/history/checkpoints` lists replay checkpoint metadata. Checkpoint editor IDs are not exposed as verified authors. Checkpoints are created at the first update, every `COLLAB_CHECKPOINT_EVERY_UPDATES` (500) or `COLLAB_CHECKPOINT_INTERVAL_SECONDS` (300), and when a room closes.
- `POST /documents/{document_id}/history/markers` with `{name, through_update_id?}` creates a named version and pins a checkpoint at that update. Omitting `through_update_id` uses the latest update. Named versions are bookmarks: deleting one never deletes the operation log.
- Restores are applied by the browser as ordinary Yjs edits (the target state is converted back to blocks), so every collaborator converges and the log keeps both the old and restored states. The client then calls `/history/restore` to record the operation; the endpoint rejects a marker whose update id does not match.
- Retention is operational, not a version-count limit: **Admin → Storage settings** exposes `document_history_retention_days` (30–3650, default 365) and `document_history_archive_enabled`. A daily task archives older log segments to the configured upload storage backend (or deletes them when archiving is off), but only after a checkpoint covers them. Checkpoints pinned by named versions stay restorable.

## Error codes

| Code | Meaning |
|---|---|
| `6700` | Project not found |
| `6701` | Project access denied |
| `6702` | Document not found (missing, trashed, or parent folder trashed) |
| `6708` | Reserved (legacy optimistic-concurrency conflict) |
| `6709` | Cannot remove the last project owner |
| `6710` | Document content exceeds 8 MiB |
| `6711` | Folder not found |
| `6716` | Document collaboration is initializing; retry |
| `6717` | Document version not found |
| `6718` | Invalid history request (bad `at`, or update id not in this document) |
| `6719` | Document history archive is temporarily unreadable; retry (history never returns a partial list) |
| `6720` | Editing session not found or not owned by the current user |
