# 协屿协作加固计划

## 背景与目标

协作通道已合并进 API 服务（每 worker 一个房间服务器 + Redis 跨 worker 扇出），审查后仍存在资源上限、长连接权限、Redis 断档回补与热路径开销等问题。本计划只覆盖审查中确认的剩余项；已完成的修复（压缩边界删除、viewer 租约、远端 worker 重复回写、票证重试退避）不在计划内。

目标：

1. 单条消息/单文档状态有硬上限，恶意或误操作不能放大 DB、Redis 与 worker 内存。
2. 长连接在角色变更后能在有限时间内被撤销。
3. Redis 短暂故障后，各 worker 的房间自动补齐断档，不需要等客户端重连。
4. 房间创建与 awareness 扇出不互相阻塞。
5. 历史文档中的媒体块有明确行为，不静默丢内容。
6. 关键分支有自动化测试与可观测指标。

### 审查中已完成（不在本计划内）

- 压缩与并发追加之间的丢更新（锁内读取 + `DELETE ... id <= last_id`）。
- viewer 占用首开引导租约（viewer 在未播种时 409 等待，不占用租约）。
- 远端 worker 重复回写 title/updated_at/revision。
- 票证初始化重试改为 500ms→5s 指数退避。

## 实施状态（2026-11-09）

- 阶段 1-10 已实施：大小上限、连接期权限复核、Redis 断档回补、按文档分锁、awareness 扇出超时、DB 并发隔离与热路径合并、媒体块检测、票证子协议、Redis 总线测试、文档与统计日志。
- 阶段 6 未引入异步持久化：先加了 DB 并发信号量与慢查询日志，并把持久化与 Redis 发布改为 `asyncio.gather`；是否进一步批量化留待生产 p95 数据决定。
- 阶段 11 接受风险：presence 的显示名仍由客户端提供（服务端重写 awareness 需要解析并重新编码 y-protocols 状态，改动与兼容风险不成比例）。当前影响仅限"在线头像显示名可被伪造"，不影响文档内容与权限。
- 验证：后端 `tests/collab tests/api tests/core` 全量通过（含新增的 30 个协作测试）；前端 `tsc`、`bun test --isolate`、ESLint、i18n lint、生产构建通过。

## 计划表

| 序号 | 优先级 | 项目 | 改动面 | 依赖 | 验收标准 |
|---|---|---|---|---|---|
| 1 | P0 | 消息与状态大小上限（S3/P5） | 中 | — | 超大 update 被拒绝并断开；状态超限时房间转只读并告警 |
| 2 | P0 | 连接期权限复核（S2） | 中 | — | 移出团队/降级后 ≤60s 被断开（4403） |
| 3 | P0 | Redis 断档回补（D2） | 中 | 1 | Redis 恢复后 1 个周期内各 worker 收敛 |
| 4 | P1 | 房间创建按文档分锁（P2） | 小 | — | 不同文档的首连互不排队 |
| 5 | P1 | awareness 扇出并发与超时（P3） | 小 | — | 单个慢连接不影响其它客户端/文档 |
| 6 | P1 | 写入热路径与连接池隔离（P1/P7） | 中 | 3 | 编辑 p95 不随 DB 抖动线性放大 |
| 7 | P1 | 媒体块引导策略（S5） | 小-中 | — | 含媒体块的文档给出明确错误，不丢内容 |
| 8 | P1 | 票证改走子协议（S1） | 小 | — | WS URL 中不再出现票证；代理透传验证通过 |
| 9 | P2 | Redis 总线自动化测试（D6） | 小 | — | CI 中覆盖 publish/subscribe/origin 抑制/重连 |
| 10 | P2 | 文档与可观测（D4/D5/S7/指标） | 小 | — | `revision` 语义、故障降级、房间/总线指标可查 |
| 11 | P2 | presence 身份防伪（S6） | 中 | — | 客户端无法伪造他人显示名（或明确接受风险） |

