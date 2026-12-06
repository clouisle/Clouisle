# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- The Agent prompt editor no longer offers the `{{query}}` system variable or placeholder hint, and generated prompts stop recommending template placeholders: the current user message is always sent as its own turn. Saved prompts that contain `{{query}}` now keep the literal placeholder and should be edited to remove it.
- The collapsed thought-process header now reports the total worked duration after a run finishes, in seconds or minutes and seconds for long tasks, instead of only the reasoning time.
- Agent orchestration no longer exposes the custom Variables section: the editor, prompt-editor variable creation, and the saved payload field are removed, and the runtime variable drawer is gone from the public chat page, agent preview, and run pages. Existing stored definitions are left untouched but are no longer collected from users.
- Chat renders selected attachments at the top of the composer and gives the text field its own full-width row, with the attachment and send controls below.
- Chat attachment chips, knowledge-base document lists, document headers and preview tabs now share the same file-type icon logic, so icons match by file type everywhere.
- Completed Mermaid blocks in chat render as a compact card with a derived title and diagram type plus a Preview action instead of a code block; clicking anywhere on the card opens the existing zoomable canvas, which shares the Mermaid renderer/cache with file preview.
- Every fenced code block reads a caption from its info string (`title="App.tsx"`, `file=`, `filename=`, `tsx:src/App.tsx` or a bare filename) and shows the caption plus a readable language label such as TSX, Python or Shell in one aligned header row instead of two differently styled labels.
- Agent context compression is always on and is no longer an Agent editor option: the whole compression section and `context_compression_config.enabled` are gone, and legacy stored `enabled: false` values are ignored. API callers can still tune the summary token budget and compression-progress events.
- Agent image and video generation failures now surface the sanitized provider cause with `provider`, `model`, `status` and error `code` instead of a bare "Unknown error", so a wrong base URL or an unavailable model can be diagnosed from the chat surface without server logs.
- Built-in, custom HTTP, workflow tool, sandbox and run failures use the same sanitized error policy: typed provider details keep their context, safe causes are shown, and secrets, stack traces and unbounded payloads still fall back to a localized message. Persisted tool results, durable run status and non-stream Agent responses carry the same detail.
- The observability run detail shows the authoritative terminal error message alongside the existing category and code; list summaries remain limited to the bounded category/code fields.
- Idle Agent Chat checks lightweight conversation state instead of downloading the message history every three seconds. History still refreshes when the conversation changes or a new run is discovered.
- Agent Chat restores the selected conversation when navigating Back or Forward and refreshes idle tabs when another tab switches message versions.
- The production web UI is served as static files without a Next.js or Node.js server. Existing URLs and the same-origin API remain in place. Upgrade the frontend and backend images together to retain chat link previews.
- Skills follow the open Agent Skills specification: packages import `name`, `description`, and optional `license`, `compatibility`, `metadata`, and `allowed-tools` (space-separated); imported names must be lowercase single-hyphen and at most 64 characters. The Clouisle-only `x-clouisle.execution` block is ignored and reported as an import warning, and the code path that parsed it is gone.
- Skill activation returns the `SKILL.md` instructions plus the bundled file inventory under `/workspace/skills/<name>-<id>/`, so the Agent runs scripts with its own sandbox tools instead of a second built-in execution mode.

### Added

- Agent prompt generation now offers a task type and detail level, and follows a canonical prompt standard (role, scope, workflow, tools, clarification, output and boundaries).
- Published Webhook workflows accept file uploads with the same API key used to trigger the run. The workflow API page shows how to pass the returned file URL as an input.

- MCP `tools/call`, `resources/read` and `prompts/get` complete modern multi-round-trip requests: a server that answers `input_required` now receives the answers on retry instead of failing the operation. The parked requests and the opaque `request_state` are returned to the caller, each answer declares the request method it answers and is validated against the matching result type, a resumed request must pin an explicit `connection_id` so both legs run under the same account, and `request_state` plus `input_responses` are bound into the approval digest.

