# MCP Connections and Approvals

This guide is for team administrators and operators who configure saved MCP
servers and review the identities and approvals used to call them. It covers
connections, OAuth, approvals, resources, prompts, live resource subscriptions,
server logs and keepalive. For request/response fields, see the [Tools API](../../api-reference/endpoints/tools.md#saved-mcp-server-protocol).

## Saved servers, not client credentials

A saved MCP tool stores its transport, URL/command and header/environment
templates in the tool definition. When an agent, workflow or the tool panel uses
that server, the backend resolves a connection for the current identity and
injects only the declared fields. Callers select **which identity** to use;
they never send `mcp_config`, headers or credential values. Responses and run
events never contain secret values or the rendered server configuration.

The raw `POST /tools/mcp/list-tools` and its admin equivalent are scratch
diagnostics for unsaved definitions and are scheduled for removal from saved
tool dialogs. Use the saved-server endpoints (`/tools/{tool_id}/mcp/...`) for
anything already stored.

## Identity types

Each tool declares an identity policy:

| Policy | Meaning |
|--------|---------|
| `none` | No external identity; no connection is required or accepted |
| `team_only` | A team-scoped connection is used |
| `personal_only` | The acting user's personal connection is used |
| `selectable` | Defaults to the invoking user's personal account; authors may explicitly choose a fixed personal or team connection |

Connections have one scope:

| Scope | Owner | Notes |
|-------|-------|-------|
| `user` | Individual user | Isolated per team; only the owner can use it interactively |
| `team` | Team | Shared account; team membership is required |
| `site` | Site administrator | Global account; cannot be overridden by tool editors |

A tool that needs an identity but has no connection fails explicitly with a
configuration/login prompt. A selected account requiring authorization reports
reconnection instead of falling back to another account.

For an unbound personal/selectable tool, interactive calls and manual workflow
runs resolve the invoking user's connection in the consuming team: the explicit
default first, otherwise the sole non-revoked personal connection. Multiple
connections without a default require setting a default or selecting a fixed
connection. An inactive default or sole connection must be reconnected; no
other user, team account or different team is tried. MCP tool discovery uses
this same connection identity before the model can call the tools.

## Connecting an account

Users can prepare and review their own connections in the active team without
editing a tool: open your avatar menu → Settings → **Tool Connections**. The tab
lists every connection available to you in the active team with its tool, account
label, scope, default flag and status, and offers add, set-default,
re-authenticate and delete actions. Adding a connection starts from the tool, so
only tools that accept an identity are offered; declared fields and OAuth are
handled the same way as in a tool's connection manager. Switching teams in the app
changes the list; the dialog does not have its own team switcher.

1. Open the tool's connection manager and choose scope (`personal` or `team`;
   site scope is administrator-only).
2. Fill only the fields the tool declares. Values are write-only and encrypted;
   the API returns field names, an optional account label and a secret version.
3. Choose whether this is the default connection for that scope and service.
4. Rotate or remove secrets with `config_set` / `config_remove`; send
   `expected_secret_version` to avoid overwriting a concurrent change.

Revoking a connection is terminal. To use a different external account, create
a new connection; do not expect an old approval to transfer to it — approvals
are bound to the connection version.

## MCP OAuth

If the server definition enables `mcp_config.oauth`, the connection must be
authorized before use:

1. `POST /tool-connections/{id}/oauth/start` returns an authorization URL and a
   one-time state. A client secret, when required, is write-only and requires
   tool write access.
2. The browser completes the provider flow and returns to the exact allowlisted
   frontend path; the callback exchanges the code.
3. `GET /tool-connections/{id}/oauth` shows authorization state, scopes and
   expiry without returning tokens.
4. Disconnecting clears local tokens and attempts provider revocation
   best-effort; remote failure is reported but never blocks the local revoke.

The flow uses PKCE S256, one-time state, exact callback matching, minimal scopes
and refresh rotation. Discovery and token endpoints follow the central SSRF
policy and HTTPS is required. An `invalid_grant` response marks the connection
`reauth_required`; the operator must run the flow again. Compliant providers
should work, but specific third-party interoperability is not claimed.

## Connection bindings and shared execution

