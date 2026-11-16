# 数据库引导提取：从 API lifespan 到一次性命令

## 背景与目标

`backend/app/main.py::lifespan` 目前在每个 API 进程中执行全部 schema 兼容迁移、`Tortoise.generate_schemas()`、pg_search 初始化和默认数据播种。Gunicorn 以 `-w 4` 启动时，4 个 worker 的 lifespan 并发执行同一批 DDL，实测在全新数据库上触发 PostgreSQL 死锁（`DeadlockDetectedError` → `Worker failed to boot`），API 无法启动。

目标：

- 冷启动 `gunicorn -w 4` 不再并发执行 schema 初始化。
- 初始化只允许单次、可串行化执行，并在失败时阻止依赖服务启动。
- API lifespan 只保留连接初始化、廉价校验和运行时后台任务。

## 高层设计

1. 新增 `backend/app/core/db_bootstrap.py`：把 lifespan 中现有初始化序列**按原顺序**原样搬入 `run_bootstrap_steps()`；`bootstrap_database()` 负责 Tortoise 初始化/关闭，并在 PostgreSQL 上持有会话级 advisory lock 覆盖整个序列，SQLite 使用进程内锁。
2. 新命令 `python main.py bootstrap-db`：显式一次性执行；失败非零退出。
3. `python main.py server` 在 fork Gunicorn/启动 uvicorn 之前先执行一次引导（单进程、父进程内），并提供 `--skip-bootstrap` 供已由部署 Job 引导的环境跳过。
4. API lifespan 删除全部 DDL/seed 调用，只做连接初始化、关键表存在性校验、上传存储配置校验、运行时后台任务与清理。
5. Celery worker 的进程初始化保持仅建立 ORM 连接（现状已如此）。
6. 部署：
   - Compose：新增一次性 `db-bootstrap` 服务，API/worker/sandbox-worker/beat 以 `service_completed_successfully` 依赖它；API 命令加 `--skip-bootstrap`。
   - Helm：新增 `pre-install,pre-upgrade` Job hook；失败即发布失败；API 命令加 `--skip-bootstrap`。
   - 静态 K8s：API/worker/beat/sandbox-worker 增加 `bootstrap-db` initContainer（advisory lock 串行化跨 Pod），API 命令加 `--skip-bootstrap`。

## 实施计划

### 阶段 1：引导模块与命令

- **文件**：`backend/app/core/db_bootstrap.py`（新增）、`backend/app/main.py`、`main.py`。
- **逻辑**：顺序搬运现有调用（`migrate_*`、全部 `init_*`、`generate_schemas`、pg_search、`init_db`），不改各 helper；`bootstrap_database()` 使用独立 asyncpg 连接执行 `pg_advisory_lock`/`pg_advisory_unlock`，连接关闭即释放；SQLite 走进程内 `asyncio.Lock`。
- **验证**：`python main.py bootstrap-db` 在隔离库上成功；重复执行幂等；并发执行串行；数据库不可达时非零退出。

### 阶段 2：API 启动瘦身

- **文件**：`backend/app/main.py`。
- **逻辑**：lifespan 仅保留 `Tortoise.init`、`validate_runtime_schema()`（关键表 `SELECT 1 ... LIMIT 0`，缺表时提示先运行 `bootstrap-db` 并失败）、`validate_upload_storage_config()`、observability/清理/实例上报/协作运行时任务与关闭逻辑。
- **验证**：迁移完成的库上 API 启动日志不再出现 `init_*`/`generate_schemas`；未引导的空库上 API 以明确错误快速失败。

### 阶段 3：部署编排

- **文件**：`deploy/docker-compose.yml`、`deploy/helm/clouisle/templates/bootstrap-job.yaml`（新增）、`deploy/helm/clouisle/values.yaml`、`deploy/k8s/clouisle.yaml`、部署文档。
- **逻辑**：见高层设计第 6 条；Job 使用与 API 相同的镜像、env 与 secret，命令为 `python main.py bootstrap-db`。
- **验证**：`docker compose config` 依赖关系正确；`helm template` 渲染出 hook Job 且 API 命令含 `--skip-bootstrap`；静态 K8s YAML 可解析。

### 阶段 4：回归与验收

- **文件**：`backend/tests/core/test_db_bootstrap.py`（新增）、相关文档与 changelog。
- **验证**：
  1. 全新空库 → `bootstrap-db` → `python main.py server --no-reload -w 4` 健康检查通过，4 个 worker 均启动。
  2. 现有库快照 → 引导不丢数据，API 正常；重复引导无副作用。
  3. 两个引导进程并发启动，第二个等待第一个完成后才开始（日志时间与 advisory lock 证据）。
  4. 强制引导失败（错误 DSN）→ 命令非零退出，且 Compose/Helm 依赖不会放行 API。
  5. API 启动日志与代码不再执行 DDL/seed。

## 验证结果

在隔离 PostgreSQL（`127.0.0.1:55439`）与隔离 Redis 上执行：

1. **空库引导**：全新数据库执行 `python main.py bootstrap-db` 成功（约 4s）；生成 99 张表、101 条权限（含 `*`）、5 个系统角色、121 条站点设置。随后 `server --no-reload -w 2` 健康检查返回 `{"status":"healthy"}`。
2. **现有库**：已迁移库重复引导约 3.3s，退出 0，用户等数据保持不变（20 用户、5 角色）。
3. **并发串行**：两个引导进程同时启动；A 于 `22:59:16.746` 完成，B 在 `22:59:16.747` 才获得锁并开始，两者均退出 0，无死锁。
4. **失败门禁**：不可达 DSN 下 `bootstrap-db` 退出码 1；未引导库上 API worker 启动失败并输出 `Required table "users" is missing... Run python main.py bootstrap-db`，Gunicorn 进程退出码 3（此前会被吞成 0）。
5. **启动瘦身**：`-w 4` 冷启动日志显示引导只在 Gunicorn 之前执行一次；`Starting gunicorn` 之后仅出现 worker boot，没有 `init_*`/`generate_schemas` 日志；4 个 worker 全部启动，健康检查通过。

验证中发现并修复的两个既有问题：

- 全新库播种时 `Permission.get(code="*")` 缺行，导致 Super Admin 创建后中断，站点设置等默认数据缺失。改为 `get_or_create` 通配权限。
- `start_server` 忽略 Gunicorn 退出码，worker 启动失败时进程仍以 0 退出，部署门禁形同虚设。改为向上传递退出码。

回归：`tests/core`、`test_main_dependency_boundaries.py`、`tests/collab`、提及投递与票证测试共 **340 项通过**；Ruff 无问题；`docker compose config`、`helm template`、静态 K8s YAML 解析均通过。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 搬运顺序变化导致迁移语义改变 | 严格保持原顺序逐条搬运，不重排、不合并 try/except 语义 |
| 已有部署未运行 bootstrap 就启动 API | `server` 默认在 fork 前引导；Job 环境显式 `--skip-bootstrap`；lifespan 校验缺表时失败并提示命令 |
| 多 Pod 同时引导 | 会话级 advisory lock 串行化；锁随连接关闭自动释放 |
| 破坏性迁移与滚动发布冲突 | 本次不新增破坏性操作；现有 `drop_*` 行为保持，回滚要求见技能文档 |
| 本地开发体验退化 | 开发模式 `server` 同样先引导；`bootstrap-db` 可单独调用 |