- Skill packages are pushed into the session workspace through the sandbox job payload as the first sandbox round begins, so a worker node never reads shared or distributed storage. Sync is bound to the workspace generation and re-runs automatically after a reset or a checkpoint rollback, replacing the previous per-call package upload.
- Added an administrator-configurable global watermark for signed-in pages (`/site-settings/watermark`, off by default). The overlay renders a per-user template (`{username}`, `{email}`, `{site_name}`, `{date}`, `{time}`) with configurable opacity, font size, rotation, tile spacing and color, delivered through the public site-settings endpoint and mounted only in the dashboard, platform and chat route groups — never on sign-in or embedded surfaces.

### Changed

- MCP resource subscriptions follow the negotiated protocol version: a session before `2026-07-28` that advertises `resources.subscribe` keeps the subscribe/unsubscribe path, a `2026-07-28` session opens a `subscriptions/listen` stream even when it also advertises `resources.subscribe`, and a session offering neither fails closed with the capability error. Capabilities are read from the subscribed session itself instead of a separate probe connection, so a subscription can no longer be granted on one server instance and opened on another.

## [0.3.0] - 2026-11-01

### Changed

- Agent runs progressively compact conversation history and completed tool results when context pressure grows, retaining original records and an authorized paginated readback; summary failures fall back without advancing the history watermark.
- Large Agent tool catalogs use authorized on-demand discovery and loading, reducing tool schema overhead; model-window diagnostics and bilingual compression settings are available in chat and Agent configuration.
- Configured sandbox file and command tools remain visible to the model in discovery mode; discovery tool names are localized in chat, including historical calls.
- Active Agent rounds can persist source-bound semantic checkpoints for completed tool exchanges across approval pauses; provider context-overflow retries are bounded and preserve user instructions and tool results.
- Chat compression notices use concise descriptions instead of token counts and budget percentages; diagnostic event data remains available.
- New AgentRun compression diagnostics persist across approval pauses and reappear in authorized conversation history; missed terminal errors recover on reconnect, and active stream updates restore a replaced assistant placeholder.
- Provider authentication failures remain visible when active conversation history reloads omit the failed assistant message.
- Active-round compression restores verified checkpoints before deciding whether further reduction is needed, avoiding decisions based solely on uncompressed history.
- Registration displays server validation messages that are not translation keys without triggering a missing-message error.
- Agent context recovery and tool discovery enforce per-turn visibility and preserve recoverable tool results; compression retries share one overflow budget, and chat history follows the selected message branch.
- Tool discovery retains long-query suffix matches, paused tool calls keep their original visibility boundary, and editing a chat message removes errors from the replaced branch.
- Paused tool calls preserve the schemas actually sent to the model across overflow retries and discovery-mode changes; legacy resumes restrict fallback to authorized core tools.
- Resumed tool batches restore their original declared visibility while still checking current authorization, including tools unloaded after the original model request.
- Fixed consumed tool calls reappearing after repeated approval pauses, checkpoint validation for JSON tool results, and discovery eviction of tools requested as already loaded. Chat retains recovered run errors and distinguishes tool-schema reduction from omitted history; compression-history lookup reads only its events.
- Centralized Tavily/Bocha web search in administrator-managed site configuration with an explicit default and enable switches. API keys are encrypted/write-only, Agent/team overrides are removed, and legacy private credentials are archived encrypted without promotion. Bing/DuckDuckGo remain removed; search failures never silently change providers.
- Fixed workflow tool nodes ignoring declared parameter types: numeric, boolean and JSON mappings are converted before invocation, and invalid values fail the node instead of reaching tool handlers as incompatible strings. This fixes `web_search` failing when a workflow supplies a string result limit.
- Agent orchestration now offers only site-enabled search engines, and workflow `web_search` nodes provide the same engine dropdown for site routing (no variable/constant switch), including nodes saved before the control existed. Existing unavailable selections remain unchanged; runtime configuration checks still apply.
- Tool approval is now configured and evaluated only on the tool definition (plus the Agent binding switch). The site/team/entrypoint policy layers, `/api/v1/tool-approval-policies` and the capabilities policy page are removed; stored layer rows are not read, and unstarted executions whose stored policy snapshot included a removed layer are cancelled with `binding_changed`. Agent runs started with an API key now pause and may be decided by that same active key when it is authorized for the Agent, while a different key owned by the same user cannot decide. API-key lists omit legacy AgentRuns without a recorded key id; those pending executions stay readable and decidable by id with the matching key. Workflow tool calls — UI, workflow API key or nested — never create approval gates; embed, legacy-channel and scheduled calls remain non-interactive and fail closed when confirmation is required.