Agent tools and workflow tool nodes offer **Automatic (current user)** by
default for personal/selectable tools. This stores no author account: each
runner supplies their own connection. Authors need not configure an account
merely to attach the tool. Users add or authorize their account in the tool's
connection manager; multiple accounts need a default.

Selecting a concrete connection explicitly pins that external identity and
authorizes the saved definition to use it. No separate delegation step exists.
Authenticated Feishu and WeChat Agent chats can automatically use the caller's
personal connection in the Agent's team. API-key, embed, legacy channel and
scheduled entrypoints require a fixed connection; IM team accounts also require
an explicit binding. No channel adopts another user's personal connection.

- Personal connections can only be selected by their owner; administrators
  cannot bind another user's personal account.
- Binding is validated when the Agent or workflow is created, updated,
  duplicated, restored from a version or imported from a package. Imported
  definitions drop environment-specific connection ids so they are chosen again.
- With a fixed connection, the binding belongs to the definition. Any user
  authorized to run that Agent or workflow (including a shared workflow,
  schedule, API key, channel or embed) uses the saved external identity.
- Execution re-checks that the connection still exists, is active, belongs to
  the consuming team and matches the tool. A revoked or unusable connection
  fails closed; it never falls back to another account.
- Callers cannot obtain credentials: connection secrets remain write-only for
  management and are never returned by run events or API responses.

Changing a fixed identity requires selecting another connection. A pending
caller confirmation stays bound to the account and connection version it was
created with; a replacement connection cannot be substituted into it, and any
later call needs its own confirmation. Changing the user's default does not
change the account or connection version bound to that execution.

## Using server capabilities

Saved MCP servers expose:

- **Tools**: call with arguments; results preserve content blocks, structured
  content and error state.
- **Resources**: list and read by URI. Treat resource text and links as
  untrusted context; links are not downloaded by the backend.
- **Resource templates**: listed separately; expand the URI and read it.
- **Prompts**: list and render with arguments. Preview messages; they are not
  system instructions automatically.
- **Completion**: complete prompt or template arguments under the same identity
  and approvals.
- **Subscriptions**: stream resource-change notifications for one URI.

Listing results are bounded, report `truncated`/`truncation_reason`, and expose a
resumable `next_cursor` except when a page was cut mid-page. Listing and other
direct capability-browser operations do not request tool-execution approval.
Authorization and connection identity checks still apply.

## Approvals

Approval is configured only on the tool definition. The tool editor's
**Require confirmation before calling** switch controls the default: on
requires caller confirmation; off does not. Other authorization and security
checks still apply. MCP operation rules can inherit the default or explicitly
require or skip confirmation. Existing deny policies remain blocked and are not
silently converted: the default deny can be explicitly replaced with caller
confirmation, and an operation deny remains until its rule is explicitly
changed. Site, team and entrypoint approval policies are no longer evaluated or
editable; only the tool's stored policy and the Agent binding switch below
participate.

### Managing approvals across a team

