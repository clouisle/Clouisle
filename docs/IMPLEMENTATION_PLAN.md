# Implementation Plan

## Active
- **message-center-page** — Move the message center from a dialog to the standalone `/app/messages` page; implemented and verified. [Plan](plan/message-center-page.md).
  - [x] 1. Extract MessageCenterContent and render it on `/app/messages`
  - [x] 2. Navigate header, launcher and mention deep links to the page
  - [x] 3. Update tests, routes and documentation
- **team-notice-card** — Render team-context system notifications as cards with a clickable team switch; implemented and verified. [Plan](plan/team-notice-card.md).
  - [x] 1. Team-context card presentation in backend payload
  - [x] 2. Frontend team card with team switching and legacy fallback
  - [x] 3. Translations, tests and documentation
- **external-notification-adapter** — Remove the legacy `/app/notifications` page and add a channel adapter that converts action notifications into email/Feishu/Webhook formats. [Plan](plan/external-notification-adapter.md).
  - [x] 1. Remove legacy `/app/notifications` page, components, routes and references
  - [x] 2. Add external notification adapter and provider action support
  - [x] 3. Regression verification and documentation
- **message-presentation** — Unify system messages into explicit `markdown` / `action` / `attachment` presentation with typed action cards. [Plan](plan/message-presentation.md).
  - [x] 1. Backend notification presentation mapping and bridge payload
  - [x] 2. Frontend explicit presentation resolver and action-card rendering
  - [x] 3. Regression verification and documentation
- **personal-message-center** — Implemented: personal message center without team switching, with read-only history after losing shared teams. Verification is focused-test based; no browser E2E was run. Deployment requires a full stop and restart. [Plan](plan/personal-message-center.md).
  - [x] 1. Personal conversation model, schema migration and attachment scope
  - [x] 2. IM service, notification bridge, APIs and tasks without team scope
  - [x] 3. Global message center UI without team switching
  - [x] 4. Verification and documentation

- **YUN-175 — Colsland formula rendering** — Implemented; browser verification pending. [Plan](plan/colsland-formula-rendering.md).
  - [x] 1. Add collaborative inline and display formulas with editing and paste support
  - [x] 2. Protect formula documents from incompatible clients
  - [x] 3. Verify collaboration, history and document behavior with focused tests

- **YUN-176 — Colsland paper typesetting** — Evaluation complete: only formula rendering is in scope for now; paper typesetting is deferred. [Decision and deferred options](plan/colsland-latex-paper-typesetting.md).
  - [x] 1. Evaluate use cases, existing boundaries and phased options

- **kb-api-access** — Implemented: knowledge-base bindings on existing API keys and a read-only retrieval endpoint. See [plan](plan/kb-api-access.md).
  - [x] 1. Add explicit knowledge-base bindings to existing API keys
  - [x] 2. Expose and verify the read-only retrieval endpoint
  - [x] 3. Add API Access and key management to the UI
  - [x] 4. Verify compatibility and document external integration

- **pr-535-review** — Address protocol, replay and compression review findings. See [plan](plan/pr-535-review.md).
  - [x] 1. Correct provider requests and stream completion
  - [x] 2. Preserve tool replay across pauses and provider changes
  - [x] 3. Correct compression accounting and summary failure handling
  - [ ] 4. Verify focused regressions and close review threads

- **anthropic-protocol** — Repair Claude Messages thinking and tool round trips. See [plan](plan/anthropic-protocol.md).
  - [x] 1. Preserve signed thinking and tool blocks across durable runs
  - [x] 2. Correct request configuration, stop reasons, structured output and usage
  - [x] 3. Verify streaming, tool recovery and upgrade guidance

- **gemini-protocol** — Repair Gemini GenerateContent tool round trips and response handling. See [plan](plan/gemini-protocol.md).
  - [x] 1. Preserve provider call identity and thought signatures through durable runs
  - [x] 2. Correct Gemini request, response, finish and usage handling
  - [x] 3. Verify tool round trips, pause/resume and protocol edge cases

- **colsland-todo** — Implemented: personal tasks with limited editing by team administrators. See [Colsland Todo](plan/colsland-todo.md).
  - [x] 1. Task lifecycle, authorization (including administrator edits), board and list
  - [x] 2. Shared filters, table and display settings
  - [x] 3. Swimlanes, subtasks and regression verification
  - [x] 4. Transactional status history and detail timeline
  - [x] 5. Personal Todo scope, team project oversight and system administrator access
  - [x] 6. Separate Todo ownership and optional assignee

- **agent-chat-error-persistence** — Persist failed Agent chat rounds so the error remains readable after a page refresh. See `docs/plan/agent-chat-error-persistence.md`.
  - [x] 1. Persist terminal error state in the worker
  - [x] 2. Serialize the run error for errored messages
  - [x] 3. Frontend rendering from persisted error

- **legacy-migration-failures** — Prevent required legacy migration failures from being recorded as successful. See `docs/plan/legacy-migration-failures.md`.
  - [x] 1. Make required initialization failures fatal
  - [x] 2. Preserve explicit fresh-database and optional-operation behavior
  - [x] 3. Retry affected databases and verify failures, recovery and documentation

- **automatic-schema-revisions** — Detect schema upgrades to existing tables automatically using a durable startup revision. See `docs/plan/automatic-schema-revisions.md`.
  - [x] 1. Serialize and record startup schema revisions
  - [x] 2. Test upgrades, failures, concurrency and newer revisions
  - [x] 3. Update migration guidance and verification

- **document-agent-output-artifacts** — Promote document Agent outputs to project assets and display them in result blocks. See `docs/plan/document-agent-output-artifacts.md`.
  - [x] 1. Persist generated artifacts as project assets with task provenance
  - [x] 2. Expose authorized artifact results and render media and files
  - [x] 3. Recover asynchronously generated videos and display their pending or failed state
  - [x] 4. Verify isolation, recovery and update documentation

- **document-agent-attachments** — On-demand, authorized access to files and images in document Agent runs. See `docs/plan/document-agent-attachments.md`.
  - [x] 1. Freeze document media identities and expose block metadata
  - [x] 2. Attach snapshot resources to the run with durable authorization
  - [x] 3. Reuse file and multimodal asset tools
  - [x] 4. Verify isolation, recovery, limits and document behavior

- **document-agent-result-display** — Simplify the document Agent result block to the answer and initiator. See `docs/plan/document-agent-result-display.md`.
  - [x] 1. Expose the initiator in the authorized task projection
  - [x] 2. Simplify the result block while retaining task controls
  - [x] 3. Verify behavior and update documentation

