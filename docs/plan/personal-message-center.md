# 个人消息中心（去团队隔离）设计文档

## 目标与验收标准

消息中心从“按团队打开不同会话列表”改为“用户维度的个人消息中心”：

- 单聊与系统通知都不再以 `team_id` 作为归属/唯一键；同一用户只有一个消息中心会话列表，同一对用户只有一个单聊会话，每个用户只有一个系统通知会话。
- 消息中心不再需要团队切换器；顶栏与独立工作区的未读数、会话列表、搜索都是跨团队统一结果。
- 单聊访问规则：两人当前共享至少一个活跃团队时可以创建会话、发送消息和上传附件；不再共享任何活跃团队后，双方仍可查看历史消息和下载历史附件，但不能再发送消息或上传附件。
- 系统通知：`GLOBAL` / `TEAM` / `USER` 范围的通知都投递到接收者唯一的系统通知会话；团队范围通知仍只投递给该团队成员。历史通知回填一次导入对该用户可见的全部历史通知（`GLOBAL`、本人 `USER`、当前所属团队的 `TEAM`）。
- 历史数据迁移：已有的每个团队的系统通知会话合并为每用户一个；同一对用户在不同团队的单聊合并为一个；消息按时间重新编号（`seq`），保留未读总数；会话作用域的附件引用改挂到目标会话。
- 附件：新 IM 附件不再绑定团队（`Asset.team_id = NULL`），文件访问由 `IM_CONVERSATION` 会话参与关系授权，覆盖旧团队附件。
- 旧通知列表 `/api/v1/notifications` 的可见范围与通知本身的范围不变，仍供管理后台/旧接口使用。

## 涉及模块与数据流

- 模型与迁移：`backend/app/models/im.py`、新迁移模块 `backend/app/core/im_personal_conversation_migration.py`、`backend/app/core/db_bootstrap.py`、`backend/app/core/runtime_schema.py`（schema revision 19）。
- IM 服务与接口：`backend/app/services/im_service.py`、`backend/app/services/im_system_bridge.py`、`backend/app/services/im_redis.py`、`backend/app/tasks/im.py`、`backend/app/tasks/document_mentions.py`、`backend/app/api/v1/endpoints/im.py`、`backend/app/schemas/im.py`。
- 附件授权：`backend/app/services/asset.py`、`backend/app/services/asset_access.py`（`IM_CONVERSATION` 作用域授权）。
- 前端：`frontend/lib/api/im.ts`、`frontend/components/im/*`、`frontend/components/layout/platform-header.tsx`、`frontend/hooks/use-open-conversation.ts`、`frontend/lib/im/open-conversation.ts`、`frontend/app/colsland/_components/{presence-bar,rich-editor,workspace-frame}.tsx`、i18n zh/en。
- 文档：`docs/guide/user-guide/profile/notifications.md`、`docs/guide/CHANGELOG_zh-CN.md`、`docs/IMPLEMENTATION_PLAN.md`。

数据流：

1. 通知创建 → `bridge_notification_to_im` → `send_system_message(recipient_user_id, ...)` → 唯一系统会话。
2. 文档提及 → 事务内 `create_system_message_in_transaction(connection, global_system_conversation, ...)`。
3. 前端打开消息中心 → `GET /im/conversations`（无 `team_id`）→ 所有参与会话 + 唯一系统会话；搜索 `GET /im/search?q=` 跨全部会话。
4. 单聊发送/上传 → 校验会话参与关系 + 当前存在共享活跃团队；历史只读时返回 403。
5. 附件访问 → `GET /upload/files/...` → `AssetScopeRef(IM_CONVERSATION)` → 会话参与者授权 → 不再依赖 `Asset.team_id`。

## 实施阶段

### 阶段 1：数据模型与迁移
- 文件：`backend/app/models/im.py`、`backend/app/core/im_personal_conversation_migration.py`、`backend/app/core/db_bootstrap.py`、`backend/app/core/runtime_schema.py`。
- 逻辑：移除 `ImConversation.team` / `team_id` 与 `(team, type, user1, user2)` 唯一约束；模型只保留 `(type, user1_id, user2_id)`。迁移在 schema 生成后执行：检测旧 `team_id` 列 → 在事务内按用户合并系统会话、按用户对合并单聊（消息去重 `client_msg_id`、重排 `seq`、合并参与者和未读游标、迁移附件作用域）→ 删除 `team_id` 列 → 创建部分唯一索引 `uniq_im_conversations_direct_pair` 与 `uniq_im_conversations_system_user`。schema revision 提升到 19。
- 验证：迁移在全新 SQLite 表上幂等创建索引；旧数据合并逻辑通过迁移测试覆盖重复系统会话、重复单聊、未读合计、附件 `scope_id` 迁移。

### 阶段 2：IM 服务、通知桥接与接口
- 文件：`backend/app/services/im_service.py`、`im_system_bridge.py`、`im_redis.py`、`backend/app/tasks/im.py`、`backend/app/tasks/document_mentions.py`、`backend/app/api/v1/endpoints/im.py`、`backend/app/schemas/im.py`。
- 逻辑：会话查询/创建/系统会话均无 `team_id`；共享团队校验改为跨团队集合判断；发送/上传要求当前共享活跃团队；读取/已读仅要求参与关系；`ImConversationOut.can_send` 指示单聊当前是否可发送；`/im/contacts` 聚合所有共享团队成员；`/im/search` 去掉 `team_id`；全局通知扇出不再解析默认团队；文档提及直接写入唯一系统会话。
- 验证：`test_im_service.py`、`test_im_coverage_suite.py`、`test_im_endpoints.py`、`test_im_attachments.py`、`test_im_system_bridge.py`、`test_im_global_fanout.py`、`test_im_redis.py` 及文档提及/工具审批相关测试。

