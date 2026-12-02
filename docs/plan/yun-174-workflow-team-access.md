# YUN-174：移除工作流独立访问策略

状态：**实施及本地回归完成，旧页面与 Webhook 已用实际服务验收；真实 PostgreSQL 兼容性待执行**。对应 [YUN-174](https://linear.app/yunhai/issue/YUN-174) / [GitHub #517](https://github.com/clouisle/Clouisle/issues/517)。行为基线取引入策略的 [PR #512](https://github.com/clouisle/Clouisle/pull/512) 之前各入口的规则，并保留此后已有的独立保护和功能；不整体回退该 PR。

## 目标与边界

删除详情、API、日志、监控页菜单中的「权限」，以及 `/app/apps/workflow/{id}/permissions` 页面。删除 `GET/PUT /api/v1/workflows/{id}/access-policy` 和 `POST /api/v1/workflows/{id}/access-policy/evaluate`；调用方会收到 `404`，没有替代接口、页面或只读说明。工作流不再读取或执行按操作、用户、团队角色或 API Key 配置的独立策略。

平台工作流继续由 `Workflow.visibility`、现有团队规则及原路由的 RBAC 权限决定。保留 `private/team/public` 的现有语义、API Key 的独立作用域、Agent 权限页、工具审批、文件归属校验、原有运行和审计记录，以及按凭据隔离的历史；不删除数据库列或回填策略数据。

## 各入口的行为基线

| 入口 | 必须保留的检查或行为 |
| --- | --- |
| 平台详情、列表、统计和管理操作 | 保留 `check_workflow_access` 的既有规则、`workflow_read_visibility_filter`、各路由的 `require_write`、`PermissionChecker` 和 `check_team_permission`。有创建者的 `private` 在资源检查中只允许创建者（系统管理员例外），团队管理员并不自动获得访问；无创建者的旧记录回退到团队检查，写入需要团队管理员。平台侧 `team/public` 仍检查团队访问，普通非创建者不能写，`public` 不等于匿名或跨团队开放。保留路由现有 RBAC 码 `workflow:read/create/update/delete/publish/run`，不合并或重新分配。 |
| 平台运行、调试和个人历史 | 保留运行/调试自身的状态和权限检查。`/runs/mine` 的列表、详情、节点继续独立检查工作流访问、API Key 作用域和精确凭据绑定；JWT 不能看到密钥运行，同一用户的不同密钥也不能互读。保留 SSE、运行来源、编排日志原有边界。 |
| Embed 与 Webhook | Embed 的 info、上传和运行保留 API Key 作用域、已发布、Embed 开关和域名限制；Webhook 的上传和触发保留 API Key 鉴权、既有工作流关联限制、token、发布和触发类型检查。触发提交前还检查密钥所有者在平台的既有工作流访问，与 SSE 的最终校验一致，避免排队后返回无法打开的 stream；上传仍保持原规则。两个入口都保留文件与工作流、凭据的归属检查；运行继续绑定原凭据。 |
| 子工作流 | 只去掉子流程的独立策略求值。保持现有嵌套执行、错误处理、父子等待、运行来源和凭据继承。现有执行器没有单独的团队/RBAC 判定；不能把删除求值描述为给子流程加上团队门禁。 |

这里的「入口一致」指**所有入口都忽略独立策略**，不是把平台的鉴权函数强行套到 Embed、Webhook 或子工作流。若产品要求这些入口也逐一执行平台的 `visibility`/团队/RBAC 检查，落地前须另行确认；这会改变既有入口行为，不属于等价移除。Webhook 触发提交按评审决定增加了与 SSE 一致的密钥所有者工作流访问检查（见上表），其余入口未加平台门禁。

## 实施与分阶段验证

### 1. 后端解耦与数据库兼容

- 在 `backend/app/api/workflow_access.py` 保留原资源检查，去掉 `operation`、`enforce_policy`、`api_key` 参数和仅用于策略的 `workflow_team_role`。在 `backend/app/api/v1/endpoints/workflows.py` 删三条路由、Webhook 的策略调用，逐一同步发布/取消发布、删除、运行/调试和 `/runs/mine` 三处调用；仅删除传给策略的 `api_key=`，不要删独立的 Key 作用域检查和历史筛选。
- 在 `backend/app/api/v1/endpoints/embed.py` 去掉 `_get_embed_workflow` 专用于策略的 `operation`、`user` 形参，同步 info、上传、运行；端点本身用于凭据绑定、归属和审计的 `user` 保留。在 `backend/app/services/workflow/executors/subworkflow.py` 只删除子流程策略检查及其专用的凭据查询和 import，不删除子运行创建时的 `api_key_id` / `api_key_origin_unknown`、来源和等待逻辑。
- 移除 `backend/app/schemas/workflow_access.py`、`backend/app/services/workflow_access.py`，以及 `backend/app/services/audit_log.py` 快照中的策略字段，不改写历史审计。按下节处理 `backend/app/models/workflow.py` 的两处 ORM 映射及 `backend/app/main.py` 的旧加列调用；保留 `execution_history_migration` 和工具审批迁移。
- 同阶段移除求值、接口、子工作流策略专属测试（`tests/services/test_workflow_access_policy.py`、`tests/api/test_workflow_access_policy_api.py`、`tests/services/workflow/test_subworkflow_access_policy.py`，均在 `backend/` 下）。先把最后一份文件里的 `test_waiting_child_parks_the_parent_instead_of_completing_it` 迁入 `test_subworkflow_executor.py`，去掉策略夹具，保留父流程等待且不提前输出的断言。其余入口回归覆盖平台角色/可见性的允许与拒绝、缺失 RBAC、Embed 或 Webhook 各自的有效和无效请求、子运行凭据继承、历史和 SSE 的跨凭据隔离。添加三条已移除接口的路由级 `404` 及 OpenAPI 缺席断言；不能仅验证求值代码已经删除。

### 2. 前端移除

- 在 `frontend/app/(platform)/app/apps/workflow/[id]/` 下删除 `permissions/page.tsx`、`_components/access-policy-editor.tsx` 及对应测试；从详情及 `api/`、`logs/`、`monitor/` 的 `page.tsx` 去掉菜单项和专用图标。同步 `_components/workflow-routes-coverage.test.tsx`、详情/日志/监控测试中仅供该项使用的图标 mock，不影响 Agent 权限或其它入口。
- 从 `frontend/lib/api/workflows.ts` 删除策略方法和 `WorkflowAccess*` 类型，清理 `workflows.test.ts` 的专属用例；删除 `frontend/i18n/{en,zh}/workflow.json` 中的 `workflow.permissions`、`workflow.accessPolicy.*`，仅在生成类型确有相关键时同步修改。
- 验证四个页的菜单不含「权限」，其它菜单、编辑器、API、日志和监控照常加载。用构建产物确认路由未生成；实际路由验收以已登录访问旧 URL 返回 `404` 为准。浏览器或服务验证须另获许可，不用静态结果代替。

### 3. 文档、发布说明与验收

- 移除 `docs/dev/design/app-platform/WORKFLOW_ACCESS_POLICY_SPEC.md` 和两个设计索引中的引用，以及 `docs/guide/api-reference/endpoints/workflows.md` 的策略章节。给 `docs/guide/CHANGELOG.md` 与 `docs/guide/CHANGELOG_zh-CN.md` 新增移除条目，保留 #512 的历史条目；说明旧接口 `404`、无替代、现有策略被忽略，以及授权可能变宽。调用方需要停止读写/预览独立策略，不能把 `404` 当作暂时失败而重试。
- 全仓检查 `access_policy`、`WorkflowAccessPolicy`、`ensure_workflow_operation`、`access-policy`、`accessPolicy`：生产鉴权、前端/API 客户端及现行 API 参考应无残留；仅允许计划、历史/发布说明、数据库兼容代码/说明及有意验证旧路由或旧库的测试引用。搜索不能替代入口和数据库功能验证。

## 数据库、上线和回滚

- 旧启动迁移给已有 `workflows` 表加 `JSONB NOT NULL DEFAULT '{}'::jsonb` 和 `INTEGER NOT NULL DEFAULT 1`，但**首次建库并不保证已有数据库默认值**：表不存在时旧迁移跳过，随后 `Tortoise.generate_schemas()` 建表。已用项目锁定的 Tortoise 1.1.7、同样的字段声明验证：`default=dict` / `default=1` 不会生成 PostgreSQL 的 `DEFAULT`。这类旧库在移除 ORM 映射后可能无法新建工作流，不能只靠 SQLite 或新库测试。
- 已用 `backend/app/core/init_data.py` 中幂等的 PostgreSQL 兼容迁移替代旧加列逻辑，由 `backend/app/main.py` 在生成 schema、对外服务前调用。使用事务、启动锁和锁超时；只给**已经存在且缺少数据库默认值**的列补默认值，不新建列、不改已有行，也不覆盖已有默认值。若检查或修复失败，不开始接流量。上线前仍须在隔离 PostgreSQL 上验证新库、旧列有/无默认值及只有一列有默认值的情况：新版可新建工作流、旧策略原样保留、重复启动无额外变更，再演练旧版读取旧数据。
- 发布前由运维只读盘点有策略列的库中 `access_policy IS NOT NULL AND access_policy <> '{}'::jsonb` 的工作流，包含无法解析的旧策略；由资源所有者确认原受限的角色、用户或 Key 恢复既有入口权限是否可接受。需要保留这类限制的部署暂不切换，不自动转换为新的团队配置。协调前端、API 和执行子流程的 worker 一起切换：混跑时同一请求可能随版本得到不同结果，旧 UI 也可能遇到已移除接口。
- 回滚时协调切回含 #512 凭据隔离的上一版本。已有列和数据未删除，旧策略会重新生效；由新版首次建库的环境，先让旧版 API 的启动迁移补列，再启动旧 worker。回滚不撤销切换窗口内已经执行的操作。物理删列是另一个运维任务；仅在回滚窗口结束、有备份且明确获批后另议，本 issue 不执行。

## 验证命令

在 `backend/` 执行，默认不连接 PostgreSQL：

```bash
env -u WORKFLOW_POLICY_TEST_DATABASE_URL uv run pytest --no-cov \
  tests/api/test_workflows.py tests/api/test_scoped_rbac_access.py \
  tests/api/test_workflow_run_history_isolation.py \
  tests/api/test_embed_workflow_info.py tests/api/test_embed_workflow_file_upload.py \
  tests/api/test_embed_residual_matrix_issue255.py \
  tests/api/test_workflow_endpoint_residuals_issue255.py \
  tests/api/test_workflow_execution_endpoints_issue255.py \
  tests/api/test_workflow_lifecycle_remaining.py \
  tests/services/workflow/test_subworkflow_executor.py \
  tests/services/workflow/test_subworkflow_executor_issue255.py \
  tests/core/test_retired_workflow_policy_defaults.py
uv run ruff check .
uv run ruff format --check .
env -u WORKFLOW_POLICY_TEST_DATABASE_URL uv run pytest
uv run python scripts/check_coverage.py
```

真实实例测试须事先取得许可。仅在 `WORKFLOW_POLICY_TEST_DATABASE_URL` 指向专用、可丢弃且未创建 `public.workflows` 的 PostgreSQL 数据库时，在 `backend/` 运行：

```bash
uv run pytest --no-cov tests/core/test_retired_workflow_policy_defaults.py \
  -k postgres_workflow_insert_and_rollback_compatibility
```

在 `frontend/` 执行。覆盖率清单依赖全量 LCOV；如果当前目录有旧开发路由产物，在干净目录构建，不改动正在运行的开发服务：

```bash
bun run lint
bun run i18n:lint
bun run i18n:check
bun run test './app/(platform)/app/apps/workflow' lib/api/workflows.test.ts
bun run test:coverage
bun run coverage:check
bun run build # 同时检查 TypeScript；检查 .next/app-path-routes-manifest.json
```

## 验证记录

- 后端聚焦回归：230 项通过。确认旧策略接口返回 `404` 且不在 OpenAPI 中，旧策略不再影响执行，平台权限、入口校验、运行凭据隔离和子工作流等待行为保留。
- 后端全量：11,821 项通过，9 项跳过（含 4 项真实 PostgreSQL 用例）；行覆盖率 96.75%，分支覆盖率 95.10%，均达到 95% 门槛。Ruff lint、格式和 i18n 检查通过。
- 数据库兼容：SQLite 新库 ORM 写入、PostgreSQL 默认值 DDL 模拟检查共 4 项通过。真实 PostgreSQL 的新表、旧列无默认值、部分有默认值、全部有默认值四个用例已编写，未连接实例执行；上线前须在可丢弃的 PostgreSQL 数据库验证，不得对部署库运行这些测试。
- 前端聚焦用例 360 项通过，确认四处菜单不再显示权限项。全量用例 3,392 项通过，函数覆盖率 95.37%、行覆盖率 97.79%，603 个应统计文件全部进入 LCOV。ESLint（0 错误、9 条现有警告）和两项 i18n 检查通过。
- 隔离目录中的 Next.js 生产构建和 TypeScript 检查通过；路由清单保留编辑器、API、日志和监控，没有旧权限页。
- 实际服务验收（隔离 QA 数据库 `clouisle_yun174_qa`，本机后端与前端）：浏览器登录超级管理员后，编排、访问 API、日志、监控四个菜单均不含「权限」；登录态访问 `/app/apps/workflow/{id}/permissions` 显示 404 页；访问策略的 GET/PUT 与 evaluate 接口均返回 `404`，且不在 OpenAPI 中。Webhook 使用所有者 API Key 触发返回 `200`，返回的 SSE 地址可正常建立（`200`）；使用无团队权限用户的 API Key 触发返回 `403` 且未创建运行（运行总数前后不变），该用户的密钥读取他人运行仍按凭据隔离返回 `404`。真实 PostgreSQL 兼容性仍未连接实例执行。
