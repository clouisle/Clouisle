# 协屿文档实时协作设计与实施计划

> 状态：已实施。协作通道内嵌在 API 服务中，跨 worker 通过 Redis 扇出，无独立服务与端口。验证：后端相关 pytest 用例（含两个独立 worker 经共享总线收敛、后加入 worker 从持久化日志恢复）、前端 bun 用例、`tsc --noEmit`、ESLint、i18n lint、生产构建均通过；未执行 Helm 渲染（本机无 helm）与浏览器人工验证。

## 背景与目标

协屿文档当前的多人语义是「整篇 JSON 快照 + `revision` 乐观锁」：

- 保存走 `PUT /colsland/projects/{project_id}/documents/{document_id}`，`WHERE revision = 客户端版本` 的原子 CAS 防止静默覆盖（`backend/app/api/v1/colsland/endpoints/documents.py`）。
- 冲突时前端只能二选一：加载最新（丢弃本地）或覆盖（丢弃对方），见 `frontend/app/colsland/_components/document-editor.tsx`。
- 没有实时同步、在线状态、光标；他人改动只有保存失败时才知道。

本阶段把文档协作升级为 **Yjs CRDT 实时协作**：多人同时编辑同一篇文档时按操作合并，不再出现「覆盖/丢弃」二选一；同时提供在线状态、断线重连与服务端只读强制。

`docs/plan/colsland-project-workspace.md` 已把本阶段列为后续目标，并明确「`content` 存物化快照，后续 Yjs 时仍是物化快照」——本次沿用该契约，不推翻 REST 文档接口。

### 成功标准

1. 两个浏览器同时编辑同一段落的不同位置，双方内容都在、不重复、不丢失；任意时刻断开一方，另一方继续编辑不受影响。
2. 编辑延迟为 WS 单跳（同机 < 100 ms，跨网络 < 500 ms），无需等待 1 s 防抖。
3. 在线状态：能看到当前文档有哪些人正在编辑（头像/用户名）；只读用户可见但不可写，且服务端拒绝其写入消息。
4. 断网 30 s 后恢复，双方状态自动收敛（Yjs 合并），无需人工冲突处理。
5. 现有 REST 契约不破坏：`GET`/`PUT`/`PATCH`/`DELETE` 文档接口仍可用，`content`/`title`/`revision` 仍可从数据库读出（作为物化快照）。
6. 后端新增逻辑有 pytest 覆盖，前端新增逻辑有 bun test 覆盖；两客户端 WS 收敛有可重复的自动化验证脚本。

### 非目标

- 评论、@提及、块级协作历史、版本恢复与差异对比（后续阶段）。
- 文档内媒体块（图片/音视频）的持久化，仍维持现有「禁用媒体块」实现。
- 多副本协作服务与 Redis 跨进程扇出（首期单副本，见「风险与回滚」）。
- 离线持久化（`y-indexeddb`）：断网期间的编辑保存在内存，刷新页面会丢失未同步内容。
- 文档级权限：仍以项目角色（`owner`/`editor`/`viewer`）为单位。

## 总体设计

### 组件与数据流

```mermaid
flowchart LR
    subgraph Browser
        Editor[BlockNote + Yjs<br/>y-websocket provider]
        Presence[在线状态条]
    end
    subgraph APIWorker1[API worker A]
        WS1[WebSocket 房间]
        Ticket1[票证 / 快照 / 权限]
    end
    subgraph APIWorker2[API worker B]
        WS2[WebSocket 房间]
    end
    Redis[(Redis pub/sub)]
    DB[(PostgreSQL)]
    Editor -- "WSS /api/v1/colsland/collab/{id}?ticket=..." --> WS1
    Editor -- "POST collab-ticket<br/>PUT snapshot" --> Ticket1
    WS1 <-- "update / awareness" --> Redis
    WS2 <-- "update / awareness" --> Redis
    WS1 -- "追加更新 / 派生字段回写" --> DB
    WS2 -- "追加更新 / 派生字段回写" --> DB
```

