# 旧通知页下线与外部通知转接层

## 目标与验收标准

- 完全移除旧用户通知列表页 `/app/notifications`：删除页面、未使用组件、展示元数据模块、路由注册与路由契约测试；保留 `/notifications` 后台通知管理页、站点通知设置页与后端通知 API。
- 新增外部通知转接层，位于 `Notification` 与邮件/Webhook/飞书渠道之间，统一把内部 `presentation`（尤其 `workflow_pause`、`tool_approval`、`document_mention` 操作卡片）转换为渠道支持的格式：
  - 通用输出：标题、Markdown 正文、可选操作按钮列表（`label`、`url`、`style`）。
  - 邮件：HTML 按钮（多按钮）与纯文本操作链接；无操作按钮时保持原“查看详情”链接。
  - 飞书：交互卡片 Markdown + 原生按钮；操作卡片使用对应动作文案。
  - Webhook：默认模板继续使用 `title`/`content`/`link_url`，可选模板变量新增 `link_label`、`action_label`、`action_url`、`actions`（JSON）。
- 外部渠道不能安全地内嵌审批决定请求，因此审批操作转换为打开站内运行/审批页面的按钮/链接；无法解析绝对 URL 时降级为原链接，不阻断通知发送。
- 普通通知仍按 Markdown 文案 + 原有链接行为发送；旧消息兼容。

## 涉及模块与数据流

- `backend/app/services/notification_channel_adapter.py`：读取 `presentation_for_notification` 与通知 `link_url`，生成渠道无关的按钮列表及本地化动作文案。
- `backend/app/tasks/notification.py`：邮件/Webhook/飞书投递在构建文案后调用转接层；邮件将按钮渲染进 HTML/文本，飞书传按钮给卡片，Webhook 传按钮变量。
- `backend/app/integrations/factory.py`、`backend/app/integrations/feishu.py`、`backend/app/core/webhook.py`：支持可选 `actions` 字段。
- `frontend/app/(platform)/app/notifications/**`、`frontend/lib/notifications/**`、`frontend/app/routes.tsx`、`frontend/app/route-contract.test.ts`：删除旧页并清理路由。

## 阶段与验证

1. 删除旧通知列表页
   - 删除页面/组件/展示模块及路由注册，更新路由契约和相关文档路径。
   - 验证：前端 typecheck/eslint、路由契约测试。
2. 外部转接层与渠道支持
   - 新增适配模块和动作数据类；邮件 HTML/文本、飞书卡片按钮、Webhook 模板变量接入。
   - 验证：适配单测（三类操作卡片、无链接回退、普通通知）、投递任务定向测试、Webhook/Feishu 集成单测。
3. 文档与回归
   - 更新变更记录与通知文档；运行相关后端/前端定向检查。

## 风险与回滚

- 外部渠道无法执行站内审批决定，转接为站内处理页面链接；不在外部消息中携带审批 token。
- 动作文案新增双语 key，需同步 backend locale catalog 与 legacy snapshot。
- 旧页删除后，遗留书签 `/app/notifications` 将 404；个人通知统一在消息中心查看，管理员仍在 `/notifications`。
- 回滚：恢复删除的前端页面/路由并移除转接层调用即可；无数据库迁移。

## 验证记录

- 前端：旧 `/app/notifications` 页面、组件、展示元数据及路由注册删除；路由契约测试、typecheck、eslint 通过。
- 后端：`tests/services/test_notification_channel_adapter.py` 新增适配单测；邮件/Webhook/飞书投递与集成测试共 111 项通过；`uv run ruff check app tests` 通过。
- 未执行：真实邮件/Webhook/飞书渠道端到端发送与浏览器回归。
