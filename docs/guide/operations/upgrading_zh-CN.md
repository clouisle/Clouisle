# 升级 Clouisle

升级应安排维护窗口。提供的 Compose 文件引用预构建镜像且没有 `build:` 段，不保证滚动更新。生产环境应使用不可变 image tag 或 digest，不要依赖 `latest`。

## 升级前检查清单

- [ ] 备份 PostgreSQL、Qdrant 快照和上传文件；决定是否需要保留 Redis 队列状态。
- [ ] 查看发布说明中的破坏性变更和配置变更。
- [ ] 在 staging 用完全相同的 image tag 测试。
- [ ] 确认回滚 image tag/digest 和可用的备份恢复路径。
- [ ] 安排并通知维护窗口。

## Gemini 工具调用兼容性

请同时升级 API 和 worker。启动时会通过现有 schema 版本机制为消息添加可空列，保存 Gemini 响应元数据。旧版本发起的工具调用不包含 Gemini 3 继续运行所需的思考签名或服务商调用 ID；升级前完成这些运行，无法恢复时请重新发起。回滚前请完成等待提问或审批的 Gemini 运行：旧 worker 不会保留新增元数据。回滚后该可空列保留。

## Anthropic 工具调用兼容性

请同时升级 API 和 worker。旧版 Anthropic 运行可能缺少继续工具调用所需的签名思考块；升级前请完成这些运行，无法恢复时请重新发起。回滚前请完成等待提问或审批的运行：旧 worker 不会保留这些思考块。本次变更复用现有服务商元数据列。

## 微信轮询升级切换

微信有界轮询现由普通 worker 消费 `default` 队列，无需专用服务。升级前先停 Beat；若曾部署专用轮询 worker，先排空其 `wechat_poll` 队列再停止，或等待旧的 90 秒领取租约到期，由新调度器恢复。启动匹配版本 API 升级 schema，再启动普通 worker、Beat。轮询与其他任务共享 worker 槽位，不保留旧队列兼容消费者。

