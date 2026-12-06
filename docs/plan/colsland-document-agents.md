# 协屿文档智能体设计

## 背景与目标

用户在协作文档中像提及成员一样提及智能体，明确启动任务；智能体在授权边界内自主读取当前文档的固定快照，执行结果作为可折叠 Agent 块展示在文档中。每次执行保留真实会话与运行记录，供 Agent 编排历史查看，不出现在交互式 Chat 历史中。

成功标准：运行由明确操作触发；读取、工具和结果遵循权限；文档和 API 调用在 Agent 编排历史可追踪，但不出现在 Chat 中。

## 高层设计

文档编辑器、协作协议、文档任务服务、现有持久化 AgentRun、快照只读工具以及聊天历史共同构成执行链路。任务记录关联文档、提及、结果块、发起人、智能体、会话及运行；文档快照和调用记录受授权保护。文档块显示任务的真实状态和持久化结果，而不是将浏览器内存作为事实来源。

## 决策记录

| 问题 | 决策及理由 |
| --- | --- |
| 提及语义 | 选择智能体只插入引用；明确点击运行才执行，复制、粘贴、恢复和同步不会运行。 |
| 确认 | 运行操作即确认；工具的既有敏感操作审批仍独立执行。 |
| 候选来源 | 优先复用项目已关联的智能体名单（`GET /projects/{project_id}/agents`）；候选展示不替代运行时智能体和项目权限检查。 |
| 读取范围 | 运行界面明确提示可按需读取当前文档；智能体通过文档结构、搜索、读取块及章节等只读工具选择内容，不默认读取其他文档或修改正文。 |
| 一致性 | 以已持久化文档状态创建每次运行固定快照；修改不改变本次输入。每次工具读取重新检查访问权限。 |
| 初始上下文 | 提供指令、文档标题和提及所在位置附近内容；按需通过工具读取其他位置，不默认注入全文。 |
| 阅读预算 | 限制返回量、调用次数和总量；受限或未完成阅读时明确告知，不宣称已完整阅读。 |
| 特殊内容 | 同一文档中已完成的 Agent 结果块包含结果、智能体名称与触发人，供后续运行按需读取；评论、历史及其他文档仍排除。 |
| 文件与图片 | 图片/文件块只提供媒体摘要；Agent 可通过 `document_attach_block` 按需把快照内资源绑定到当前运行，再复用资产工具读取。绑定按运行、文档、项目、校验和与当前权限逐次重新校验；音频和视频本期不纳入。详见 `docs/plan/document-agent-attachments.md`。 |
| 可见性 | Agent 块和结果对文档读者可见；运行前提示。跨资源访问遵循资源授权与审批，不能将读取文档的授权视为其他资源授权。 |
| 结果 | 下方独立 Agent 块展示回复与触发人，保留任务状态和操作；指令和阅读记录仍由服务端保存，但不在结果块展示。 |
| 生命周期 | 展示排队、运行、等待输入或审批、完成、失败、取消；支持明确取消。删除运行中块须确认取消，后台不得重建已删除的块。 |
| 重试 | 同一次提交按操作 ID 幂等；明确重新运行创建新任务与新块，不覆盖原结果。 |
| 历史 | 为每次任务创建真实 Agent 会话和运行；Agent 编排历史保留该记录，交互式 Chat 历史不展示。 |
| 历史权限 | 会话和文档分别遵循既有授权；文档读者不因此获得发起人的会话或工具详情权限。其他读者仅看经文档授权的结果。 |
| 共享投影 | 文档读者仅能获取任务状态、最终回答和必要来源；聊天消息、工具参数、推理、事件及审批只向会话所有者开放。任务详情按文档与任务关联校验，不能仅凭运行 ID 查询。 |
| 块状态 | 块保存稳定任务 ID，服务端任务详情为状态和结果的事实来源；恢复历史、撤销重做和重连只读取现有任务，不触发运行。 |
| 历史实现 | 复用 `submit_chat_run` 创建发起人的真实会话和运行，任务表关联会话与文档；Chat 列表按持久化来源过滤，编排历史保留完整记录。 |
| 快照来源 | `ProjectDocument.content` 是派生缓存，可能滞后；从协作持久化更新构造权威状态并固定更新序号及摘要。 |
| 未引导文档 | `build_state` 无更新时不能将空 Yjs 状态误当已保存正文；必须确认引导完成或明确拒绝提交，不能静默遗漏内容。 |
| 崩溃恢复 | Worker 丢失可能进入 interrupted，而非自动安全重试；块须显示真实终态，只有用户明确重新运行才建立新任务。 |
| 提交与分发 | `submit_chat_run` 本身不提供请求幂等；任务操作 ID 唯一约束并使用先持久化关联、后派发的路径，覆盖进程崩溃与队列派发失败。 |
| 块的权威性 | 当前服务端没有通用 BlockNote 块写入机制；方案须明确块创建、Yjs 持久化和广播的原子性及恢复，不得仅依靠在线浏览器完成结果写回。 |
| 工具作用域 | 文档工具按运行时服务端身份注入，模型不能指定其他文档 ID；不得通过客户端提供的历史或变量确定权限。 |
| 协作与兼容 | 复用既有提及和协作机制，但不将 agent ID 伪装成 user ID；版本化兼容现有文档、旧客户端和现有通知。折叠行为沿用编辑器既有约定。 |
| 快照与审计 | 记录输入、实际读取的块与版本、运行和结果；不将未经授权的内容暴露给文档读者或聊天访问者。 |
| 风险 | 文档内容视为不可信数据；不允许通过提示注入更改权限或审批。图片、附件、输出转换、导出和模型上下文上限必须显式处理。 |

