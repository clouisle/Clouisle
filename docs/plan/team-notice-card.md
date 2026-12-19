# 团队通知卡片与团队切换

## 目标与验收标准

- 带团队上下文的系统通知（团队成员加入/移除、角色/所有权变更、团队模型授权/撤销、Agent 上下线、工作流与知识库团队通知、后台团队通知等）以卡片展示，不再展示为普通 Markdown 气泡。
- 卡片顶部显示可点击团队标签：点击后在 `TeamProvider` 中切换当前团队并提示成功；当前团队显示勾选且不重复切换；用户已不在该团队时显示不可点击提示。
- 卡片结构：事件图标、团队标签、团队动态徽标、标题、Markdown 正文；旧消息缺少 `payload.title`/`payload.body` 时从 `**标题**\n\n正文` 兼容解析。
- 操作卡片（工作流暂停、工具审批、文档提及）保持 `action` 优先级；用户发送消息不能伪造团队卡片。
- 无团队名或非系统消息继续按 Markdown 渲染；无团队上下文的普通系统通知保持原行为。

## 涉及模块与数据流

- `backend/app/services/im_message_presentation.py`：新增 `kind=card / card_type=team_notice`；团队上下文由调用方传入，`action` 映射优先。
- `backend/app/services/im_system_bridge.py`：有 `team_id + team_name` 时输出团队卡片展示协议，payload 增加 `title`/`body`/`team_id`/`team_name`，仍生成会话预览用的 Markdown `content`。
- `frontend/lib/im/message-presentation.ts`：解析 `card/team_notice`；兼容旧消息（含此前 `markdown` 但带团队上下文的记录）；提供 `teamNoticeContext` / `teamNoticeText`。
- `frontend/components/im/team-notification-card.tsx`：卡片渲染、事件图标、团队切换按钮、不可用/当前团队状态。
- `frontend/components/im/chat-window.tsx`：按解析结果渲染团队卡片，给卡片分配更合适的宽度。
- `frontend/i18n/{en,zh}/notifications.json`：团队卡片文案。

## 验证

- 后端：桥接/展示映射单测（团队事件→`team_notice`、有团队上下文仍优先 `action`、默认 Markdown）；相关定向测试 101 项通过；`uv run ruff check app tests` 与 i18n 快照检查通过。
- 前端：`bun run typecheck` 通过；展示解析测试 13 项、消息中心测试 27 项（含 ChatWindow 团队卡片渲染与点击切换）、团队卡片组件测试 3 项（覆盖当前团队不可点击与图标回退）通过；改动文件 eslint 通过；i18n lint/check 通过。
- 未执行真实浏览器视觉回归；卡片布局基于 Tailwind/现有卡片样式实现。

## 风险与回滚

- 旧消息靠 `data.team_id/team_name` 推断团队卡片；缺少团队信息时回退 Markdown，不影响阅读。
- 团队切换只调用已有 `setCurrentTeam`（更新全局状态与 localStorage），不改路由、不关闭消息中心。
- 无数据库迁移；回滚仅需恢复前后端版本，消息仍按 Markdown 兼容展示。