### Added

- Added a centralized **Tool Approvals** tab to platform team management (`/app/team?tab=approvals`). It lists the current team's built-in, custom, MCP and shared tools and edits each tool's own approval policy — a default decision plus exact-name per-operation overrides for MCP — through the existing tool-update authorization. It adds no team, site, entrypoint or workflow approval layer; another member's private tool is never listed, private tools stay creator-editable, shared tools are read-only without exposing the owning team, and viewers cannot save.
- Added audit events for tool approvals: `approve_tool_execution`, `reject_tool_execution` and `update_tool_approval_policy`. Entries record the actor, authentication method and API key id, team/tool/execution/run identifiers, decision outcome or before/after policy; parameters, credentials, key material and reviewer reasons are never stored. Idempotent decision replays do not duplicate success events, and audit writes are best-effort.
- Added an enabled-only search engine selector to the `web_search` tool test page, submitted as `search_engine`; the previous test form could only send the site default.
- Added a site search configuration entry to the platform Capabilities page for administrators; the shared dialog offers the same default provider, enable switches and write-only credentials as the dashboard, including previously missing DeepSeek settings.
- Added DeepSeek's Search API as a site-managed web search provider: an encrypted write-only API key, an explicit enable flag and default selection, enabled-provider discovery, and Agent/workflow engine choices. Results use DeepSeek's long summary as model-facing text; searches do not fall back to another provider.
- Added site-managed SearXNG JSON search with reverse-proxy Base URL support, optional encrypted HTTPS bearer authentication, SSRF validation at save/use and refused redirects. Changing an instance with a saved token requires explicitly replacing or clearing that token. Administrators can test saved search configuration without exposing secrets to Agents.

#### Messaging Integration Features
- Replaced the per-provider Feishu and WeChat delivery tables with one provider-neutral `integration_deliveries` queue; startup copies existing rows and drops the legacy tables, so deploy API and workers together.
- Added a standalone **Delivery log** page (`/deliveries`, Monitoring navigation) and `GET /api/v1/admin/deliveries` to inspect shared outbound delivery outcomes by provider, status, run ID or file name, following the audit-log search/select/pagination layout.
- Aligned Delivery log with Audit Logs using shared multi-select faceted filters, one URL-backed search field for full run IDs or file-name substrings, page-size controls and loading state; original provider errors wrap directly in the table instead of requiring hover.
- Added WeChat iLink to site integrations with independent Agent chat and knowledge collection feature switches; personal QR authorization and connection purposes remain user-owned. Disabled features pause intake, execution and unsent replies without deleting durable state.
- Made Feishu long connections automatic in existing Agent-queue workers, with singleton ownership, live connection status, dynamic mode/credential changes and failure recovery. No extra service or receiver command is required; HTTP callbacks remain supported.
- Fixed the Feishu Celery recovery task's import scope so scheduled recovery can advance persisted receipts and completed-receipt outbox replies without a `NameError`.
- Replaced unconditional WeChat/Feishu Beat entries with database-reconciled schedules: feature changes add/remove the corresponding tasks within the normal two-second refresh window without restarting Beat. Feishu Wiki dispatch follows enabled source records independently of login/directory/notification/Agent switches. Database refresh failures pause integration dispatch while ordinary maintenance continues; queued work retains execution-time guards.
- Replaced all-binding WeChat polling with oldest-due, durable bounded batches routed to ordinary workers across Compose, Helm and Kubernetes. Added deployment-wide backpressure, stale-generation/claim fencing, finite batch deadlines and shared per-batch HTTP pools with request-local authentication. Empty/replayed polls no longer wake business tasks; empty changed cursors still commit. Agent recovery scans bindings fairly and coalesces queued/running wakeups, including completed-receipt outbox work.
- Final Feishu Agent answers now use interactive cards with Markdown; artifact discovery recovers the tool-result round from AgentRun when a canonical message lacks its round ID.
- Added an always-visible bilingual Feishu Agent chat setup checklist with private-message receive/send and identity permissions, event subscription, and publication/approval requirements; clarified that a connected WebSocket does not confirm message readiness.
- Clarified bilingual Feishu artifact upload permission guidance, including file-only upload scopes, app publication and administrator approval, and a fresh file-generation verification step.
- Moved Feishu replying-Agent selection to each user's personal settings, shared with `/use`; removed the admin global list, preserved accepted-run bindings, and migrated existing session selections without assigning administrator defaults to unused users.
- Added a per-user Feishu Agent chat switch that preserves Agent selection/history while pausing intake, queued processing and unsent replies; re-enabling resumes pending work without affecting other users.
- Simplified personal Feishu settings with one prioritized setup hint and compact controls; moved usage help to the replying-Agent label's hover/focus tooltip, separate from save actions, and clarified automatic switch saving, paused-message handling, per-Agent conversation reuse and bilingual commands.
- Compacted personal WeChat settings with authorization/refresh in the header, smaller connection cards, inline purpose actions and responsive two-column forms. Removed Agent activity and collection history panels and their requests; retained current-run status, stop controls, help-icon tooltips and backend records.
- Aligned personal Feishu and WeChat settings with compact configuration cards, consistent spacing, small action buttons and secondary-before-primary save actions, preserving each channel's controls and help tooltips.
- Added WeChat iLink `/agents` (`/智能体`) and `/use <number>` (`/使用 <编号>`) commands, sharing personal configuration and published-Agent authorization, refusing busy switches, preserving accepted-message bindings and per-Agent conversations, with durable bilingual replies.
- Expanded personal Feishu and WeChat instruction tooltips to document each channel's available bot commands and behavior.
- Added an explicit Feishu identity binding flow under Account security for existing accounts, using owner-scoped expiring OAuth sessions, same-tab confirmation, and conflict checks without email matching or changing the current login.

