# 协屿 Bot Super-Agent 双平面架构设计

设计稿 · 2026-12-29 · 状态：实施中

## 1. 背景与目标

现有协屿 Bot（`is_colsland_bot=True`）与普通业务 Agent 共享同一个执行平面和会话级互斥锁（`one active run per conversation`）：用户发起需要多步工具调用、知识库检索或工作流编排的请求后，当前主对话会被这条 `AgentRun` 占用，用户无法在同一对话流中继续插话、补充要求或发起并行任务。

本方案将协屿 Bot 重构为 **零历史包袱、高可用的双平面架构（Two-Plane Super-Agent）**，实现：

1. **实时非阻塞主对话**：L1 Coordinator（控制面）仅绑定极简非阻塞工具集，派单毫秒返回并立即释放主对话；重活全部下沉至 L2 异步执行面并行推进。
2. **默认模型不变、主界面形态不变**：L1 和 L2 沿用协屿 Bot 现有默认模型解析逻辑；前端保持 `BotChatWorkspace` + `BotRightPanel`（`activity` / `files` / `customize`）+ `ColslandOrb` 形态。
3. **活动面板即任务中心**：废除前端从消息 `tool_call` 临时拼接活动的做法，引入一等持久化实体 `bot_activities`，直接驱动右侧 `activity` 标签页、内嵌任务卡与产物汇总。
4. **离页持续运行 & 无损恢复**：关闭 Bot 页面/浏览器不中断 Coordinator 或任何后台 `BotActivity`；进度、审批、产物和终态回传全部持久化至 PostgreSQL（离线时发送站内通知），重开页面通过快照 + SSE 游标无损恢复。
5. **零历史包袱**：不增加 `legacy` / `super_agent` 双模式开关，不做旧消息向 `bot_activities` 的回填迁移；普通团队 `Agent`、API Key、Embed 嵌入页保持 100% 隔离不受影响。
6. **统一主动入口已落地并可扩展**：`bot_scheduled_events`、`bot_triggers` 及主动调度已按第 10 节实现，统一复用 `BotTimelineInjector` 与 `Message.origin`；`bot_goals` 与 Webhook 推模式仍作为后续扩展位。

---

## 2. 总体架构：双平面解耦 + 离页高可用闭环

```mermaid
flowchart TB
    subgraph UI["Bot 前端页面 (BotChatWorkspace · 形态不变)"]
        Chat["主对话流<br/>随时可输入 + 内嵌任务卡 / 审批卡"]
        Panel["右侧面板 BotRightPanel<br/>activity(实时/历史任务) · files · customize"]
        SSE["统一 SSE 订阅<br/>(主对话流 + activities 流)"]
    end

    subgraph L1["L1 实时对话编排面 (bot_coordinator 队列 · 默认模型)"]
        Coord["Coordinator 轻量循环<br/>极简工具 + 稳定前缀 Cache + Active Ledger"]
    end

    subgraph L2["L2 异步并行执行面 (agent / workflow / sandbox 队列)"]
        DefWorker["DefaultBotWorker<br/>(现有协屿 Bot 全套工具/KB/MCP/Skills)"]
        TeamAgent["团队业务 Agent<br/>(独立 AgentRun)"]
        WfWorker["Workflow / Sandbox<br/>(独立 WorkflowRun)"]
    end

    subgraph Core["高可用持久化底座 (PostgreSQL 权威源 + Redis 加速唤醒)"]
        ActDB["bot_activities<br/>+ worker_conversation_id 隔离"]
        EventDB["PostgreSQL 活动/消息权威源 + active_projection<br/>+ Redis Pub/Sub 唤醒 + DB 轮询兜底"]
        Callback["bot_callback 聚合回传器<br/>(BotTimelineInjector + 站内通知)"]
        Watchdog["失联看门狗<br/>(sweep_lost_bot_activities)"]
    end

    UI <--> SSE
    SSE <--> EventDB
    Chat -- "随时提交 / 纠偏 / 审批 / 取消" --> L1
    Coord -- "异步派发 / 纠偏 / 取消" --> ActDB
    ActDB --> L2
    L2 -- "L1 进度 Patch (0 Token)" --> ActDB
    L2 -- "L2 带外审批/提问卡 (0 Token)" --> ActDB
    L2 -- "L3 终态事件" --> Callback
    Callback -- "写入主对话 + 离线站内通知" --> EventDB
    Watchdog --> ActDB
```

---

## 3. 核心数据模型（PostgreSQL 权威源）

### 3.1 新增 `bot_activities` 表