---

## 阶段 1（P0）：消息与状态大小上限

**问题**：单条 Yjs update 最大可达 uvicorn 默认 16 MB；Yjs 状态总量无上限，快照的 8 MB 限制不覆盖协作日志。每个 worker 还会加载一份完整状态。

**改动**：

- `backend/app/core/config.py`
  - `COLLAB_MAX_UPDATE_BYTES: int = 1 MiB`
  - `COLLAB_MAX_STATE_BYTES: int = 8 MiB`
- `backend/app/collab/channel.py`
  - `AuthorizedChannel` 增加 `on_violation` 回调与 `close(code)` 能力（直接向底层 ASGI `send` 发 `websocket.close`）。
  - 拦截 `SYNC_STEP2/SYNC_UPDATE` 时先 `read_message` 取 update 长度；超过上限 → 关闭连接（`4409`），不交给房间。
  - awareness 消息加独立小上限（如 64 KiB）。
- `backend/app/collab/server.py`
  - 每次持久化后累计字节数；每 N 次（如 100）或每个刷新周期检查 `len(room.ydoc.get_update())`。
  - 超 `COLLAB_MAX_STATE_BYTES` → 记录告警、删除房间、断开所有连接；后续连接以只读方式打开（或直接拒绝，二选一，建议只读）。
- `backend/app/collab/store.py`
  - `append_update` 入口再做一次长度断言（纵深防御）。

**验证**：

- `tests/collab/test_channel.py`：超限 update 触发关闭；正常 update 不受影响。
- `tests/collab/test_server.py`：构造超过状态上限的 Doc，刷新后房间被删除。
- 手动：`wscat` 发送 2 MB 消息被 `4409` 关闭。

**风险**：上限过小会误伤大段粘贴。默认值取 1 MB/8 MB 与现有快照上限对齐；超限时给出明确 close reason 与日志。

---

## 阶段 2（P0）：连接期权限复核

**问题**：`authorize` 只在握手时执行；被移出团队或降级为 viewer 的用户保持原权限直到断开。

**改动**：

- `backend/app/core/config.py`：`COLLAB_AUTH_RECHECK_SECONDS: int = 60`。
- `backend/app/collab/server.py`
  - 记录每个房间的 `project_id`（房间创建时查一次 `ProjectDocument`）。
  - 新增 `revalidate_connections()` 循环：遍历 `room.clients`，对每个 `AuthorizedChannel.user_id` 重跑 `check_project_access` + 文档可见性。
  - 失败 → 关闭该连接（`4403`）；角色从 editor 降为 viewer → 关闭（保持简单一致），由客户端重新取票。
- `backend/app/collab/runtime.py`：在 `start/stop` 中启停该循环。

**验证**：

- `tests/collab/test_revalidation.py`：移除成员后下一次复核关闭连接；角色降级同样关闭；正常用户不被断开。
- 复核周期内不产生额外 DB 压力：每个房间每 60s 一次（每连接一次查询）。

**风险**：大量空闲房间会周期性查询；仅对 `room.clients` 非空的房间执行。

---

## 阶段 3（P0）：Redis 断档回补

**问题**：`publish` 失败只记日志；Redis 恢复后订阅恢复，但断档期间的更新只存在于 DB，其它 worker 的房间不会自动补齐。

**改动**：

- `backend/app/collab/bus.py`
  - 监听器异常恢复后触发 `on_reconnected` 回调。
- `backend/app/collab/server.py`
  - 新增 `resync_rooms()`：对本地每个房间重新 `load_updates` 并 `apply_update`（幂等，compaction 后行数有界）。
- `backend/app/collab/runtime.py`
  - 把 `on_reconnected` 接到 `server.resync_rooms()`；启动后也执行一次（覆盖启动窗口）。
- 可选：每 5 分钟做一次轻量对账（只比较最大行 id，落后才重载）。

**验证**：

