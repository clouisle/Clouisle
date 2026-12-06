# 协屿文档历史：操作流 + 检查点 + 归属

## 背景与定位

之前的设计把「历史」做成了定时全量快照，并用 5 分钟 / 90 天 / 100 个来限制成本。这实质上是用**存储快照的成本模型**去逼近历史，粒度粗、空间浪费，而且“版本数”变成了产品限制。

正确的主模型是：**历史 = 带作者的操作流（Yjs 增量日志），检查点只是索引/加速，不是历史本身。**

- 操作流：一次插入/删除/格式化就是一条更新，带 `author_id`、`client_id`、时间；长期追加。
- 检查点：定期把截至某条更新的状态合并成完整 Yjs 状态，用于「按时间点查看」时避免重放几万条；数量远少于操作数。
- 命名版本：只是操作流/检查点上的一个**标记**（名称 + 时间点 + 作者），不是全量副本。
- 保留策略：运维/企业参数（保留期、归档层、配额），不写死成产品限制。

文本级“谁改了什么”由两套数据互补：

| 数据 | 回答 |
|---|---|
| 更新日志（作者 + 时间 + clientID） | 谁在什么时候产生了变更 |
| `y-attributed-*` marks（随 Yjs 状态保存） | 哪段文字被谁插入/删除/改格式 |
| 相邻时间点的状态 diff | 哪些块发生了变化 |

## 关键现状与必须改动

| 现状 | 问题 | 改动 |
|---|---|---|
| `project_document_y_updates` 无作者 | 无法归属 | 增加 `author_id`、`client_id` |
| `compact_if_needed` 把全部行合并成一行并删除旧行 | **直接销毁操作历史** | 改为「写检查点 + 按保留策略归档/裁剪」，不再无差别删除 |
| 无检查点表 | 按时间点重建需要重放全部更新 | 新增 `project_document_checkpoints` |
| 历史只存在内存/派生字段 | 无用户可见历史 | 新增历史 API 与 UI |
| `revision` 是派生计数 | 不是时间点 | 历史以更新 `id`/`created_at` 为坐标 |

## 数据模型

### 1. `project_document_y_updates`（主历史，长期追加）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | bigserial PK | 全局单调；文档内顺序由 `(document_id, id)` 索引保证 |
| `document_id` | UUID FK CASCADE | 索引 `(document_id, id)` |
| `author_id` | UUID null FK SET NULL | 产生该更新的连接用户；旧行为空 |
| `client_id` | bigint null | Yjs clientID，关联 attribution marks |
| `update` | bytea | 单次 Yjs 更新 |
| `byte_size` | int | 便于统计/配额 |
| `created_at` | timestamptz | 服务器接收时间 |

- 只追加；**不按版本数截断**。
- 清理只由保留/归档任务执行，且必须保证「被检查点覆盖 + 已归档或超过保留期」；命名版本引用的时间点必须保留。

### 2. `project_document_checkpoints`（索引/加速）

| 字段 | 说明 |
|---|---|
| `id` UUID PK | |
| `document_id` | |
| `through_update_id` | 该检查点已包含到的更新 id（含） |
| `yjs_state` | 截至该更新的完整状态 |
| `state_hash` / `size_bytes` | 去重与容量 |
| `created_at` / `reason` | `auto` / `restore` / `archive` |

- 生成条件：首次打开有日志的文档时在首条更新处建基线；每 `COLLAB_CHECKPOINT_EVERY_UPDATES`（默认 500）条或每 `COLLAB_CHECKPOINT_INTERVAL_SECONDS`（默认 300 秒有编辑）；房间关闭时；创建命名书签时固定。检查点数量不设历史上限。
- 检查点不替代历史；删除检查点不影响历史可重建性（最多变慢）。

### 3. `project_document_version_markers`（命名版本）

| 字段 | 说明 |
|---|---|
| `id` UUID PK | |
| `document_id` | |
| `through_update_id` | 标记指向的时间点 |
| `name` varchar(255) | 用户命名 |
| `created_by_id` / `created_at` | 谁在何时命名 |
| `restored_from_marker_id` | 恢复来源 |
| `metadata` jsonb | 可选产品信息 |

