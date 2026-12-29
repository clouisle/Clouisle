# Colsland Bot 平台工具审查修复

- 状态：已完成（2026-12-29；保留 1 项需 schema 变更的限制，见下）
- 基线：PR #561 分支 `feat/colsland-bot-platform-tools`（复审基线 `b0b19b9b`）
- 目标：按功能调用链修复 PR #561 复审中仍未关闭和新增的问题，保持既有权限边界、事务一致性和队列隔离，不引入额外功能。

## 验收标准

1. 复审列出的 High/Medium 项在对应调用链上修复，并有回归测试覆盖。
2. `b0b19b9b` 修复代码自身引入的回归（活动同步竞态、工具平面隔离、附件转交、模型对话框校验、GPT Image multipart、STT 语言解析等）关闭。
3. 后端与前端相关定向测试、类型检查、lint 通过；未执行全量测试。
4. 文档与部署说明和实际实现一致。

## 阶段与改动范围

1. **BotActivity 持久化与回调链**
   - 文件：`backend/app/services/bot_activity.py`、`backend/app/core/bot_activity_migration.py`、`backend/app/services/workflow/orchestrator.py`、`backend/app/tasks/workflow.py`
   - 内容：sync 钩子条件更新（CAS）、steer/cancel 竞态、batch 回调隔离、目标 Agent 预检、workflow 派发顺序、回调注入一致性、未使用迁移对象清理。
   - 验证：`backend/tests/services/test_bot_activity.py`、`backend/tests/test_workflow_task.py`、`backend/tests/services/test_branch_gate_final.py`。
2. **工具执行平面与 Coordinator 调用链**
   - 文件：`backend/app/api/v1/endpoints/chat_tools.py`、`backend/app/services/harness_runtime.py`、`backend/app/services/agent_run_worker.py`、`backend/app/services/agent_run_store.py`、`backend/app/services/colsland_bot_coordinator_tools.py`、`backend/app/api/v1/admin/endpoints/conversations.py`
   - 内容：L1/L2 工具名强制校验、`source_message_id` 透传、早退异常变量绑定、内部会话过滤、局部化文案。
   - 验证：worker/chat/coordinator 相关定向测试与 harness 测试。
3. **文档工作区工具链**
   - 文件：`backend/app/services/colsland_bot_workspace_tools.py`、`backend/app/services/colsland_bot_doc_edit.py`
   - 内容：Yjs 原子性/媒体对账/大小校验、大块分页、项目/待办字段、BlockNote 表格与内联节点转换、JSON 文档版本令牌。
   - 验证：`backend/tests/services/test_colsland_bot_workspace_tools.py`、`backend/tests/services/test_colsland_bot_doc_edit.py`。
4. **App/Asset 编写与编排工具链**
   - 文件：`backend/app/services/colsland_bot_app_authoring_tools.py`、`backend/app/services/colsland_bot_orchestration_tools.py`、`backend/app/services/colsland_bot_asset_authoring_tools.py`
   - 内容：工作流节点配置容器与绑定校验、重名校验、复制 Agent KB、tools_config schema、取消 run 停止信号、工具/Skill 权限与删除清理。
   - 验证：`test_colsland_bot_app_authoring_tools.py`、`test_colsland_bot_orchestration_tools.py`、`test_colsland_bot_asset_authoring_tools.py`。
5. **KB 与扩展/补全工具链**
   - 文件：`backend/app/services/colsland_bot_kb_manage_tools.py`、`backend/app/services/knowledge_base_access.py`、`backend/app/services/colsland_bot_extended_tools.py`、`colsland_bot_completion_tools.py`、`colsland_bot_ops_tools.py`、`colsland_bot_account_tools.py`
   - 内容：`rechunk_staging`/错误序列化、共享 KB 读取、重索引并发、文档元数据守卫、工作流版本与绑定、团队所有权/会话/记忆/成员清理、权限声明。
   - 验证：对应 `test_colsland_bot_*` 定向测试。