- 内存总线增加 `disconnect()/reconnect()` 测试辅助：断档期间发布、恢复后两个 worker 收敛。
- Redis 手动冒烟：停 Redis → 编辑 → 起 Redis → 另一 worker 客户端在 1 个周期内看到内容。

**风险**：重载期间占用 DB 与内存；按房间串行执行并限制并发（如 4）。

---

## 阶段 4（P1）：房间创建按文档分锁

**问题**：`get_room` 在全局 `_rooms_lock` 内加载全量更新，worker 内所有新文档房间创建被串行化。

**改动**：

- `backend/app/collab/server.py`：参考 `store._lock_for`，引入 `dict[str, Lock]` 的按文档锁；双重检查后创建房间；`delete_room` 时清理锁表。

**验证**：

- `tests/collab/test_rooms.py`：并发打开两个不同文档，两个房间都正确创建；同一文档并发只加载一次（用计数器断言 `load_updates` 调用次数）。
- 不再断言时间；以调用次数与正确性为准。

---

## 阶段 5（P1）：awareness 扇出并发与超时

**问题**：`handle_bus_message` 顺序 `await client.send(...)`，一个慢连接阻塞该 worker 上所有文档。

**改动**：

- `backend/app/collab/server.py`：
  - awareness 分支改为 `asyncio.gather(*(send_with_timeout(c, body) for c in clients), return_exceptions=True)`。
  - `send_with_timeout` 超时（如 5s）或异常 → 记录并移除该客户端。
  - update 分发仍走 pycrdt 的内部 task group（已是并发）。

**验证**：

- `tests/collab/test_fanout.py`：一个永不返回的 fake channel 不影响另一个客户端收到 awareness；慢客户端最终被移除。

---

## 阶段 6（P1）：写入热路径与连接池隔离

**问题**：每键同步 DB INSERT + Redis PUBLISH；collab 与 HTTP 共用 Tortoise 池（默认 5）。先测量再决定是否重构。

**改动**：

1. 增加计时：`append_update`/`publish` 的 p50/p95 指标（日志或现有 observability 机制）。
2. 若 p95 超过阈值（如 50ms）：
   - `on_message` 先 publish（Redis 快），持久化转入每房间写队列，50–100ms 批量 `bulk_create`；崩溃最多丢一个批次，靠重连同步补齐。
   - 若顺序必须保留，至少把 `append_update` 与 `publish` 改为 `asyncio.gather`（两者无依赖）。
3. 连接池隔离：`COLLAB_DB_CONCURRENCY: int = 2`，用信号量包住 collab 的 DB 操作，避免与 API 查询争用。

**验证**：

- 微基准脚本（throwaway）比较改动前后 p95；不提交脚本。
- `tests/collab/test_store.py`：批量写入路径的状态一致性。

**风险**：异步持久化改变“收到即落库”的语义；若最终不做，需要在文档中写明当前延迟模型。

---

## 阶段 7（P1）：媒体块引导策略

**问题**：协作 schema 禁用 `image/audio/video/file`；历史文档含这些块时 `blocksToYDoc` 直接抛错（已实测），用户无法进入文档。

**候选方案**：

| 方案 | 行为 | 代价 |
|---|---|---|
| A（推荐） | 引导前扫描块类型，发现不支持的类型 → 返回明确错误 `collabUnsupportedContent`，释放租约，UI 提示需先清理/迁移 | 小；不丢内容 |
| B | 播种时保留媒体块的原始 JSON（自定义 Yjs 节点），编辑器暂时只读展示占位 | 中；需要 schema 扩展与渲染 |
| C | 播种时静默丢弃媒体块 | 禁止：会丢内容 |

**改动（方案 A）**：

- `frontend/lib/collab/document-schema.ts`：导出 `SUPPORTED_BLOCK_TYPES`。
- `frontend/lib/collab/use-collaborative-document.ts`：播种前遍历 `document.content`（含 children），发现不支持类型 → 释放租约、`error='unsupported'`。
- `DocumentEditor`：新增错误态与 i18n 文案（列出不支持的块类型/数量）。