- **权威源**：Yjs 文档（`project_document_y_updates` 追加表）。`project_documents.content` / `title` / `revision` / `updated_at` 降级为派生快照。
- **进程模型**：协作通道就是 API 服务里的 WebSocket 路由，每个 Gunicorn worker 持有本 worker 连接对应的房间；进程之间通过 Redis pub/sub 广播增量更新与 awareness，因此 4 worker × N 副本都能直接工作，不需要粘性会话。
- **持久化**：收到本地客户端更新的进程负责追加写日志；远端进程只应用不重复落库。Yjs 更新满足交换律，跨进程写入顺序无关。

### 关键决策

| 决策 | 选择 | 理由 |
|---|---|---|
| CRDT 引擎 | Yjs（前端 BlockNote 内置 `@blocknote/core/yjs`） | BlockNote 0.57 官方支持，编辑器无需自研协同层 |
| 服务端实现 | `pycrdt-websocket` 0.16.x，内嵌 FastAPI | Jupyter RTC 同款引擎，纯 Python，复用 Tortoise/配置/pytest；不新增 Node 运行时 |
| 传输协议 | y-websocket 协议（`y-websocket@3.x` provider） | pycrdt-websocket 实现同一协议，含 awareness；前端无需额外适配层 |
| 进程模型 | API worker 内嵌 + Redis 扇出 | 房间状态在内存，但跨 worker 通过 Redis 同步；多 worker/多副本无需粘性会话 |
| 鉴权 | 短时票证 JWT（120 s）+ 连接时 DB 复核 | 避免把 8 天有效期的 `access_token` 放进 WS URL；角色变更 120 s 内生效 |
| 只读强制 | 服务端按连接丢弃 `SYNC_STEP2`/`SYNC_UPDATE` | 前端 `editable=false` 只是 UI，服务端必须兜底 |
| 标题协作 | 写入 Yjs `Y.Map("document-meta").title`（LWW） | 标题与正文同一文档历史，避免二次冲突；DB 列由服务端回写 |
| 首开引导 | 浏览器端 `blocksToYDoc` 转换 + 数据库单占位 claim | 服务端是 Python，无法把 BlockNote JSON 转成 ProseMirror Yjs 结构；claim 保证只有一个客户端做种子 |
| 物化快照 | 保留 `PUT /documents/{id}`，语义改为「内容快照，最后写入胜出」 | 不破坏 REST 契约与旧前端；`content` 仍可被外部读取 |
| 部署 | 不新增服务/端口，复用现有 `/api` 路由 | 浏览器只访问现有入口，dev/prod 使用同一前缀 |

## 数据模型

新增于 `backend/app/models/colsland.py`，由启动流程的 `Tortoise.generate_schemas()` 建表。

### `project_document_y_updates`（`ProjectDocumentYUpdate`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | bigint PK auto | 单调追加序号，`ORDER BY id` 即更新顺序 |
| `document_id` | UUID FK → `project_documents.id`，`CASCADE` | 索引 `(document_id, id)` |
| `update` | bytea | Yjs 增量更新（`Doc.get_update()` / 客户端 update） |
| `created_at` | datetime | 写入时间 |

只追加、不原地修改；压缩时在一个事务内删除该文档旧行并写入合并后的单行。

### `project_document_collab`（`ProjectDocumentCollab`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `document_id` | UUID PK，FK → `project_documents.id`，`CASCADE` | 一文档一行 |
| `bootstrapped_at` | datetime nullable | 首次 Yjs 状态落库时间；非空后永不再引导 |
| `claim_expires_at` | datetime nullable | 首开引导的租约到期时间 |
| `last_edited_by_id` | UUID nullable，FK → `users.id`，`SET NULL` | 最近一次刷新快照的写入者 |

### 不修改既有列

`project_documents.content` / `title` / `revision` / `updated_at` 保持原列，只改变写入者（从 REST 改为 collab 刷新任务 + 快照接口）。

## 服务端设计

### 1. 票证（REST）

新增 `POST /api/v1/colsland/projects/{project_id}/documents/{document_id}/collab-ticket`：

- 权限：`check_project_access(project_id, user)`（读）；`can_edit = access.effective_role in {"owner","editor"}`。
- 文档必须存在、未删除、所在文件夹未删除。
- 响应：

```json
{
  "ticket": "<JWT>",
  "room": "<document_id>",
  "can_edit": true,
  "bootstrap_required": false,
  "expires_in": 120
}
```

- JWT claims（`settings.SECRET_KEY` + `settings.ALGORITHM`）：