#### Personal WeChat Knowledge Collection

- Added personal ClawBot QR authorization independent of feature configuration; connections may remain unused, with optional knowledge collection configured and disabled separately without disconnecting.
- Added Celery Beat-driven WeChat polling on the existing `agent` queue, encrypted credentials and receipts, target snapshots, replay protection, PostgreSQL processing locks and knowledge-queue recovery; no standalone receiver is required.
- Added automatic text, link and document collection, team-authorized image/audio extraction and time-labelled video frame sampling; all received attachments have independent outcomes and guarded original downloads.
- Added English/Chinese personal settings, explicit extraction/index failures and cautious reply acceptance reporting; native article cards and real-account delivery remain upstream-dependent.
- Packaged ffmpeg in backend images; WeChat intake reuses the deployed worker and Beat services in Compose, Helm and Kubernetes.
- Added an idempotent startup migration for existing WeChat binding tables missing `disconnected_at`; API startup fails rather than serving an incompatible schema if the upgrade fails.
- Preserved original document types, filenames and downloads for WeChat file collection; URL submissions remain links, while Markdown is only an internal extraction format. Existing collected file/link records are restored at startup without rebuilding their indexes.
- Removed the WeChat collection button and dialog from knowledge-base detail pages; personal settings remain the collection configuration entry point.
- Named the personal settings tab “WeChat iLink” (“微信 iLink”), distinguishing the overall connection entry from its current knowledge collection capability.
- Split connection credentials from saved purpose settings; each connection activates exactly one of none, knowledge collection, or a single Agent application.
- Upgraded MarkItDown to 0.1.8 to process PPTX files containing embedded SVG images without raster fallbacks, preserving slide text and embedded media instead of failing with `no embedded image`.
- Added owner-authorized WeChat Agent configuration, durable private conversations and input snapshots, queued messages, interactive answers and run controls using the existing AgentRun runtime.
- Added WeChat Agent input mapping for text, images, files, voice transcripts and video, plus native outbound image/video/file delivery through the iLink CDN and durable per-message delivery outcomes that are never blind-resent after an ambiguous send.
- Extracted the durable chat submission pipeline into `agent_submission`, shared by the web chat routes and the WeChat Agent runtime so both commit the run, the input row and their mapping before publishing.
- Documented the separate Sandbox Worker dependency for WeChat Agent tools and existing-session checkpointing, including isolated Linux-container startup on macOS and diagnosis of recovery/checkpoint timeouts.
- Fixed isolated Bash tools rewriting `/workspace` to caller-host physical paths, which misplaced generated files when macOS callers and Linux sandbox workers used different `/tmp` aliases and made artifact collection report missing files.
- Added deduplicated WeChat Agent receipt acknowledgements before attachment preparation and run submission, while preserving command/question replies and the existing busy notice for queued messages.