- 命名版本 = 操作流上的书签，不复制文档内容。
- 创建书签时**固定一个检查点**（`through_update_id` 为书签时间点）：之后热数据按保留策略清理，书签仍可查看/恢复，不因保留期而失效。
- 删除命名版本只删书签，不删操作流（除非同时满足保留策略）；未被任何书签/归档边界引用的固定检查点可随检查点清理策略回收。
- 「恢复」指把文档状态恢复到某个 marker/时间点，见恢复协议。

### 4. 归档（冷存储）

`project_document_update_archives`（或对象存储目录索引）：

| 字段 | 说明 |
|---|---|
| `document_id` | |
| `from_update_id` / `to_update_id` | 归档的连续区间 |
| `storage_key` | 压缩后的更新段（如 NDJSON + zstd，或 Yjs update 批） |
| `created_at` | |

- 超过热保留期的更新从主表移动到归档；按时间点查看仍可回读（先查归档索引）。
- 归档格式必须保留 `author_id/client_id/created_at` 与更新字节。

## 读路径：按时间点重建

```
GET /history/state?at=<timestamp|update_id>
  1. 找 <= at 的最近检查点
  2. 读主表 (checkpoint.through, at] 的更新
  3. 若主表已归档，按归档索引读取对应段
  4. 在独立 Y.Doc 上应用检查点 + 更新
  5. 返回 Yjs 状态（前端用 createYjsVersionView 渲染）
```

- 读路径不触碰实时房间；在独立 Doc 中重建。
- 单次重建的更新数上限由检查点密度保证（默认 ≤ 500 条 + 检查点大小）。
- 目标时间点可以是：任意时间、某条更新、某个命名版本、某次恢复前快照。
- 并发编辑期间读取：以 `created_at <= at` 的更新为准，结果稳定。

## API

Base：`/api/v1/colsland/projects/{project_id}/documents/{document_id}/history`

| Method | Path | 权限 | 说明 |
|---|---|---|---|
| GET | `/` | project read | 操作流分页：`id, author_id, client_id, created_at, byte_size`（可按时间/作者过滤） |
| GET | `/state?at=` | project read | 返回重建后的 Yjs 状态（octet-stream） |
| GET | `/markers` | project read | 命名版本/书签列表 |
| POST | `/markers` | project update | 在指定时间点/当前点命名 |
| PATCH | `/markers/{id}` | project update | 重命名 |
| DELETE | `/markers/{id}` | project owner/team admin | 删除书签 |
| POST | `/markers/{id}/restore` | project update | 恢复到书签时间点 |
| GET | `/checkpoints` | project read | 可选：检查点元数据（前端一般不直接使用） |

- 操作流接口默认不返回二进制更新；需要逐条回放时由服务端聚合（前端只取 `state`）。
- 二进制状态带 `ETag=state_hash`，支持缓存。
- 所有写操作审计。

## 归属与“谁改了什么”

1. **时间与作者**：每条更新一行，`author_id`/`client_id`/`created_at` 精确到服务器接收顺序。
   - 本地更新由持有连接的 worker 落库，作者来自 `AuthorizedChannel.user_id`；远端 worker 不重复写。
   - 旧行 `author_id` 为空，UI 显示“系统/未知”。
2. **文本级**：启用 `YAttributionMarksExtension`，`y-attributed-*` marks 随状态保存；版本预览/对比中 tooltip 显示作者与时间。
3. **块级**：对比两个时间点的 Yjs 状态（客户端 `DiffVersioningExtension`），列出变化的块。
4. **边界**：一次 Yjs 更新可能包含同一事务的多处修改，归属粒度到“更新”而非每个字符；逐字符归属由 attribution marks 提供。

## 前端

- 复用 BlockNote 0.57：
  - `YjsVersioningExtension({ storage, resolveUsers })`
  - `VersionStorage<Uint8Array>` 适配器：`list`（操作流/书签）、`getContent`（`GET /state?at=`）、`create`（命名书签）、`rename/remove`、`restore`。
  - `VersioningSidebar`（`@blocknote/react/versioning`）放在 `BlockNoteView` children 中，获得编辑器上下文。
  - `DiffVersioningExtension` + attribution marks 用于对比与作者 tooltip。