```json
{"typ":"collab","aud":"colsland-collab","sub":"<user_id>","doc":"<document_id>",
 "proj":"<project_id>","edit":true,"iat":...,"exp":...}
```

- 若文档尚无任何 Yjs 更新且 `bootstrapped_at IS NULL`：在同一事务里尝试占用引导租约

```sql
UPDATE project_document_collab
SET claim_expires_at = now() + interval '30 seconds'
WHERE document_id = $1
  AND bootstrapped_at IS NULL
  AND (claim_expires_at IS NULL OR claim_expires_at < now())
RETURNING document_id
```

命中则 `bootstrap_required=true`；未命中说明另一个客户端正在初始化，返回 `409 PROJECT_DOCUMENT_NOT_READY (6716)` 并在 `data.retry_after_ms` 中给出 500，前端无限退避重取。租约默认 5 秒；客户端在连接前取消或种子转换失败时调用 `DELETE .../collab-ticket` 立即释放，避免占着租约让其他人白等。

### 2. WebSocket 连接

- 路径：`/collab/{document_id}?ticket=<JWT>`（nginx / Ingress 透传，保持 path）。
- `scope["type"] == "websocket"` 的连接校验顺序：
  1. 路径末段必须是合法 UUID，否则 close `4400`。
  2. 校验 JWT 签名、`exp`、`aud`、`typ`、`doc`，否则 close `4401`。
  3. 按 `sub` 取 `User`，按 `proj` 重跑 `check_project_access`。无权限 close `4403`。
  4. 复核文档存在且不在回收站（`deleted_at IS NULL` 且文件夹未删），否则 close `4404`。
  5. `edit=false` 的连接标记为只读。
- 健康检查：同一 ASGI app 处理 `GET /healthz`，返回 `{"status":"ok"}`（供 compose/Helm probe）。

### 3. 房间与持久化

- 以 `document_id` 为房间名。房间创建时：

```python
store = PostgresYStore(document_id=doc_id, on_flush=flush_metadata)
room = YRoom(ready=True, ystore=store, exception_handler=...)
```

- `app/collab/store.py`：
  - `load_updates(document_id)`：按 `id` 读取该文档的全部 Yjs 更新。
  - `append_update(document_id, update)`：追加一行；`bootstrapped_at` 为空时回填。
  - 压缩：每累计 256 次写入检查行数，超过 1024 行时合并为一个 `Doc.get_update()` 全量状态并重写为单行；PostgreSQL 下用 `pg_try_advisory_xact_lock` 保证多 worker 只有一个执行压缩。
- `app/collab/bus.py`：Redis pub/sub 桥。每个 worker 有唯一 origin id，发布 `origin + kind + payload`；订阅 `colsland:collab:{document_id}`，跳过自己的消息，把远端更新应用到本地房间并转发给本地客户端。
- 元数据刷新：房间内维护 `dirty` 标志，后台任务每 1 s 执行一次（有变更时）：
  - 从 `room.ydoc.get_map("document-meta").get("title")` 取标题（截断 255）。
  - 执行一次带回收站作用域的 UPDATE（0 行说明文档已进回收站，直接关闭房间并断开所有连接）：

```sql
UPDATE project_documents d
   SET title = $2, updated_at = now(), revision = d.revision + 1, updated_by_id = $3
 WHERE d.id = $1
   AND d.deleted_at IS NULL
   AND (d.folder_id IS NULL OR EXISTS (
         SELECT 1 FROM project_asset_folders f
          WHERE f.id = d.folder_id AND f.deleted_at IS NULL))
RETURNING d.revision
```

### 4. 首次引导（历史文档与新建空文档）

1. 第一个取得租约的客户端（`bootstrap_required=true`）在连接 provider **之前**，用非协作编辑器实例转换本地 `content`：

```ts
const seedEditor = BlockNoteEditor.create({ schema: documentSchema })
const seed = blocksToYDoc(seedEditor, blocks)      // @blocknote/core/yjs
Y.applyUpdate(ydoc, Y.encodeStateAsUpdate(seed))
ydoc.getMap('document-meta').set('title', title)
```