大规模启用前，请在 PostgreSQL 自动提交模式下执行[英文指南中的四条并发建索引语句](upgrading.md#wechat-polling-cutover)，每条语句都必须在事务外运行。索引不放入 API 启动迁移，避免大表构建超过启动超时；`IF NOT EXISTS` 不会修复无效索引，失败后须检查有效性并重新构建。

使用有代表性的数据对到期轮询和恢复查询执行 `EXPLAIN (ANALYZE, BUFFERS)`。各副本使用相同轮询参数；增加副本不会提高全局 `WECHAT_POLL_MAX_BATCHES` 上限。恢复流量前验证新消息接入、空消息行为、Agent 回复、开关启停及 worker 崩溃恢复。

## 移除工作流独立访问策略

1. 升级前先检查 `public.workflows` 是否有 `access_policy` 列。有该列时，在只读数据库会话中执行下列查询，盘点有存量策略的工作流，包括无效策略：

   ```sql
   SELECT id, team_id, name
   FROM public.workflows
   WHERE access_policy IS NOT NULL AND access_policy <> '{}'::jsonb;
   ```

2. 由工作流所有者确认现有可见性、团队权限和各入口规则是否足够。仅由旧策略拦截的角色、用户或密钥可能重新获得访问。系统不会自动将策略转换为团队规则；如果仍需依赖旧策略的限制，请推迟升级。
3. 在维护窗口统一切换前端、API 和工作流 worker。混用版本时，同一请求的授权结果可能不同，旧界面也可能调用已经下线的接口。先启动匹配版本的 API，再启动 worker。API 启动时仅给旧策略列补缺失的默认值，不删除列或修改已有值；新建库不再创建这两列。
4. 回滚时统一恢复包含 [PR #512](https://github.com/clouisle/Clouisle/pull/512) 凭据隔离的上一版本，存量策略会重新生效。如果当前数据库不含旧策略列，请先启动上一版本的 API，由其启动迁移补列，再启动旧 worker。回滚不会撤销升级后已执行的操作。

## Docker Compose 升级

在包含当前 `docker-compose.yml` 和 `.env` 的安装目录执行（安装器默认目录为 `/opt/clouisle`）。以下命令不会本地构建镜像；请先在 Compose/环境配置中替换为已发布的 `IMAGE_TAG`。

```bash
cd /opt/clouisle  # 替换为实际安装目录
git pull          # 仅源代码 checkout 需要；安装器部署可能没有 Git 仓库

# 拉取固定版本并重建服务。这是停止/重建操作，不是滚动重启。
docker compose pull
docker compose up -d --force-recreate --remove-orphans

# 验证所有服务和 API 健康检查
docker compose ps
docker compose logs --tail=50 api worker sandbox-worker beat frontend
curl --fail http://localhost:8000/api/v1/health
```

如果自行构建镜像，必须从**仓库根目录**构建，给三个镜像使用同一个不可变 release tag 并推送，然后更新 Compose 中的镜像引用，再执行 `docker compose pull`：

```bash
# 从仓库根目录执行；REGISTRY 和 IMAGE_TAG 是需替换的示例。
REGISTRY=registry.example.com/clouisle
IMAGE_TAG=vX.Y.Z
docker build -f deploy/dockerfiles/backend.Dockerfile -t "$REGISTRY/clouisle-backend:$IMAGE_TAG" .
docker build -f deploy/dockerfiles/frontend.Dockerfile -t "$REGISTRY/clouisle-frontend:$IMAGE_TAG" .
docker build -f deploy/dockerfiles/sandbox-worker.Dockerfile -t "$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG" .
docker push "$REGISTRY/clouisle-backend:$IMAGE_TAG"
docker push "$REGISTRY/clouisle-frontend:$IMAGE_TAG"
docker push "$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG"
```

## Kubernetes 升级

提供的 Kubernetes 部署包含 `api`、`worker`、`beat` 和 `frontend` Deployment，以及 `sandbox-worker` DaemonSet。微信轮询复用普通 worker，不单独部署。

若现有安装仍运行旧版 `sandbox-worker` Deployment，请先排空其任务并删除该 Deployment，再应用更新后的 manifest；不要让两个 controller 同时挂载同一沙箱本地路径。应用 `deploy/k8s/clouisle.yaml` 创建 DaemonSet 后，再执行下方镜像更新命令。

```bash
# 通用 registry/tag 示例：替换为实际值。
REGISTRY=registry.example.com/clouisle
IMAGE_TAG=vX.Y.Z
docker build -f deploy/dockerfiles/backend.Dockerfile -t "$REGISTRY/clouisle-backend:$IMAGE_TAG" .
docker build -f deploy/dockerfiles/frontend.Dockerfile -t "$REGISTRY/clouisle-frontend:$IMAGE_TAG" .
docker build -f deploy/dockerfiles/sandbox-worker.Dockerfile -t "$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG" .
docker push "$REGISTRY/clouisle-backend:$IMAGE_TAG"
docker push "$REGISTRY/clouisle-frontend:$IMAGE_TAG"
docker push "$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG"

kubectl -n clouisle set image deployment/api api="$REGISTRY/clouisle-backend:$IMAGE_TAG"
kubectl -n clouisle rollout status deployment/api

kubectl -n clouisle set image deployment/worker worker="$REGISTRY/clouisle-backend:$IMAGE_TAG"
kubectl -n clouisle set image daemonset/sandbox-worker sandbox-worker="$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG"
kubectl -n clouisle set image deployment/beat beat="$REGISTRY/clouisle-backend:$IMAGE_TAG"
kubectl -n clouisle set image deployment/frontend frontend="$REGISTRY/clouisle-frontend:$IMAGE_TAG"

kubectl -n clouisle rollout status deployment/worker
kubectl -n clouisle rollout status daemonset/sandbox-worker
kubectl -n clouisle rollout status deployment/beat
kubectl -n clouisle rollout status deployment/frontend
```

使用 Helm 时，在 values 文件中更新 backend、sandbox-worker 和 frontend tag，并带 `--namespace clouisle` 执行 `helm upgrade`；保留现有 Secret 及全部必需 key。不要执行常规 Alembic 命令：Clouisle 在 backend 启动时通过 Tortoise ORM（`init_db`）初始化/更新 schema。

## 回滚

```bash
# Compose：在当前配置中恢复上一版本 tag/digest，然后重建。
docker compose pull
docker compose up -d --force-recreate

# Kubernetes：在 clouisle 命名空间回滚每个应用 Deployment。
kubectl -n clouisle rollout undo deployment/api
kubectl -n clouisle rollout status deployment/api
kubectl -n clouisle rollout undo deployment/worker
kubectl -n clouisle rollout undo daemonset/sandbox-worker
kubectl -n clouisle rollout undo deployment/beat
kubectl -n clouisle rollout undo deployment/frontend
```

如果数据/schema 发生不兼容变更，不要在未遵循该版本发布说明恢复流程的情况下回滚应用代码。

## 升级后验证

- [ ] 所有基础设施和应用服务正常运行。
- [ ] 通过公网代理访问 `GET /api/v1/health` 成功。
- [ ] 登录、Agent 对话/流式响应、文件上传、知识库检索和工作流执行正常。
- [ ] worker、sandbox-worker、beat 日志无启动错误；beat 始终只有 1 个副本。
- [ ] 备份与监控任务仍在运行。