- 历史入口：标题栏“历史”按钮 → `editor.getExtension(YjsVersioningExtension).open()`。
- 时间轴：
  - 默认展示命名书签 + 自动检查点/会话边界，支持“选择任意时间点”。
  - 列表显示时间、作者、涉及编辑者集合（来自该时间窗口的更新作者）。
- 恢复：调用 API 后整页重载（v1）；关闭房间码 `4410`；恢复前自动写书签/检查点，避免丢失。

## 保留、归档与合规

### 后台配置（站点设置，不是环境变量）

沿用审计日志已有的「站点设置 + Storage 页面 + Celery 任务」模式，新增到 `DEFAULT_SETTINGS`（`category: "storage"`，`public: False`）：

| 设置项 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `document_history_retention_days` | int | 365 | 热表保留天数，范围 30–3650（与审计日志一致） |
| `document_history_archive_enabled` | bool | true | 超过热保留后归档而不是直接丢弃 |

- 管理员在 **后台 → 存储设置**（`/site-settings/storage`）的「保留策略」区域修改；与现有的「审计日志保留天数」放在同一组，形成统一的后台保留管理。
- 任务运行时读取站点设置，修改后下一轮任务生效，无需重启。
- 归档介质复用 `get_upload_storage_backend()`（local / object / s3），前缀固定为 `document-history/<project_id>/<document_id>/`，不新增一套存储配置；归档对象可通过同一后端回读。
- 审计日志的现有归档是**手动触发 + 本地文件**；文档历史需要回读与自动执行，因此只复用其模式（设置项、任务、状态轮询），不复用其文件路径实现。

### 清理与归档规则

- 热保留：更新行超过 `document_history_retention_days` 后才允许移出主表。
- 归档：超过热保留的连续更新段压缩后写入对象存储；写入成功并校验后，才删除主表对应行。
- 检查点保留：最近 N 个 + 命名书签引用的检查点 + 归档边界检查点。
- 命名书签的时间点必须可重建：创建书签时确保该时间点存在检查点（或保留其归档段），之后即使热数据被清理，书签仍可查看/恢复。
- 自动执行：Celery beat 每日执行保留/归档任务；可选提供「立即归档」按钮（复用审计日志的任务状态轮询），但策略本身由保留天数驱动，不依赖手动操作。
- 合规删除（立即执行，不归档）：
  - 删除文档/项目：级联删除更新、检查点、书签、归档索引与归档对象。
  - 删除用户：`author_id` SET NULL；按企业策略选择匿名化 attribution marks（marks 内是用户 ID，需要在删除用户时清理/匿名化）。
- 后续监控：每日更新字节数、检查点数量/大小、重建延迟、归档积压、单文档日志大小告警（本次未实现指标导出，保留任务日志摘要）。

## 检查点与清理策略（替代现有压缩）

现有 `compact_if_needed` 的「合并后删除」必须替换：

1. **写检查点**：把截至当前 `max(update.id)` 的状态写入 `project_document_checkpoints`；不删除任何更新。
2. **归档**：保留任务按时间/大小把连续更新段移到归档表/对象存储，并在主表删除已归档且已被检查点覆盖的行。
3. **安全条件**：只删除 `id <= checkpoint.through_update_id` 且 `created_at < retention` 且归档成功的行；命名书签时间点之前的更新不得删除（或保留其可重建的检查点+归档）。
4. 检查点数量：当前不主动裁剪；每 500 条更新生成一个，容量可控。后续如需裁剪，只删除未被命名书签引用的最旧检查点。

## 分阶段实施

### 阶段 1：主历史与归属

- 文件：`models/colsland.py`、`collab/store.py`、`collab/server.py`、`config.py`、测试。
- 逻辑：更新表加 `author_id/client_id/byte_size`；`_handle_client_message` 传入作者；**停用破坏性压缩**，改为只写检查点；旧行兼容。
- 验证：两客户端编辑 → 每条更新有作者；历史行数只增；检查点可重建状态。

### 阶段 2：检查点与按时间点重建

- 文件：`collab/history.py`（新建）、版本/历史端点、schemas、tests。
- 逻辑：检查点生成（条数/时间触发）、`GET /history/state?at=`、主表 + 归档读路径、重建上限。
- 验证：任意时间点重建 == 当时状态（对照更新窗口）；检查点缺失时仍可回放；并发写入不影响结果。