2. provider 连接后按协议发送同步消息，服务端写入首条更新并置 `bootstrapped_at`。
3. 其余客户端在租约期内拿票证会收到 `409 PROJECT_DOCUMENT_NOT_READY`，前端 500 ms 退避重试；租约 5 s 到期仍未落库时，下一个客户端可重新占用。客户端取消或种子失败时主动释放租约。
4. 一旦 `bootstrapped_at` 非空或表内已有更新，该文档永不进入引导路径。

### 5. 只读连接

- `edit=false` 的连接在进入房间前包一层 channel 过滤：`YMessageType.SYNC` 且子类型为 `SYNC_STEP2`/`SYNC_UPDATE` 的消息直接丢弃；`SYNC_STEP1`（请求状态）与 `AWARENESS`（在线状态）放行。
- 这样即使绕过前端直接发协议消息，viewer 也无法写入。

### 6. 失效与生命周期

- 回收站/删除：元数据刷新时的 UPDATE 命中 0 行 → 关闭房间、`4404` 断开。
- 房间为空自动清理（`auto_clean_rooms=True`）并取消 Redis 订阅，最后一条更新在断开前已逐条落库。
- 运行时由 API 的 lifespan 启动/停止：每个 worker 各自启动房间服务器与 Redis 订阅，随 worker 生命周期创建和回收。

### 7. 配置

`backend/app/core/config.py` 新增：

| 变量 | 默认 | 说明 |
|---|---|---|
| `COLLAB_TICKET_TTL_SECONDS` | `120` | 票证有效期 |
| `COLLAB_BOOTSTRAP_CLAIM_SECONDS` | `5` | 首开引导租约 |
| `COLLAB_CHECKPOINT_EVERY_UPDATES` | `500` | 写检查点的更新条数阈值（不删除历史） |
| `COLLAB_CHECKPOINT_INTERVAL_SECONDS` | `300` | 检查点最大间隔 |

## 前端设计

### 依赖

`frontend/package.json` 增加 `yjs@^13.6.33`、`y-websocket@^3.1.0`（`y-protocols`、`y-prosemirror` 由 BlockNote peer 依赖提供，如缺失显式补齐）。

### 编辑器

`frontend/app/colsland/_components/rich-editor.tsx`：

```ts
const editor = useCreateBlockNote(
  withCollaboration({
    schema: documentSchema,
    dictionary: locale.startsWith('zh') ? zh : en,
    extensions: [colslandShortcuts()],
    collaboration: {
      provider: { awareness: provider.awareness },
      fragment: ydoc.getXmlFragment('document-store'),
      user: { name: username, color: colorFor(userId) },
    },
  }),
  [locale, documentId],
)
```

- 协作模式下不再传 `initialContent`；内容由 Yjs 同步。
- `editable` 仍由 `canEdit` 控制。

### 生命周期（`document-editor.tsx` 重写保存层）

1. `GET` 文档元数据（标题、`can_edit` 由票证返回）→ `POST collab-ticket`（`PROJECT_DOCUMENT_NOT_READY` 时按 `retry_after_ms` 重试）。
2. 创建 `Y.Doc`；若 `bootstrap_required`，先做种子转换（见上）；再 `new WebsocketProvider(collabUrl, documentId, ydoc, { params: { ticket } })`。
3. 状态机替换现有 `saved/dirty/saving/error/conflict`：`connecting | synced | reconnecting | readonly | unavailable`。`provider.on('status')` 驱动显示；不再有 1 s 防抖与 `pagehide` keepalive。
4. 在线状态：订阅 `provider.awareness.on('change')`，取 `states` 中的 `user` 渲染头像条；本人自动着色（按 `user.id` 哈希取调色板）。
5. 标题：`ydoc.getMap('document-meta')` 双向绑定输入框（本地输入 `set('title')`，远端变化更新输入框），不再调用 REST。
6. 物化快照：`editor.onChange` 防抖 10 s + 组件卸载时调用 `PUT /documents/{id}` 发送 `{content}`；失败仅记日志（快照是派生数据）。
7. 删除冲突相关代码：`ConflictData`、冲突横幅、`DOCUMENT_CONFLICT_CODE`、`persist/overwrite/reloadLatest`，以及对应 i18n 文案。
8. 只读：`editable={canEdit}`；票证 `can_edit=false` 时额外隐藏标题输入与保存指示。

### API 客户端

`frontend/lib/api/colsland.ts` 增加：