每个由 Coordinator 异步派发的后台任务对应一条 `bot_activities` 记录，直接作为活动面板与内嵌任务卡的权威数据源：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `UUID` PK | 活动任务 ID |
| `user_id` | `UUID` FK | 归属用户（严格校验，防 IDOR） |
| `bot_conversation_id` | `UUID` FK | 所属协屿 Bot 主对话 ID |
| `source_message_id` | `UUID` NULL | 发起该任务的用户消息 ID |
| `card_message_id` | `UUID` NULL | 主对话关联的回复/回传消息 ID |
| `target_type` | `VARCHAR` | `default_worker` / `agent` / `workflow` |
| `target_id` | `UUID` NULL | 目标 Agent 或 Workflow ID |
| `worker_conversation_id` | `UUID` NULL (indexed) | 独立内部执行会话（`is_internal_worker=true`），不占用主对话 `active_run` 锁 |
| `underlying_run_type` | `VARCHAR(32)` NULL | `agent_run` / `workflow_run` |
| `underlying_run_id` | `UUID` NULL (indexed) | 底层运行 ID |
| `status` | `VARCHAR` | `queued` / `running` / `waiting_approval` / `waiting_input` / `completed` / `failed` / `cancelled` |
| `kind` | `VARCHAR` | `task` / `file` / `audio` / `workflow` / `agent` |
| `title` | `VARCHAR(200)` | 活动面板与任务卡标题 |
| `instruction_summary` | `TEXT` NULL | 任务指令简述 |
| `progress_summary` | `TEXT` NULL | 实时进展摘要（L1 静默 Patch 原位更新） |
| `result_summary` | `TEXT` NULL | 终态结果摘要 |
| `error_message` | `TEXT` NULL | 失败或中断原因 |
| `artifact_refs` | `JSONB` | 产出的文件/图片/音频/文档引用数组（同步汇总至 `files` 面板） |
| `budget_policy` | `JSONB` | 消耗与执行护栏（`max_tokens`、`max_iterations`、`max_wall_seconds`） |
| `batch_id` | `UUID` NULL (indexed) | 同轮并行派发聚合键 |
| `idempotency_key` | `VARCHAR(128)` NULL | 与 `user_id` 组成唯一键，防止重复派发 |
| `callback_status` | `VARCHAR` | `pending` / `coalescing` / `delivered` / `suppressed` |
| `worker_generation` | `BIGINT` | 代际版本号，防旧 Worker 脑裂写入 |
| `heartbeat_at` | `TIMESTAMPTZ` NULL | Worker 心跳时间（供看门狗巡检失联任务） |
| `created_at` / `started_at` / `finished_at` / `updated_at` | `TIMESTAMPTZ` | 完整时序与可观测字段 |

索引：
- `(user_id, bot_conversation_id, created_at)`
- `(bot_conversation_id, status)`
- `(underlying_run_id)`

### 3.2 增量扩展现有表（100% 向后兼容）

- `conversations.is_internal_worker` (`BOOLEAN NOT NULL DEFAULT FALSE`)：标记 L2 后台 Worker 专用执行会话。所有面向用户的会话列表接口与 `_latest_conversation_id` 必须过滤 `is_internal_worker=False`。
- `messages.origin` (`VARCHAR(32) NULL`)：消息来源语义，取值 `user` / `coordinator` / `task_callback` / `proactive`（主动调度与规则触发已使用 `proactive`，后续 Webhook 等入口可复用）。
- `messages.linked_activity_id` (`UUID NULL`, indexed)：关联的 `bot_activities.id`，便于主对话气泡原位挂载对应任务卡或回传状态。

数据库变更通过 `backend/app/core/bot_activity_migration.py` 接入 `run_bootstrap_steps()`。Schema revision 29 为旧活动表先安装并验证用户级唯一约束，再移除全局唯一约束。构建失败会中止启动并保留旧版本号，下一次启动会自动重试。迁移会幂等清理遗留的 PostgreSQL `LISTEN/NOTIFY` 触发器。SSE 使用 Redis Pub/Sub 唤醒，并由数据库轮询兜底（见第 6 节）。

---

## 4. L1 / L2 工具边界与 Prompt Cache 策略