### 阶段 3：书签与历史 API/UI

- 文件：`version_markers` 端点、`lib/collab/version-storage.ts`、`rich-editor.tsx`、`document-editor.tsx`、i18n。
- 逻辑：命名书签、列表、任意时间点选择、`VersioningSidebar`、历史按钮。
- 验证：书签创建/重命名/删除；时间轴加载；viewer 只读。

### 阶段 4：恢复协议

- 文件：恢复端点、`version-storage.ts` 的 `restore`、BlockNote `yForkDoc.merge`。
- 逻辑：恢复**不重写日志**。浏览器把目标时间点的状态转换为 blocks，写入历史预览的 fork，再以 `merge({ keepChanges: true })` 合并回实时文档，产生一条普通 Yjs 更新；随后调用 `/history/restore` 记录审计。这样其他协作者正常收敛，恢复前后的历史都保留。
- 验证：两客户端恢复后收敛；恢复前后的状态都可在历史中查看。

### 阶段 5：文本级归属与 diff

- 文件：编辑器扩展、`resolveUsers`、版本存储 `getAttributions`、对比 UI。
- 逻辑：启用 `YAttributionMarksExtension`；diff 中展示作者；确认旧文档无 marks 时兼容。
- 验证：两用户分别插入/删除/格式化，第三用户按时间点对比能看到各自归属。

### 阶段 6：归档、后台保留配置与监控

- 文件：`models/site_setting.py`、`api/v1/admin/endpoints/site_settings.py`、`frontend/app/(dashboard)/site-settings/storage/page.tsx`、`frontend/lib/api/site-settings.ts`、i18n、`tasks/document_history.py`、`core/celery.py`、文档、CHANGELOG。
- 逻辑：新增 `document_history_retention_days` / `document_history_archive_enabled` 站点设置；Storage 页面在「保留策略」组中与审计日志保留天数一起展示；Celery beat 每日执行归档/清理；复用 upload storage 后端存储归档段；可选「立即归档」按钮与任务状态轮询。
- 验证：管理员改保留天数后下一轮任务生效；超过热保留的更新仍可重建；命名书签不受保留期影响；删除用户/文档后的清理；容量告警。

## 测试策略

- 操作流：作者/时间/顺序；并发两 worker 只落库一次；旧行兼容。
- 重建：检查点 + 增量 == 全量状态；缺失检查点；归档区间回读；目标时间在无更新时刻。
- 归属：attribution marks 跨版本可读；用户删除后的匿名化。
- 恢复：客户端把目标状态作为普通编辑合并回实时文档；恢复前后状态都可追溯。
- 保留/归档：只删除满足条件的数据；书签/归档边界受保护。
- 回归：协作实时链路、媒体引用、快照 PUT、Redis 扇出不受影响。

## 风险

| 风险 | 缓解 |
|---|---|
| 更新日志无限增长 | 检查点密度 + 热/冷分层 + 配额告警 |
| 重建慢 | 检查点 ≤500 条回放；归档按段读取；缓存 ETag |
| 归档读回失败 | 归档索引与校验 hash；失败时不删主表行 |
| 恢复导致分叉 | 关闭码 4410 + 强制重载 + 恢复前快照 |
| 归属误判 | 更新级作者精确；逐字归属以 marks 为准；旧数据标记未知 |
| 用户删除与 marks | 删除用户时清理/匿名化 marks 中的用户 ID |

## 产品/运维待确认

1. 后台保留天数默认值（建议 365 天，范围 30–3650，管理员可改）。
2. 是否默认开启归档（建议开启，关闭则到期直接删除）。
3. 检查点密度（内部参数，建议 500 条或 5 分钟取先到者）。
4. 恢复权限：editor vs owner/team admin。
5. 删除用户时 attribution marks 的处理：匿名化还是保留用户 ID 仅显示“已删除用户”。

## 回滚

- 新表/可空列为增量；历史开关关闭后回到当前行为。
- 停用检查点/归档任务不影响实时协作；日志可继续增长，必要时执行一次性清理脚本。
