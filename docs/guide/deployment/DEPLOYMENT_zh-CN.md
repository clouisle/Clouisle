# 部署指南

本指南介绍如何在生产环境中使用 **Docker Compose** 或 **Kubernetes** 部署 Clouisle。

---

## 目录

- [架构总览](#架构总览)
- [前置要求](#前置要求)
- [构建镜像](#构建镜像)
- [Docker Compose 部署](#docker-compose-部署)
  - [快速开始](#快速开始)
  - [配置说明](#配置说明)
  - [卷挂载](#卷挂载)
  - [端口映射](#端口映射)
  - [自定义域名与 HTTPS](#自定义域名与-https)
  - [扩缩容](#扩缩容)
  - [运维操作](#运维操作)
- [Kubernetes 部署](#kubernetes-部署)
  - [快速开始（K8s）](#快速开始k8s)
  - [清单结构](#清单结构)
  - [Secrets 配置](#secrets-配置)
  - [持久化存储](#持久化存储)
  - [Ingress 与 TLS](#ingress-与-tls)
  - [扩缩容（K8s）](#扩缩容k8s)
  - [运维操作（K8s）](#运维操作k8s)
- [环境变量参考](#环境变量参考)
- [请求流与代理架构](#请求流与代理架构)
- [备份与恢复](#备份与恢复)
- [升级](#升级)
- [安全检查清单](#安全检查清单)
- [故障排查](#故障排查)

---

## 架构总览

Clouisle 使用 **3 个 Docker 镜像**，运行为 **5 个应用服务** + **3 个基础设施服务**：

```
                         ┌─────────────────────────────────────────────┐
                         │              Frontend Container             │
  Browser ──────────────►│  Next.js standalone (node server.js, :3000) │
                         │    └── /api/*  ──► Next rewrites → api:8000 │
                         └──────────────────┬──────────────────────────┘
                                            │
                         ┌──────────────────▼──────────────────────────┐
                         │             Backend Container               │
                         │  Gunicorn + UvicornWorker (:8000)           │
                         │    └── FastAPI application                  │
                         └──────┬──────────┬───────────────────────────┘
                                │          │
              ┌─────────────────┤          ├─────────────────┐
              ▼                 ▼          ▼                 ▼
         PostgreSQL          Redis      Qdrant         Celery Worker
           (:5432)          (:6379)    (:6333)         (background)
                                                       Celery Beat
                                                       (scheduler)
```

frontend 容器直接运行 Next.js standalone 服务（`node server.js`，端口 3000），**不包含 Nginx**；API 请求通过 Next.js rewrites（`/api/:path*`）转发到后端。`deploy/nginx/default.conf` 是可选的外部 Nginx 示例，不属于前端镜像。

| 镜像 | 服务 | 说明 |
|------|------|------|
| `clouisle-backend` | api, worker, beat, db-bootstrap | Python 3.13：API 服务、Celery worker、Celery beat、一次性 schema 引导 |
| `clouisle-sandbox-worker` | sandbox-worker | 沙箱任务执行和产物上传 |
| `clouisle-frontend` | frontend | Next.js standalone（SSR） |

后端镜像被 3 个服务复用，沙箱使用独立镜像，通过启动命令区分：

| 服务 | 命令 | 副本数 |
|------|------|--------|
| db-bootstrap | `python main.py bootstrap-db` | 每次部署执行一次 |
| api | `python main.py server -H 0.0.0.0 -w 4 --no-reload --skip-bootstrap` | 1+ |
| worker | `python main.py worker -c 4 -Q default,agent,knowledge,workflow` | 1+ |
| sandbox-worker | `python main.py sandbox-worker -c ${SANDBOX_WORKER_CONCURRENCY:-1}` | 1+ |
| beat | `python main.py beat` | **必须为 1** |

> **重要**：启动 API 前必须先执行一次 `bootstrap-db`。它负责 schema 兼容迁移、建表和默认数据播种；完成后所有 API/worker 进程启动时不再执行 DDL。多 Pod 并发执行会在 PostgreSQL advisory lock 上串行等待。`python main.py server` 在 fork Gunicorn 之前也会自动执行一次，除非传入 `--skip-bootstrap`。

> **重要**：beat 服务必须始终保持 1 个副本。运行多个 beat 会导致定时任务重复执行。

Sandbox Worker 消费共享 `sandbox` 队列及每个 Worker 的专属会话队列。首个会话任务会等待就绪 Worker、在其上准备工作区，并将 worker/instance/node/storage/workspace 绑定持久化到 Redis；后续会话任务继续投递到该 Worker 的队列；无状态任务仍使用共享队列。未设置时，`SANDBOX_WORKER_ID` 会在每块 Worker 磁盘上生成并持久化，`SANDBOX_NODE_ID` 默认取 hostname。每个独立本地文件系统都必须有唯一磁盘身份，每台主机都应设置唯一 node ID；不要让副本共用 Worker ID 或物理工作区。工作区、检查点、身份、锁和缓存应保存在同一块持久化本地磁盘上。同盘上的受监督进程重启后可恢复最近一次已提交检查点。若原磁盘在有界恢复期内仍不可用，运行时可将会话重置到另一个就绪 Worker 上已准备好的工作区，并返回 `WORKSPACE_RESET`；未检查点状态会丢失，过时代次任务不会自动重放。增加 Worker 会提升新会话容量，但通常不会迁移已有会话。

---

## 前置要求

| 要求 | 最低配置 | 推荐配置 |
|------|----------|----------|
| Docker | 24.0+ | 最新版 |
| Docker Compose | v2.20+ | 最新版 |
| Kubernetes（如使用 K8s） | 1.25+ | 1.28+ |
| 内存 | 4 GB | 8 GB+ |
| 磁盘 | 20 GB | 50 GB+ |
| CPU | 2 核 | 4 核+ |

---

## 构建镜像

所有命令都在**项目根目录**执行：

```bash
# Backend image (shared by api, worker, beat services)
docker build -f deploy/dockerfiles/backend.Dockerfile -t clouisle-backend:latest .

# Sandbox worker image
docker build -f deploy/dockerfiles/sandbox-worker.Dockerfile -t clouisle-sandbox-worker:latest .

# Frontend image (Next.js standalone)
docker build -f deploy/dockerfiles/frontend.Dockerfile -t clouisle-frontend:latest .
```

私有镜像仓库示例：

```bash
docker tag clouisle-backend:latest registry.example.com/clouisle/clouisle-backend:latest
docker tag clouisle-sandbox-worker:latest registry.example.com/clouisle/clouisle-sandbox-worker:latest
docker tag clouisle-frontend:latest registry.example.com/clouisle/clouisle-frontend:latest
docker push registry.example.com/clouisle/clouisle-backend:latest
docker push registry.example.com/clouisle/clouisle-sandbox-worker:latest
docker push registry.example.com/clouisle/clouisle-frontend:latest
```

---

## Kubernetes Helm 部署

Kubernetes 推荐使用 Helm 部署：

```bash
# 仅用于 lint：此占位令牌只用于满足 chart 的必填校验，不会部署服务。
helm lint deploy/helm/clouisle \
  --set-string secrets.values.INTERNAL_API_TOKEN=lint-only-token

# 仅用于演示。不要直接暴露此安装；生产环境请设置全部密钥，或使用已有 Secret。
helm upgrade --install clouisle deploy/helm/clouisle \
  --namespace clouisle \
  --create-namespace \
  --set-string secrets.values.SECRET_KEY="$(openssl rand -hex 32)" \
  --set-string secrets.values.POSTGRES_PASSWORD="$(openssl rand -hex 16)" \
  --set-string secrets.values.REDIS_PASSWORD="$(openssl rand -hex 16)" \
  --set-string secrets.values.QDRANT_API_KEY="$(openssl rand -hex 16)" \
  --set-string secrets.values.INTERNAL_API_TOKEN="$(openssl rand -hex 32)"
```

生产环境建议先创建 `clouisle-secret`，再使用生产 values：
```bash
kubectl create namespace clouisle
kubectl -n clouisle create secret generic clouisle-secret \
  --from-literal=SECRET_KEY='replace-with-strong-random-key' \
  --from-literal=POSTGRES_PASSWORD='replace-with-postgres-password' \
  --from-literal=REDIS_PASSWORD='replace-with-redis-password' \
  --from-literal=QDRANT_API_KEY='replace-with-qdrant-api-key' \
  --from-literal=SANDBOX_ARTIFACT_UPLOAD_API_KEY='replace-with-sandbox-artifact-key' \
  --from-literal=INTERNAL_API_TOKEN="$(openssl rand -base64 32)"
```


```bash
helm upgrade --install clouisle deploy/helm/clouisle \
  --namespace clouisle \
  --create-namespace \
  -f deploy/helm/clouisle/values-production.yaml
```

单文件 manifest 仍保留在 `deploy/k8s/clouisle.yaml`，用于 fallback 或调试。

## Docker Compose 部署

### 快速开始

在任意目录运行交互式安装脚本：

```bash
curl -fsSL https://raw.githubusercontent.com/clouisle/Clouisle/main/deploy/install.sh | bash
```

根据提示选择单机 Docker Compose、Kubernetes Helm，或 Kubernetes 单文件 manifest（仅生成）。Docker 模式会交互式询问安装目录，默认为 `/opt/clouisle`，随后自动生成强随机密钥、下载当前 Compose 文件、拉取镜像并启动服务。Helm 模式会引导配置命名空间、Ingress、共享存储和可选的镜像拉取 Secret。单文件 manifest 模式默认在当前目录生成权限为 `0600` 的 `./clouisle-k8s.yaml`（可通过 `CLOUISLE_K8S_MANIFEST` 指定路径），不会自动应用；请先审阅文件，再运行 `kubectl apply -f ./clouisle-k8s.yaml`。

如需非交互式安装 Docker Compose：

```bash
curl -fsSL https://raw.githubusercontent.com/clouisle/Clouisle/main/deploy/install.sh | \
  CLOUISLE_DEPLOYMENT=docker CLOUISLE_YES=1 bash
```

### 配置说明

Docker 安装会把生成的配置保存在 `<安装目录>/.env`（默认为 `/opt/clouisle/.env`）。对外开放前请检查该文件。以下变量为空时会自动生成：

| 变量 | 原因 | 示例 |
|------|------|------|
| `SECRET_KEY` | JWT 签名密钥，默认值不安全 | `openssl rand -base64 32` |
| `POSTGRES_PASSWORD` | 数据库访问密码 | `openssl rand -base64 16` |
| `REDIS_PASSWORD` | 缓存/队列访问密码 | `openssl rand -base64 16` |
| `QDRANT_API_KEY` | 向量数据库访问密钥 | `openssl rand -base64 16` |
| `SANDBOX_ARTIFACT_UPLOAD_API_KEY` | 沙箱产物上传的可选 API Key 认证 | `openssl rand -base64 32` |
| `INTERNAL_API_TOKEN` | worker 到 API 上传网关的认证令牌 | `openssl rand -base64 32` |

以下 URL 与安全变量需要按生产环境配置：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `API_BASE_URL` | `http://localhost:8000` | 服务端文件解析和沙箱产物链接使用的内部 API 地址；不要填写公网域名。 |
| `PUBLIC_API_URL` | *(empty)* | 浏览器可见的公网 API origin，用于绝对 API/文件 URL。 |
| `FRONTEND_URL` | `http://localhost:3000` | 前端公网 origin，用于 SSO 重定向 URI。生产环境请设置为实际域名。 |
| `BACKEND_CORS_ORIGINS` | `http://localhost:3000` | 精确的允许 CORS origin 列表，不要使用 `*`。 |

> **说明**：`POSTGRES_SERVER`、`REDIS_HOST`、`QDRANT_URL` 会在 `docker-compose.yml` 的 `environment` 中被覆盖为 Docker 服务名（`db`、`redis`、`qdrant`）。无需在 `.env` 里修改它们。

### 沙箱文件系统隔离

Sandbox Worker 镜像已安装 Bubblewrap，并默认启用任务级文件系统隔离：

```bash
SANDBOX_FILESYSTEM_ISOLATION_ENABLED=true
SANDBOX_FILESYSTEM_ISOLATION_BINARY=/usr/bin/bwrap
```

生产环境应保持这两个配置。每个任务只会将当前任务/会话目录挂载到 `/workspace`，不会向任务命名空间挂载其他会话或 `/app/uploads`。

Bubblewrap 需要 namespace/mount 系统调用。项目提供的 sandbox-worker 以 root 运行：`CAP_SYS_ADMIN` 和 `CAP_SETFCAP` 用于命名空间设置，`CAP_NET_ADMIN` 供可信出网代理在每个隔离任务网络命名空间内启用 loopback。Compose 和 Helm 会丢弃运行时默认 capabilities，保持 `no-new-privileges`，并只对 worker 设置 `seccomp=unconfined`。除非替换为允许必要系统调用的 Localhost seccomp profile，否则不要删除该配置。

特权 Worker 直接创建 Bubblewrap 用户命名空间，因此项目提供的部署即使宿主限制非特权用户命名空间（如 Ubuntu 23.10+ 的 `kernel.apparmor_restrict_unprivileged_userns=1`、Debian 的 `kernel.unprivileged_userns_clone=0`）也能正常工作——**无需修改宿主 sysctl**。自定义部署若保持 Worker 非 root，则需要在节点级别允许非特权用户命名空间（见 [代码沙箱 → 宿主内核要求](../concepts/code-sandbox_zh-CN.md#宿主内核要求)）；否则所有沙箱任务都会失败，报错为 `bwrap: No permissions to create new namespace, likely because the kernel does not allow non-privileged user namespaces.`

### 用户命名空间重映射（加固）

沙箱任务运行在全新的 Bubblewrap 用户+挂载命名空间内，无法直接触及 Worker 容器的 capabilities。但如果任务成功逃出 Bubblewrap（bwrap 或内核漏洞），落点就是容器内 root，并拥有 `CAP_SYS_ADMIN`、`CAP_SETFCAP` 和 `CAP_NET_ADMIN`。默认 Docker daemon 下，`CAP_SYS_ADMIN` 属于宿主初始用户命名空间，经典逃逸链（cgroup `release_agent`、重挂 `/proc` 写入 `kernel.core_pattern`、sysctl 写入）在原理上可达；`CAP_NET_ADMIN` 则限制在 Worker 容器的网络命名空间。

**Docker daemon 用户命名空间重映射**可以收敛宿主 userns 风险：`CAP_SYS_ADMIN` 只作用于容器的嵌套 userns，上述宿主逃逸链不再可用。`CAP_NET_ADMIN` 仍限制在 Worker 容器的网络命名空间内。沙箱 Worker 仍能在重映射后的命名空间内创建 Bubblewrap userns，沙箱功能不受影响。

在 Docker 宿主的 `/etc/docker/daemon.json` 启用并重启 daemon：

```json
{
  "userns-remap": "default"
}
```

```bash
systemctl restart docker
```

`default` 使用 `dockremap` 用户及 `/etc/subuid`、`/etc/subgid` 中的子 uid/gid 范围（多数发行版 Docker 会自动创建）。验证 daemon 已重映射、容器 root 对应映射后的非零宿主 uid：

```bash
docker info | grep -i userns          # 期望 "userns: remap"（而非 "host"）
docker run --rm alpine cat /proc/self/uid_map   # 期望 "0 100000 65536" 样式映射，而非 "0 0 4294967295"
```

对本次部署的影响：

- **只有命名卷**——项目 Compose 全部使用命名卷（`postgres_data`、`redis_data`、`qdrant_data`、`uploads_data`），无宿主 bind mount。Docker 会在首次使用时自动将命名卷属主改为重映射 uid 范围。**启用前已存在**的卷需手动重设一次属主，例如：
  ```bash
  docker run --rm -v uploads_data:/v -v postgres_data:/p alpine sh -c \
    'chown -R 100000:100000 /v /p'
  ```
  （uid 以 `docker info` 显示的实际重映射范围为准）。
- **daemon 上所有容器都会被重映射**（daemon 级设置）。需要看到宿主 uid 的服务可按容器用 `userns_mode: "host"` 退出重映射；Clouisle 提供的服务均不需要。
- 启用后重启全部服务（`docker compose up -d`），确保每个容器都运行在重映射的 userns 内。

Kubernetes 不适用 daemon 级重映射：需节点级用户命名空间支持（containerd + Kubernetes `UserNamespaces` 特性，1.31+）才能在支持的集群达到同等收敛；否则依赖 NetworkPolicy 限制沙箱出网、及时升级 Bubblewrap 并关注其 CVE。

### 卷挂载

Docker Compose 使用命名卷持久化数据：

| 卷 | 容器路径 | 用途 | 数据丢失影响 |
|----|----------|------|--------------|
| `postgres_data` | `/var/lib/postgresql/data` | 数据库文件 | **全部数据丢失** |
| `redis_data` | `/data` | 缓存与 Celery broker 状态 | 队列丢失，可恢复 |
| `qdrant_data` | `/qdrant/storage` | 向量嵌入数据 | 需重建知识库索引 |
| `uploads_data` | `/app/uploads` | 用户上传文件 | 上传文档丢失 |

如需使用主机路径挂载（便于备份），可替换为：

```yaml
# In docker-compose.yml, replace:
volumes:
  postgres_data:

# With:
volumes:
  postgres_data:
    driver: local
    driver_opts:
      type: none
      o: bind
      device: /data/clouisle/postgres
```

或者直接在服务中指定：

```yaml
volumes:
  - /data/clouisle/postgres:/var/lib/postgresql/data
  - /data/clouisle/uploads:/app/uploads
```

> **重要**：`uploads_data` 卷**仅**由 `api` 服务挂载。`worker` 与 `sandbox-worker` 服务没有 uploads 卷；它们通过带认证的内部上传网关访问上传文件（`UPLOAD_STORAGE_MODE=remote`、`API_INTERNAL_BASE_URL` + `INTERNAL_API_TOKEN`，端点为 `/internal/uploads/`）。

### 端口映射

默认暴露端口：

| 服务 | 主机端口 | 容器端口 | 用途 |
|------|----------|----------|------|
| frontend | 3000 | 3000 | Web UI（Next.js standalone） |
| backend | 8000 | 8000 | API（Gunicorn） |
| db | 5432 | 5432 | PostgreSQL |
| redis | 6379 | 6379 | Redis |
| qdrant | 6333 | 6333 | Qdrant |

**生产环境**建议仅暴露 frontend 端口，并放在反向代理后。请移除或注释基础设施端口：

```yaml
# In docker-compose.yml, remove these lines for production:
  db:
    ports:
      - "5432:5432"    # Remove — no external DB access needed
  redis:
    ports:
      - "6379:6379"    # Remove
  qdrant:
    ports:
      - "6333:6333"    # Remove
  api:
    ports:
      - "8000:8000"    # Remove — frontend Next rewrites proxy API requests
```

### 自定义域名与 HTTPS

在生产环境使用自定义域名时，建议在 frontend 容器前增加外部反向代理（如 Nginx、Caddy、Traefik）：

**方案 A：Caddy（自动 HTTPS）**

```
# Caddyfile
example.com {
    reverse_proxy localhost:3000
}
```

**方案 B：外部 Nginx**

```nginx
server {
    listen 443 ssl http2;
    server_name example.com;

    ssl_certificate     /etc/ssl/certs/example.com.pem;
    ssl_certificate_key /etc/ssl/private/example.com.key;

    client_max_body_size 100m;

    location / {
        proxy_pass http://127.0.0.1:3000;

        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # WebSocket
        proxy_http_version 1.1;
        proxy_set_header Upgrade    $http_upgrade;
        proxy_set_header Connection "upgrade";

        # Streaming
        proxy_buffering off;
        proxy_read_timeout 1800s;
    }
}
```

启用 HTTPS 后，将浏览器可见的公网 origin 与服务间内部地址分开配置：

```bash
# Compose/Kubernetes 内部服务地址
API_BASE_URL=http://api:8000
API_INTERNAL_BASE_URL=http://api:8000

# 浏览器公网 origin 与 CORS
PUBLIC_API_URL=https://example.com
FRONTEND_URL=https://example.com
BACKEND_CORS_ORIGINS='["https://example.com"]'
```

### 扩缩容

```bash
# Scale Celery workers (safe to run multiple)
docker compose up -d --scale worker=4

# Scale backend API (safe to run multiple behind the frontend/external proxy)
docker compose up -d --scale api=2

# NEVER scale beat beyond 1
# docker compose up -d --scale beat=2  ← DO NOT DO THIS
```

当 backend 扩容到多个副本时，移除主机端口映射避免冲突：

```yaml
api:
    # Remove: ports: ["8000:8000"]
    expose:
      - "8000"
```

### 运维操作

```bash
# View logs (follow mode)
docker compose logs -f api
docker compose logs -f worker
docker compose logs -f frontend

# View logs for a specific time range
docker compose logs --since 1h api

# 重启服务可能造成短暂中断；Docker Compose 不提供零停机保证。
docker compose restart api

# Stop all services
docker compose down

# Stop and destroy all data (CAUTION)
docker compose down -v

# 更新镜像并重建服务（提供的 Compose 没有 rolling update 保证）
docker compose pull
docker compose up -d --force-recreate
```

---

## Kubernetes 部署

### 快速开始（K8s）

所有资源都在单一文件中定义：`deploy/k8s/clouisle.yaml`。

```bash
# 1. Edit the manifest — replace secret placeholders and set your domain
vi deploy/k8s/clouisle.yaml

# 2. Apply everything
kubectl apply -f deploy/k8s/clouisle.yaml

# 3. Wait for infrastructure
kubectl -n clouisle wait --for=condition=ready pod -l app=postgres --timeout=120s
kubectl -n clouisle wait --for=condition=ready pod -l app=redis --timeout=120s
kubectl -n clouisle wait --for=condition=ready pod -l app=qdrant --timeout=120s

# 4. Verify all pods
kubectl -n clouisle get pods
```

### 清单结构

该清单包含 13 组资源，不使用 YAML anchor，每段均显式写出：

| # | 资源 | 类型 | 说明 |
|---|------|------|------|
| 1 | Namespace | Namespace | `clouisle` |
| 2 | ConfigMap | ConfigMap | `clouisle-config`，非敏感配置 |
| 3 | Secret | Secret | `clouisle-secret`，6 个 key（**必须编辑/生成**） |
| 4 | PostgreSQL | StatefulSet + Service + PVC | Headless Service，`postgres-data` 10Gi |
| 5 | Redis | Deployment + Service | |
| 6 | Qdrant | StatefulSet + Service + PVC | Headless Service，`qdrant-data` 10Gi |
| 7 | Uploads | PVC | `uploads-data` 10Gi，ReadWriteMany |
| 8 | API | Deployment + Service | 2 副本，端口 8000 |
| 9 | Worker | Deployment | 2 副本，无 Service |
| 10 | Sandbox Worker | DaemonSet | 每个符合条件的节点一个 Pod，使用节点本地 hostPath，无 Service |
| 11 | Beat | Deployment | 1 副本，`Recreate` 策略 |
| 12 | Frontend | Deployment + Service | 2 副本，端口 3000 |
| 13 | Ingress | Ingress | `/api` → api:8000，`/` → frontend:3000 |

### Secrets 配置

应用前，先替换 Secret 段中的 base64 占位值。`clouisle-secret` Secret 共有 **6 个 key**：

```bash
# Generate base64-encoded values
echo -n 'your-strong-secret-key' | base64
echo -n 'your-postgres-password' | base64
echo -n 'your-redis-password' | base64
echo -n 'your-qdrant-api-key' | base64
echo -n 'your-sandbox-artifact-key' | base64
echo -n 'your-internal-gateway-token' | base64
```

在 `clouisle.yaml` 中替换：

```yaml
data:
  SECRET_KEY: <paste-base64-here>
  POSTGRES_PASSWORD: <paste-base64-here>
  REDIS_PASSWORD: <paste-base64-here>
  QDRANT_API_KEY: <paste-base64-here>
  SANDBOX_ARTIFACT_UPLOAD_API_KEY: <paste-base64-here>
  INTERNAL_API_TOKEN: <paste-base64-here>
```

> **说明**：`INTERNAL_API_TOKEN` 为必填，并由 api、worker 与 sandbox-worker 共享。`SANDBOX_ARTIFACT_UPLOAD_API_KEY` 为可选项；设置后可为沙箱产物上传增加 API Key 认证。未使用时，随附 manifest 仍保留该 Secret key，但值可以为空。`deploy/install.sh` 会在 Kubernetes 输出副本中生成内部令牌（权限为 `0600`），请审阅后手动应用；各工作负载通过 `INTERNAL_API_TOKEN_FILE` 挂载读取该令牌。

> **提示**：生产环境建议使用外部密钥管理（Vault、AWS Secrets Manager 等）配合 External Secrets Operator，而不是将明文/编码后的密钥直接放在 YAML 中。

### 持久化存储

| PVC | 大小 | 使用方 | 访问模式 |
|-----|------|--------|----------|
| `postgres-data` | 10Gi | PostgreSQL | ReadWriteOnce |
| `qdrant-data` | 10Gi | Qdrant | ReadWriteOnce |
| `uploads-data` | 10Gi | API（uploads） | ReadWriteMany |

如需修改容量或存储类，编辑 PVC 定义：

```yaml
spec:
  accessModes: [ReadWriteOnce]
  storageClassName: your-storage-class    # Add this line
  resources:
    requests:
      storage: 50Gi                       # Adjust size
```

`uploads-data` PVC（10Gi，`ReadWriteMany`）由 `api` Deployment 挂载到 `/app/uploads`。worker 与 sandbox-worker **不挂载**该卷——它们通过带认证的内部上传网关读写授权文档并上传沙箱产物。仅当使用本地上传存储且将 `api` 扩容到多个副本时才需要 `ReadWriteMany`；使用 `ReadWriteOnce` 时请保持 `api` 为单副本（worker 与 sandbox-worker 副本数仍可独立扩展）。

### Ingress 与 TLS

编辑 Ingress 区段，设置你的域名：

```yaml
spec:
  ingressClassName: nginx
  rules:
    - host: your-domain.com        # ← Change this
```

启用 TLS：

```yaml
spec:
  ingressClassName: nginx
  tls:
    - hosts:
        - your-domain.com
      secretName: clouisle-tls      # cert-manager or manual TLS secret
  rules:
    - host: your-domain.com
```

使用 cert-manager（自动 Let's Encrypt）：

```yaml
metadata:
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt-prod
```

同时更新 ConfigMap（`API_BASE_URL` 保持内部地址，公网域名放入 `PUBLIC_API_URL`）：

```yaml
data:
  PUBLIC_API_URL: "https://your-domain.com"
  FRONTEND_URL: "https://your-domain.com"
  BACKEND_CORS_ORIGINS: "https://your-domain.com"
```

### 扩缩容（K8s）

```bash
# Scale workers
kubectl -n clouisle scale deployment worker --replicas=4

# Scale backend
kubectl -n clouisle scale deployment api --replicas=3

# Scale frontend
kubectl -n clouisle scale deployment frontend --replicas=3

# NEVER scale beat beyond 1
```

自动扩缩容示例：

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: api-hpa
  namespace: clouisle
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: api
  minReplicas: 2
  maxReplicas: 10
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 70
```

### 运维操作（K8s）

```bash
# View pod status
kubectl -n clouisle get pods -o wide

# View logs
kubectl -n clouisle logs -f deployment/api
kubectl -n clouisle logs -f deployment/worker
kubectl -n clouisle logs -f deployment/beat
kubectl -n clouisle logs -f deployment/frontend

# View logs for a specific pod
POD_NAME='replace-with-pod-name'
kubectl -n clouisle logs -f "$POD_NAME"

# Restart a deployment (rolling restart)
kubectl -n clouisle rollout restart deployment api

# Check rollout status
kubectl -n clouisle rollout status deployment api

# Execute a command in a pod
kubectl -n clouisle exec -it deployment/api -- bash

# View resource usage
kubectl -n clouisle top pods
```

---

## 环境变量参考

### 必填（必须修改）

| 变量 | 描述 | 生成方式 |
|------|------|----------|
| `SECRET_KEY` | JWT 签名密钥。修改后会使现有会话全部失效。 | `openssl rand -base64 32` |
| `POSTGRES_PASSWORD` | PostgreSQL 密码 | `openssl rand -base64 16` |
| `INTERNAL_API_TOKEN` | API、worker、sandbox-worker 共享的内部上传网关令牌 | `openssl rand -hex 32` |

### 生产环境 URL 与安全配置

| 变量 | 默认值 | 描述 |
|------|--------|------|
| `REDIS_PASSWORD` | *(empty)* | Redis 密码。生产环境应设置。 |
| `QDRANT_API_KEY` | *(empty)* | Qdrant API 密钥。生产环境应设置。 |
| `PUBLIC_API_URL` | *(empty)* | 浏览器可见的公网 API origin；需要绝对文件/API URL 时设置。 |
| `FRONTEND_URL` | `http://localhost:3000` | 前端公网 origin，用于 SSO 重定向 URI。 |
| `BACKEND_CORS_ORIGINS` | `http://localhost:3000` | 精确的允许 CORS origin 列表，不要使用 `*`。 |

`API_BASE_URL` 和 `API_INTERNAL_BASE_URL` 是服务间内部地址（Compose/K8s 中通常为 `http://api:8000`），不是公网域名。部署文件会覆盖 `POSTGRES_SERVER`、`REDIS_HOST`、`QDRANT_URL` 等容器内部连接地址。

### 可选

| 变量 | 默认值 | 描述 |
|------|--------|------|
| `PROJECT_NAME` | `Clouisle` | 展示名称 |
| `TIMEZONE` | `Asia/Shanghai` | 服务器时区（影响定时任务） |
| `POSTGRES_SERVER` | `localhost` | PostgreSQL 主机。部署配置中会覆盖为 Compose 的 `db` 或 K8s 的 `postgres`。 |
| `POSTGRES_PORT` | `5432` | PostgreSQL 端口 |
| `POSTGRES_USER` | `postgres` | PostgreSQL 用户 |
| `POSTGRES_DB` | `clouisle` | PostgreSQL 数据库名 |
| `DATABASE_URL` | *(auto-assembled)* | 完整 PostgreSQL DSN。若设置则覆盖 `POSTGRES_*` 变量。 |
| `REDIS_HOST` | `localhost` | Redis 主机。部署配置中会覆盖为 `redis`。 |
| `REDIS_PORT` | `6379` | Redis 端口 |
| `VECTOR_BACKEND` | `qdrant` | 向量数据库后端 |
| `QDRANT_URL` | `http://localhost:6333` | Qdrant 地址。部署配置中会覆盖为 `http://qdrant:6333`。 |
| `QDRANT_COLLECTION_PREFIX` | `kb_dim` | Qdrant collection 前缀 |
| `QDRANT_DISTANCE` | `Cosine` | 向量距离度量 |
| `TAVILY_API_KEY` | *(empty)* | 首次迁移时在缺少全局 Key 的情况下导入站点搜索配置；后续通过管理端维护 |
| `SANDBOX_RUNTIME_ENABLED` | `true` | 将可执行任务路由到沙箱运行时。 |
| `SANDBOX_FILESYSTEM_ISOLATION_ENABLED` | `true` | 启用 Bubblewrap 挂载命名空间；通用应用默认值为 `true`。 |
| `SANDBOX_FILESYSTEM_ISOLATION_BINARY` | Sandbox Worker 部署中为 `/usr/bin/bwrap` | Bubblewrap 可执行文件路径；通用应用默认值为 `bwrap`。 |
| `SANDBOX_WORKER_CONCURRENCY` | `1` | Sandbox Celery Worker 并发数。 |
| `SANDBOX_WORKSPACE_ROOT` | `/tmp/clouisle-sandbox/jobs` | 沙箱任务和会话目录在 Worker 上的根路径。 |

---

## 请求流与代理架构

理解请求流对于调试和配置外部反向代理非常关键。

### 客户端 API 请求流

```
Browser
  │
  ├── Page requests (HTML/SSR) ──► Node.js SSR（frontend 容器，:3000）
  │
  └── API requests (/api/*) ──► Next rewrites（frontend 容器）──► Backend Gunicorn (:8000)
```

frontend 容器运行 Next.js standalone 服务（`node server.js`），监听 3000 端口。它负责 SSR，并通过 Next.js rewrites（`frontend/next.config.ts`，目标取自 `BACKEND_INTERNAL_URL`，代码默认 `http://localhost:8000`，Compose 中设为 `http://api:8000`）将 `/api/*` 请求代理到后端。

### Header 转发

可选的 Nginx 示例（`deploy/nginx/default.conf`）是 sidecar 布局，并非 frontend 镜像本身：它监听 3000 端口，将 `/api/` 代理到 `http://api:8000`，其余请求代理到 `http://127.0.0.1:3001` 上的 Next.js 服务（frontend 镜像本身在 3000 端口运行 `node server.js`，不含 Nginx）。它在 `/api/*` 请求中向后端转发以下 Header：

| Header | 值 | 用途 |
|--------|----|------|
| `Host` | 原始 Host | 虚拟主机路由 |
| `X-Real-IP` | 客户端 IP | 真实客户端地址 |
| `X-Forwarded-For` | 客户端 IP 链 | 代理链路追踪 |
| `X-Forwarded-Proto` | `http` 或 `https` | 原始协议 |
| `X-Forwarded-Host` | 原始 Host | 原始主机名 |
| `X-Forwarded-Port` | 原始端口 | 原始端口 |
| `Accept-Language` | 浏览器语言 | i18n（后端兜底） |
| `X-Language` | 应用语言 | i18n（前端设置，优先级更高） |

Gunicorn 配置了 `--forwarded-allow-ips *` 以信任这些代理头。

### 如使用外部反向代理

如果在 frontend 容器前再加一层反向代理（Nginx、Caddy、Traefik、云 LB），请确保链路为：

```
External Proxy → frontend 容器（node server.js，:3000）→ Next rewrites → Backend Gunicorn (:8000)
```

外部代理必须正确设置 `X-Real-IP` 和 `X-Forwarded-For`。若外部代理直接代理 `/api/*` 到后端，则需转发同样的 Header 集合（`deploy/nginx/default.conf` 示例展示了完整集合）。

---

## 备份与恢复

### PostgreSQL

```bash
# Docker Compose — backup
docker compose exec -T db pg_dump -U postgres -Fc clouisle > backup_$(date +%Y%m%d).dump

# Docker Compose — restore
docker compose exec -T db pg_restore -U postgres -d clouisle --clean --if-exists < backup_20260206.dump

# Kubernetes — backup
kubectl -n clouisle exec -i statefulset/postgres -- pg_dump -U postgres -Fc clouisle > backup.dump

# Kubernetes — restore
kubectl -n clouisle exec -i statefulset/postgres -- pg_restore -U postgres -d clouisle --clean --if-exists < backup.dump
```

### Qdrant

请在包含当前 `docker-compose.yml` 和 `.env` 的目录运行这些 Compose 命令：源码 checkout 使用 `deploy/`，安装脚本创建的部署使用如 `/opt/clouisle` 的安装目录。提供的 Compose 卷带项目名前缀，不要假定卷名为 `deploy_qdrant_data`，先发现实际卷名再做文件备份。

下面的 Qdrant 卷文件备份不需要主机端口。如果改用 API 快照流程而生产环境已移除端口映射，请临时添加 `127.0.0.1:6333:6333`、重新创建 Qdrant，并在 API 备份完成后移除映射。不要为了备份而将 Qdrant 发布到所有主机网卡。

```bash
QDRANT_VOLUME="$(docker inspect "$(docker compose ps -q qdrant)" --format '{{range .Mounts}}{{if eq .Destination "/qdrant/storage"}}{{.Name}}{{end}}{{end}}')"
test -n "$QDRANT_VOLUME"
docker run --rm -v "$QDRANT_VOLUME:/data:ro" -v "$(pwd):/backup" \
  alpine tar czf /backup/qdrant_backup.tar.gz -C /data .
```

可移植的 Qdrant 备份应针对每个 collection 使用 Qdrant 的 collection snapshot API，并在启用鉴权时传递 `api-key: $QDRANT_API_KEY`。该 API 按 collection 作用；项目没有通用的 `/snapshots` 端点。

### 上传文件

从挂载 uploads 卷的 API 容器流式备份，不依赖 Docker 卷前缀：

```bash
docker compose exec -T api \
  tar -czf - -C /app uploads > uploads_backup.tar.gz
```

Kubernetes 中使用由 `api` 挂载的 `uploads-data` PVC，并指定明确的备份目的地：

```bash
kubectl -n clouisle exec -i deployment/api -- tar -czf - -C /app uploads > uploads_backup.tar.gz
```

### 自动备份计划

提供的 Kubernetes manifest 没有声明 `backup-pvc`，也不会自动安装备份 CronJob。请先准备批准的对象存储、备份 PVC 或 CSI snapshot 目的地，再调度上述 PostgreSQL/Qdrant/uploads 命令；不要把 Pod 内的 `emptyDir` 当作持久备份存储。

---

## 升级

### Docker Compose

```bash
cd /opt/clouisle  # 替换为实际安装目录；源代码 checkout 才需要 git pull
git pull

# Compose 使用预构建镜像；拉取并重建，不保证滚动重启。
docker compose pull
docker compose up -d --force-recreate
docker compose ps
docker compose logs --tail=50 api worker sandbox-worker beat frontend
```

### Kubernetes

以下是通用 registry/tag 示例，请替换 `REGISTRY` 和 `IMAGE_TAG`。命令从仓库根目录构建三个实际镜像，并在 `clouisle` 命名空间更新全部应用工作负载：

```bash
REGISTRY=registry.example.com/clouisle
IMAGE_TAG=vX.Y.Z
docker build -f deploy/dockerfiles/backend.Dockerfile -t "$REGISTRY/clouisle-backend:$IMAGE_TAG" .
docker build -f deploy/dockerfiles/frontend.Dockerfile -t "$REGISTRY/clouisle-frontend:$IMAGE_TAG" .
docker build -f deploy/dockerfiles/sandbox-worker.Dockerfile -t "$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG" .
docker push "$REGISTRY/clouisle-backend:$IMAGE_TAG"
docker push "$REGISTRY/clouisle-frontend:$IMAGE_TAG"
docker push "$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG"

kubectl -n clouisle set image deployment/api api="$REGISTRY/clouisle-backend:$IMAGE_TAG"
kubectl -n clouisle set image deployment/worker worker="$REGISTRY/clouisle-backend:$IMAGE_TAG"
kubectl -n clouisle set image daemonset/sandbox-worker sandbox-worker="$REGISTRY/clouisle-sandbox-worker:$IMAGE_TAG"
kubectl -n clouisle set image deployment/beat beat="$REGISTRY/clouisle-backend:$IMAGE_TAG"
kubectl -n clouisle set image deployment/frontend frontend="$REGISTRY/clouisle-frontend:$IMAGE_TAG"

kubectl -n clouisle rollout status deployment/api
kubectl -n clouisle rollout status deployment/worker
kubectl -n clouisle rollout status daemonset/sandbox-worker
kubectl -n clouisle rollout status deployment/beat
kubectl -n clouisle rollout status deployment/frontend
```

不要执行常规 Alembic 迁移命令：Clouisle 在 backend 启动时通过 Tortoise ORM（`init_db`）初始化/更新 schema。

---

## 安全检查清单

- [ ] **修改所有默认密码**：`SECRET_KEY`、`POSTGRES_PASSWORD`、`REDIS_PASSWORD`、`QDRANT_API_KEY`
- [ ] **启用 HTTPS**：在外部反向代理或 K8s Ingress 做 TLS 终止
- [ ] **限制暴露端口**：生产环境仅暴露 3000（或反向代理后的 443），移除 DB/Redis/Qdrant 的端口映射
- [ ] **设置 CORS 来源**：`BACKEND_CORS_ORIGINS` 仅包含真实前端域名，不要使用 `*`
- [ ] **按职责设置 URL 变量**：`API_BASE_URL` 保持内部地址（Compose/K8s 中例如 `http://api:8000`）；浏览器可见的 API/文件链接使用 `PUBLIC_API_URL`，SSO 重定向使用 `FRONTEND_URL`
- [ ] **网络隔离**：Compose 下基础设施服务（db、redis、qdrant）不应对外访问；K8s 下默认使用 ClusterIP（不对外）
- [ ] **定期备份**：配置 PostgreSQL 与 Qdrant 自动备份
- [ ] **资源限制**：按实际负载调整 K8s 清单中的 CPU/内存 limits
- [ ] **验证沙箱隔离**：保持 `SANDBOX_FILESYSTEM_ISOLATION_ENABLED=true`，确认 Sandbox Worker 镜像存在 `/usr/bin/bwrap`，保留 Worker 专用 seccomp 配置，并确认 Worker 以 root + `CAP_SYS_ADMIN`、`CAP_SETFCAP`、`CAP_NET_ADMIN` 运行（容器内 `grep CapEff /proc/self/status` 非零）——若为非 root Worker 配置，则需确认宿主允许非特权用户命名空间（`unshare -U true`）
- [ ] **Docker daemon 加固（Compose）**：考虑启用用户命名空间重映射（`/etc/docker/daemon.json` 的 `userns-remap`），让 Worker 的 `CAP_SYS_ADMIN` 被限制在嵌套 userns 内（见[用户命名空间重映射（加固）](#用户命名空间重映射加固)）；启用后需重设既有卷属主
- [ ] **镜像扫描**：部署前对 Docker 镜像进行漏洞扫描

---

## 故障排查

### Backend 无法连接数据库

```bash
# Docker Compose
docker compose logs db          # Check PostgreSQL logs
docker compose exec db pg_isready -U postgres

# Kubernetes
kubectl -n clouisle logs statefulset/postgres
kubectl -n clouisle exec statefulset/postgres -- pg_isready -U postgres
```

常见原因：
- `POSTGRES_PASSWORD` 在数据库与 backend 中不一致
- backend 启动时数据库尚未就绪（通常 healthcheck 会避免）
- `POSTGRES_SERVER` 错误（Compose 应为 `db`，K8s 应为 `postgres`）

### Frontend 访问 API 返回 502

frontend 容器通过 Next.js rewrites（目标取自 `BACKEND_INTERNAL_URL`；代码默认 `http://localhost:8000`，Compose 中设为 `http://api:8000`）将 `/api/*` 代理到后端。502 说明 backend 不可达。

```bash
# Check if backend is running
docker compose ps api
# or
kubectl -n clouisle get pods -l app=api

# Test connectivity from frontend container
docker compose exec frontend wget -qO- http://api:8000/api/v1/health
```

### Worker 不处理任务

```bash
# Check worker logs
docker compose logs worker
# or
kubectl -n clouisle logs deployment/worker

# Verify Redis connectivity
docker compose exec worker python -c "import redis; r = redis.Redis(host='redis'); print(r.ping())"
```

常见原因：
- `REDIS_PASSWORD` 不一致
- Redis 尚未就绪
- 队列名称配置错误

### 沙箱任务报 bwrap 用户命名空间错误

```text
bwrap: No permissions to create new namespace, likely because the kernel does not allow non-privileged user namespaces.
```

使用项目提供的部署时出现该报错，说明 Worker 未以 root + `CAP_SYS_ADMIN` 运行（镜像的非 root 用户 effective capabilities 恒为空，仅加 `cap_add` 无效——部署必须设置 `user: "0"` / `runAsUser: 0`）。`CAP_SETFCAP` 用于命名空间设置，`CAP_NET_ADMIN` 供出网代理启用隔离的 loopback；请在容器内检查 effective capability set。

自定义部署若保持 Worker 非 root，则宿主内核必须允许非特权用户命名空间，需要在**节点级别**修复（`seccomp=unconfined` 无效）：Ubuntu 23.10+ 执行 `sysctl -w kernel.apparmor_restrict_unprivileged_userns=0`；Debian 执行 `sysctl -w kernel.unprivileged_userns_clone=1`，并通过 `/etc/sysctl.d/` 持久化，最后用 `unshare -U true` 验证。详见 [代码沙箱 → 宿主内核要求](../concepts/code-sandbox_zh-CN.md#宿主内核要求)。在 Kubernetes 中需对每个节点生效，无法按 Pod 设置。

### Beat 重复执行定时任务

确保只有 1 个 beat 实例在运行：

```bash
# Docker Compose
docker compose ps beat    # Should show exactly 1 replica

# Kubernetes
kubectl -n clouisle get pods -l app=beat    # Should show exactly 1 pod
```

K8s 中 beat Deployment 使用 `strategy: Recreate`，确保新 Pod 启动前旧 Pod 已完全终止。

### 上传文件不可访问

项目提供的部署中，`uploads_data` 卷**仅**由 `api` 服务挂载；worker 通过带认证的内部上传网关（`/internal/uploads/...`，由 `INTERNAL_API_TOKEN` 保护）访问文件：

```bash
# Docker Compose — api 挂载该卷；worker 不应挂载
docker compose exec api ls -la /app/uploads
docker compose exec api env | grep -E "UPLOAD_STORAGE_MODE|INTERNAL_API_TOKEN"
```

若设置了 `UPLOAD_STORAGE_MODE=remote`（worker）但网关令牌缺失或不一致，文档处理会因认证错误失败——请重新生成并在 api 与各 worker 间共享同一个 `INTERNAL_API_TOKEN`。Kubernetes 中 `uploads-data` 是 10Gi 的 `ReadWriteMany` PVC，仅由 `api` 挂载（见[持久化存储](#持久化存储)）。

### 内存不足 / OOMKilled

检查资源使用并调整限制：

```bash
# Docker
docker stats

# Kubernetes
kubectl -n clouisle top pods
POD_NAME='replace-with-pod-name'
kubectl -n clouisle describe pod "$POD_NAME"  # Check "Last State" for OOMKilled
```

可在 `docker-compose.yml`（`deploy.resources`）或 `clouisle.yaml`（`resources` 段）中调大限制。

### LLM 请求超时

默认代理超时为 1800 秒（30 分钟）。若 LLM 操作较长：

- 可选 Nginx sidecar 示例：编辑 `deploy/nginx/default.conf` 中的 `proxy_read_timeout` / `proxy_send_timeout`
- K8s Ingress：编辑 `nginx.ingress.kubernetes.io/proxy-read-timeout` 注解
- Gunicorn：编辑 `main.py` 中 `start_server` 命令的 `--timeout`（生产 gunicorn 调用）——项目提供的 Compose/K8s `api` 命令未覆盖该值