#### Admin Observability

- Rebuilt the admin observability console with six focused views for run outcomes, on-demand traces, model/tool/retrieval dependencies, queues, infrastructure, and alerts.
- Added bounded tool and knowledge retrieval spans to durable AgentRun details, plus tool and retrieval success-rate and latency aggregates in the Dependencies view.
- Agent dependency traces retain at most 128 spans per run and display when the cap truncates a trace; historical runs are not backfilled.
- Added translations for every persisted AgentRun lifecycle status in both locales and a raw-status fallback for future values.
- Added bounded PostgreSQL, Redis, Celery worker, and Qdrant connectivity probes for infrastructure dependencies, including measured latency and explicit unhealthy/unconfigured states.
- Added single-leader terminal AgentRun summary reconciliation every minute, repairing stale status, timing, model, and token fields in bounded batches without replaying runs; fixed the ORM query that dropped terminal summaries.
- Model dependency cards now resolve existing telemetry UUIDs to configured model names and provider labels, including custom gateway names, while keeping same-named models separate.
- Reduced queue snapshot latency by collecting active tasks, reserved tasks, scheduled tasks, and active queues concurrently with independent Celery inspectors; preserved existing cache and failure behavior.
- Reduced infrastructure snapshot latency by collecting health probes and slow-query statistics concurrently and shortening Celery reply collection to 0.5 seconds; retained existing probe deadlines, failure behavior, and caching.
- Added Redis-backed API instance discovery with per-instance reporter leases, host-scoped resource samples, readable names, and stale/offline aging; infrastructure now lists retained instances across backends rather than only the serving process.
- Added a two-month calendar range picker to observability, with rolling presets at the bottom of its popover, inclusive local-day selection, URL persistence, and consistent UTC filtering for overview, runs, and dependency statistics.
- Added the same calendar range picker to the dashboard with 7/30/90-day and all-time shortcuts; custom dates consistently filter trends, rankings, model usage, workflow summaries, and conversation/message/token summaries and averages, while unrelated cumulative indicators retain their definitions.


#### Sandbox Security
- Added a persisted Security setting for exact sandbox egress hostnames; updates apply to new jobs without restarting workers.

#### Chat and File Previews
- Added a unified artifact list with file counts, expandable results, authenticated downloads, and shared previews for common document, media, and code formats.
- Added DOCX thumbnails, page synchronization, responsive fit-to-width, and zoom controls; added read-only PDF and spreadsheet preview controls.

#### Sandbox Lifecycle Audit
- Added audit events for sandbox task start, completion, failure, cancellation, and recovery. Entries capture available task/session/worker context and safe error codes without recording code, arguments, output, or raw exception text.

#### Memory and RAG
- Added optional background memory extraction controls in the admin `memory` site-settings category, including model selection, debounce cooldown, and pending-turn trigger limits.
- Added the bounded `get_memory_subgraph` Agent tool for relationship-aware memory retrieval.

#### Models and Workflows
- Added the TypeSafe AI (`typesafe`) decision-model provider and the `decision` model type, which evaluates a state against typed `choice`, `score`, or `noul` questions and returns typed answers with probability distributions and confidence.
- Added the Decision workflow node: it asks one typed question, routes on the returned answer (or the highest-probability score level), and supports a fallback branch plus an optional confidence threshold.

### Changed

#### Admin Dashboards

- Unified the Activity Log, Audit Log, and Observability statistic cards with the dashboard's shared data card: muted small titles, large values, and tinted 48px icon tiles. The card is now one shared component, and the observability run-detail panel keeps a compact variant.

