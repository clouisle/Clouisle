# 工具审批改为消息投递

## 背景与目标

`/app/approvals`（导航「审批」）是 #512 为后台工作流运行新增的独立收件箱页面：工作流运行停在工具审批点时没有打开的会话，无法像 Agent 对话那样渲染审批卡片。但项目里更早的审批流都不是独立页面，而是以消息形式送达用户：

- Agent 对话：消息流中的 `PendingToolApprovalCard`，直接调用 `POST /api/v1/tool-executions/{execution_id}/decision`。
- 工作流暂停审批：`workflow.pause_pending` 通知（`backend/app/services/workflow/pause_approvers.py`）→ 通知中心行内 `PauseRequestActions` + IM 系统会话卡片。

本方案把工具审批也收敛到消息面：每个待审批请求按受众投递站内通知，并桥接为 IM 系统会话卡片；卡片内就地批准/拒绝，复用 Agent 的执行级决策接口；随后移除独立「审批」菜单。审批的受众、绑定、幂等、过期与恢复语义不变。

## 现状与可复用点

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 待审批请求与受众判定 | `backend/app/services/tool_approvals.py` `list_pending_approvals_for_user` / `_request_audience_matches` | 通知收件人必须与该判定一致 |
| 执行级决策 | `POST /tool-executions/{execution_id}/decision`；`frontend/lib/api/tool-approvals.ts` `toolExecutionsApi.decide` | 消息卡片直接复用 |
| Agent 审批卡片 | `frontend/components/tool-interactions/pending-tool-approval-card.tsx` | 复用加载/决策/刷新逻辑 |
| 自动通知与 IM 桥接 | `AutoNotificationService.send_to_user` → `bridge_notification_to_im` | `type` 含 `approval` 时自动成为 IM CARD |
| 行内审批动作 | `frontend/components/chat/pause-request-actions.tsx` + `notifications-client.tsx` + `components/im/chat-window.tsx` | 新增同构的 `ToolApprovalActions` |

## 总体流程

```mermaid
flowchart LR
  A[create_execution 提交事务] --> B[解析待审批受众]
  B --> C[AutoNotificationService 站内通知]
  C --> D[IM 桥接系统会话 CARD]
  C --> E[通知中心行内动作]
  D --> F[ToolApprovalActions]
  E --> F
  F --> G[POST /tool-executions/:id/decision]
  G --> H[decide_approval + 恢复运行]
  G --> I[删除该用户的通知]
  H --> J[执行 ready 后执行工具]
```

## 实施阶段

### Stage 1：通知类型、开关与文案

- **涉及文件**：
  - `backend/app/models/notification.py`：新增 `AutoNotificationType.TOOL_APPROVAL_PENDING = "tool.approval_pending"`。
  - `backend/app/models/site_setting.py`、`backend/app/core/init_data.py`：加入默认 `enabled_types` 与 `NEW_AUTO_NOTIFICATION_TYPES`，保证老部署能合并新类型。
  - `backend/app/locales/en|zh/LC_MESSAGES/messages.po`：新增 `notify_tool_approval_pending_title/content`，内容只含工具名、操作、来源运行，不含参数密文或凭据；重新编译 `.mo`，同步 `i18n_legacy.py` 快照。
- **逻辑**：标题/内容按用户 locale 渲染；类型名含 `approval`，IM 桥接自动使用 CARD。
- **验证**：`backend/scripts/check_i18n_legacy_sync.py`、目录同步检查；新类型在设置默认值与迁移合并后可见。

### Stage 2：在审批创建后投递消息

- **涉及文件**：
  - 新增 `backend/app/services/tool_approval_notifications.py`。
  - `backend/app/services/tool_approvals.py`：`create_execution` 事务提交后调用投递；导出/复用受众判定，禁止再写一份分叉规则。
  - `backend/app/services/workflow/pause_approvers.py` 的 `resolve_language`、`AutoNotificationService` 用法作为模板。
- **收件人**：
  - `caller` 门：执行 `actor_user_id`（且 `is_active`）。
  - 工作流运行：追加该团队 `owner/admin` 作为兜底，与 `_request_audience_matches` 完全一致；按用户去重。
  - API Key 发起的执行仍通知其所属用户；API Key 本身不消费站内消息。
- **通知数据**：`execution_id`、`request_id`、`run_kind`、`run_id`、`tool_name`、`operation`、`entrypoint`、`expires_at`；不含明文参数。
- **深链**：
  - 工作流：`/run/{workflowId}?type=workflow&run={runId}`（按 `execution.run_id` 读 `WorkflowRun.workflow_id`）。
  - Agent：`/run/{agentId}?type=agent`（按 `execution.run_id` 读 `AgentRun.agent_id`）。
- **级别**：`high`，让通知中心按既有高优先级逻辑突出显示。
- **幂等/失败策略**：同一 `(user, execution_id)` 已有未读通知则跳过；投递整体尽力而为，失败只记日志，绝不阻塞或回滚审批创建。
- **验证**：actor、团队 owner/admin 兜底、非成员、停用用户；重复 `create_execution` 不产生重复通知；通知收件人集合与 `GET /tool-approvals` 对该用户的可见集合一致。