- **L1 Coordinator（`is_colsland_bot=True` 且 `conversation.is_internal_worker=False`）**：
  - 仅加载记忆工具 + 5 个极简非阻塞调度工具：
    - `dispatch_activity`（派发任务至 `default_worker` / `agent` / `workflow`，立即返回 `activity_id`，绝不等待或轮询）
    - `steer_activity`（向运行/等待中的活动注入补充/纠偏指令；若任务已结束则携带前序摘要续跑派生）
    - `cancel_activity`（取消排队/运行/等待中的活动）
    - `get_activity_detail`（按需拉取某个活动的详情、步骤与产物）
    - `lookup_capabilities`（轻量检索当前用户可访问的团队 Agent 与已发布 Workflow）
  - System Prompt 固定结构：`[固定系统路由指令 + 固定工具 Schema]`（命中供应商 Prefix Cache）→ `[历史摘要 + 近 N 轮主对话]` → `[动态 Active Activities Ledger]`（最多 6 条，严格有界 ≤ ~800 tokens）。
- **L2 DefaultBotWorker（`is_colsland_bot=True` 且 `conversation.is_internal_worker=True`）**：
  - 完整保留现有协屿 Bot 全部工具（KB、Builtin、Discoverable、MCP、Skills 与 13 个平台工具包）。
  - 执行与审批状态独立持久化，不占用主对话锁。
- **普通 Agent（`is_colsland_bot=False`）**：
  - 完全不受双平面分支影响，保持 100% 既有行为。

---

## 5. Celery 队列舱壁隔离与高可用

在 `backend/app/core/celery.py` 的任务路由中：

- 静态路由仅将 `app.tasks.bot_activity.*` 指向 `bot_callback`（承载后台任务终态聚合回传与离页站内通知投递）；`bot_coordinator` **不在静态路由中**，而是由 `agent_submission.py`（以及 `chat.py` 兼容路径）在 `is_colsland_bot_agent(agent)` 且非 `is_internal_worker` 时动态写入 `payload["celery_queue"] = "bot_coordinator"`。
- `agent` / `workflow` / `sandbox`：承载 L2 后台耗时执行。
- `main.py bot`（默认命令 `python main.py bot -c 4`）同时消费 `bot_coordinator,bot_callback` 两条队列。随附的 Compose、Kubernetes 与 Helm 清单均单独声明 `bot-worker` 服务/Deployment 并执行该命令，因此 L1 主对话与 `bot_callback` 不与普通 `worker`（`default,agent,knowledge,workflow`）争抢执行槽位；但两条 Bot 队列共享同一个 4 进程 worker 池，并非每队列各自独立的 worker 池。若自定义部署只运行普通 `worker`，必须额外部署消费 `bot_coordinator,bot_callback` 的 worker，否则 Bot 队列无人消费。

### 并发保护与失联回收
- **并发上限**：单用户默认最多并行 5 个活跃 `bot_activities`（`queued` / `running` / `waiting_*`），超限拒绝并给出清晰提示，防失控派单。
- **幂等防重**：`idempotency_key` 唯一约束防止重复提交造成双跑。
- **失联看门狗**：`sweep_lost_bot_activities` 挂入 `tasks.sweep_lost_agent_runs` 定期任务，巡检底层已进入终态/中断态或心跳超时的活动，收敛为 `failed` 并触发回传，杜绝永久转圈的僵尸卡片。

---

## 6. 三级任务回传与并发竞态处理

| 级别 | 触发时机 | 行为 | LLM Token 消耗 |
| --- | --- | --- | --- |
| **L1 静默进度 Patch** | Worker 推进步骤、更新工具调用或产出引用 | 更新 `bot_activities.progress_summary` / `artifact_refs` / `heartbeat_at`，广播 `activity_patch` 事件原位刷新活动面板与内嵌卡，**不新增对话气泡** | 0 |
| **L2 带外交互卡** | Worker 触发 `tool_approval` 或 `ask_user` | 更新活动状态为 `waiting_approval` / `waiting_input`，广播事件并发送站内提醒；用户点击操作直达 `underlying_run_id`，**主对话输入框始终可用** | 0 |
| **L3 终态交给对话 Agent 汇报** | Worker 进入 `completed` / `failed` / `cancelled` | 通过 `bot_callback` 队列执行 `deliver_bot_activity_callbacks`：使用条件更新 `pending -> coalescing -> delivered` 原子认领，聚合同一 `batch_id` 内的终态任务后将结果以**内部交接（不落库用户消息）**交给 L1 Coordinator，由 Coordinator 结合近期对话上下文与自身人设生成自然回复，再经 `BotTimelineInjector` 写入主对话 `Message(origin="task_callback", linked_activity_id=...)` 并广播 `timeline_updated`；LLM 超时或失败时降级为确定性结构化摘要兜底 | 单次轻回复（无工具循环） |