#### Admin Observability

- Aligned console tabs and filters with the shared dashboard Tabs, Select, and Input components; standardized control heights.

#### Assets and Media
- Persisted generated images and videos as scoped Assets and exposed conversation/workflow-scoped media references for model use.
- Updated CSV handling for GBK/GB18030 content and removed duplicate spreadsheet viewer downloads.

#### Agent Retrieval and Chat Timeline
- Agents with no knowledge-base associations now persist and run with `rag_mode: off`; the Agent editor hides the RAG selector until a knowledge base is selected.
- RAG context remains `null` when retrieval did not run and `[]` when retrieval ran but returned no contexts.

#### Dependencies and Tooling
- Updated backend and frontend dependency manifests and lockfiles to current compatible releases.
- Made the Python lint policy explicit for stable Ruff upgrades and audited the complete Bun production dependency closure.
- Replaced the sandbox tests' Redis-server process with an in-process fake and removed the Redis server install from backend CI.
- Added `MIT-0` to the approved permissive-license policy.

### Fixed

#### Feishu Agent Channel
- Recorded provider file-upload rejections as upload failures instead of unsupported formats, and kept the provider's original error message, HTTP status and code on the delivery row so failed rows show the real cause. Feishu API errors subclass `ValueError`, so a permission, size or storage rejection previously appeared as `feishu_agent_asset_unsupported`.

#### Admin Observability
- Made the Overview and Dependencies quality state describe real coverage: `partial` now means the bounded sample was truncated or the window begins before retained telemetry, instead of flagging every non-empty sample as incomplete coverage.
- Kept the Dependencies view available when tool and retrieval spans have no token counts; those rows now report unavailable token usage instead of failing the response.
- Migrated `model_name` and `message_started_at` on existing PostgreSQL `observability_runs` tables before Tortoise schema and index generation, preventing API startup and summary-query failures on older databases.

#### Sandbox Sessions
- Routed session jobs to per-worker Celery queues and persisted a fenced worker/storage binding. Stale-generation messages are rejected; a command with uncertain completion is never automatically replayed.
- Added sandbox-worker readiness heartbeats, same-disk supervised restart and checkpoint recovery, plus bounded atomic rebinding to a fresh workspace generation when the original worker storage is unavailable. AgentRun receives `WORKSPACE_RESET` and replans instead of reusing stale paths or process state.
- Kept each sandbox worker's workspace and checkpoints on worker-local storage (Compose named volume; Kubernetes node-local hostPath DaemonSet). Same-node process replacement can restore checkpointed data; permanent loss of the node or disk cannot.
- Used the platform's `ELOOP` errno constant when rejecting symlinked workspace paths.
- Routed deferred cleanup and idle-eviction retries through separate Redis indexes so an unavailable owner queue cannot block later sessions; spread first-time session placement across ready workers and bounded binding/tombstone retention.
- Rejected zero-valued sandbox worker recovery timeouts.
- Routed isolated sandbox and dependency-install egress through a per-job HTTPS proxy with exact-host allowlisting; blocked hosts are reported in execution diagnostics.
- Kept legacy code execution and workflow code nodes behind the sandbox gateway; disabled, unavailable, and failed runtimes fail closed without executing payloads on the caller.
- Bounded Python and Node dependency installation to 300 seconds by default; timed-out install process groups are terminated and incomplete environments are discarded.
- Bounded captured sandbox output in memory and applied per-process `prlimit` controls. Direct payloads drop all capabilities in Bubblewrap; the trusted egress bridge raises loopback in its isolated network namespace, then sets `no-new-privileges` and clears payload capabilities. Supplied workers receive `NET_ADMIN` for that setup and remain resource-capped.

#### Asset Access and Previews
- Protected generated images, generated videos, and sandbox artifacts with scope-aware authorization and authenticated client downloads.
- Preserved explicit too-large, unauthorized, permission-denied, unsupported, and parse-failure preview states without falling back to unprotected URLs.

#### Chat Experience
- Kept agent conversations pinned to the latest message as soon as a send begins, before streaming starts.
- Deduplicated overlapping Agent conversation pages and preserved the loaded pagination position when refreshing the chat sidebar.