```ts
createDocumentTicket(projectId, documentId): Promise<{ticket, room, can_edit, bootstrap_required, expires_in}>
saveDocumentSnapshot(projectId, documentId, content): Promise<ProjectDocument>
```

`saveDocument` 保留（旧客户端与快照兼容），内部改为新载荷。

### i18n

`frontend/i18n/{zh,en}/platform.json`：新增 `collabConnecting` / `collabSynced` / `collabReconnecting` / `collabOffline` / `collabOnlineUsers` / `collabUnavailable`；移除 `saveConflict*`、`reloadLatest`、`overwrite`。

## 分阶段实施

### 阶段 1：模型、依赖与 Postgres YStore

- **改动文件**：`backend/pyproject.toml`、`backend/app/models/colsland.py`、`backend/app/collab/store.py`、`backend/tests/collab/test_store.py`。
- **逻辑**：新增 `pycrdt-websocket` 依赖；新增两张表模型；实现 `PostgresYStore`（追加、读取、压缩、`bootstrapped_at` 回填）；压缩使用 advisory lock。
- **验证**：`Doc` → 写入 → 新 `Doc` 读取 → `get_state()` 一致；写入 1200 条后行数被压缩且状态不变；两个并发压缩只有一个生效。

### 阶段 2：协作运行时与 WebSocket 路由

- **改动文件**：`backend/app/collab/{__init__,auth,server,store,bus,channel,runtime}.py`、`backend/app/api/v1/colsland/endpoints/collab.py`、`backend/app/main.py`、`backend/tests/collab/*`。
- **逻辑**：票证校验、连接时权限复核、只读 channel 过滤、房间创建与回收、Redis 扇出、元数据刷新任务、API lifespan 启停。
- **验证**：过期/错签/错文档票证被拒；viewer 的 sync 更新被丢弃而 awareness 通过；元数据刷新把标题写回 DB，文档进回收站后房间关闭。

### 阶段 3：REST 契约与权限

- **改动文件**：`backend/app/api/v1/colsland/endpoints/documents.py`、`backend/app/schemas/colsland.py`、`backend/app/schemas/response.py`、`backend/app/core/i18n_legacy.py`、`backend/tests/api/test_colsland_documents.py`、`backend/tests/api/test_colsland_collab_ticket.py`。
- **逻辑**：新增 `collab-ticket` 端点（含 `409 PROJECT_DOCUMENT_NOT_READY = 6716`）；`PUT` 改为物化快照语义（保留 `title` 可选以兼容旧前端，忽略 `revision`，不再返回 409）；删除冲突分支与 `project_document_conflict` 文案。
- **验证**：viewer 拿到 `can_edit=false`；editor 拿到可写票证；冲突用例改为「快照覆盖后 GET 返回最新内容且不再 409」；旧载荷（含 `title`/`revision`）仍通过校验。

### 阶段 4：前端协作编辑器

- **改动文件**：`frontend/package.json`、`frontend/lib/api/colsland.ts`、`frontend/lib/collab/use-collaborative-document.ts`（新建）、`frontend/lib/collab/presence.ts`（新建）、`frontend/app/colsland/_components/rich-editor.tsx`、`frontend/app/colsland/_components/document-editor.tsx`、`frontend/app/colsland/_components/presence-bar.tsx`（新建）、`frontend/i18n/{zh,en}/platform.json` 及对应 `*.test.ts(x)`。
- **逻辑**：票证获取与退避、种子转换、provider 生命周期、在线状态、标题双向绑定、快照防抖、只读态、移除冲突 UI。
- **验证**：`bun test` 覆盖票证重试、bootstrap 只执行一次、awareness 状态映射、只读禁用、卸载清理；`bun run typecheck` / lint / i18n 检查通过。

### 阶段 5：部署、路由与文档

- **改动文件**：`docs/guide/api-reference/websocket-api.md`、`docs/guide/api-reference/endpoints/colsland.md`（新建）、`docs/guide/deployment/environment-variables.md`、`CHANGELOG.md`。
- **逻辑**：不新增服务与端口；协作 WS 走现有 `/api` 前缀（Next rewrite / nginx / Ingress 已带 Upgrade 头）；文档说明多 worker 与 Redis 扇出。
- **验证**：`helm template` 渲染通过；compose 本地起服务后 `curl /healthz` 正常；`wscat` 能完成握手。