### 并发与离页保障
- **离页持续运行**：SSE 断连仅关闭观察流，绝不取消任何 Run 或 Activity；回传消息仍写入主对话并触发 `AutoNotificationService.send` 站内通知。
- **锁冲突处理**：`BotTimelineInjector` 将结果消息持久化至主对话时遵循幂等去重（若该批次/活动已完成 `delivered` 则跳过），避免重复气泡。
- **冷恢复协议**：重开 `/colsland/bot` 时并行拉取 Bot 元信息、主对话历史及 `GET /api/v1/colsland/bot/activities`，同时订阅 `GET /api/v1/colsland/bot/activities/stream`（Redis Pub/Sub 实时唤醒，发布到 `bot_activity_events:<user_id>:<conversation_id>`；同时以约 1s tick 周期性查询 PostgreSQL 对账，Redis 不可用或事件丢失时降级为每秒数据库轮询，不丢状态）。收到 `timeline_updated` 时增量刷新主对话状态。

---

## 7. 运行中插话纠偏（Steering）

当用户说“刚才那个任务顺便加上 X”或“停掉那个文档任务”时：
1. Coordinator 依据注入的 Active Activities Ledger 定位目标 `activity_id`。
2. `steer_activity`：校验归属后，若底层 `AgentRun` 为 `queued` / `running` / `waiting`，直接写入现有 `AgentRunInput(kind=STEER)` 并唤醒 Worker；若任务已结束，自动基于前序结果摘要与产物创建续跑 `BotActivity`。
3. `cancel_activity`：校验归属后，调用 `stop_queued_run` / `stop_waiting_run` / `AgentRunInput(STOP)`（或取消 `WorkflowRun`），更新 `BotActivity.status = cancelled` 并广播 Patch。
4. Workflow 暂停时，活动同步为等待输入或等待审批。活动详情提供运行页入口，由现有 Workflow 权限校验决定谁可以查看和提交暂停请求。恢复执行后，活动回到运行中。

---

## 8. API 与前端对齐

### 8.1 后端接口（`/api/v1/colsland/bot/activities*`）
- `GET /activities`：列出当前用户的活动任务（支持按 `conversation_id` 过滤，附带待审批/待回答元数据）。
- `GET /activities/{activity_id}`：查询单条活动详情（包含关联运行步骤摘要、结果、错误与 `artifact_refs`）。
- `POST /activities/{activity_id}/cancel`：取消活动任务。
- `POST /activities/{activity_id}/steer`：向活动任务投递补充/纠偏指令。
- `GET /activities/stream`：活动实时状态 SSE（首帧 `snapshot`，后续 `activity_created` / `activity_patch` / `timeline_updated` + 心跳）。

### 8.2 前端组件改造（`frontend/app/colsland/bot/`）
- `BotChatWorkspace`：启动时并行拉取 `listActivities()` 并订阅 `streamActivities()`；保持 `BotComposer` 在后台任务运行时始终可输入；当存在 `waiting_approval` / `waiting_input` 的后台活动时渲染带外审批/提问卡片并直达对应 `underlying_run_id`。
- `BotRightPanel`：
  - `activity` 标签页直接渲染持久化 `activities`（按日期分组、`Loader2` 运行指示、待审批/等待徽标、取消按钮、点击查看详情与产物、初始加载使用 `<Skeleton>`）。
  - `files` 标签页自动合并主对话与 `activities.artifact_refs` 文件（去重）。
- `BotMessageTurn`：对关联 `linked_activity_id` 的消息展示紧凑内嵌活动状态卡，状态随 SSE Patch 实时同步。
- `ColslandOrb`：状态派生融合主对话流与后台活跃/等待中的 `activities`。

---

## 9. 安全与权限不变量

- 所有 `BotActivity` 查询、详情、纠偏、取消与 SSE 订阅均严格校验 `user_id == current_user.id`（防 IDOR）。
- L2 `DefaultBotWorker`、团队 `Agent` 与 `Workflow` 严格继承用户实时身份与 RBAC 权限，高风险工具审批红线完全沿用现有 `tool_approval` 状态机。
- `dispatch` / `steer` / `cancel` 关键状态变更均记录 `AuditLogService` 审计日志。

---

## 10. 主动调度与确定性规则触发（双层设计）

已按“确定性规则优先、复杂任务再走 LLM”的双层思路落地，统一汇聚到 `bot_events` 总线：

1. **纯提醒 / 复杂定时任务（`bot_scheduled_events`）**：
   - `proactive.reminder`：纯静态文本直推 `BotTimelineInjector`（0 LLM）。
   - `proactive.task`：每次到期派发后台 `BotActivity`（适合周报、多源调研、需要工具编排或推理的周期任务）。
   - 用户可在任务列表恢复已暂停的周期任务，或通过 Coordinator 的 `resume_scheduled_event` 和 `POST /api/v1/colsland/bot/schedules/{event_id}/resume` 恢复。恢复保留已执行次数，从原时区和 cron 表达式计算下一次执行时间，并将恢复时间计为一次活动。