### 阶段 3：附件作用域授权
- 文件：`backend/app/services/asset.py`、`backend/app/services/asset_access.py`。
- 逻辑：`IM_CONVERSATION` 访问授权只校验会话参与关系；新增 scope-authorized 读取路径跳过 `Asset.team_id` / `created_by` 归属校验；新上传附件 `team_id=None`；`_resolve_im_attachment` 只按会话作用域绑定校验。
- 验证：附件上传/读取、`test_asset_access.py`、`test_im_attachments.py` 与旧团队附件可读场景。

### 阶段 4：前端消息中心全局化
- 文件：`frontend/lib/api/im.ts`、`frontend/components/im/{message-center-dialog,conversation-list,new-chat-dialog,chat-window,message-center-launcher}.tsx`、`frontend/components/layout/platform-header.tsx`、`frontend/hooks/use-open-conversation.ts`、`frontend/lib/im/open-conversation.ts`、`frontend/app/colsland/_components/{presence-bar,rich-editor}.tsx`、i18n zh/en。
- 逻辑：移除消息中心的 `TeamSwitcher` 与 `teamId` 参数/状态；会话/搜索/联系人请求无团队参数；打开会话事件不再切换团队；单聊 `can_send === false` 时显示只读提示并禁用输入；新 i18n 文案同步 en/zh。
- 验证：`im.test.ts`、`message-center-dialog.test.tsx`、`message-center-launcher.test.tsx`、`conversation-list`/`chat-window` 相关测试、`mention-member-chip.test.tsx`、`presence-bar.test.tsx`、`use-open-conversation.test.ts`、`platform-header.test.tsx`。

### 阶段 5：文档与发布说明
- 文件：`docs/guide/user-guide/profile/notifications.md`、`docs/guide/CHANGELOG_zh-CN.md`、`docs/IMPLEMENTATION_PLAN.md`。
- 逻辑：说明个人消息中心、跨团队单聊权限与只读历史、全量停机重启发布要求（旧构建会按团队查询/写入 `im_conversations.team_id`）。

## 测试策略

### 正常路径
- 同一用户在多个团队只看到一份系统通知会话；同一对用户跨团队只有一个单聊会话。
- 在任一共享团队发起单聊、发消息、上传附件成功；联系人列表按用户去重。
- 通知 `GLOBAL/TEAM/USER` 均写入唯一系统会话；历史通知按可见范围回填且不重复。
- 旧附件在新全局会话读取时通过 `IM_CONVERSATION` 作用域授权。

### 异常与安全路径
- 无共享团队时创建单聊/发送/上传附件返回 403；仍可读取历史消息和下载附件（附件可按已绑定会话作用域授权）。
- 非会话参与者读写消息/附件返回 403/404；跨团队用户不能通过附件 id 越权读取。
- 迁移失败不记录 schema revision；重复运行迁移幂等。

### 回归
- 工具审批卡片、工作流暂停审批、文档提及投递与跳转、SSE 实时消息与已读同步、未读红点、附件清理任务保持原有行为。
- 旧 `/api/v1/notifications` 与管理后台通知功能保持原行为。

## 风险与回滚

- **滚动升级不兼容**：旧进程仍按 `team_id` 查询/写入 `im_conversations`，迁移删除该列后旧进程会失败。发布必须全量停机重启（停止 API、WebSocket、Celery worker 后启动新版本）；回滚到旧版本前需从备份恢复数据库，或保留发布前数据库快照。
- **历史合并不可逆**：删除旧会话行并重排消息 `seq` 前创建数据库备份；迁移在单事务内执行，任一步失败回滚且不记录 revision。
- **未读游标精度**：合并多个会话时用“总消息数 - 合计未读数”推导新游标，保留总未读数量但可能调整跨会话交错消息的未读位置。
- **附件兼容**：旧附件保留原 `team_id`，授权路径对 `IM_CONVERSATION` 跳过团队校验，避免旧附件不可读。

## 验证记录（2026-12-18）

- 后端定向测试：`tests/core/test_im_personal_conversation_migration.py`、IM 服务/接口/附件/桥接/Redis/任务测试、文档提及与工具审批测试、Colsland 历史与提及测试、资产访问测试、数据库引导/revision 测试，共 274 + 38 + 157 项通过（含新增迁移测试与无共享团队发送拒绝测试）。
- 静态检查：`uv run ruff check app tests` 无问题；`bun run typecheck`、`bunx eslint`（改动文件）、`bun run i18n:lint`、`bun run i18n:check` 通过。
- 前端定向测试：消息中心对话框（26 项）、IM API/事件/hook、提及名片、草稿入口、Colsland 在线状态与富文本提及、顶栏消息测试通过（按文件隔离运行，避免 Bun `mock.module` 跨文件污染）。
- 未执行：真实浏览器/生产 PostgreSQL 迁移演练与全量测试套件（按仓库约定仅跑定向验证；SQLite 上的旧 schema 迁移重建已由迁移测试覆盖）。