#### WeChat Agent
- Kept a failed `/skip` on a waiting run from falling through and being interpreted as a user answer.

#### Dependency Compatibility
- Adapted Redis, MCP, SMTP, sandbox session, React, Radix, TypeScript, and ICU message-format integrations to their refreshed APIs while preserving exception tracebacks.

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

## [0.2.5] - 2026-05-20

### Changed

#### UI Consistency
- Unified destructive delete affordances across platform menus and dialogs, including SSO provider, knowledge base, and capability actions.
- Kept notification badge text legible when hovering destructive menu items.
- Aligned workflow run status labels and badge styling across workflow logs, run details, and activity logs.

#### Deployment
- Packaged the backend application as bytecode in Docker images.
- Enabled Docker standalone frontend deployments to proxy `/api/*` requests to the internal backend service.
- Added a server-side API URL resolver for frontend SSR fetches when the public API URL is relative.

### Fixed

#### Chat and Logs
- Fixed Docker builds excluding `logs` route directories and causing logs pages to return 404 in production.
- Prevented `UnboundLocalError` during chat streaming failures.
- Fixed Docker deployment failures for auth and public chat SSR metadata fetches.
- Restored workflow log run details when selecting a run from the workflow logs page.
- Fixed workflow log filtering to use backend run status values and corrected workflow monitor navigation from the logs page.
- Localized workflow run detail labels for started time, finished time, and debug mode.

#### Skills and Automation
- Installed Git in the skill import environment so Git-backed skill imports can complete successfully.

### Security

#### Chat Streaming
- Removed stack trace exposure from chat streaming error responses.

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

## [0.2.1] - 2026-05-11

### Fixed

#### Chat and Agent Runtime
- Preserved uploaded file context across agent conversations by caching parsed file content and reusing it during follow-up turns.
- Restored knowledge search tool execution in backend chat tool handling.
- Avoided wrapping errored agent messages in the full message container so error display matches manual interruption behavior.
- Returned structured, localized validation errors for unsupported HTTP tool URL templates.

#### Security and Dependencies
- Updated `langchain-core` to the patched backend dependency version for the reported security advisory.
- Adjusted Dependabot frontend update grouping so incompatible frontend dependency upgrades are handled separately.

#### Documentation
- Corrected backend startup commands in the English README, Chinese guide README, and quick-start guide.
- Documented explicit `celery_app` usage for Celery worker and beat startup commands.

## [0.1.2] - 2026-03-04

### Added

#### 🧠 User Memory System
- Interactive memory graph visualization with D3.js force-directed layout
- Memory management dashboard with full CRUD operations
- LLM function calling for autonomous memory creation and updates
- Semantic search with vector retrieval using Qdrant
- Multi-tenant data isolation with user-based filtering
- 10 entity types with color-coded nodes (person, preference, skill, project, goal, fact, concept, organization, location, custom)
- 9 relation types with color-coded edges (prefers, works_on, knows, uses, works_at, located_in, has_goal, related_to, part_of)
- Configurable auto-extract, importance threshold, and max memories per retrieval
- Search, filter, zoom controls for graph visualization
- Entity detail sheet with relationship navigation

#### 🎯 Agent Features
- Agent interactive question tool with structured multi-question input
- Multiple choice options support in conversations
- Dynamic question generation during chat flow
- Memory configuration in agent orchestration form

#### 🔍 Workflow Enhancements
- Knowledge retrieval node for workflow integration
- Parameter extractor node for data processing
- Sub-workflow support for modular workflow design
- Variable reference validation system
- Loop iteration with internal variable access
- Debug mode with breakpoints and time-travel debugging
- Real-time execution monitoring with streaming updates

#### 📚 Documentation
- Comprehensive bilingual documentation (EN/ZH) with 18,000+ lines
- Architecture guides and API references
- Deployment guides for Docker and Kubernetes
- MCP (Model Context Protocol) documentation
- Sandbox execution documentation
- Auto-generation scripts for documentation

#### 🔐 Authentication & Security
- SSO provider name routing
- JSONPath support in SSO attribute mapping
- Email templates for password reset and verification
- Default role assignment on registration
- Global role synchronization from team membership