### Stage 3：决策、过期与取消时清理消息

- **涉及文件**：`backend/app/services/tool_approvals.py`（`decide_approval`、`expire_due_executions`、`_cancel_execution_locked`/revoke、停止运行路径）、`tool_approval_notifications.py`。
- **逻辑**：
  - 批准/拒绝该用户的通知：只删除该用户的行；若 `remaining == 0` 再删除该执行的全部残留。
  - 过期、拒绝、绑定失效、运行停止、策略取消：删除该执行的全部通知。
  - 删除按 `type=tool.approval_pending` + `data.execution_id` 匹配，沿用 pause 通知的 Python 侧过滤方式，避免 JSONB 方言差异。
- **验证**：批准后通知消失；require-all 多门时其余审批人仍保留；过期/取消后无残留；IM 卡片在再次加载后不再显示可操作按钮。

### Stage 4：前端消息卡片

- **涉及文件**：
  - `frontend/lib/notifications/display.ts`：识别 `tool.approval_pending`，加入 `ACTION_TYPES`，新增 `getToolApprovalActionMeta(item)`（`executionId`、可选 `requestId`、`runKind/runId`）。
  - 新增 `frontend/components/tool-interactions/tool-approval-actions.tsx`：加载 `toolExecutionsApi.get(executionId)`；`awaiting_approval` 时显示批准/拒绝，调用 `toolExecutionsApi.decide(executionId, {decision, idempotency_key: crypto.randomUUID()})`，成功后 toast + `onResolved`。与 `PendingToolApprovalCard` 共享文案 `approvals.chat.*`。
  - `frontend/app/(platform)/app/notifications/_components/notifications-client.tsx`：动作列优先渲染 `ToolApprovalActions`。
  - `frontend/components/im/chat-window.tsx`：CARD 分支按 payload 类型渲染 `ToolApprovalActions`；保留 `PauseRequestActions` 分支。
  - `frontend/i18n/{en,zh}/approvals.json` 与类型：新增卡片标题、状态、打开运行等文案；复用已有批准/拒绝/参数文案。
- **交互**：批准/拒绝后就地刷新；外部已决策时卡片只显示终态，不重复提交；「打开运行」跳转深链。
- **验证**：组件单测覆盖批准、拒绝、已过期、外部已决策、重复点击；通知中心与 IM 卡片均能渲染；`bun test` 相关文件与 `tsc` 通过。

### Stage 5：移除独立审批菜单与页面

- **涉及文件**：`frontend/components/layout/platform-header.tsx`（删除 `approvals` 导航项）、`frontend/app/(platform)/app/approvals/page.tsx` 及其测试。
- **策略**：消息投递与端到端验证通过后，先删除导航项；`/app/approvals` 页面与 `GET /tool-approvals` API 保留一个发布周期作为回退入口，随后删除页面、保留 API 供外部调用方使用。
- **验证**：导航无「审批」；直达旧 URL 回退期间仍可用；移除页面后无残留 i18n/route 引用，`tsc`/路由检查通过。

### Stage 6：文档、变更记录与回归

- **涉及文件**：`docs/guide/admin-guide/tools/mcp-connections-and-approvals.md`、Agent/工作流用户指南、`docs/guide/CHANGELOG.md` 与 `CHANGELOG_zh-CN.md`。
- **回归重点**：Agent 对话 `PendingToolApprovalCard` 不变；`workflow.pause_pending` 通知与 IM 卡片不变；API Key 决策仍绑定执行；执行受众、绑定哈希、幂等键、过期与恢复语义不变；外部通知渠道默认行为不变。

## 测试策略

- **正常路径**：工作流运行 / 非交互 Agent 运行命中审批 → 发起人与团队 owner/admin 各收到通知与 IM 卡片 → 行内批准 → 执行 `ready` 并恢复运行。
- **异常路径**：非受众用户看不到也无法决策；停用用户不投递；执行过期/绑定变化/运行停止后通知被清理；通知已删除但卡片仍可加载终态；重复决策幂等。
- **回归**：通知类型开关被关闭时审批仍可通过 API 决策（建议审批通知绕过 enable 开关，或在该类型上禁用开关），不会把运行永久挂起。

## 风险与回滚

- **漏投递**：通知是提醒，不是审批状态的唯一来源。发布期保留 `/app/approvals` 与列表 API 作为回退；审批通知建议强制发送，不受 `auto_notification_config.enabled_types` 关闭影响。
- **重复消息**：以 `(user, execution_id)` 去重；多门审批按用户聚合或逐门投递需在 Stage 2 固定规则并测试。
- **受众分叉**：通知收件人必须复用 `_request_audience_matches` 的判定；增加“通知受众 == 列表可见受众”的回归测试，防止再次出现 YUN-153 式分叉。
- **回滚**：删除导航项与页面可单独回退；通知类型为新增 CharField 值，无表结构迁移；旧页面与 API 在回退窗口内保持可用。