### 阶段 6：端到端验证

- **改动文件**：`backend/tests/collab/test_convergence.py`（使用真实 collab ASGI app + 两个 WebSocket 客户端）。
- **逻辑**：签发两张票证 → 两个客户端连接同一房间 → 各自 `apply_update` 不同文本 → 等待双向收敛 → 断言双方 `get_text()` 一致且服务端 `project_document_y_updates` 可重建同一状态；随后关闭其中一个客户端，另一个继续写入仍落库。
- **验证**：`pytest backend/tests/collab`；`bun test`；`ruff`；前端 `bun run build`。

## 测试策略

### Happy path

- `Doc` 追加写入 → 重启读取 → 状态一致（`test_store.py`）。
- 两张可写票证的两个客户端同时编辑不同块 → 收敛（`test_convergence.py`）。
- 标题在 `document-meta` 中修改 → 1 s 内 `project_documents.title` 更新。
- awareness 同步：第二个客户端能读到第一个客户端的 `user` 状态。

### 错误路径

- 票证过期 / 签名错误 / `doc` 不匹配 / `aud` 错误 → close `4401`。
- 非项目成员、viewer 请求可写票证 → 403 或 `can_edit=false`。
- viewer 直接发送 `SYNC_STEP2` → 服务端不写入、其他客户端看不到。
- 文档已软删或在回收站 → 票证 404；已连接房间在下一次刷新时被关闭。
- 引导租约被占用 → 409 + `retry_after_ms`；租约过期后可被重新占用。
- 快照 PUT 载荷超过 8 MiB → 仍返回 `PROJECT_DOCUMENT_TOO_LARGE`。

### 回归范围

- 文档列表/搜索/文件树仍按 `title`、`updated_at` 排序与展示。
- 文档移动、重命名（文件夹）、软删、恢复、永久删除行为不变。
- 旧前端（滚动发布窗口）仍能 `PUT` 保存并读到最新内容；新前端忽略 `revision` 不报错。
- `GET /documents/{id}` 响应结构与现有前端类型兼容（仅新增 `content_synced_at`）。

## 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| Redis 不可用 | 跨 worker 的更新停止同步，同一文档降级为单 worker 内协作 | 更新仍逐条落库；客户端重连后按 Yjs 状态向量补齐；恢复后其余 worker 重新订阅 |
| 房间内存随 worker 数放大 | 同一文档在多个 worker 各持一份 | 仅持有本地连接的文档；空闲房间自动清理 |
| 部署重启 worker | 该 worker 上的连接断开 | 客户端 provider 自动重连并从持久化日志恢复；最多丢失在途未发送的更新 |
| WS URL 携带票证 | 代理访问日志泄露 | 票证 120 s、限定单文档、签名校验；生产关闭 query string 访问日志 |
| 连续打字产生大量小行 | 表膨胀、重建变慢 | 1024 行阈值压缩；`(document_id, id)` 索引保证读取顺序 |
| 历史文档种子转换失败 | 用户打开空白文档 | 转换在浏览器执行，失败时回退到「只读 + 重新加载」；租约 30 s 后其他人可重试 |
| 混合版本窗口内标题双写 | DB 标题可能被旧客户端覆盖后被 Yjs 地图回写 | 仅存在于滚动发布窗口；下一个刷新周期以 Yjs 为准 |
| Yjs 文档无限增长 | 内存与压缩成本上升 | 沿用 8 MiB 内容上限校验；后续阶段引入快照截断 |

### 回滚

- 数据库只新增两张表与一组可空列，无破坏性 DDL；回滚代码即可回到快照模型。
- 前端回滚：旧版本仍走 `PUT`（保留兼容），不依赖协作通道。
- 运维回滚：移除 WS 路由即回到纯 HTTP 快照模型，旧编辑器不受影响。

## 已知限制（本阶段明确不做）

- 跨 worker 的 presence 断开事件不广播：远端 worker 依赖 y-protocols 的 awareness 超时清理离线头像。
- 不做 `y-indexeddb`：断网期间刷新会丢失未同步内容。
- 快照 `content` 是 10 s 防抖的近似值，外部读取可能滞后于 Yjs 状态。