## 实施计划

### 阶段 1：契约与权限
- **涉及文件**：`backend/app/models/colsland.py`、`backend/app/collab/mentions.py`、`frontend/lib/collab/mention.ts`、`frontend/lib/collab/document-schema.ts`。
- **具体逻辑**：确定兼容旧节点的智能体引用及结果块格式；定义任务、快照、关联标识和权限边界；设计 schema 升级及回滚策略。
- **验证**：旧文档、旧客户端和成员提及正常；伪造引用及跨团队访问被拒绝。

### 阶段 2：任务执行与文档读取
- **涉及文件**：`backend/app/api/v1/colsland/endpoints/documents.py`、`backend/app/services/agent_run_store.py`、`backend/app/services/agent_run_worker.py` 及相关服务、模型和迁移。
- **具体逻辑**：原子创建幂等任务与快照，关联真实会话和 AgentRun；复用持久化调度、停止、审批及恢复；注入只读、限量、逐次鉴权的当前文档工具；持久化阅读记录。
- **验证**：重复请求、权限撤销、快照稳定、工具预算、工作进程中断及恢复均有确定结果。

### 阶段 3：编辑器与结果块
- **涉及文件**：`frontend/app/colsland/_components/rich-editor.tsx`、`frontend/app/colsland/_components/document-editor.tsx`、`frontend/lib/collab/`。
- **具体逻辑**：在 @ 菜单中区分成员和智能体；明确运行；展示带持久身份的可折叠块、状态、结果、阅读记录和交互；处理删除、取消和复制转换。
- **验证**：多人同步、块移动与删除、断线刷新、恢复历史及重做不重复执行。

### 阶段 4：Agent 编排历史追踪
- **涉及文件**：会话历史 API、Agent 编排历史组件、文档任务 API。
- **具体逻辑**：同一运行使用正常会话消息，Agent 编排历史保留文档调用；Chat 不展示文档或 API 调用，也不增加文档来源专用 UI。详见 `docs/plan/chat-history-source-boundary.md`。
- **验证**：编排历史可查看记录，Chat 列表和详情排除文档及 API 调用；跨用户和跨团队仍受独立鉴权。

### 阶段 5：验证与交付
- **涉及文件**：对应后端和前端测试、用户文档及部署说明。
- **具体逻辑**：验证正常、失败、撤权、审批、幂等、恢复、迁移和导出等契约，记录不支持的格式和发布顺序。
- **验证**：运行针对性的自动化测试；不启动服务或浏览器，除非用户明确授权；确认旧功能回归。

## 当前验证记录

- 本轮完整验证：`tests/collab` 136 passed（含 29 项 `test_yjs_causality.py` 与真实 `pycrdt` 对照、普通帧/意图 fence、跨 worker 因果缓存折叠）；`tests/api` 全量 2696 passed；`document_agent*` 相关 services/tasks/models 11 passed；Ruff 与 `tsc --noEmit` 通过。
- 浏览器端到端与全量停机切换演练均已完成；发布按下方“全量停机重启”执行，不做滚动更新。

### 多 worker 实测（2026-11-20，本地 PostgreSQL 17 + Redis 7，两个独立 API 进程）