**验证**：

- `frontend/lib/collab/document-schema.test.ts`：image 块被识别为不支持；纯文本/标题/列表可播种。
- 手动：构造含 image 的历史文档，页面显示明确提示而不是通用失败。

---

## 阶段 8（P1）：票证改走子协议

**问题**：票证在 query string，会被访问日志记录。

**改动**：

- `frontend/lib/collab/use-collaborative-document.ts`：`new WebsocketProvider(url, room, doc, { protocols: [ticket] })`，不再使用 `params`。
- `backend/app/api/v1/colsland/endpoints/collab.py`：从 `websocket.headers["sec-websocket-protocol"]` 读取票证；`websocket.accept(subprotocol=ticket)` 回显。
- 兼容期：同时接受 query 票证，前端切换后删除。
- nginx / Helm ingress 验证 `Sec-WebSocket-Protocol` 透传。

**验证**：

- `tests/collab/test_ws_route.py`：子协议票证通过；无票证/坏票证关闭。
- 代理链路：本地 nginx + `wscat -s <ticket>` 验证。

**风险**：部分代理会剥离子协议；保留 query 回退一个版本，再删除。

---

## 阶段 9（P2）：Redis 总线自动化测试

**改动**：

- 开发依赖引入 `fakeredis`（若其 asyncio pub/sub 支持满足需求），或 CI 增加 Redis service。
- `tests/collab/test_redis_bus.py`：跨实例投递、origin 抑制、subscribe/unsubscribe、监听器异常后重订阅、`on_reconnected` 触发。

**验证**：CI 中运行，不依赖外部服务（若用 fakeredis）。

---

## 阶段 10（P2）：文档与可观测

- `docs/guide/api-reference/endpoints/colsland.md`：明确 `revision` 不再是并发版本号；说明 Redis 故障时的降级（同 worker 可编辑，跨 worker 延迟到重连/回补）。
- `docs/guide/deployment/environment-variables.md`：新增 `COLLAB_MAX_*`、`COLLAB_AUTH_RECHECK_SECONDS`、`COLLAB_DB_CONCURRENCY`。
- 指标/日志：房间数、连接数、update 大小分布、bus 断线次数、超限拒绝次数。沿用现有 observability 机制，不新增服务。
- 回收站事件主动驱逐（D5）：可选，用 Redis 事件替代 1s 轮询延迟；不做也可接受。

---

## 阶段 11（P2）：presence 身份防伪

**问题**：awareness 的 `user{id,name,color}` 由客户端提供，可冒充他人。

**改动（二选一）**：

- 服务端在转发 awareness 前重写 `user` 字段为票证身份（需要解析 y-protocols awareness 更新，改动中等）。
- 或 UI 不直接信任 awareness 的显示名，改为按 `user.id` 从项目成员列表渲染；未匹配的显示为匿名。

**验证**：伪造 `user.name` 的客户端在另一端显示为真实用户名/匿名。

---

## 测试策略汇总

- 单元：大小上限、权限复核、按文档锁、扇出超时、媒体块检测、子协议票证、Redis 总线（fakeredis）。
- 集成：两个 runtime + 内存总线的跨 worker 收敛与断档回补；真实 FastAPI ASGI 的 WS 路由（票证/只读）。
- 手工：本地 Redis 断档恢复、nginx/Ingress 子协议透传、含媒体块的历史文档提示。
- 回归：`tests/api tests/core` 全量；前端 `tsc`、`bun test`、`eslint`、`build`。

## 风险与回滚

- 所有新增配置均有默认值；大小上限与复核周期可热改环境变量重启生效。
- 票证子协议保留 query 回退一个版本，出问题可回退前端。
- 异步持久化若实施，保留开关（默认关闭），先测量再启用。
- 本计划不改变数据库结构，无需迁移与回滚脚本。