6. **Admin/Team/平台注册链**
   - 文件：`admin_tools.py`、`admin_crud_tools.py`、`team_tools.py`、`colsland_bot_platform_tools.py`、`colsland_bot_playbooks.py`
   - 内容：审批锚点、全局审批团队解析、UUID/Email/TeamModel 校验、角色审计、移除成员顺序、playbook 通配权限。
   - 验证：对应管理员工具定向测试。
7. **LLM 适配器链**
   - 文件：`backend/app/llm/adapters/**`、`backend/app/llm/token_counter.py`、`backend/app/models/model.py`
   - 内容：Chat 适配器 thinking/effort 参数、Responses summary/token 估算、STT languages、GPT Image multipart/remote、Azure/Google 端点、Volcengine MIME、MiniMax H3/Kling/Runway/DashScope rerank。
   - 验证：`backend/tests/llm/*` 与 admin model 相关定向测试。
8. **模型配置前后端链**
   - 文件：`frontend/app/(dashboard)/models/_components/model-dialog.tsx`（及测试）、`frontend/i18n/types/models.ts`、`backend/app/core/init_data.py`（allowlist 升级）
   - 内容：隐藏 reasoning_effort 校验、发现模型级别查找、GPT Image 尺寸/质量谓词、i18n 类型同步、allowlist 保留自定义项。
   - 验证：model dialog 测试、`test_init_data.py`、前端 typecheck/i18n lint。
9. **前端 Bot 活动 UI 链**
   - 文件：`frontend/app/colsland/bot/**`、`frontend/lib/utils/message-converter.ts`、`frontend/lib/api/colsland.ts`、`frontend/i18n/*/platform.json`
   - 内容：waiting_input 回答表单、多审批选择、行内活动卡片、linked_activity_id 映射、强制刷新竞态、活动详情状态同步、i18n。
   - 验证：`frontend/app/colsland/bot/page.test.tsx`、`frontend/lib/api/colsland.test.ts`、相关组件测试。
10. **基础设施/观测/文档链**
    - 文件：`backend/app/services/observability_v2.py`、`backend/app/services/admin_observability.py`、`deploy/**`、`docs/dev/design/app-platform/COLSLAND_BOT_SUPER_AGENT_ARCHITECTURE.md`、部署 README/NOTES
    - 内容：新队列观测、legacy 去重、架构与部署文档同步（revision、唤醒机制、队列/worker 说明、bot-worker 服务）。
    - 验证：observability 定向测试、deploy install 测试、文档链接检查。

## 风险与回滚

- 活动状态更新改为条件更新，需覆盖取消/steer 与回调投递并发；若失败保留旧行为回滚本次提交。
- 工具执行边界改动可能影响正常工具调用；仅收紧未声明调用并补测试，可按模块回滚。
- 迁移仅清理未使用的 NOTIFY 对象，需保证 rolling upgrade 幂等；本次未新增 bootstrap step，`SCHEMA_REVISION` 保持 28。

## 验证结果

- 后端定向测试：1065 passed（覆盖活动、工具平面、工作区/Yjs、App/Asset/KB/Admin/扩展工具、LLM 适配器、模型配置、观测、部署文档测试与 collab store 回归）。
- 后端 `ruff check`（全部修改/新增 Python 文件）通过；`git diff --check` 通过；Babel/legacy i18n 同步检查通过。
- 前端 `bun run typecheck` 通过；变更相关 `bun test --isolate` 5 个文件 100 passed。
- 未执行全量测试/全量覆盖率；未运行 Helm 模板渲染（环境无 helm）。
- 未修复限制：`ToolExecution.team_id` / `Tool.team_id` 为非空级联外键，无团队成员的非超管全局 Admin 角色或在空实例创建首个团队时的全局审批锚点需要 schema 迁移，当前仍返回 `tool_approval_unavailable`；已在代码中说明。Workflow 运行中的周期进度/等待同步仍只有终态钩子。