- **document-agent-result-reading** — Make completed Agent result blocks readable in later document-agent snapshots. See `docs/plan/document-agent-result-reading.md`.
  - [x] 1. Resolve same-document completed results in snapshots
  - [x] 2. Verify Yjs/JSON, authorization and snapshot limits
  - [x] 3. Update documentation

- **chat-history-source-boundary** — Separate interactive Chat history from document and API invocations while retaining Agent orchestration logs. See `docs/plan/chat-history-source-boundary.md`.
  - [x] 1. Define and implement source-aware Chat history filtering
  - [x] 2. Remove document-specific Chat displays and navigation
  - [x] 3. Verify history, pagination and update documentation

- **colsland-document-agents** — Completed and always on (the `COLLAB_DOCUMENT_AGENTS_ENABLED` gate was removed). Browser E2E and multi-worker drills done; release uses a full stop-and-restart, no rolling updates (verified 12/12). See `docs/plan/colsland-document-agents.md`.
  - [x] 1. Design decisions, security boundaries and history contract
  - [x] 2. Durable document tasks, snapshots and authorized reading tools
  - [x] 3. Agent mentions and collaborative result blocks
  - [x] 4. Agent orchestration history and Chat source separation
  - [x] 5. Verification, documentation and deployment compatibility

- **db-bootstrap-extraction** — Initialization logic is centralized in `app/core/db_bootstrap.py`; API and Celery workers automatically invoke it under an advisory lock when required schema is missing. The former manual CLI was removed. Historical design: `docs/plan/db-bootstrap-extraction.md`.
  - [x] 1. Extract the serialized initialization sequence
  - [x] 2. Automatically initialize missing schema during API and worker startup
  - [x] 3. Remove the manual bootstrap command and document automatic migration requirements
  - [x] 4. Verify startup initialization and concurrent serialization

- **colsland-document-mentions** — Completed and always on (the `COLLAB_MENTIONS_ENABLED` gate was removed). Isolated PostgreSQL/Redis verification covers concurrency, Redis outage, provider ACK-loss reconnect, cross-worker convergence, Celery crash points after commit, real broker visibility-timeout redelivery and a load-balanced drain. Publish with a full stop-and-restart; mixed old/new workers are unsafe because old builds lack the `mention` schema gate. See `docs/plan/colsland-document-mentions.md`.
  - [x] 1. Add mention inline schema and initial editor UX
  - [x] 2. Search eligible project members and enforce access
  - [x] 3. Implement mention-intent frame, atomic event persistence, durable ACK, replay handling and ACK-loss retransmission
  - [x] 4. Add durable notification delivery and deduplicated IM message persistence
  - [x] 5. Add message-center navigation, workspace entry, mention targeting, legacy-schema guards and refresh guidance
  - [x] 6. Complete provider reconnect, worker-crash recovery, cross-worker convergence, rolling-upgrade/rollback drill and regression records
  - [x] 7. Defer mention notifications until block completion, with durable timeout and current-content validation; fix block-start insertion. See `docs/plan/colsland-mention-notification-timing.md`.

- **colsland-embed-block** — Click-to-load web/video embeds in documents. See `docs/plan/colsland-embed-block.md`.
  - [x] 1. Embed block, URL providers and sandboxed facade
  - [x] 2. Slash-menu label, history tombstone and tests
  - [ ] 3. Deployment `frame-src` CSP documentation

- **colsland-user-session-history** — Net changes per user editing session. See `docs/plan/colsland-user-session-history.md`.
  - [x] 1. Persist and query user edit sessions
  - [x] 2. Show session final changes without intermediate steps
  - [x] 3. Verify concurrent editing, disconnect and restore
  - [x] 4. Keep history visible when the session endpoint is unavailable

- **colsland-edit-sessions** — Implemented continuous editing groups without delaying collaborative updates. See `docs/plan/colsland-edit-sessions.md`.
  - [x] 1. Persist and replay operation boundaries
  - [x] 2. Display grouped history and coherent diffs
  - [x] 3. Verify concurrent edits, disconnects and recovery

- **colsland-character-attribution** — Implemented for declared local transactions; unknown for legacy, ambiguous and incomplete history. Attribution is not cryptographic proof. See `docs/plan/colsland-character-attribution.md`.
  - [x] 1. Record authenticated connection and declared insertion/deletion operations
  - [x] 2. Persist and replay attribution across sync and archives
  - [x] 3. Render independently attributed text ranges in historical diffs
  - [x] 4. Test concurrent editing, reconnect, restore and legacy history without browser sessions

- **colsland-history-view** — Redesign the document history view around the operation timeline. See `docs/plan/colsland-history-view.md`.
  - [x] 1. Feed paginated operation records into the version controller
  - [x] 2. Build the full-screen preview, navigation, comparison and restore controls
  - [x] 3. Verify selection, pagination, restore and access behavior

- **colsland-document-history** — Implemented. History is the append-only Yjs operation log with author/time/clientID; checkpoints index it for time-point replay, named versions are markers, and retention/archiving is an admin storage setting. UI uses BlockNote 0.57's `YjsVersioningExtension`, `VersioningSidebar`, `DiffVersioningExtension` and `YAttributionMarks`; restore is a browser-applied Yjs edit merged back into the live document, so the log stays append-only. See `docs/plan/colsland-document-history.md`.
  - [x] 1. Append-only update log with author/clientID; replace destructive compaction with checkpoints
  - [x] 2. Checkpoints and time-point state reconstruction API (hot + archived updates)
  - [x] 3. Named markers, history API/UI and arbitrary time-point selection
  - [x] 4. Non-destructive restore: browser applies a Yjs edit, merges the preview fork, and records audit
  - [x] 5. Attribution marks enabled; version rows expose editor ids; diffs show block-level changes
  - [x] 6. Hot/archive retention via admin settings, daily Celery task, upload-storage archive read-back and docs

- **colsland-media-blocks** — Completed. `image/audio/video/file` blocks plus a horizontal `mediaRow` for multi-file drops/pastes: uploads go through project assets; documents store stable protected URLs plus an optional `assetId`; renderers use short-lived signed URLs (authenticated blob fallback for legacy blocks); external URLs are blocked unless imported; snapshot writes record asset usage for trash warnings; the project sidebar and file blocks reuse the shared knowledge-base file icons, and editor uploads refresh the sidebar. See `docs/plan/colsland-media-blocks.md`.
  - [x] 1. Backend audio/video content types for project assets
  - [x] 2. Frontend uploadFile, authenticated media renderer, URL policy and blob cache
  - [x] 3. Enable media blocks in the collaboration schema and bootstrap detection
  - [x] 4. Tests, documentation and regression verification
  - [x] 5. Optional v2: signed media URLs, assetId prop, usage warnings