2. **确定性规则触发器（`bot_triggers`）**：
   - 表结构保存调度配置（`interval` / `cron`，最小频率 15 分钟 / 默认 30 分钟，支持正随机抖动打散突发请求）、`rule_config`（`source` / `extract` / `condition` / `delivery` / `guard`）、持久化快照 `state`、冷却与失败保护计数。
   - Celery Beat 每 30 秒通过 `SKIP LOCKED` + `next_run_at` Lease 抢占执行 HTTP 拉取（强制 SSRF 校验、禁用重定向、显式超时与字节上限）、提取（`json_path` / `json_list` / `regex` / `rss`）、与 `state` 比对（`changed` / 阈值 / `drop_pct` / `rise_pct` / `list_diff` 含防抖与 Decimal 归一化 / `dedup_new` 热点去重）。
   - **平时 0 LLM 消耗**；未命中只更新 `state` 静默结束。命中后通过异步 `emit_bot_event` 发出 `BotEvent(event_type="external.trigger", source="trigger")`（不占用 HTTP 并发信号量），默认 `delivery_mode="bot"` 先交由用户的 L1 Coordinator Bot（`synthesize_coordinator_trigger_reply`）结合对话上下文自然组织回复再通知用户（超时/异常时回退确定性摘要，保证不漏报）；也可显式选择 `delivery_mode="template"`（纯 0 LLM 直推）或 `delivery_mode="agent"`（把结构化 `diff` 派发给后台 `BotActivity` 做多步工具分析）。
   - 连续失败达到 `fail_threshold` 时自动暂停并发送告警消息，避免静默失效；敏感请求头复用 `app.core.tool_secrets` 在库内加密落盘，仅在发起 HTTP 请求前解密，序列化响应中自动脱敏为 `***`（更新时传入 `***` 保留原密文）。
   - 长期循环监控与周期任务在到期执行前按用户懒检测助理会话最后一条消息时间：超过 `bot_trigger_inactive_pause_days`（默认 30 天）且配置了 `bot_trigger_inactive_grace_hours`（默认 24 小时，设为 `0` 直接暂停）时，先由助理发送预提醒，期间用户任意回复自动清除预警标记；缓冲期满仍无交互再批量暂停并由助理通知。
   - **沙箱脚本模式（`kind="script"`）**：复用现有 `SandboxGateway`（`SandboxJobSource.TRIGGER`）与 `snippet.py`，同时支持 Python 与 JavaScript（标准库零冷启动）。`source` 可选，推荐默认 `network_mode="none"`（宿主代抓 HTTP 并经 SSRF 校验/敏感头解密后仅将 `json`/`text` 通过 `params.response` 传入离线沙箱，凭据绝不进入沙箱）；若管理员开启 `bot_trigger_script_allow_network`，脚本可声明 `allowed_hosts` 走 `SandboxEgressProxy` 白名单代理。单次超时时间可由助理在 `1-600` 秒内按任务设置，未指定时使用系统设置 `bot_trigger_script_timeout_seconds`（默认 `10` 秒）；脚本扫描使用独立保守并发信号量（上限 2），返回值严格校验 JSON schema 与大小上限（`next_state <= 64KB`、`diff <= 32KB`）。
   - 系统设置「助理」（`/site-settings/bot`）统一管理总开关、单用户循环规则上限（一次性提醒/监控/单次 cron 不计入）、最小/默认间隔、单批扫描/并发上限、不活跃自动暂停天数、暂停前缓冲期小时数，以及脚本触发器开关、直连网络开关、默认脚本超时（秒，1-600）与脚本代码上限（字符，200-65536，默认 10000）。
   - Coordinator 提供 `create_watch_rule`（`dry_run` 默认 `False`，不执行同步基线校验；如需在创建时同步拉取校验并建立基线，需显式传入 `dry_run=True`；支持 `kind="rule" | "script"`）、`list_watch_rules`、`update_watch_rule`、`pause_watch_rule`、`resume_watch_rule`、`cancel_watch_rule`，REST 端点挂在 `/api/v1/colsland/bot/triggers`。
   - 未来接入 `bot_goals` 或外部 Webhook 推模式时，继续复用同一套 `bot_events` 与 `BotTimelineInjector` / `dispatch_bot_activity` 入口。
