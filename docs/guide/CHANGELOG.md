# Changelog

This document records all significant changes to the project.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
versioning follows [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

### Changed

- Agents can use all enabled built-in tools from the first model turn, including when other tools are loaded on demand.
- Included the SOCKS dependency required by `urllib3` to eliminate the missing PySocks warning in worker logs.
- Fixed an error when saving an Agent with a tool connection selected.
- Sandbox artifact collection no longer asks the model to repeat download links in its reply: collected files appear in the message artifact panel, and the model-facing tool result lists filenames and asset refs without download URLs. External channel delivery and the structured artifact payload are unchanged.
- Conversations in the message center no longer show the "earliest message" divider notice on initial load when there is no earlier history; the date divider is also omitted before the first message. The earliest-message notice appears only after the user loads earlier history, and date dividers only appear between messages from different days.
- Fixed single newlines being collapsed by Markdown in message center and standalone-page chat messages: single line breaks in text messages, system notices, and team notification card bodies now render as hard breaks, while line breaks inside code blocks and inline code stay untouched.
- The message center is now a full-screen standalone page at `/app/messages` instead of a dialog. It does not render the platform layout header, the message-center title row, or the dialog frame/shadow—only the left conversation history list and right chat content remain. The page keeps search, new direct message flow, team notification cards, and approval actions. The header bell, desktop-notification clicks, and the workflow-editor/Colsland floating launcher navigate to this page; mention deep links select the conversation through `?conversation=` and then clear the query parameter. `MessageCenterDialog` was removed. The message composer is now a full rounded input area with attachment and a circular arrow-up send button at the bottom right, supporting auto-growing multi-line input.
- Team-context system notifications (team member add/remove, role/ownership changes, team model grants, agent publish/unpublish, workflow/knowledge-base notices, admin team notices, and similar events) now render as cards with an event icon, title, Markdown body, and a clickable team label. Clicking the team switches the current team; the current team shows a check mark and teams the user no longer belongs to are not switchable. Action cards for approvals, tool approvals, and document mentions keep their action priority; older team messages with team context upgrade to the card form automatically and fall back to Markdown when team info is missing.
- Removed the legacy `/app/notifications` list page, its dedicated components, display metadata, and frontend route; personal notifications now live in the message center (admin `/notifications` management remains). Added an external channel adapter: action notifications such as workflow pause/input, tool approval, and document mentions are converted into Markdown copy plus channel-supported action buttons/links (email HTML/text buttons, Feishu interactive-card buttons, Webhook `link_label`/`action_label`/`action_url`/`actions` template variables); regular notifications keep Markdown plus link behavior, and external channels do not submit approval decisions directly—links open the in-app handling page.
- Message presentation is now explicit: regular system notifications and admin-created notifications render as Markdown; workflow pause approvals, tool approvals, and document mentions are action cards (`ImMessageType.CARD` + `payload.presentation.card_type`); direct chat messages also carry server-written `presentation` (Markdown/attachment), and approval-card refreshes match the explicit `card_type`; `link_url` on workflow results, knowledge-base notifications, and admin notifications does not render a jump button yet; old messages keep the compatible inference fallback.
- Team-related system notifications now show the originating team name before the title (for example `[Research Team] New member joined`), covering team member add/remove, agent publish/unpublish, team model grant/revoke, workflow runs and pending approvals, knowledge-base document processing, tool approvals, admin-created team notifications, and document mentions. Previously sent messages are not rewritten.
- The message center is now a personal, user-scoped inbox instead of being split by team. Each user pair keeps one direct conversation and each user has one System Notifications conversation; conversation lists, contacts, search, and unread counts are unified across teams. Users who currently share at least one non-deleted team can start direct chats, send messages, and upload attachments; after they no longer share any team, message history and attachments remain readable but the conversation is read-only. `GLOBAL`, `TEAM`, and `USER` notifications all land in the recipient's single System Notifications conversation, while team-scoped notifications are still delivered only to that team's members. Existing team-scoped conversations and notifications are merged and deduplicated during the startup migration, preserving total unread counts. New IM attachments no longer bind to a team; historical attachments are authorized by conversation participation. The migration drops `im_conversations.team_id` and is incompatible with old builds: deploy with a **full stop and restart** (stop all API/WebSocket and Celery workers, then start the new version), and restore the pre-release database backup before rolling back.
- Idle Agent Chat checks for conversation or run changes without repeatedly downloading messages. Deploy the updated backend before the frontend.
- The frontend no longer needs a Node.js server in production. Existing page URLs and the same-origin API are unchanged. Upgrade the frontend and backend images together; custom proxies must keep API requests separate from the page fallback.

- Tool approvals are delivered as messages instead of a separate inbox page. Opening a
gate notifies every approver — a high-priority notification-center entry bridged as an IM
system card — where it can be approved or rejected in place, with a link to the paused run.
Recipients come from the same predicate that authorizes the decision, so a notified user
can always act; inactive users are skipped. A decided request keeps its message: the card
reports the outcome, who decided and when, so the conversation stays the record of an
approval that was acted on. A gate still waiting on other approvers shows the decider's
vote plus "waiting for other approvers" while the remaining cards stay actionable, and
cards display the current result from the approval record when their message page loads.
The separate `/app/approvals` inbox page and its "Approvals" navigation entry are removed; `GET /api/v1/tool-approvals` stays available as the API and documented
fallback.

### Added

- Colsland documents support inline and display formulas with preserved LaTeX source. Upgrade the frontend and backend together; older clients cannot safely edit documents containing formulas.
- Knowledge bases can be queried from external services through `POST /api/v1/knowledge-bases/{kb_id}/retrieve`. Open a knowledge base and choose **访问 API / Access API** to copy a request example and create an API key bound to that knowledge base. API keys now accept knowledge-base bindings alongside Agents and Workflows: bound keys only retrieve those knowledge bases, while unbound keys follow the owner's access. Deleting a key's last bound knowledge base keeps the key restricted and denies retrieval until it is rebound, instead of widening it to every accessible base. Removal of a key, sharing or team access takes effect on the next request, and `rate_limit` is enforced per key on this endpoint. Management routes still require a JWT session.
- Colsland documents support `@agent` mentions: selecting an agent inserts a reference only, and clicking **Run** immediately uses the text in that block as the instruction for a durable agent task on a frozen snapshot of the current document. The agent reads the document through server-authorized, budgeted read-only tools; its result block displays the answer and the initiating user, along with task status and controls.
- Document agents can now open files and images that appear in the document: the model discovers media blocks, attaches a needed resource to the current run, then reads it with the existing attachment tools. Images reach vision-capable models as real image input; plain-text models fail explicitly. Attachment access is revalidated against the run, document, project, resource checksum and current user permissions, and is hidden from ordinary conversation history and downloads. No separate migration command is required: API startup validates the schema and bootstraps it automatically (serialized by an advisory lock) when required tables are missing; the added binding table is covered.
- Document Agent mentions display the linked agent's current icon, including on existing mentions; unavailable images fall back to the agent initial.
- Later document-agent runs can read completed Agent result blocks in the same document, including the answer, agent name and initiating user; results remain subject to the existing snapshot and reading limits.
- Document and API agent invocations remain available in Agent orchestration history, but are excluded from the interactive Chat history. Document readers only see the final answer projection, without the initiator's messages, tool arguments or reasoning.
- Document mention notifications now name the actor, the document title and a quoted excerpt of the paragraph around the mention, so the message center is readable without opening the document.
- Message-center navigation: document mentions now render as compact user chips; hovering one opens a profile card whose **Message** action creates or opens the direct conversation in the project's team.
- Colsland documents now support project-scoped inline `@mentions` with permission-filtered member search, durable notification delivery to the recipient's project-team system conversation, message-center team switching, a workspace message-center entry, and navigation to the selected mention after document sync. Clients that do not advertise inline-mention schema support are refused when the document contains mentions; legacy live sockets are closed before mention-bearing updates are applied or relayed. Publish mentions with a full stop-and-restart (see `docs/plan/colsland-document-mentions.md`).
- Agent chat history is isolated per calling surface. One conversation belongs to
exactly one surface: the platform Agent Chat (JWT) or one API key. A key can no longer
read, continue or edit another key's history — even when both keys belong to the same
user — and the platform chat never shows API-key history. The Agent orchestration log
view still lists every conversation for its owner. Existing records carry no credential,
so they remain the owner's own platform-chat history.
- Workflow run history is isolated the same way: `/workflows/{id}/runs/mine` lists only the
runs the caller started from the app, while an API-key request lists exactly the runs that
credential created. Orchestration logs stay the full debugging view.
- Workflows gain an optional per-workflow access policy over view/run/edit/publish/delete,
with audience gates by team role, user or API key. An empty policy keeps the existing
rules, so the feature only ever narrows access; a policy that no longer validates denies.
- Workflow runs now pause for tool approval. A tool node whose stored policy requires
  confirmation parks the run as `waiting` instead of failing the node, and the decision
  resumes it. The run's initiator decides; a team owner/admin of that team is accepted as
  fallback, since a scheduled or webhook run may have no reachable initiator. Plain members
  see nothing. Stopping a waiting run cancels its pending gate.
- The pending-approval inbox page (removed in the entry above) originally listed tool
  approvals with their originating run; approvals are now delivered as messages instead.

### Changed

- Document agent tasks are always available. Publish with a **full stop-and-restart**: stop every API/WebSocket worker and Celery worker, then start the new build. Do not use an incremental/rolling rollout — older builds lack the `agent_task_schema` gate and can still write `agentTask` blocks while sharing a document with a new worker. Remove Agent blocks before returning to an older build.

- Database initialization is automatic. API and Celery worker startup validate the schema and, only when required tables are missing, run the idempotent bootstrap under a PostgreSQL advisory lock; normal restarts execute no DDL. Compose, Helm and Kubernetes no longer define a separate bootstrap service, hook Job or init container, and operators never run a migration command.

- Tool approvals are delivered as messages instead of a separate inbox page. Opening a
gate notifies every approver — a high-priority notification-center entry bridged as an IM
system card — where it can be approved or rejected in place, with a link to the paused run.
Recipients come from the same predicate that authorizes the decision, so a notified user
can always act; inactive users are skipped. A decided request keeps its message: the card
reports the outcome, who decided and when, so the conversation stays the record of an
approval that was acted on. A gate still waiting on other approvers shows the decider's
vote plus "waiting for other approvers" while the remaining cards stay actionable, and
cards display the current result from the approval record when their message page loads.
The separate `/app/approvals` inbox page and its "Approvals" navigation entry are removed; `GET /api/v1/tool-approvals` stays available as the API and documented
fallback.

- Webhook trigger submissions now also require the API key owner to have platform access to the workflow, matching the check that guards the returned run stream. A key whose owner cannot open that stream gets `403` instead of queuing a run nobody can follow. Webhook file uploads and API-key scope are unchanged.
- Workflow tool calls no longer bypass tool approval: the tool's stored policy applies to
  them exactly as to Agent calls, and a legacy `user`/`team_role` audience now fails closed
  (`6510`) for workflows instead of being silently ignored.
- Saving a workflow now rejects a pause node, or a tool node whose tool can require approval,
  inside an iteration/loop body (`workflow_pause_inside_container`,
  `workflow_approval_inside_container`). A container round cannot resume mid-way, so such a
  node could only fail at run time.
- An API-key approval is authorized only when the owning Agent run proves the same key — from
  its `api_key_id` column or, for pre-column rows, its worker payload. A run that names no key
  is no longer decidable by an explicit execution id, matching the key-scoped list, which
  already excluded it.

### Fixed

- Reconnect the message-center event stream when the server closes it cleanly, and refresh unread counts, conversations and the current message window after reconnection. Fix TypeScript errors in the document-mention editor and locale types.
- Resend an unacknowledged document mention while the socket stays connected, so a dropped ACK no longer leaves the mention pending forever; a late attempt can no longer overwrite a delivered or failed mention event status.

### Removed

- **Breaking: per-workflow access policies.** The workflow Permissions page (`/app/apps/workflow/{id}/permissions`) is gone. `GET` and `PUT /api/v1/workflows/{id}/access-policy` and `POST /api/v1/workflows/{id}/access-policy/evaluate` now return `404` and have no replacements. Remove these API calls rather than retrying them.
- Stored policies no longer restrict access. A previously denied operation can succeed if the existing entrypoint rules allow it. Workflow visibility, team and endpoint permissions, API-key scope, and credential-isolated run history are unchanged. Review affected workflows before switching versions; see the [upgrade and rollback instructions](operations/upgrading.md#workflow-access-policy-removal).

## [0.3.0] - 2026-11-01

### Fixed

- Citation sources with non-HTTP or invalid URLs are displayed as text rather than links.
- Preserve small upward scrolls during streaming; fix closed trace visibility, touch copy controls, localized accessibility labels and scroll direction indicators.
- Chat follows newly added content when the reader was at the bottom before it grew, while preserving deliberate scrolling into history.
- The scroll-to-bottom button stays above sticky thought-process headers.
- Thought-process and tool details now use a short fade on expansion instead of conflicting height and visibility transitions.
- Thought-process steps use distinct icons for tools, Skills and other actions, with error states still highlighted.
- Long thought processes keep their header available while scrolling for easy collapse.
- Tool calls in the thought process now use a single expandable trace step instead of a duplicate nested card.
- Migrated the local AI Elements patterns to shadcn/ui primitives and removed the obsolete `ai-elements` CLI dependency. Conversation scrolling now uses Message Scroller instead of spring-based scrolling.
- Chat thought-process timelines now show `ask_user` calls and their waiting, answered, or skipped state; the question form remains in the composer area.
- MCP browsing distinguishes unsupported capabilities and invalid resource templates, resets server state, labels untrusted prompt content and reports truncated results.
- Tool-connection revocation and OAuth disconnect require confirmation, configured badges reflect active connections, and administrators can open builtin connection management.
- The Agent API approval preview explanation renders its execution ID placeholder correctly.
- Restored `POST /agents/{id}/chat/stream` (the helper was registered as a route ahead of the authenticated wrapper), so chat streaming and the in-chat approval card work again.
- Tool-connection startup constraints and the retired grant cleanup now actually run on PostgreSQL; skill approval versions fit the stored integer column; private database-tool credentials migrate to a personal scope.
- Tool approval pauses keep the model's original tool-call arguments in the visible call, provider history and `parameters_preview`; `interaction_kind`/`execution_id` execution metadata is no longer shown as the call's parameters, and the Agent-selected web-search engine is added only to the dispatched parameters rather than presented as a model argument.
- MCP tool calls no longer time out before their configured approval window, and approved resource/prompt previews can be replayed.
- Connection update/revoke can no longer resurrect a revoked credential or roll back its secret version; stopping a waiting run cancels its pending approval, and approved sandbox tools resume in their conversation workspace.
- Package import keeps the tool's approval policy and invalidates pending approvals on a definition change; MCP header values are masked again, and admin tool lists no longer show each builtin twice.
- Conversation wrappers now use the MessageScroller contract directly, preserve per-message keys/refs, apply message IDs and scroll anchors, and forward scroll-button callbacks and refs.

- Inactive accounts are rejected before API-key identity processing when submitting an Agent chat run.
- A fixed personal tool connection whose owner has left the team now returns an access-denied error rather than an internal error.
- Client-side fallback errors (permission denied, session expired, timeout, network, server and not-found) now come from the shared `errors` i18n catalogs instead of a second hardcoded map, and regional locales such as `zh-CN` or an app language without the locale cookie no longer fall back to English.

### Added

- Team management now has a **Tool Approvals** tab (`/app/team?tab=approvals`) that lists the current team's built-in, custom, MCP, and shared tools and edits each tool's own approval policy: a default decision plus exact-name per-operation overrides for MCP. It creates no team, site, entrypoint, or workflow approval layer. Another member's private tool is never listed, tools shared into the team stay read-only without exposing the owning team, and saving uses the existing tool-update authorization.
- Audit logs now record `approve_tool_execution` and `reject_tool_execution` decisions and `update_tool_approval_policy` changes with the actor, authentication method and API key id, team/tool/execution/run identifiers, outcome, and error code. Tool parameters, credentials, key material, and reviewer reasons are never stored; idempotent decision replays do not duplicate success events, and best-effort audit failures never roll back a decision or policy save.
- The profile Settings dialog now has a Tool Connections tab for the active team. It lists every connection available to the user with its tool, account label, scope, default flag and status, and supports adding a connection from a tool picker, setting a default, re-authenticating an expired account and deleting one. The tab and those actions are hidden when the caller cannot perform them: it requires `tool:read`, while team-wide connections are managed only by team owners/admins.

### Changed

- Simplified the chat tool-confirmation card with plain-language choices, one status, and optional redacted action details.
- Aligned the confirmation panel with the composer parameters panel and cleared the previous conversation's pending confirmation when switching chats; returning to the conversation restores its pending approval.
- Chat confirmations show the called tool's description when available, including MCP child-tool descriptions; existing pending confirmations without a captured description remain actionable.
- Preserve unstarted calls when a multi-tool Agent turn pauses for approval. Calls resume in order and receive independent decisions; remaining arguments are encrypted in the durable run payload.
- Made the chat tool-confirmation panel background transparent.
- Keep chat messages and the stop control in an active-run state while tool confirmation or an ask-user answer is pending; prevent editing, regeneration and version switching until the run ends.
- Feishu and WeChat Agent chat support caller-only tool confirmations through `/approve <execution UUID>` and `/reject <execution UUID>`; `ask_user` remains a separate answer flow. Upgrade API and all Agent/channel workers together; finish or stop waiting IM approvals before rollback.
- Authenticated Feishu and WeChat Agent chat now resolves the caller's personal tool connection automatically; team accounts still require an explicit binding.
- Fixed IM tool executions failing before confirmation on databases created before Feishu and WeChat origins were added. Restart the API to widen the existing execution entrypoint column before running IM tools.
- Opening a conversation in Chat now recovers an active IM run and its pending tool confirmation without relying on browser-local run history.
- Open Chat conversations refresh idle history to pick up IM messages and load the incoming message before reconnecting its active run.

- Removed the site web-search notice and configuration shortcut from team capabilities; site administrators configure search in the dashboard.

- Tool configuration now uses a caller-confirmation switch. Existing deny policies stay blocked until explicitly changed; MCP operation rules retain inheritance and existing deny overrides.

- Tool approval is now tool-level only. The site/team/entrypoint policy layers, their `/tool-approval-policies` API and the capabilities policy page are removed; stored layer rows are kept for audit but never read. Unstarted executions whose stored policy snapshot included a removed layer are cancelled with `binding_changed` instead of running under the narrower policy.
- Agent API-key runs now pause for a required tool approval instead of failing closed, and the same active key that started the run can decide it; another key, even one owned by the same user, cannot. Decisions remain bound to the recorded key id, Agent binding and execution, and the non-streaming `/chat` route cannot complete a paused call — use `/chat/runs`. API-key lists omit legacy AgentRuns that have no recorded key id (those pending executions remain readable and decidable by id with the matching key).
- Workflow tool calls never create tool-approval gates, including runs started from the UI, through a workflow API key, or from nested/sub-workflows. Embed, legacy-channel and scheduled calls remain non-interactive and fail closed when confirmation is required.
- Tool execution approval is now caller-only. Interactive Agent chat pauses for the user who initiated the call, and only that caller can approve or reject it once; team members, team administrators and superusers cannot decide, and the former designated-user and team-role approver settings can no longer be created or saved. Stored legacy `user`/`team_role` policies, including nested MCP operation overrides, are preserved unchanged but fail closed with `6510` before the tool runs, never becoming caller confirmation or allow; administrators must re-save them. Unstarted executions associated with an external gate — awaiting confirmation or ready, including work whose external gate was already approved — are cancelled on upgrade with their pending gates, and the startup pass wakes their owning waiting runs to record a terminal failure instead of leaving them parked; executing and terminal rows are left for audit. Workflows never create approval gates; tool tests and discovery do not prompt; embed, legacy channel and scheduled origins fail closed, and stored legacy external approval configuration there never becomes consent. Rolling back the application does not reactivate cancelled executions; start a new run.
- Tool permission denial, missing connections, and inactive authorization now return localized guidance naming the specific Agent tool and prompting access or connection login.
- MCP header and environment templates suggest declared connection field names when typing `{{`.
- MCP HTTP and SSE header values are visible while editing, making connection templates readable; connection secrets remain masked.
- Simplified tool connection cards by removing internal credential-field names and allowing actions to wrap on narrow screens; account labels and management controls remain available.
- macOS Celery prefork children use a verified `certifi` CA bundle when no explicit TLS CA file/directory is configured, avoiding the MCP HTTP client's Objective-C `SecPolicyCreateSSL` fork crash. Explicit CA overrides and Linux behavior are unchanged.
- Agent tools and manual workflow tool nodes now default to automatic current-user connections for personal/selectable identities: explicit default first, otherwise the sole personal account. Multiple accounts require a default; missing or expired authorization prompts configuration/login without borrowing another account. Authors can still pin a connection, background entrypoints remain fixed-only, and MCP discovery now uses the invoking user's credentials as well as execution.
- HTTP tools support URL placeholders with final-target SSRF validation and variable completion in request configuration. Code tools expose selected connection fields through the per-execution `credentials` mapping in Python and JavaScript; sandbox queue payloads carry encrypted credentials rather than plaintext. Database querying moves from custom-tool creation to builtin tools backed by personal/team connections, with existing definitions and bindings migrated.
- Upgrade API/Agent and Sandbox Workers together with the same tool-secret keyring; retain old keys until queued sandbox jobs drain. Database migration preserves historical tool rows and connection ids, rewrites live/versioned definitions atomically, and conservatively retains disabled/approval restrictions. Conflicting defaults or duplicate same-engine Agent attachments stop migration rather than silently switching identities; resolve them in the previous release before upgrading. The code editor's Run remains connectionless; saved-tool Test selects a connection.
- Removed separate tool-connection delegation grants and their API/model contract. Selecting a connection in an Agent or workflow definition now authorizes that saved definition to use the identity when shared or run in the background; configuration-time binding checks, owner-only personal selection, secret isolation and runtime connection/team validation remain.
- MCP tool and approval-rule lists now scroll internally above a responsive height limit (400px or 45vh), keeping headings and manual rule controls outside the scroll region.
- MCP listings and tool calls now attach OAuth credentials from the selected authorized connection even when provider discovery used an absent or empty `mcp_config.oauth`. Existing connection authorization, token refresh and version checks still apply.
- OAuth tool connections accept provider-declared token lifetimes longer than seven days; nonpositive and datetime-overflowing lifetimes remain rejected. This prevents valid long-lived tokens from being reported as unusable.
- MCP editors now combine discovered tool names, descriptions and approval selectors into one list. Saved rules missing from the current discovery result remain editable under Other operation rules; refreshing discovery never deletes them.
- MCP tool descriptions retain a two-line preview with full text in the shared shadcn tooltip on hover or keyboard focus, without a disclosure control.
- The in-chat MCP server-request panel now stays hidden during empty background polls, rather than appearing on every loading cycle. Actual pending requests remain actionable.
- MCP child-operation approval rules now apply in interactive Agent chat without gating discovery, testing or workflows. MCP invocation details stay inside the thought trace, and partial streamed MCP names no longer replace the thought header.
- Tool-domain secrets (tool connections, approval execution parameters, OAuth client secrets/PKCE verifiers, tool interaction responses) now use versioned envelope encryption (`enc:tool:v1:<key_id>:…`) with a configurable keyring (`TOOL_SECRET_KEYS` / `TOOL_SECRET_PRIMARY_KEY_ID`). Existing single-key ciphertext still decrypts; rotate with `python -m app.core.tool_secret_rotation` (compare-and-swap, dry-run supported). See [environment variables](deployment/environment-variables.md#tool_secret_keys).
- Builtin tool outputs now separate complete structured display data from concise model text through shared utilities. Document and sandbox reads preserve line/snapshot anchors; referenced search, memory and short results omit redundant presentation fields. Explicit model summaries survive durable replay without leaking storage envelopes into public message results. Web/document URL readers persist full extracted text for scoped continuation instead of truncating it. TOON remains an evaluated alternative, not a global format or runtime dependency.
- Document attachments now use on-demand persistent text representations and bounded `read_asset` / `search_asset` tools instead of automatic full-text injection. Models can continue through long documents, including oversized lines, with version-bound cursors. The truncating `parse_asset` tool and obsolete Agent text-length settings were removed; native PDF viewing requires explicit page selection. Original Asset permissions, expiry and active-branch visibility apply on every read/search. Complete extraction fails explicitly beyond its resource ceiling rather than silently discarding the tail.
- Unified SSO login providers, email, Webhook, and manual Feishu directory sync under Integration records and `/site-settings/integrations`, with static capabilities and separate login/settings permission domains.
- Moved management APIs to `/api/v1/admin/integrations` and public login discovery to `/api/v1/sso/integrations`. Existing login/callback URLs, integration UUIDs, and identity bindings are preserved. Credentials are encrypted and omitted from admin responses.
- Schema cutover requires a database backup and matching `SECRET_KEY`; rollback restores the matching database/application version. See [upgrade instructions](admin-guide/settings/SSO.md#upgrading-existing-installations). The Feishu integration additionally provides opt-in sign-in (`user_login`); see [Configure Feishu sign-in](admin-guide/settings/SSO.md#configure-feishu-sign-in).
- Added Feishu notifications as an opt-in integration capability. Admins can send test messages to an explicitly selected linked user; notification delivery runs asynchronously and reports per-channel status for bound active recipients.
- Team ownership transfers now write an audit event with the old/new owner and identify the acting administrator, including super administrators.
- Super administrators bypass global permission checks and may grant team-admin membership to any user; regular operators can grant the team-admin role only to users with `team:manage`.
- Fixed a `NameError` in Feishu's scheduled recovery task, restoring recovery of persisted receipts and unsent replies after their receipts complete.
- Made WeChat polling/recovery and Feishu Agent recovery schedules follow administrator feature switches without restarting Beat (normally within two seconds). Feishu Wiki dispatch runs only with an enabled integration and at least one enabled source, independently of other capabilities. Restart Beat once when upgrading to load the new scheduler; already queued tasks keep their feature checks.
- Routed bounded, oldest-due WeChat polling batches through the ordinary worker deployment instead of a dedicated polling worker. Durable claims, global backlog limits and shared HTTP connections remain; idle/replayed polls do not create Agent tasks, and recovery remains fair across bindings and completed-receipt outboxes. Follow the maintenance-window cutover and concurrent-index instructions before enabling at scale.
- Added an always-visible bilingual Feishu Agent chat setup checklist naming the required permissions, event subscription and publication/approval steps; clarified that WebSocket connectivity does not confirm message readiness.
- Moved Feishu replying-Agent selection to Personal settings → Feishu, shared with `/use`. Admin integration settings now manage transport only. Existing session choices migrate per user; switching does not reroute accepted messages or active runs.
- Added an immediately saved personal Feishu Agent chat switch, independent of shared channel availability. Turning off preserves selection/history and pauses intake, queued processing and unsent replies.
- Simplified personal Feishu settings with a prioritized setup hint and a help-icon tooltip beside the replying-Agent label, separate from save actions; clarified automatic switch saving, paused-message handling, per-Agent conversation reuse and bilingual commands.
- Expanded personal Feishu and WeChat instruction tooltips to describe each bot's supported commands and what they do.
- Added Account security → Connected Accounts → Link Feishu for existing accounts, with explicit authorization, same-tab confirmation, owner-scoped completion and identity-conflict rejection; corrected the earlier binding guidance.
- Excluded self-service Feishu account links from directory user/profile and department-membership synchronization, preventing duplicate imports while preserving ordinary directory-managed users. Link provenance survives sign-in; upgrades recover previous manual links from retained binding audit events.
- Compacted personal WeChat settings with header authorization/refresh, inline actions and responsive forms. Removed Agent activity and collection history panels and their requests; current-run status, stop controls and backend history remain.
- Aligned personal Feishu and WeChat settings card styling, spacing, action sizes and save-button order without changing channel behavior.
- Fixed WeChat Agent first-run dispatch being delayed by the retry backoff. Terminal receipt completion, reply outbox creation and session release now commit atomically, so a failed outbox write remains recoverable instead of silently losing the model reply. Restart all ordinary Celery workers after upgrading; already completed historical receipts without final deliveries require explicit reconciliation and are not automatically resent.
- WeChat Agent chat now combines adjacent ordinary messages from one `getupdates` response into one prompt, including text and attachments, with one run and one reply. Original message identities remain deduplicated; merged receipts share the run without producing duplicate replies. Commands split groups, waiting structured answers keep their existing handling, and separate responses are never combined. No extra waiting window or database migration is required; restart ordinary workers to load the change.
- Fixed silent rejection of Feishu file, image and rich-text messages. Accepted resources now become private conversation Assets and durable Agent inputs, with attachment limits and explicit failure replies. Upgrade the receipt schema via API startup and restart ordinary workers/receivers; resend previously ignored messages.
- Feishu and WeChat replies now split at paragraph, line and sentence boundaries within the existing 3500-byte UTF-8 limit. Long Markdown tables repeat headers and separator rows; oversized cells continue in column-preserving rows, and long code blocks repeat language fences. Headers too large to fit fall back to bounded plain-text splitting. Restart ordinary workers to load the change; inbound grouping is unchanged.
- Chat input attachments and `view_asset` now resolve through authorized private Asset storage. Supported image, audio, video and PDF inputs are serialized according to the selected adapter's actual modality and MIME capabilities; parseable documents use extracted text when native file input is unavailable. Durable tool replay stores only asset references and metadata, then reloads and reauthorizes content before another model turn.
- Fixed Agent context planning rejecting `model_config`; model configuration now flows through both planning and finalized-context entrypoints to asset input preparation.
- Added Agent `list_assets` filename search, media-type filters and cursor pagination so older conversation assets remain discoverable beyond the initial preview. Scope authorization, active-branch visibility and asset availability are enforced before metadata is returned.
- Removed automatic asset-directory previews from Agent input. Asset discovery is now on demand through `list_assets`, with 10 results per page by default and a maximum of 30; larger histories use filename search and cursor pagination.

### Added

#### Integrations
- Added optional Feishu WebSocket long connections managed automatically by existing Agent-queue workers, with live receiver status, dynamic feature/configuration changes and singleton failure recovery. No extra service or receiver command is required; HTTP callbacks remain supported.
- Added WeChat iLink integration settings with independent Agent chat and knowledge collection feature switches. Personal bindings remain user-owned; disabled features preserve history, pending work and unsent replies.
- Added WeChat Agent listing and switching commands (`/agents`, `/use`, `/智能体`, `/使用`) with shared personal selection, idle guards, required-variable guidance and preserved per-Agent conversations.

#### Chat and File Previews
- Added a unified artifact list with file counts, expandable results, authenticated downloads, and shared previews for common document, media, and code formats.
- Added DOCX thumbnails, page synchronization, responsive fit-to-width, and zoom controls; added read-only PDF and spreadsheet preview controls.
- Added an Agent setting to hide generated artifact lists from assistant messages in chat and preview; defaults to off.

#### Memory and RAG
- Added optional background memory extraction controls in the admin `memory` site-settings category, including model selection, debounce cooldown, and pending-turn trigger limits.
- Added the bounded `get_memory_subgraph` Agent tool for relationship-aware memory retrieval.

#### Models and Workflows
- Added the TypeSafe AI (`typesafe`) decision-model provider and the `decision` model type, which evaluates a state against typed `choice`, `score`, or `noul` questions and returns typed answers with probability distributions and confidence.
- Added the Decision workflow node: it asks one typed question, routes on the returned answer (or the highest-probability score level), and supports a fallback branch plus an optional confidence threshold.

### Changed

#### Agent Studio

- On phones, the Agent preview opens as a full-screen, drawer-like overlay instead of compressing the editor and chat side by side.

#### Assets and Media
- Persisted generated images and videos as scoped Assets and exposed conversation/workflow-scoped media references for model use.
- Updated CSV handling for GBK/GB18030 content and removed duplicate spreadsheet viewer downloads.

#### Agent Retrieval and Chat Timeline
- Agents with no knowledge-base associations now persist and run with `rag_mode: off`; the Agent editor hides the RAG selector until a knowledge base is selected.
- Chat thought-process rendering preserves the emitted order of retrieval, compression, reasoning, tool, and generation steps.
- RAG context remains `null` when retrieval did not run and `[]` when retrieval ran but returned no contexts.

### Fixed

#### Integrations
- Added the missing Chinese and English Agent chat capability labels so the integrations page renders Feishu capability badges without missing-message errors.

#### Asset Access and Previews
- Protected generated images, generated videos, and sandbox artifacts with scope-aware authorization and authenticated client downloads.

- Preserved explicit too-large, unauthorized, permission-denied, unsupported, and parse-failure preview states without falling back to unprotected URLs.

#### Chat Experience
- Deduplicated overlapping Agent conversation pages and preserved the loaded pagination position when refreshing the chat sidebar.

#### Database Tools
- Replaced regex and keyword-based SQL checks with bounded, dialect-aware AST validation; safely quote database-discovered table names before sampling.


## [0.2.9] - 2026-06-09

### Added

#### Admin and Observability
- Added an admin observability dashboard for platform usage, performance, errors, and activity monitoring.
- Added admin management panels and routes for agents and workflows.

#### Packages
- Added Clouisle package import and export support for moving apps and resources between environments.

#### Knowledge Base
- Added multimodal knowledge base asset support for uploaded images and media references.
- Added failed chunk retry and bulk knowledge base document/chunk actions.

#### Chat and Agents
- Added uploaded chat images as media references.
- Expanded prompt generation context for agent configuration.

### Changed

#### Chat Experience
- Reworked chat message rendering, chain-of-thought displays, tool displays, and scrolling behavior to reduce flicker and frozen states.
- Optimized AI conversation streaming timeout handling.

#### Platform and Permissions
- Allowed superadmins to transfer team ownership.
- Improved skill capability views and completed skill action mappings.
- Simplified media generation selectors to show model names only.

#### Automation and Dependencies
- Updated GitHub automation action versions and dependency lockfiles.
- Removed generated repository activity and documentation sync workflow reports from version control.

### Fixed

#### Chat and Workflow
- Fixed agent chat flicker, thought-chain scroll state, chat scrolling, agentic workflow rendering, and production chat collapsible freezes.
- Fixed agent message version branch context when continuing conversations.

#### Knowledge Base
- Fixed knowledge base bulk action review issues and media asset processing/search paths.

#### Admin and Tools
- Fixed admin tool management copy and skill capability page regressions.

### Security

#### Dependencies
- Updated backend `aiohttp`, `starlette`, and `idna` dependencies for security maintenance.

## [0.2.3] - 2026-05-19

### Fixed

#### Authentication
- Redirect unauthenticated users away from protected app and dashboard pages before rendering credential-dependent content.
- Preserve backend invalid-credential messages on login instead of replacing them with the session-expired notice.
- Keep authentication form borders on the centered card layout while preserving the borderless split layout.

#### Dashboard
- Give dashboard trend charts measurable containers to avoid invalid Recharts width and height warnings.

## [0.2.2] - 2026-05-17

### Added

#### Authentication
- Added a configurable split authentication layout so deployments can switch between centered and split-screen auth pages.

#### Automation
- Added automatic GitHub issue and pull request assignment workflow support.

### Changed

#### Frontend and Site Settings
- Updated site settings UI and API wiring for configurable auth layout options.
- Refined numeric input handling across admin and platform forms.
- Updated frontend dependencies including React, React DOM, shadcn, lucide-react, TypeScript, and Next.js lint configuration.

#### CI/CD
- Updated GitHub Actions release and automation dependencies.

### Fixed

#### Documentation
- Corrected PostgreSQL environment variable references in deployment documentation from `POSTGRES_HOST` to `POSTGRES_SERVER`.
- Tightened documentation sync verification notes for repository automation.

## [0.1.0] - 2025-02-07

First public release of Clouisle - an enterprise-grade knowledge base and AI Agent platform.

### Core Features

#### Agent System

- **Agent Types**: Support for Chat Agent and Workflow Agent
- **Agent Orchestration**: Modern three-column layout with real-time preview
  - Prompt editor with AI generation
  - Variable configuration
  - Knowledge base association
  - Tool configuration
  - Vision capability support
- **Agent Publishing**: Publish/unpublish workflow with status management
- **Agent API Access**: OpenAI-compatible API with documentation and code examples
- **Agent Monitor**: Usage statistics, conversation trends, token usage, response time metrics

#### Workflow Engine

- **Visual Workflow Editor**: React Flow based drag-and-drop workflow builder
- **Node Types**:
  - Start/End nodes
  - LLM nodes (with model selection and parameter tuning)
  - Condition nodes (branching logic)
  - Code nodes (JavaScript/Python execution)
  - Tool nodes (HTTP API, MCP, built-in tools)
  - Iteration/Loop nodes
  - Variable assignment/aggregator nodes
  - Sub-workflow nodes
  - Question classifier nodes
  - Parameter extractor nodes
- **Variable System**: Upstream variable reference with validation
- **Execution**: Real-time streaming execution with node-level status tracking

#### Knowledge Base

- **Document Management**:
  - Multi-format support: PDF, DOCX, TXT, MD, HTML, CSV, XLSX, JSON, PPTX
  - URL import
  - Drag-and-drop batch upload
- **Document Processing**:
  - Smart text chunking (configurable chunk_size, chunk_overlap, separator)
  - Chunk preview before committing
  - Text cleaning options
- **Search Modes**:
  - Vector search (semantic similarity)
  - Full-text search (jieba Chinese tokenization)
  - Hybrid search (RRF algorithm)
- **Dynamic Embedding**: Support for multiple embedding dimensions (768, 1024, 1536, 3072)

#### Chat System

- **Universal Chat Components**: Reusable chat component library
- **Message Types**: Text, reasoning (chain of thought), tool calls, files, sources
- **Streaming**: Real-time streaming responses with Streamdown rendering
- **Multi-turn Conversations**: Conversation history management

#### Tool System

- **Built-in Tools**: Calculator, time/timezone
- **HTTP API Tools**: Configurable URL, method, headers, body template
- **MCP Server Tools**: stdio/sse transport, command execution
- **Code Tools**: Online JavaScript/Python editor

### Platform Features

#### User Management

- **Authentication**: Username/password, SSO (OIDC, SAML, CAS)
- **Registration**: Configurable registration, approval workflow, email verification
- **Password Policy**: Configurable strength requirements
- **Session Management**: Timeout, single session mode
- **Login Security**: Max attempts, lockout, captcha

#### Team Management

- **Multi-tenant**: Team-based resource isolation
- **Role-based Access Control**: Customizable roles and permissions
- **Team Members**: Invite, remove, role assignment

#### Model Management

- **Multi-provider Support**: OpenAI, Anthropic, Azure, local models
- **Model Authorization**: Team-level model access control
- **Usage Tracking**: Token usage statistics per team

#### API Key Management

- **API Key CRUD**: Create, rotate, expire API keys
- **Agent Binding**: Restrict API key access to specific agents
- **Rate Limiting**: Configurable rate limits

#### Site Settings

- **General**: Site name, description, URL, icon
- **Default Language**: Configurable default language for system messages
- **Security**: Registration, password policy, session, login security
- **Notifications**: Email (SMTP) and generic Webhook delivery, plus in-app notifications
- **Auto Notifications**: Configurable system event notifications
- **SSO**: OIDC, SAML, CAS provider configuration
- **Storage**: Audit log retention and archiving

#### Audit Logging

- **Comprehensive Logging**: All user actions logged
- **Log Viewer**: Filterable, searchable audit log interface
- **Export**: CSV export support
- **Archiving**: Configurable retention with automatic archiving

### Internationalization

- **Languages**: English, Chinese (Simplified)
- **User Locale**: Per-user language preference
- **Site Default**: Configurable default language for system messages
- **Dynamic i18n**: All user-facing messages internationalized

### UI/UX

- **Theme**: Light/dark mode with system preference detection
- **Dynamic Favicon**: Theme-aware favicon switching
- **Responsive Design**: Desktop-optimized dashboard
- **Component Library**: shadcn/ui based components

### Technical Stack

#### Backend
- Python 3.13, FastAPI
- Tortoise ORM with AsyncPG
- Celery for background tasks
- Redis for caching and pub/sub
- Qdrant for vector storage

#### Frontend
- Next.js 15, React 19
- TypeScript
- Tailwind CSS
- shadcn/ui components
- Bun package manager

---

## Contributing

When submitting code, please reference related Issues in commit messages:

```
feat(knowledge-base): implement knowledge base search

- Add vector search, full-text search, hybrid search modes
- Integrate jieba Chinese tokenization

Closes #12
```