#### 📬 Notifications
- Browser push notifications for new messages
- User locale-aware notification delivery
- Workflow run notifications to triggering user
- Knowledge base document processing notifications

#### 🌐 Internationalization
- Complete frontend i18n support with modular structure
- Complete backend i18n support for system messages
- User locale persistence and auto-sync
- Language-aware system prompts for agents
- Builtin tool display names in user's language
- Default language site setting

#### 🏗️ Infrastructure
- Health check endpoint for container orchestration
- CI/CD workflow for automated Docker image builds
- Multi-stage Docker builds for optimized images
- Kubernetes manifests without YAML anchors

### Changed

- Reorganized platform header dropdown menu with logical grouping
- Improved conversation list updates and state management
- Enhanced error handling with better user feedback
- Optimized chunk reindexing with bulk updates
- Refactored LLM chat adapters for better modularity
- Improved vector store service performance

### Fixed

#### Frontend
- SSE parser dropping events when TCP splits across chunks (#61)
- Tool call status stuck on "Running" after completion (#60)
- Prompt editor newlines preservation (#59)
- Chat input auto-resize for multi-line text (#59)
- Dev page auto-refresh and auth redirect loop (#58)
- Password validation and email verification (#57)
- Locale sync and favicon theme switching
- Conversation list updates and reasoning block state management
- Browser notification icon using absolute URL

#### Backend
- Bcrypt 5.0 compatibility by using bcrypt directly
- N+1 queries in user serialization with prefetched data (#56)
- SSO callback URL construction using public site_url
- Duplicate /api/v1 prefix in SSO login URL
- Language detection from user.locale instead of request header
- Workflow run notifications using triggering user's locale
- Knowledge base document notifications using uploader's locale
- Skip logging middleware for SSE stream responses

#### Deployment
- Bun lockfile compatibility in Docker build (#52)
- CORS configuration using JSON array format (#51)
- Kubernetes manifest compatibility for kubectl

### Security

- Enhanced password validation
- Secure credential storage for custom tools
- API key scoped access with expiration tracking

## [0.1.0] - 2026-02-01

### Added

#### Core Features
- Multi-provider LLM support (15+ providers: OpenAI, Anthropic, Google, xAI, DeepSeek, Azure, Moonshot, Zhipu, Qwen, Ollama, Custom)
- Visual workflow builder with drag-and-drop interface
- Knowledge base system with RAG integration
- AI agent management with multi-model support
- Tool system (built-in, custom HTTP, MCP integration)

#### Enterprise Features
- Multi-tenancy with team-based resource isolation
- RBAC with granular permission system
- SSO support (OIDC, OAuth2, SAML 2.0, CAS)
- Comprehensive audit logging
- API key management

#### Knowledge Base
- Multi-format document support (PDF, DOCX, XLSX via MarkItDown)
- Intelligent chunking with configurable strategies
- Vector search with Qdrant
- Async processing via Celery

#### Workflow System
- 15+ node types (LLM, Condition, Code, HTTP, Tool, etc.)
- Multiple execution modes (manual, scheduled, webhook, API)
- Real-time monitoring with streaming updates
- Debug mode for testing

#### User Interface
- Dashboard for admin management
- Platform interface for end users
- Chat interface with conversation history
- Responsive design with dark mode support

### Technical Stack

#### Backend
- FastAPI (Python 3.13)
- Tortoise ORM with AsyncPG
- Celery + Redis for task queue
- Qdrant for vector storage
- LangChain + LangGraph for LLM integration

#### Frontend
- Next.js 16 (App Router)
- Bun runtime
- shadcn/ui + Tailwind CSS
- TypeScript

[Unreleased]: https://github.com/clouisle/Clouisle/compare/v0.2.9...HEAD
[0.2.9]: https://github.com/clouisle/Clouisle/compare/v0.2.5...v0.2.9
[0.2.5]: https://github.com/clouisle/Clouisle/compare/v0.2.1...v0.2.5
[0.2.1]: https://github.com/clouisle/Clouisle/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/clouisle/Clouisle/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/clouisle/Clouisle/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/clouisle/Clouisle/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/clouisle/Clouisle/releases/tag/v0.1.0