- **colsland-collaboration-hardening** — Completed. Follow-up hardening from the collaboration review: payload/state caps, connection-time permission revalidation, Redis gap resync, per-document room locks, awareness fan-out timeouts, write-path/pool isolation, media-block bootstrap handling, ticket transport, and bus observability/tests. See `docs/plan/colsland-collaboration-hardening.md`.
  - [x] 1. P0: update/state size caps and room shutdown on overrun
  - [x] 2. P0: periodic authorization revalidation for open sockets
  - [x] 3. P0: Redis outage gap resync for local rooms
  - [x] 4. P1: per-document room creation locks
  - [x] 5. P1: concurrent awareness fan-out with send timeouts
  - [x] 6. P1: measure and isolate the collaboration write path / DB pool
  - [x] 7. P1: explicit handling for documents with unsupported media blocks
  - [x] 8. P1: move the collaboration ticket to a WebSocket subprotocol
  - [x] 9. P2: automated Redis bus tests and reconnect coverage
  - [x] 10. P2: documentation, metrics and optional trash eviction
  - [x] 11. P2: presence identity hardening — accepted risk documented (client-provided display names)

- **colsland-realtime-collaboration** — Completed. Yjs CRDT collaboration replaces snapshot autosave + `revision` optimistic locking: the API itself serves y-websocket rooms at `/api/v1/colsland/collab/{document_id}` on every worker, with ticket auth, presence, reconnect and server-enforced read-only; PostgreSQL holds an append-only update log with compaction, and Redis fans updates out across workers and replicas without sticky sessions; `content`/`title`/`revision` remain derived snapshots. Verified by backend tests (including two independent workers converging through the shared bus and a late-joining worker restoring persisted state), frontend tests, typecheck, ESLint, i18n lint and a production build; Helm rendering and browser verification not performed. See `docs/plan/colsland-realtime-collaboration.md`.
  - [x] 1. Models, `pycrdt-websocket` dependency and Postgres YStore with compaction
  - [x] 2. Embedded collaboration runtime, ticket auth, read-only channel filter and Redis fan-out
  - [x] 3. REST contract: collab ticket endpoint and snapshot-semantics `PUT`
  - [x] 4. Frontend collaborative editor, presence and conflict-UI removal
  - [x] 5. API docs, environment variables and changelog
  - [x] 6. Two-client convergence and focused regression verification

- **colsland-project-workspace** — Completed; backend 11366 tests passed, frontend 3362 tests passed, typecheck/lint/i18n/build passed; browser visual verification not performed. See `docs/plan/colsland-project-workspace.md`.
  - [x] 1. Project models, permissions, error codes and access helpers
  - [x] 2. Project, member and agent APIs
  - [x] 3. Project asset folder tree and protected storage
  - [x] 4. Project documents with optimistic concurrency and trash
  - [x] 5. Frontend API client and project home
  - [x] 6. Workspace shell and document autosave
  - [x] 7. Members, agents and asset UI
  - [x] 8. Cleanup, i18n, transition integration and delivery verification

- **colsland-rich-editor** — Completed; real-editor DOM smoke, targeted tests and production build passed; browser visual verification not performed. See `docs/plan/colsland-rich-editor.md`.
  - [x] 1. Integrate rich block editor and ephemeral media
  - [x] 2. Preserve keyboard/layout behavior and expose future integration interfaces
  - [x] 3. Verify document interactions, localization and cleanup

- **colsland-block-editor** — Completed; component tests and DOM smoke passed, browser visual verification not performed. See `docs/plan/colsland-block-editor.md`.
  - [x] 1. Implement the central unsaved block editing interface
  - [x] 2. Add bilingual copy and interaction verification

- **colsland-entrance** — Completed; independent route, authentication and transition tests passed. Browser visual verification not performed. See `docs/plan/colsland-entrance.md`.
  - [x] 1. Add responsive entrance, animation and localized feedback
  - [x] 2. Align onboarding and verify navigation behavior
  - [x] 3. Implement original expression ball and interaction/business states
  - [x] 4. Replace custom orb rendering with the upstream animation engine
  - [x] 5. Add blank Colsland page and ripple-to-corner transition — See `docs/plan/colsland-page-transition.md`.
  - [x] 6. Move Colsland to independent authenticated route with persistent cross-layout transition — See `docs/plan/colsland-standalone.md`.


- **agent-prompt-generator-options-standard** — Completed. Improve the Agent orchestration prompt generator's options and output standard. See `docs/plan/agent-prompt-generator-options-standard.md`.
  - [x] 1. Add task type, detail level and the generated-prompt standard
  - [x] 2. Rework the dialog options
  - [x] 3. Documentation, tests and static verification

- **clouisle-harness** — In progress. Extract the agent harness into an independently installable `clouisle-harness` package used by the production worker, with native model/tool/context/checkpoint plugin contracts and a standalone CLI. See `docs/plan/clouisle-harness.md`.
  - [x] 1. Lock production wait/resume behavior with a cutover fixture
  - [x] 2. Extract the state machine, product adapter, packaging and coverage
  - [x] 3. Deliver the CLI, default components and installable plugins
  - [x] 4. Wire the Terminal-Bench 2.0 subset and the offline report pipeline
  - [ ] Before release: run the staged subset with Harbor on an isolated VM and real credentials

- **chat-idle-state** — [Plan](plan/chat-idle-state.md)
  - [x] Add a credential-scoped conversation state read without loading messages
  - [x] Switch idle chat to state checks and verify history recovery

- **static-frontend** — [Plan](plan/static-frontend.md)
  - [x] Replace the Next.js runtime with a static SPA without changing public routes
  - [x] Preserve chat preview metadata, iframe behavior, and same-origin API routing
  - [x] Switch deployment artifacts for Compose, Helm, and Kubernetes
  - [x] Verify static build, route inventory, and focused regressions
  - [ ] Before release: verify end-to-end feature parity in a browser

- **YUN-174 — Remove per-workflow access policy** — Implementation complete. [Plan](plan/yun-174-workflow-team-access.md)
  - [x] 1. Remove backend policy checks and add database compatibility handling
  - [x] 2. Remove the workflow permissions page and frontend policy client
  - [x] 3. Update API references and release notes; run local regressions
  - [ ] Before release: validate against PostgreSQL and check the authenticated old page URL

- **tool-approval-message-delivery** — Planned; replaces the standalone `/app/approvals` menu with per-approver notifications and IM cards. See `docs/plan/tool-approval-message-delivery.md`.
  - [ ] 1. Notification type, settings and translations
  - [ ] 2. Deliver pending approvals to the resolved audience
  - [ ] 3. Clean up notifications on decision, expiry and cancellation
  - [ ] 4. Inline actions in notification center and IM cards
  - [ ] 5. Remove the approvals navigation item and page
  - [ ] 6. Documentation, changelog and regression verification

