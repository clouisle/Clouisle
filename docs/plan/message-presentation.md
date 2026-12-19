# 消息展示分类与协议

## 目标与验收标准

- 服务端系统通知不再通过 `notification.type` 子串或字段猜测交互类型，而是显式输出 `payload.presentation`。
- 全量消息分为三类：
  - `markdown`：系统通知正文与普通单聊文本（用户确认“纯文本就是 Markdown”）。
  - `action`：带就地操作或明确动作入口的卡片，统一使用 `ImMessageType.CARD`。
  - `attachment`：单聊文件/图片。
- 审批输入与打开文档统一归入 `action`，通过 `card_type` 区分：
  - `workflow_pause`：工作流暂停审批/输入。
  - `tool_approval`：工具调用审批/拒绝。
  - `document_mention`：文档提及卡片（打开被提及文档）。
- 工作流运行结果、知识库文档通知、后台默认创建通知均默认 `markdown`，`link_url` 保留但在无显式动作协议前不渲染跳转按钮。
- 前端按 `payload.presentation` 分发渲染；旧消息缺少该字段时走原兼容推断，行为不回退。
- `documents mention` 新消息使用 `CARD` + `presentation.card_type=document_mention`；旧消息仍可按原结构渲染。

## 涉及模块与数据流

- `backend/app/services/im_message_presentation.py`：唯一的通知类型 → `presentation` 映射表。
- `backend/app/services/im_system_bridge.py`：构建 IM 消息时写入 `presentation`、按映射选择 `msg_type`；实时桥接与历史回填共用。
- `backend/app/tasks/document_mentions.py`：文档提及通知经同一构建器生成 `card` + `document_mention`。
- `frontend/lib/im/message-presentation.ts`：显式协议解析与旧消息兼容推断、文档提及目标解析。
- `frontend/components/im/chat-window.tsx`：按解析结果渲染文档提及卡、工具审批卡、工作流审批卡或 Markdown 气泡。

## 阶段与验证

1. 后端映射协议
   - 文件：新增 `im_message_presentation.py`，改造 `im_system_bridge.py`。
   - 验证：映射表与 `_build_notification_message` 单元测试；文档提及/审批桥接测试。
2. 前端解析与渲染
   - 文件：新增 `message-presentation.ts`，改造 `chat-window.tsx`、`message-center-dialog.tsx` 类型导入。
   - 验证：解析器单测（新协议、未知 card、伪造 sender、旧消息兼容、附件）与消息中心定向测试。
3. 回归与文档
   - 验证：相关前端 typecheck / eslint / 定向测试；后端 ruff / 定向测试。
   - 文档：更新变更记录与通知指南；标记索引完成。

## 风险与回滚

- 旧消息无 `presentation`：前端兼容推断保留；新字段为 payload 增量，不改数据库结构。
- 新 `document_mention` 改为 `CARD`：依赖 `msg_type` 的旧逻辑需同步检查；前端用 `card_type` 渲染，旧消息仍兼容。
- 恶意/损坏 payload：只有系统消息（`sender_id` 为空）才接受 `action`；缺字段或不支持的类型回退 Markdown，不相信 `link_url` 做文档导航。
- 回滚：移除 `presentation` 字段并恢复旧渲染分支即可，无数据迁移。

## 验证记录

- 后端：`tests/services/test_im_system_bridge.py`、`tests/tasks/test_document_mentions.py`、`tests/api/test_colsland_history_todo_branches.py`、`tests/services/test_im_coverage_suite.py`、`tests/tasks/test_im_global_fanout.py` 共 74 项通过；新增映射表、三类 action card、未知类型默认 Markdown 及旧消息回填测试。
- 前端：新增 `lib/im/message-presentation.test.ts`（解析器与旧消息兼容分支）；消息中心对话框 26 项测试与 `bun run typecheck` 通过；改动文件 eslint 通过。
- 未执行：真实浏览器交互回归与全量测试套件（按仓库约定仅跑定向验证）。

## 全部消息推送复查

- 站内系统通知来源：`AutoNotificationService.send`、后台单条/批量创建通知、文档提及、全局通知扇出、历史通知回填，最终都调用 `_build_notification_message` 生成 `payload.presentation`。
- 站内 IM 系统消息写入入口：`send_system_message` 仅由桥接与全局扇出调用，`create_system_message_in_transaction` 仅由文档提及调用，payload 均来自同一构建器。
- 单聊消息：`send_direct_message` 服务端写入 `presentation`（`text`/`markdown` → `markdown`，`file` → `attachment`）并覆盖客户端同名字段；前端不再仅靠 `msg_type` 推断，用户消息不能声明 `action`。
- 前端审批刷新与消息历史审批投影改为显式 `card_type=tool_approval`，保留旧消息的 `payload.type` 兼容。
- 旧 `/app/notifications` 列表页已移除；外部渠道（邮件 / Webhook / 飞书）现由 `notification_channel_adapter` 基于同一 `presentation` 转换操作卡片为按钮/链接（见 `docs/plan/external-notification-adapter.md`）。
