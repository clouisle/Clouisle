# Colsland Documents API

Colsland documents are BlockNote rich-text documents inside a project workspace. The document body is stored twice:

- **Authoritative**: an append-only Yjs update log (`project_document_y_updates`), replicated to editors over a WebSocket channel.
- **Derived**: the `content` JSON snapshot on the document row, used by list/export/API consumers. It can lag the live document by up to ten seconds.

`title`, `revision` and `updated_at` on the document row are also derived from the collaboration service, which refreshes them about once per second while someone is editing.

**Base URL**: `/api/v1/colsland/projects/{project_id}`

Permissions follow the project role model: `owner` and `editor` can write, `viewer` is read-only. Team owners/admins act as project owners.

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

- `ticket` is a 120-second JWT scoped to this user, project and document. It is the only credential the WebSocket accepts; never reuse the long-lived access token there.
- `can_edit` mirrors the caller's effective project role at issue time.
- `bootstrap_required` is `true` for the first editor of a document that has no Yjs state yet (legacy JSON-only documents). That client must convert the snapshot with BlockNote's `blocksToYDoc` and push it before connecting.
- `409 PROJECT_DOCUMENT_NOT_READY (6716)` means another client currently holds the one-shot bootstrap claim. Retry after `data.retry_after_ms` (500 ms).

Tickets are audited only by issuance; access is re-checked against the database when the socket connects.

---

## 3. Collaboration WebSocket

```
wss://<host>/api/v1/colsland/collab/{document_id}
Sec-WebSocket-Protocol: <ticket>
```

- Protocol: y-websocket (Yjs sync + awareness).
- Room: the document UUID. Any client without a valid ticket, project access, or a live document is closed before the handshake with `4401` / `4403` / `4404`.
- Awareness carries presence (`user: { id, name, color }`); BlockNote renders remote cursors from it.
- Read-only tickets are accepted for live viewing, but the server drops sync updates from those connections. Viewers can never write, even by speaking the protocol directly.
- The endpoint is served by every API worker. Room state lives in the worker handling the connection, updates are persisted to PostgreSQL, and Redis fans them out to the other workers hosting the same document. Reconnects replay the stored updates, so no sticky sessions are required. A `?ticket=` query parameter is still accepted for older clients; prefer the subprotocol so tickets stay out of URL logs.
- Project access is re-checked every `COLLAB_AUTH_RECHECK_SECONDS` (default 60); removed members and demoted roles are disconnected with `4403`.
- A single update is capped at 1 MiB, awareness at 64 KiB, and total document state at 8 MiB. Violations close the socket with `4409`.
- Documents containing media blocks (`image`, `audio`, `video`, `file`) cannot be bootstrapped into the collaborative editor yet; the UI reports the unsupported block types instead of dropping them.
- If Redis is unavailable, editing continues on the worker that owns each connection and returns to normal after the bus reconnects and rooms replay the persisted log.

The collab channel is the only WebSocket endpoint in Clouisle. Chat and workflow streaming still use SSE.

---

## 4. Media blocks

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
- Clicking a file card, a media-row image, a file block or an image block navigates to the project file detail page (`/colsland/projects/{project_id}/files/{asset}`), exactly like clicking the asset in the sidebar. Video and audio keep their inline playback controls. Right-clicking inside the editor opens the shadcn context menu instead of the browser menu: file/image blocks and media-row items expose View, Download and (for row items) Delete; selected text exposes Copy, Paste, Bold, Italic, Underline and Strikethrough; empty areas expose Paste and Select all. The page resolves either the project-asset link id or the underlying asset id and renders the shared preview panel (image, PDF, DOCX, PPTX, XLSX/CSV, HTML/Markdown/text; unsupported types offer download). The preview loads through the authenticated asset URL, so protected files never become public. Document previews (image/PDF/Office/text) are capped at 20 MiB; video and audio previews bypass that cap by streaming a short-lived signed URL in the browser, so they are limited only by the 50 MiB asset upload limit.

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