- **workflow-webhook-file-upload** — [Plan](plan/workflow-webhook-file-upload.md)
  - [x] Upload and run attachment authorization
  - [x] API page and reference
  - [x] Focused verification

- **embed-workflow-file-upload** — [Plan](plan/embed-workflow-file-upload.md)
  - [x] Backend upload and run authorization
  - [x] Embed form and API documentation
  - [x] Targeted verification

- **message-center-im** — Completed; verification via backend pytest/ruff and frontend bun test/tsc/i18n-lint. See `docs/plan/message-center-im.md`.
  - [x] 1. Backend models, database schemas, and Redis concurrency infrastructure
  - [x] 2. High-concurrency IM core service layer and sequence/dedup logic
  - [x] 3. FastAPI endpoints, team-level authorization, and contract schemas
  - [x] 4. System notification bridge and workflow approval integration
  - [x] 5. Frontend MessageCenterDialog modal and IM stream components
  - [x] 6. Deprecate legacy notifications page and adapt navigation/i18n
  - [x] 7. Automated tests, regression verification, and lint/type checks

- **im-rich-media** — In progress: stages 1-5 delivered (file attachments incl. images, split sends, team-scoped assets, orphan reclamation); stage 6 pending. Distributed concurrency and team-scoped asset authorization are the core constraints. See `docs/plan/im-rich-media.md`.
  - [x] 1. Backend models and backward-compatible migration
  - [x] 2. IM-scoped upload endpoint and asset authorization
  - [x] 3. Send path: single-row write, idempotency, attachment metadata
  - [x] 4. Read contract, frontend upload queue and rendering
  - [x] 5. Orphan-asset reclamation and concurrency regression
  - [ ] 6. Feature flag, documentation and delivery verification

- **global-watermark** — Completed; verification via backend/frontend suites and typecheck/lint (no server or browser run). See `docs/plan/global-watermark.md`.
  - [x] 1. Backend settings definition, public contract, validation
  - [x] 2. Frontend contract and rendering primitives
  - [x] 3. Watermark settings subpage
  - [x] 4. Documentation and verification

- **file-preview-extend-ui-alignment** — Completed. Replaced the custom PDF/DOCX/XLSX/PPTX/CSV preview wrappers with the official Extend UI registry viewers and reconnected the shared panel through blob URLs, theme sync, and lazy loading. See `docs/plan/file-preview-extend-ui-alignment.md`.
  - [x] 1. Vendor official viewers, shared helpers, and dependencies
  - [x] 2. Reconnect panel with src, theme, CSV mode, and lazy imports
  - [x] 3. Add portal, coverage exclusions, tests, and docs
  - [x] 4. Localize viewer toolbars, menus, and accessibility labels
  - [x] 5. Verify typecheck, lint, i18n checks, build, and full test suite

- **knowledge-base-image-understanding** — Completed; browser end-to-end verified 2026-10-30. See `docs/plan/knowledge-base-image-understanding.md`.
  - [x] 1. Fix authenticated display, resource safety and preview parity
  - [x] 2. Configure site-wide vision and recognize DOCX/PPTX images
  - [x] 3. Process scanned and illustrated PDF pages
  - [x] 4. Support XLSX, image uploads and controlled external images
  - [x] 5. Publish processed versions safely and expose status
  - [x] 6. Verify and document behavior; do not migrate historical documents

- **ai-elements-shadcn-migration** — Completed; browser visual verification not performed. See `docs/plan/ai-elements-shadcn-migration.md`.
  - [x] 1. Add shadcn UI primitives and migrate trace patterns
  - [x] 2. Migrate message, citation, code and chat patterns
  - [x] 3. Remove obsolete CLI dependency and verify chat behavior
  - [x] 4. Update changelogs and complete regression verification
  - [x] 5. Address PR review findings and verify chat interactions

- **tiered-context-management** — In progress. See `docs/plan/tiered-context-management.md`.
  - [x] 1. Budget diagnostics and resilient history compaction
  - [ ] 2. Active-round compaction, recoverable results and durable safety
  - [x] 3. Authorized on-demand tool discovery
  - [x] 4. Configuration, UI, documentation and compatibility
  - [ ] 5. Complete regression and browser verification
  - [ ] 6. Persist compression history and repair live run/error visibility
  - [x] 7. Reuse validated active-round checkpoints before pressure decisions
  - [x] 8. Localize discovery tools and expose configured sandbox capabilities
  - [x] 9. Address PR review findings and verify recovery, discovery and UI contracts
  - [x] 10. Address review follow-ups for search, paused tool visibility and edited branches
  - [x] 11. Correct resumed tool snapshots and search boundary regressions
  - [x] 12. Correct review findings in recovery, checkpointing, discovery, history and chat UI

- **team-tool-approval-management** — Completed. See `docs/plan/team-tool-approval-management.md`.
  - [x] 1. Add team-level view of individual tool approval settings
  - [x] 2. Audit approval decisions and tool approval configuration changes
  - [x] 3. Verify authorization, API-key approval and workflow boundaries
  - [x] 4. Update user guidance and changelogs

- **tool-only-api-key-approval** — Completed. See `docs/plan/tool-only-api-key-approval.md`.
  - [x] 1. Remove site, team and entrypoint policy layers
  - [x] 2. Support API-key-bound Agent approval and resume
  - [x] 3. Exclude workflows from tool approval
  - [x] 4. Update API page, guides and security regression verification


- **pr480-browser-qa-fixes** — Completed. See `docs/plan/pr480-browser-qa-fixes.md`.
  - [x] 1. Fix API approval translation
  - [x] 2. Correct MCP errors, browsing and policy enforcement
  - [x] 3. Restore approval policy administration
  - [x] 4. Fix connection management and destructive-action safeguards
  - [x] 5. Verify browser workflows, approval and regression tests

- **agent-api-approval-parameters** — Completed. See `docs/plan/agent-api-approval-parameters.md`.
  - [x] 1. Document Agent API approval interaction and authentication
  - [x] 2. Correct the approval preview of tool call arguments
  - [x] 3. Verify behavior, security and documentation


- **pr480-review-fixes** — In progress. See `docs/plan/pr480-review-fixes.md`.
  - [x] 1. Fix chat stream route and policy-layer enforcement
  - [x] 2. Fix migrations, connection writes, OAuth and MCP budgets
  - [x] 3. Fix interaction, package import, resume and stop semantics
  - [x] 4. Fix frontend masking, picker, bounds and reconnect races
  - [ ] 5. Decide OAuth callback binding and non-interactive gate contract