Team owners and administrators can review and edit the policy of every editable
tool available to the current team from **Team management → Tool Approvals**
(`/app/team?tab=approvals`). The page writes only each tool's own stored policy
through the normal tool-update authorization; it does not add a team, site,
entrypoint, or workflow approval layer. Another member's private tool is never
listed, your own private tool is editable by you, and a tool shared into the
team stays read-only there without disclosing the owning team's identity. See
[Team management § Tool Approvals](../../user-guide/settings/team-settings.md#tool-approvals)
for the row-level permissions and read-only reasons.

Tool-execution approval is caller-only. An interactive Agent conversation
pauses for the user who initiated the call, including authenticated Feishu and
WeChat Agent conversations. An Agent run started with an API key pauses for
that same key, which may read and decide its own pending execution through the
API. Tool discovery and direct testing do not prompt.

| Origin | Tool approval |
|--------|---------------|
| Signed-in Agent chat (web, Feishu, WeChat) | Pauses for the initiating user |
| Agent API key (`clou_...`) | Pauses for the same key; only that key may decide |
| Embed, legacy channel, scheduled run | Never waits; a required approval fails closed with `6510` |
| Workflow (UI run, workflow API key, nested call) | Pauses the run for its initiator; a team owner/admin may decide as fallback |

Enable **Require Confirmation** on the Agent's MCP server binding to confirm
every child call. To require approval for selected children, configure an exact
caller operation override such as `tool:delete_task` on the saved MCP
definition. An explicit child policy is evaluated during Agent runs even when
the Agent-wide switch is off; an `allow` override cannot relax an enabled Agent
confirmation switch. An empty saved policy does not implicitly require
approval. Policies cannot name individual users or team roles as approvers.

Chat pauses before invoking the external tool and shows the approval card above
the composer to the user who initiated the call. That caller — and only that
caller — can approve to resume the original call once or reject to cancel it.

A workflow tool node parks the whole run instead: the run becomes **WAITING**,
the task exits, and the decision resumes it. The initiator decides; because a
scheduled or webhook-started run may have no reachable initiator, a team
owner/admin of the run's team is accepted as fallback. Plain members never see
the request. Stopping the run cancels any pending gate. This applies to every
workflow origin (UI run, workflow API key, embed, schedule, nested Agent node
and sub-workflow).

Approvals are delivered as messages, not collected in a separate inbox. When a
gate opens, every approver receives a notification (a high-priority entry in the
notification center, bridged as an IM system card) that can approve or reject
in place through `POST /api/v1/tool-approvals/{request_id}/decision`. The
notification carries the run it belongs to so "open run" still works. Because a
parked run has no open conversation, this is the only surface that reaches its
approvers. The recipient set is the same predicate that authorizes the decision,
so a notified user can always act and a user who cannot act is never notified;
inactive users and non-caller gates (which this deployment cannot decide) are
delivered nothing. The message stays after the decision as the record of what was
asked: an approved or rejected gate shows the outcome together with who decided
and when, while a gate that expired or was cancelled shows the outcome alone —
no decision was recorded, so nobody is named. The conversation therefore does not
lose an approval that was acted on. A gate that still needs other approvers
records only the decider's own vote — that card shows the vote plus "waiting for
other approvers" while the remaining cards stay actionable — and each card
reads its current result from the approval record when its message page loads.
The in-app card bypasses the `enabled_types` setting so a deadline cannot be
lost to it, but delivery runs after the execution commits and stays best-effort:
should it fail, the run waits with no card to act on. External channels respect
`enabled_types` and are skipped while the type is disabled.
Parameters, identity, connection version and tool definition are bound to the
approval. Another team member, team administrator, superuser, or a different
API key owned by the same user cannot decide, and rejection, expiry, revocation
and stopped runs never become approvals.

Approval decisions and policy changes are audited. `approve_tool_execution`
and `reject_tool_execution` entries record the actor (a user, or the API key id
for key decisions), the tool and execution identifiers, operation, entrypoint,
run, connection scope, decision and outcome. `update_tool_approval_policy`
records the before/after policy of a tool whose approval settings actually
changed. Not-authorized, expired, already-decided, binding-changed, and
idempotency-conflict attempts are recorded as failed decisions. Tool call
parameters, credentials, API key material, and the reviewer's reason are never
recorded. Audit writes are best-effort: a logging failure never rolls back or
reports a durable decision or policy save as failed. See
[Audit Log Management § Tool Approval Events](../audit-logs/audit-log-management.md#tool-approval-events).

An API-key Agent client keeps using the same key for the whole run. When the
run enters `waiting`, it can list gates at `GET /api/v1/tool-approvals` or read
`GET /api/v1/tool-executions/{execution_id}` and submit
`POST /api/v1/tool-executions/{execution_id}/decision` (or the inbox decision
route) with that key. The key must still be active, remain authorized for the
Agent (a key with no Agent associations covers all Agents) and be allowed to
reach the execution; an unrelated key, including one owned by
the same user, receives `6504 tool_approval_not_authorized` and cannot see the
gate. Reconnection with `after_sequence` then delivers the resumed
`tool_result` for the same tool call.

An API key's inbox and execution list only include executions whose durable
AgentRun was submitted by that same key. Legacy AgentRuns created before
run-level key binding (no recorded key id) are omitted from lists for safety.
If you still hold such a pending execution id, you can read or decide it
directly: detail and decision validate the recorded legacy binding and reject a
conflicting key.

Embed widgets, legacy channels and scheduled entrypoints remain
non-interactive: when the tool policy or Agent binding requires confirmation,
the call fails closed with `6510 tool_approval_policy_configuration_required`
(reason `approval_audience_unavailable`) and performs no side effect instead of
waiting for a decision. Workflows behave differently: their tool calls never
create an approval gate at all, whether the run is started from the UI, through
a workflow API key or by a nested/sub-workflow, so a confirmation-required tool
does not park a workflow run.

The confirmation card shows the action, its status and the account label when available. Expand **View action details** to inspect redacted parameters; choose **Allow** to continue or **Decline** to cancel the call.

In Feishu and WeChat, the caller receives a redacted confirmation message. Reply with the exact `/approve <execution UUID>` or `/reject <execution UUID>` shown in that message. Each decision applies only to that call; plain text such as “agree” or “reject” cannot decide an approval. Ordinary answers remain reserved for `ask_user`.

When one model turn requests several tools, each call that requires confirmation is presented separately. After an approval or rejection, the run continues with the remaining calls in their original order; rejecting one call does not approve or cancel the others. Calls that do not require confirmation execute according to their own policy.

**Legacy approver configuration fails closed.** A stored tool policy containing
`user` or `team_role` gates anywhere, including nested MCP operation overrides,
is kept unchanged but never treated as caller confirmation or as allow.
Execution fails with `6510 tool_approval_policy_external_audience_unsupported`
before the external call. The tool editor blocks saving such a policy and
offers a one-way **Replace with caller confirmation** action; an administrator
can also edit the policy manually and re-save it with a caller gate, or an
explicit allow/deny decision without an external audience. Upgrading cancels
every unstarted execution associated with a legacy external gate —
`awaiting_approval` or `ready`, including work whose external gate was already
approved — together with its pending gates. The same startup pass then wakes
owning waiting runs: a waiting AgentRun is requeued with a terminal tool error
and a waiting WorkflowRun's parked node fails, rather than remaining parked.
Users must start a new run. Executions already running or terminal are left
untouched for operator audit. The startup
cutover logs one warning with the counts of cancelled executions, cancelled
pending gates, and tools still carrying legacy gates; it is idempotent and
repeats on every restart, so a legacy worker left running during a rolling
upgrade cannot approve new work — its attempts fail closed at execution time.
Cancelled executions stay terminal and rollback does not reactivate them.
Completed execution history remains available for audit. Embed, legacy-channel
and scheduled entrypoints never prompt; if a stored legacy external gate reaches
them, it still fails closed rather than being bypassed.

Removing the site, team and entrypoint policy layers is a separate cutover.
Stored layer rows remain for audit but are never read, and their management
routes and UI are gone. Any unstarted execution (`awaiting_approval` or `ready`)
whose stored policy snapshot included a removed layer is cancelled with
`cancel_reason: binding_changed` instead of running under the narrower
tool-only policy; the startup log records the cancelled count, and those
executions can never be approved afterwards. After the cancellation commit the
cutover wakes owning runs: a waiting AgentRun whose pending call matches a
cancelled execution is queued with a terminal `binding_changed` tool error, and
a waiting WorkflowRun is dispatched so its parked node fails with `6507
tool_approval_binding_changed` instead of hanging. The wake-up reconciles
waiting runs on every startup, so a crash or broker outage between the commit
and dispatch is repaired later and reruns are no-ops. The retired policy table
is left in place but is no longer read or written.

MCP call names, inputs and results remain inside the expandable thought trace.
The active header does not cycle through MCP identifiers, and partial streamed
MCP names are not published as tool calls.

**Uncertain outcomes are not retried.** If an external side effect may have
happened but the outcome is unknown (crash, lost connection), the execution is
marked `outcome_unknown`. Check the external system and start a new request;
the platform never silently replays the call.

Server-initiated sampling and elicitation also wait for a human: only the
explicit audience can accept/decline, form content is schema-validated and may
not collect credentials, URL elicitation only allows configured hosts, and
losing the session marks the interaction `connection_lost` without replaying the
outer call.

## Resource subscriptions

Open `GET /tools/{tool_id}/mcp/resources/subscribe?team_id=…&uri=…` with
`Accept: text/event-stream`. Authorization and connection checks precede opening
the stream; this direct capability-browser operation does not request execution approval.

- Events: `subscription_opened`, `resource_updated`, `subscription_closed`.
- Close reasons: `client_disconnected`, `ttl_expired`, `connection_lost`,
  `capability_unavailable`.
- The subscription is request-scoped. There is no background listener or durable
  subscription: disconnecting or restarting the process ends it, and updates
  are not replayed.
- At most 100 updates are queued; a slow client drops the oldest update.
- Lifetime is bounded by `MCP_SUBSCRIPTION_TTL_SECONDS` (default 300 s, max
  3600 s).

## Limits and operations

| Setting | Default | Range | Purpose |
|---------|---------|-------|---------|
| `MCP_SUBSCRIPTION_TTL_SECONDS` | 300 | 10–3600 | Maximum live subscription lifetime |
| `MCP_INTERACTION_TTL_SECONDS` | 300 | 10–900 | Maximum wait for sampling/elicitation and cap for the MCP callback window |

Server-side protocol budgets are fixed for callers: 10 s connect, 20 s metadata
listing/capabilities, 30 s resource read and prompt fetch. Tool calls use at
least 60 s and grow with the server's configured
`mcp_config.callback_timeout_seconds` (default 120 s, bounded by the interaction
TTL). Content limits default to 1,000,000 bytes per block and 4,000,000 bytes
total.

## Server logs and keepalive

MCP servers can send `notifications/message` records while a session is open.
They are off by default, because a server's log bodies are untrusted and may
carry user content. An administrator can opt a server in with
`mcp_config.server_log_level` (an MCP level such as `debug` or `warning`):

- the session asks the server for that level — via `logging/setLevel` on
  protocol versions before 2026-07-28, and via the per-request
  `io.modelcontextprotocol/logLevel` metadata on 2026-07-28 and later, where the
  old request is deprecated;
- each record is logged at the matching application level with `mcp_server`
  (for example `tool:<uuid>`) and `mcp_server_log_level` fields, so a
  server-side complaint can be correlated with the tool that saw it;
- the message body is only written at debug level and is truncated, so normal
  logs never contain server payload.

Long-lived resource-subscription sessions also ping the server at half of their
TTL budget. A failing ping marks the subscription `connection_lost` and ends the
event stream instead of waiting for the deadline or a read timeout; nothing is
reconnected or replayed.

## Troubleshooting

| Symptom / code | Meaning |
|----------------|---------|
| `403 tool_access_denied` | No access to the consuming team, or a private tool cannot be shared |
| `409 tool_connection_required` | Configure an account or sign in through the connection manager; background origins need a fixed connection |
| `409 tool_connection_default_required` (6403) | Multiple personal accounts without a default; set one or pin an account explicitly |
| `409 tool_connection_inactive` | Connection is revoked or requires re-authentication; reconnect before retrying |
| `409 mcp_capability_unavailable` | Server did not advertise the requested capability |
| `504 mcp_request_timeout` | Protocol budget expired |
| `413 mcp_content_too_large` | Resource/prompt/result exceeded byte budgets |
| `409 tool_execution_not_ready` | Pending execution was denied, expired, or already completed |
| `401 invalid_api_key` / `401 api_key_expired` | The API key that started the run was revoked or expired; it can no longer decide pending approvals |
| `6504 tool_approval_not_authorized` | Neither the initiating user nor the API key that started this execution, so you cannot decide its confirmation |
| `422 6510` | Saving a tool policy with legacy `user`/`team_role` approvers is rejected; replace them with caller confirmation |
| `409 6510` | Tool approval policy is malformed, or still uses legacy user/role approvers; an administrator must re-save it with caller confirmation |
| `409 6510` and reason `approval_audience_unavailable` | A non-interactive embed, legacy-channel or scheduled call requires confirmation and cannot wait; start it interactively or change the tool policy |
| `6434 tool_oauth_reauth_required` | OAuth tokens are no longer usable; run the authorization flow again |

## Related Documentation

- [Tools API](../../api-reference/endpoints/tools.md#saved-mcp-server-protocol) - Exact routes, DTOs and envelopes
- [Tools Guide](TOOLS.md) - Tool types and configuration
- [Tool Management](tool-management.md) - Administrator workflows