| 演练 | 结果 |
| --- | --- |
| 跨 worker 更新经 Redis 扇出并落 PostgreSQL 日志 | 通过 |
| 因果 pending 增量：fence 与线上均拒绝（fence 判 `agent_task`，连接以 4407 关闭） | 通过 |
| fenced intent 在 worker B 提交、同帧在 worker A 重放 | 通过（ACK 相同，`(document, operation_id)` 仅 1 行） |
| 第二个普通帧插入 `agentTask` | 通过（拒绝） |
| 滚动重启：停 worker B、A 继续编辑、重启 B 后新客户端从日志重建同一状态 | 通过 |
| 6 个并发写者跨两个 worker 收敛，各写恰好 1 行、无重复内容负载 | 通过 |
| 旧 schema 客户端（无 `agent_task`）在含 Agent 块的文档上被拒绝 | 通过（403） |
| **混版本窗口** | **未通过**：`HEAD` 之前的 worker 没有 `agent_task_schema` 校验，实测它可经普通帧把 `agentTask` 持久化（`rows=2`，未拒绝连接） |

**结论**：本版本自身在单/双进程下的写栅栏、幂等与恢复成立。旧构建缺少 `agent_task_schema` 门禁，因此**采用全量停机重启发布，不做滚动更新**：停止全部 API/WebSocket/Celery 进程 → 启动新构建 → 观察期后才允许回滚。回滚前须移除文档中的 Agent 块，或回滚到含该门禁的版本。
- 回归修正（本轮）：`run_agent_round` 恢复既有“RUNNING 也走会话锁”的语义（早前 `document_task` 补丁误加提前返回，导致 8 项生命周期测试失败），`sweep_lost_agent_runs_task` 返回值新增 `recovered_document_tasks` 字段并同步测试断言；`resolve_document_sources` 在 Tortoise 未初始化时直接返回空映射，避免伪造会话的单元测试取默认连接失败。
- 后端全量 `tests/services tests/tasks tests/models tests/collab tests/api`：8945 passed、4 skipped、2 failed。两项失败均为 `tests/services/test_im_coverage_suite.py::test_get_or_create_system_conversation_branches` / `test_im_service_residual_branches`；在 `HEAD` 干净 worktree 上单独运行同样失败（`No TortoiseContext is currently active`），与本改动无关。前端 `bun test --isolate lib/collab hooks/use-chat.test.tsx app/colsland lib/api/colsland` 216 passed。
- 最终全量（同一工作区）：
  - 后端 `uv run pytest -q` + `scripts/check_coverage.py`：**11608 passed / 3 failed / 4 skipped**；行覆盖 **95.28%**（达标）、分支覆盖 **92.95%**（未达 95%）。失败项与分支缺口均为既有基线：即使把本功能新增模块的分支全部剔除，基线分支覆盖仍约 93.2%，低于门槛；新增模块自身覆盖为 `document_agent.py` 84% 行、`document_agent_source.py` 95%、`yjs_causality.py` 89%。
  - 前端 `bun scripts/run-coverage.ts` + `check-coverage.ts`：3520 passed / 4 failed（与 `HEAD` 基线相同）；覆盖率脚本因既有失败用例返回非零，且 18 个既有 Colsland/布局源文件不在 LCOV 中（均非本功能新增文件）。
  - 前端 `bun test --isolate` 失败集合与 `HEAD` 基线完全一致（3 个既有 mock 冲突 + 1 个既有 launcher 断言），无新增回归。
  - Ruff、`tsc --noEmit`、i18n lint、i18n usage 检查全部通过；`docs/guide/CHANGELOG.md` 与 `CHANGELOG_zh-CN.md` 已补充本功能条目。
- 浏览器端到端（2026-11-20，Next dev + PostgreSQL 17 + Redis 7 + Celery worker + 本地 OpenAI 兼容桩模型）已验证：`@` 菜单列出项目智能体；选择后只插入引用并显示「运行」按钮；运行对话框展示固定快照与只读边界说明；提交后 Agent 块出现在提及下方；模型成功返回后块显示「已完成」并渲染结果；「打开会话」跳转到 `/chat/{agentId}?conversation=...`，聊天历史出现「来自文档：QA Design」与「打开文档」；反向链接带 `?block=` 回到文档；刷新后两个任务块从服务端状态重建（已完成/失败）；折叠/展开、复制、插入正文、两次确认删除块均正常。
  过程中发现并确认两处**环境性**注意点（非功能缺陷）：Next 16 dev 只允许 `allowedDevOrigins` 内的 origin，用 `127.0.0.1` 访问会导致水合失败、页面空白，需用 `localhost`；模型端点受 SSRF 白名单约束，本地桩需在 `model_endpoint_allowlist` 中登记。
