# 消息中心独立页面

## 目标与验收标准

- 新增独立路由 `/app/messages`，把原消息中心弹窗中的会话列表、ChatWindow、搜索、新建私信、团队通知卡片、审批操作与会话切换行为完整迁入页面；页面不沿用平台 layout header，不显示消息中心标题行与外层边框/阴影，整页只保留左侧会话树与右侧聊天内容两栏。
- 顶栏铃铛、桌面通知点击、工作流编辑器和协屿的 `MessageCenterLauncher` 均跳转 `/app/messages`。
- 文档提及/打开会话事件通过 `?conversation=<id>` 驱动页面选中对应会话；加载后清理查询参数；页面内再次收到事件可更新到新的目标会话。
- 移除已无调用方的 `MessageCenterDialog`，保留 `MessageCenterContent` 作为页面主内容组件。
- 消息中心页面使用内部双栏滚动，不产生整页滚动条；平台布局对 `/app/messages` 直接渲染全屏内容，不挂载 `PlatformHeader`、密码横幅等页面外壳。
- 聊天输入区为整块圆角背景，多行自适应高度，附件按钮与圆形上箭头发送按钮位于右下角。

## 涉及模块与数据流

- `frontend/components/im/message-center-content.tsx`：由弹窗逻辑提取出的页面内容组件（状态、SSE、会话切换、新建私信、文档提及跳转）。
- `frontend/app/(platform)/app/messages/page.tsx`：独立页面，加载当前用户、读取 `?conversation=` 深链并渲染内容组件。
- `frontend/components/layout/platform-header.tsx`、`frontend/components/im/message-center-launcher.tsx`：入口改为 `router.push` 页面路由；打开会话事件携带 conversation id。
- `frontend/hooks/use-open-conversation.ts`：事件回调直接接收 conversation id，不再维护弹窗 pending 状态。
- `frontend/app/routes.tsx`、`route-contract.test.ts`、`platform/layout.tsx`：路由注册、路由契约与页面滚动策略。

## 验证

- 页面路由契约测试通过；新页面测试通过（用户加载、深链参数传递、清理查询参数、后续 query 变化）；内容组件既有 27 项测试通过。
- 顶栏测试 17 项、启动器测试 1 项、打开会话 hook 测试 4 项通过；`typecheck` 与改动文件 eslint 通过。
- 未执行真实浏览器交互回归。

## 风险与回滚

- 直接访问旧书签或未登录访问仍由路由/AuthGuard 处理；`/app/messages` 不需要团队切换即可查看个人通知。
- 深链 `?conversation=` 仅在页面挂载时消费，选中后 replace 清理，避免刷新反复定位；页面内事件可重新设置。
- 回滚可恢复 `MessageCenterDialog` 及 header/launcher 的弹窗调用；无后端数据库变更。