- **im-chat-run-discovery** — Completed. See `docs/plan/im-chat-run-discovery.md`.
  - [x] 1. Discover owner-scoped active runs
  - [x] 2. Recover chat state safely
  - [x] 3. Verify and document cross-surface recovery

- **im-agent-tool-approval** — Completed. See `docs/plan/im-agent-tool-approval.md`.
  - [x] 1. Define trusted channel origins and shared approval boundary
  - [x] 2. Implement Feishu and WeChat confirmation delivery and decisions
  - [x] 3. Verify authorization, replay, recovery and ask-user regressions
  - [x] 4. Update channel and deployment documentation

- **multi-tool-approval-resume** — Completed. See `docs/plan/multi-tool-approval-resume.md`.
  - [x] 1. Preserve and resume unstarted calls across approvals
  - [x] 2. Verify separate decisions, ordering, and interruption safety
  - [x] 3. Update operator and user guidance

- **approval-tool-description** — Completed. See `docs/plan/approval-tool-description.md`.
  - [x] 1. Preserve the called tool's description with the approval pause
  - [x] 2. Display it in the chat approval panel
  - [x] 3. Verify waiting, restoration, and missing-description behavior

- **caller-only-tool-confirmation** — Completed. See `docs/plan/caller-only-tool-confirmation.md`.
  - [x] 1. Define safe legacy-data cutover
  - [x] 2. Restrict execution and API contracts to caller confirmation
  - [x] 3. Remove external approver configuration and obsolete surfaces
  - [x] 4. Verify migration, interactive and non-interactive behavior

- **tool-runtime-coverage** — Completed. See `docs/plan/tool-runtime-coverage.md`.
  - [x] 1. Investigate and resolve pre-push failures
  - [x] 2. Cover tool runtime authorization, connections and approvals
  - [x] 3. Run coverage gates and push

- **user-tool-connections-management** — Completed. See `docs/plan/user-tool-connections-management.md`.
  - [x] 1. Design document & secondary task registration
  - [x] 2. User tool connections component & quick creation
  - [x] 3. SettingsDialog integration & i18n
  - [x] 4. Component tests & regression verification

- **agent-tool-access-guidance** — Completed. See `docs/plan/agent-tool-access-guidance.md`.
  - [x] 1. Contextualize tool permission and connection failures
  - [x] 2. Verify chat error delivery and localization

- **automatic-tool-connections** — Completed. See `docs/plan/automatic-tool-connections.md`.
  - [x] 1. Runtime current-user selection and identity-bound execution
  - [x] 2. Automatic/fixed authoring controls and localized guidance
  - [x] 3. Integration verification and documentation

- **tool-connections-completion** — Completed. See `docs/plan/tool-connections-completion.md`.
  - [x] 1. HTTP URL templates and variable completion
  - [x] 2. Secure code-tool connection credentials
  - [x] 3. Builtin database cutover and saved-resource migration
  - [x] 4. Integration verification and documentation

- **remove-tool-connection-delegation** — Completed. See `docs/plan/remove-tool-connection-delegation.md`.
  - [x] 1. Backend grant removal and persisted-binding execution authorization
  - [x] 2. Frontend delegation cutover and localized hints
  - [x] 3. Data migration, verification and documentation alignment

- **mcp-chat-approval-display** — Completed. See `docs/plan/mcp-chat-approval-display.md`.
  - [x] 1. Restore explicit MCP child approvals in Agent chat
  - [x] 2. Stabilize streamed MCP thought presentation
  - [x] 3. Verify dispatch, resume and presentation regressions

- **in-chat-tool-approvals** — Completed. See `docs/plan/in-chat-tool-approvals.md`.
  - [x] 1. Backend direct execution decision endpoint and notification deep-linking
  - [x] 2. Inline Approve/Reject actions in PendingToolApprovalCard and auto-resume
  - [x] 3. Remove standalone approvals center page and obsolete navigation links
  - [x] 4. Automated verification and test suite alignment

- **explicit-agent-tool-approvals** — Completed. See `docs/plan/explicit-agent-tool-approvals.md`.
  - [x] 1. Agent ToolConfig require_approval schema and execution boundary bypass for workflows
  - [x] 2. Eliminate heuristic concurrency/read-only approval deduction on builtin tools
  - [x] 3. Frontend Agent orchestration per-tool confirmation switch and localization
  - [x] 4. Automated verification and regression test alignment

- **tool-connections-approvals-mcp** — Completed. See `docs/plan/tool-connections-approvals-mcp.md`.
  - [x] 0. Connection identity, unified approval and MCP protocol design
  - [x] 1. Connection models, encrypted secrets and migration
  - [x] 2. Shared identity resolution and execution entrypoint cutover
  - [x] 3. Unified approvals and durable execution recovery
  - [x] 4. MCP protocol, OAuth and managed sessions
  - [x] 5. Bidirectional interactions and unified UI
  - [x] 6. End-to-end verification and operator documentation

- **network-allowlist-switches** — Completed. See `docs/plan/network-allowlist-switches.md`.
  - [x] 1. Site settings, model endpoints and SSRF
  - [x] 2. Sandbox policy and isolation
  - [x] 3. Admin UI and localization
  - [x] 4. Integrated verification and operator documentation

- **agent-prompt-runtime-conflicts** — Completed. See `docs/plan/agent-prompt-runtime-conflicts.md`.
  - [x] 1. Correct runtime capability guidance
  - [x] 2. Separate generated business rules from platform protocols
  - [x] 3. Verify prompt composition and tool boundaries

- **prompt-generator-quota-errors** — Completed. See `docs/plan/prompt-generator-quota-errors.md`.
  - [x] 1. Preserve safe provider-quota error semantics
  - [x] 2. Verify dialog reporting and document recovery

- **agent-prompt-generation-alignment** — Completed. See `docs/plan/agent-prompt-generation-alignment.md`.
  - [x] 1. Align editor context and bilingual generation instructions
  - [x] 2. Verify compatibility and document the generation contract

- **deepseek-search-provider** — Completed. See `docs/plan/deepseek-search-provider.md`.
  - [x] 1. Site configuration, encrypted key and runtime dispatch
  - [x] 2. Admin dialog, enabled-engine selectors and localization
  - [x] 3. Documentation and integrated verification

- **enabled-search-engine-selection** — Completed. See `docs/plan/enabled-search-engine-selection.md`.
  - [x] 1. Safe enabled-engine availability API
  - [x] 2. Agent and workflow search-engine selectors
  - [x] 3. Verification and documentation