- 已用 `tests/collab/test_agent_task_intent.py::test_pending_plain_frame_cannot_hide_an_agent_task` 取代旧的“记录现有漏洞”用例：普通帧的 `agentTask` 判定改为解码 v1 struct 列表（`protocol/yjs_causality`），因果未就绪也可拒绝，并拒绝未完整增量；实现位于 `store.document_write_fence`，与提及/Agent 意图共用同一跨 worker 锁。真实多 worker 乱序投递仍未在生产环境验证。
- 无 Yjs 状态时，attach 不再将客户端可写的 JSON 快照当作 Agent 块已持久化的证明；伪造快照的拒绝场景及现有恢复测试共 6 项通过。此项不解决 JSON 引导和普通 Yjs 帧的其余安全边界。

## 测试策略

- 正常：提及、确认、只读工具查阅、完成、块渲染、双向历史跳转。
- 异常：无权限、智能体删除、撤权、读取预算耗尽、注入攻击、审批等待、取消失败及任务中断。
- 回归：成员提及通知、旧协作文档、消息历史、重试幂等、多个协作者修改、撤销重做、文档版本恢复。

## 风险与缓解

- **实现取舍（最小实现）**：本功能按“能跑就行”收敛，未实现普通帧写栅栏、恢复租约/claim、请求幂等、持久化屏障、旧 schema 能力协商和进程中断自动重派。结果块由编辑器在任务创建成功后用普通 `insertBlocks` 写入，`agentTask` 节点只携带任务 ID，状态与结果始终从服务端任务投影读取。由此继承的已知风险：任何获得写权限的客户端都能通过普通协作帧插入 `agentTask` 块；请求重发会创建第二个任务；旧客户端可能无法渲染这些节点。若后续需要收紧，应按 `docs/plan/` 中记录的方案逐步补回，而不是在 UI 层伪造限制。
- **JSON 引导入口（已收口）**：没有 Yjs 状态时，`PUT /documents/{id}` 拒绝写入含 `agentTask` 的快照（409 `agent_task_snapshot_unverified`），出票前也拒绝此类脏快照且不消耗 bootstrap 租约；已有权威状态时保留合法回写。归档段（`ProjectDocumentUpdateArchive`）现在计入权威状态判断。attach 在无 Yjs 状态时不再把 JSON 当作块已持久化的证据。`tests/api/test_colsland_document_agent_bootstrap.py` 覆盖上述四条。
- **方案约束**：仅比较每个 client 的起始 clock 不足以验证跨 client 的 origin、rightOrigin 和 parent；struct 数量也不等于时钟长度。`pycrdt` 0.14.13 未暴露 pending 状态，因此改用完整 v1 解码器（`app/collab/yjs_causality.py`）而非依赖运行时 pending 或字节搜索；解码器对截断、尾随字节、v2 编码、未知 ref 一律 fail closed。
- **发布方式：全量停机重启（不使用滚动更新）**。功能已无条件开启，不再有 `COLLAB_DOCUMENT_AGENTS_ENABLED` 开关。实测旧构建没有 `agent_task_schema` 门禁，新旧 worker 同时服务同一文档时旧 worker 可经普通帧写入 `agentTask`。因此本功能**不做滚动更新**，统一按全量停机重启发布：停掉全部 API worker（含 WebSocket 入口）与 Celery worker → 启动新构建 → 观察期结束后才允许回滚。停机期间用户看到短暂的连接中断；重连后客户端从持久化日志恢复全部状态，不需要任何版本协商逻辑。
  实测（2026-11-20，`HEAD` 旧构建 + 当前构建，各自独立 API 进程）：全量停机后新构建启动，意图提交成功并广播到客户端、旧 schema 客户端被 403 拒绝（12/12 通过）。反向验证：新旧 worker 混跑时旧 worker 确实能写入 `agentTask`（`smuggled` 出现在权威状态、连接未关闭），说明必须停机而不能滚动；旧构建重新上线后仍能完整交出既有 `agentTask` 状态，但缺少门禁，因此回滚前需移除文档中的 Agent 块，或回滚到含该门禁的版本。
  其余多 worker 实测（本地 PostgreSQL 17 + Redis 7，两个独立 API 进程）：跨 worker 扇出与落库、pending 增量被拒（fence 判 `agent_task`、连接 4407 关闭）、跨 worker 意图重放同一 ACK 且仅一行、二次普通帧插入被拒、重启后新客户端从日志重建同一状态、6 并发写者各写恰好一行且无重复内容负载，均通过。
- **数据泄露**：文档读者与会话拥有者权限不同；导航和任务详情独立鉴权，结果和工具输入不能通过另一入口绕过限制。
- **持久化一致性**：任务、会话、文档块与执行之间的崩溃窗口必须可重试且幂等；不能让块永久加载或执行重复。
- **输入不可信**：文档文本不是权限指令，工具必须服务端执行授权和预算校验。
- **回滚**：关闭功能入口和任务创建，保留既有任务、会话与已存块的读取能力；不删除历史数据。