- **site-managed-web-search** — Completed. See `docs/plan/site-managed-web-search.md`.
  - [x] 1. Centralize Tavily/Bocha site configuration and migrate credentials
  - [x] 2. Add configured SearXNG with safe Base URL handling
  - [x] 3. Integrated verification and operator documentation

- **keyed-web-search-only** — Completed. See `docs/plan/keyed-web-search-only.md`.
  - [x] 1. Remove keyless providers and migrate saved selections
  - [x] 2. Update selector, translations and behavior contracts
  - [x] 3. Verify explicit failures and update operator docs

- **bing-keyless-web-search** — Superseded by `keyed-web-search-only` after unrelated live results. See `docs/plan/bing-keyless-web-search.md`.
  - [x] 1. Backend provider and saved Agent configuration cutover
  - [x] 2. Frontend engine selector and documentation cutover
  - [x] 3. Behavior tests and real-search verification

- **dashboard-search-debounce** — Completed. See `docs/plan/dashboard-search-debounce.md`.
  - [x] 1. Activity and audit searches
  - [x] 2. Applications and capabilities
  - [x] 3. Knowledge, memories and models
  - [x] 4. Integrated verification

- **platform-infinite-scroll** — Completed. See `docs/plan/platform-infinite-scroll.md`.
  - [x] 1. Shared sentinel and truncated lists
  - [x] 2. Applications and execution logs
  - [x] 3. Documents and notifications
  - [x] 4. Verification and delivery

- **run-execution-trajectory** — Completed. See `docs/plan/run-execution-trajectory.md`.
  - [x] 1. Runtime model context capture
  - [x] 2. Correlated trajectory and payload API
  - [x] 3. Independent execution inspector
  - [x] 4. Verification and operator documentation

- **builtin-tool-output** — Completed. See `docs/plan/builtin-tool-output.md`.
  - [x] 1. Shared result utils and replay contract
  - [x] 2. Asset, sandbox and persistent web reading outputs
  - [x] 3. Search, memory and short-result renderers
  - [x] 4. Encoding evaluation, regression verification and delivery

- **asset-document-reading** — Completed. See `docs/plan/asset-document-reading.md`.
  - [x] 1. Complete extraction and persistent text representations
  - [x] 2. Bounded reads, search and continuation
  - [x] 3. Tool and chat-context cutover
  - [x] 4. End-to-end verification and delivery

- **backend-push-gate-repair** — Completed. See `docs/plan/backend-push-gate-repair.md`.
  - [x] 1. Repair backend regression contracts and serialization
  - [x] 2. Verify unchanged backend/frontend coverage gates
  - [x] 3. Commit and push with hooks enabled

- **ask-user-custom-answers-and-skip** — In progress. Allow custom text alongside ask_user choices and permit users to explicitly skip every question while preserving a model-visible durable result. See `docs/plan/ask-user-custom-answers-and-skip.md`
  - [ ] 1. Define custom-answer and explicit-skip contract
  - [ ] 2. Extend durable answer submission
  - [ ] 3. Add composer custom-answer and skip controls
  - [ ] 4. Verify adapters and regressions
- **context-compression-three-level-redesign** — Superseded by `agent-simple-context-summary`. Its planned bounded-normalization, active-tool rolling compaction, and historical-checkpoint layers were not adopted. See `docs/plan/context-compression-three-level-redesign.md`
- **remove-worker-uploads-mount** — In progress. Removed the shared uploads volume mount from the Celery worker (and sandbox-worker) so distributed deployments without distributed storage work: media assets moved onto UploadStorageBackend, worker file access goes through explicit internal `/internal/uploads/*` endpoints on api (`INTERNAL_API_TOKEN` auth), and the workflow `file_to_url` node became a pure URL passthrough. See `docs/plan/remove-worker-uploads-mount.md`
  - [x] 1. Media assets on UploadStorageBackend (list/save/delete/serve)
  - [x] 2. Internal file endpoints + token auth + worker remote-mode branches
  - [x] 3. Deployment manifests, env/secret, and docs
  - [ ] 4. End-to-end verification in a real cluster (local + object modes)

- **pr-315-review-fixes** — In progress. Complete P0–P3 remediation for lexical recovery, lifecycle consistency, global retrieval, AUTO-RAG, Retrieval Lab, and PostgreSQL image publication. See `docs/plan/pr-315-review-fixes.md`
  - [x] 1. Complete remediation design and defect mapping
  - [ ] 2. Authoritative lexical versions, bounded backfill, and reconciliation
  - [ ] 3. Celery loop reuse and independent projection repair
  - [ ] 4. Lifecycle dispatch compensation and transactional chunk mutations
  - [ ] 5. Global retrieval fusion, ordered context, detached shadow, and pipelined telemetry
  - [ ] 6. Bounded fail-open AUTO-RAG history
  - [ ] 7. Sparse settings merge and Retrieval Lab validation
  - [ ] 8. Verified dual-architecture PostgreSQL deployment image
  - [ ] 9. Full validation and evidence

- **pr-473-review-fixes** — Completed (13 confirmed issues and candidate #14 fixed; #15 remains unconfirmed, parser unchanged). See `docs/plan/pr-473-review-fixes.md`
  - [x] 1. Detailed design, evidence thresholds, and agent ownership
  - [x] 2. Feishu callback compatibility and atomic delivery finalization (#1, #4; verify #14)
  - [x] 3. Integration migration, notification compatibility, webhook clearing, and send-time gates (#5–#7, #10)
  - [x] 4. Agent asset/context/public contracts and HTML candidate comparison (#2, #3, #8; verify #15)
  - [x] 5. Model update and edit hydration (#9, #13)
  - [x] 6. Infinite-scroll generations and WeChat draft preservation (#11, #12)
  - [x] 7. Full validation and evidence-based disposition

- **postgres-pg-search-alpine-image** — In progress. ARM64 passed at 426,942,814 bytes; native amd64 and release-manifest evidence remain required before adoption. See `docs/plan/postgres-pg-search-alpine-image.md`
  - [x] 1. Reproducible Alpine source build
  - [x] 2. Runtime and size acceptance harness
  - [x] 3. Native multi-architecture CI and publication workflow
  - [ ] 4. Dual-architecture qualification and deployment adoption

- **retrieval-failure-handling** — In progress. Make first-use lexical retrieval safe, preserve sanitized per-channel diagnostics, return actionable localized retrieval guidance without exposing infrastructure details, remove rerank fail-open degradation, and add stage-aware error reporting. See `docs/plan/retrieval-failure-handling.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Lexical index and alias initialization
  - [x] 3. Sanitized retrieval diagnostics and endpoint mapping
  - [x] 4. Localized failure copy
  - [x] 5. Preserve dual-channel failure classifications
  - [x] 6. Focused tests, live retry, underlying channel diagnosis, and reconciliation of 184 missing lexical documents
  - [x] 7. Actionable safe error categories and per-side Retrieval Lab guidance
  - [x] 8. Normalize lexical result names to the search response contract and cover HTTP 500 classification
  - [x] 9. Final live fulltext and hybrid A/B verification
  - [x] 10. Remove rerank fail-open, add stage-aware errors, restore toast notifications

- **yun-105-click-captcha-hardening** — In progress. Harden click captcha with a Cloudflare-like single click check, pointer trajectory validation, and backend-only proof minting. See `docs/plan/yun-105-click-captcha-hardening.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Backend pointer payload and trajectory scoring
  - [x] 3. Frontend click-area pointer collection
  - [x] 4. Tests and validation

- **yun-105-click-captcha** — In progress. Replace typed captcha with click-based human verification while preserving login/register verification coverage. See `docs/plan/yun-105-click-captcha.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Backend click captcha contract and enforcement
  - [x] 3. Frontend login click interaction and i18n
  - [x] 4. Documentation and validation

- **embed-chat-performance** — In progress. Apply the optimized chat streaming/rendering patterns to the script-embedded Agent chat widget. See `docs/plan/embed-chat-performance.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Embedded streaming commit batching
  - [x] 3. User-input XML parse gating
  - [x] 4. Final/stop/error cleanup
  - [x] 5. Validation and regression checks

- **chat-extreme-performance-refactor** — In progress. Refactor the chat page/message renderer for extreme performance: bounded rendering, streaming batching, memoized message bodies, and lazy source/tool output. See `docs/plan/chat-extreme-performance-refactor.md`
  - [x] 1. Design docs and implementation index
  - [ ] 2. Renderer boundary extraction
  - [x] 3. Render-time citation handling
  - [x] 4. Streaming state commit throttling
  - [x] 5. Message shell/body memoization
  - [x] 6. Chat list/windowing and conversation switch optimization
  - [x] 7. Source/tool/reasoning bounded rendering
  - [ ] 8. Performance and regression validation

- **yun-101-edit-agent-user-message-history** — In progress. Let users edit their own Agent conversation messages, store edits as message versions, and keep downstream context on the active edited branch. See `docs/plan/yun-101-edit-agent-user-message-history.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Backend edit endpoint, branching, audit, and tests
  - [x] 3. Frontend edit API, UI, and i18n
  - [x] 4. Validation and regression checks

- **yun-102-configurable-theme** — In progress. Expand site theme configuration to cover practical core colors with native color pickers and runtime CSS variable application. See `docs/plan/yun-102-configurable-theme.md`
  - [x] 1. Backend theme settings and validation (`ruff check`, `ruff format --check`, `mypy app/`)
  - [x] 2. Public/admin theme API typing and normalization
  - [x] 3. Runtime CSS variable mapping
  - [x] 4. Admin color picker UI and i18n
  - [x] 5. Targeted validation

- **yun-97-observability-upgrade** — In progress. Upgrade admin observability IA, alerts, drilldowns, token/cost, workers, and slow-query guidance using existing APIs. See `docs/plan/yun-97-observability-upgrade.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Observability navigation, overview, and alert cards
  - [x] 3. Token/cost, worker, slow-query, Agent, and Workflow display upgrades
  - [x] 4. i18n, generated types, and validation

- **yun-96-site-legal-settings** — In progress. Add configurable ICP record and login/register terms/privacy entries with optional required registration acceptance. See `docs/plan/yun-96-site-legal-settings.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Backend public settings and registration enforcement
  - [x] 3. Frontend admin settings UI and i18n
  - [x] 4. Auth legal footer and registration checkbox
  - [x] 5. Validation and regression checks

- **yun-85-admin-agent-workflow-management** — In progress. Add admin dashboard management for Agents and Workflows with tabbed lists and admin-prefixed APIs. See `docs/plan/yun-85-admin-agent-workflow-management.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Backend admin permissions and APIs
  - [x] 3. Frontend admin API clients
  - [x] 4. Dashboard Apps management route and tab panels
  - [x] 5. Navigation, route permissions, i18n, and generated types
  - [x] 6. Validation and regression checks

- **yun-80-retry-failed-chunk** — In progress. Add single failed knowledge-base chunk retry without reprocessing the whole document. See `docs/plan/yun-80-retry-failed-chunk.md`
  - [x] 1. Backend chunk retry task and API
  - [x] 2. Frontend API and detail-page controls
  - [x] 3. Document-list recovery access
  - [x] 4. Validation and regression checks

- **yun-78-clouisle-packages** — In progress. Add `.clouisle` import/export for Tools, Agents, Workflows, and Knowledge Bases with manifest validation, dependency preview, conflict handling, secret-safe packages, and audit logs. See `docs/plan/yun-78-clouisle-packages.md`
  - [x] 1. Planning docs
  - [x] 2. Backend schemas, session model, and migration
  - [x] 3. Shared package validation service
  - [x] 4. Resource adapters for Tool, Agent, Workflow, and Knowledge Base
  - [x] 5. Packages API and audit logging
  - [x] 6. Frontend API and shared import dialog
  - [x] 7. Resource page import/export integration
  - [x] 8. Tests and validation

- **agent-reference-image-inputs** — In progress. Let Agent media generation tools use selected uploaded chat images as reference inputs via indexed references and backend base64 conversion. See `docs/plan/agent-reference-image-inputs.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Uploaded image labeling and tool context plumbing
  - [x] 3. Image generation indexed reference resolution and i18n
  - [x] 4. Tests and backend validation
  - [x] 5. Video start-image entrypoint and explicit unsupported-provider failure
  - [x] 6. SiliconFlow video start-image support
  - [x] 7. Runway video start-image support
  - [x] 8. DashScope video start-image support
  - [x] 9. Kling video start-image support
  - [x] 10. Luma video start-image support
  - [x] 11. Pika video start-image support
  - [x] 12. Volcengine video start-image support

- **helm-chart-deployment** — Complete. Add a minimal production-ready Helm chart for the current API/worker/sandbox-worker/scheduler/frontend deployment model. See `docs/plan/helm-chart-deployment.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Helm chart scaffold and values schema
  - [x] 3. Application service templates
  - [x] 4. Built-in infrastructure templates
  - [x] 5. Helm deployment docs and validation

- **admin-capabilities** — Complete. Rename admin Tools to Capabilities, add Tools/Skills tabs, and back them with admin-prefixed APIs. See `docs/plan/admin-capabilities.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Admin capability permissions and APIs
  - [x] 3. Admin route, navigation, search, and i18n
  - [x] 4. Admin Tools tab on `/admin/tools` APIs
  - [x] 5. Admin Skills tab on `/admin/skills` APIs
  - [x] 6. Validation and regression checks

- **agent-skills** — In progress. Import Agent Skills as standard `SKILL.md` packages (zip or Git), preview/install selected packages, keep Agent-scoped function calling, and mount each package into the session workspace so the Agent runs bundled scripts with its sandbox tools. See `docs/plan/agent-skills.md`
  - [x] 1. Design docs and implementation index
  - [x] 2. Backend package-driven Skill model and schemas
  - [x] 3. Zip/Git scanning, package parsing, and import sessions
  - [x] 4. Skills import API, permissions, audit, and i18n
  - [x] 5. Skill tool definition and instructions execution
  - [x] 6. Frontend import, preview, install, and detail UI
  - [x] 7. Agent selection and security/regression tests (backend suite only; cross-host failover and script execution for Git-imported Skills remain unverified)
  - [x] 8. Standard alignment: spec frontmatter, `allowed-tools`, and deprecation of `x-[REDACTED].execution`
  - [x] 9. Workspace sync of Skill packages through the sandbox job payload, including reset and checkpoint-rollback invalidation
  - [x] 10. Frontend Skill test panel and documentation refresh

- **sandbox-runtime-migration** — In progress. Migrate subprocess-based code execution to a long-running sandbox worker runtime that supports Python/JS package installation, CLI and custom command execution, skill compilation, and compatibility bridges for tools, chat, and workflow code nodes. See `docs/plan/sandbox-runtime-migration.md`
  - [ ] 1. Runtime contracts, policies, and compatibility schema
  - [ ] 2. Queue, gateway, and result transport
  - [ ] 3. Long-running worker, scheduler, and workspace/process isolation
  - [ ] 4. Python environment cache and CLI execution
  - [ ] 5. Node environment cache and CLI execution
  - [ ] 6. Tool, chat, and workflow entry migration
  - [ ] 7. Skill compilation and frontend editor/test path
  - [ ] 8. Deployment rollout, observability, and legacy deprecation

- **mermaid-streaming-growth** — In progress. Rework chat Mermaid streaming so diagrams advance only on stable render frontiers, preserve the last successful SVG during streaming, and animate only newly appeared nodes and edges. See `docs/plan/mermaid-streaming-growth.md`
  - [ ] 1. Frontier-based Mermaid rendering
  - [ ] 2. Stable session identity and visual continuity
  - [ ] 3. Entry animation and verification

- **model-provider-params-extension** — In progress. Extend admin model management so known provider-specific params get dedicated controls, unknown params can be attached via JSON extension areas, runtime defaults survive edit/save, and adapter test/use paths honor `default_params`. See `docs/plan/model-provider-params-extension.md`
  - [ ] 1. Admin test API and base adapter param helpers
  - [ ] 2. OpenAI-like adapter passthrough and reasoning params
  - [ ] 3. Anthropic and Gemini normalization
  - [ ] 4. Admin model dialog known params + JSON extension
  - [ ] 5. Regression and verification

- **agent-simple-context-summary** — Complete. Before every provider call, the full request payload is estimated. At more than 90% of the model context limit, one model-generated summary replaces the old history; the new context is system prompt + structured summary + current user request; active tool-round assistant/tool protocol messages after the current user request are also retained, with a persisted conversation watermark.
  - [x] 1. Replace staged compression with 90% preflight summary
  - [x] 2. Cut over non-streaming, streaming, edit, and regenerate paths
  - [x] 3. Remove checkpoint, session-memory, and tool-step compaction paths
  - [x] 4. Keep summary persistence and align configuration surface
  - [x] 5. Verify the real summary replacement smoke path

- **agent-context-compression-ratio-thresholds** — Superseded by `agent-simple-context-summary`; the staged warning/auto-compact/blocking governance and its config fields were removed. See `docs/plan/agent-context-compression.md`

- **agent-context-compression** — Complete (superseded by `agent-simple-context-summary`). The original shared compression pipeline and SSE integration were replaced by the 90% preflight summary flow.

- **agent-chat-parity** — Aligned non-streaming agent chat request semantics with the streaming path for file parsing, vision inputs, history overrides, and tool metadata/timeouts.

- **backend-babel-i18n-migration** — Introduced a Babel-backed backend i18n runtime with compatibility fallback so existing `t()`, `msg_key`, `BusinessError`, and `ResponseCode` flows stayed compatible during migration.

- **model-provider-icons** — Complete. Render a shared provider icon and localized provider label on every model display surface (admin table/dialog, catalog cards, KB/agent/workflow selectors), with `provider_display_name` precedence, model-family inference for custom gateways, and a monogram fallback. See `docs/plan/model-provider-icons.md`
  - [x] 1. Shared provider icon/label primitives and vendored assets
  - [x] 2. Admin model table, dialog, and team authorization surfaces
  - [x] 3. Platform catalog, team page, and knowledge base surfaces
  - [x] 4. Agent and workflow model pickers
  - [x] 5. Tests, coverage, lint, and regression verification

- **docs-code-alignment-audit** — Completed. Verification of `docs/` against `98d3e88e`.
  - [x] Internal link integrity (854 links, 0 broken after fix)
  - [x] API route/verb coverage vs generated OpenAPI schema (377 documented calls, 0 unmatched)
  - [x] Environment variables vs `config.py` and deploy manifests (all 84 settings documented)
  - [x] Permission codes vs `core/permissions.py` (0 unknown codes)
  - [x] Settings defaults vs `DEFAULT_SETTINGS`; agent/model/workflow defaults spot-checked
  - [x] Stale-feature sweep (keyless search, legacy delivery tables, removed channels)
  - [x] Fixed sorting guide, notification analysis payload, and one broken design-doc link

- **colsland-bot-platform-tools-hardening** — Completed. Fix remaining and newly discovered call-chain issues from the PR #561 re-review (BotActivity CAS, L1/L2 tool plane, attachments handoff, workspace/Yjs, admin/KB/extended tools, LLM adapters, model dialog, deploy docs). See `docs/plan/colsland-bot-platform-tools-hardening.md`
  - [x] 1. BotActivity persistence and callback chain
  - [x] 2. Tool execution plane, coordinator handoff, and internal conversation filtering
  - [x] 3. Workspace/document tools and Yjs/doc-edit chain
  - [x] 4. App/asset authoring and orchestration chain
  - [x] 5. KB, extended, completion, ops, account tools chain
  - [x] 6. Admin/team/platform registry chain
  - [x] 7. LLM chat and media adapters chain
  - [x] 8. Model config backend/frontend chain
  - [x] 9. Frontend Bot activity UI chain
  - [x] 10. Infrastructure/observability/deploy docs chain
