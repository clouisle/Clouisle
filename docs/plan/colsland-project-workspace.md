# 协屿项目工作区设计与实施计划

## 背景与目标

协屿是以团队为边界的项目工作区。一个项目是一个资产包：

- 一组协屿文档（BlockNote 富文本文档），是项目的主内容；
- 一组项目资产（Word、PDF、PPT、Excel、图片等普通文件）；
- 一组项目成员（当前团队成员的子集）；
- 一组项目智能体（当前团队可用智能体的子集）。

本阶段先把项目、文档、资产、成员、智能体的持久化和单用户编辑闭环做完，并为后续的多人实时协作、多智能体参与文档、项目级检索留出稳定的数据与接口契约。

### 本阶段目标

1. `/colsland` 从占位页升级为项目主页（项目列表、创建、最近文档）。
2. `/colsland/projects/{projectId}` 成为项目工作区：左侧为项目概览 + 项目文件树（文档与资产统一），中间文档编辑器；不再设置右侧信息栏。
3. 协屿文档可创建、重命名、保存、软删除与恢复；刷新、换设备、换窗口后内容不丢。
4. 项目文件（协屿文档 + 资产）统一以树形文件夹组织（项目根 → 部门/分类子文件夹 → 文档/文件），可上传、移动、重命名、预览、下载、删除，且严格受项目权限保护。
5. 项目成员与项目智能体可增删改；离开团队自动失去项目访问。
6. 单人编辑具备乐观锁与冲突提示，避免多窗口静默覆盖。

### 非目标（后续阶段）

- 多人实时协作、光标/在线状态、评论、@提及。
- 智能体自动编辑文档、多智能体协同、文档内智能体会话。
- 文档版本历史、逐块历史、差异对比。
- 文档内图片/音视频的持久化：本阶段不实现，也不会使用 base64；后续以认证媒体块引用项目资产。
- 文件夹级独立权限：本阶段文件夹只做组织层级，权限仍以项目为单位。
- 项目级 RAG / 向量检索、文档导出为 Word/PDF、项目打包下载。
- 文档级权限（当前项目内成员共享全部文档）。

## 总体设计

### 实体关系

```mermaid
erDiagram
    Team ||--o{ Project : owns
    Project ||--o{ ProjectMember : has
    Project ||--o{ ProjectAgent : has
    Project ||--o{ ProjectAssetFolder : has
    ProjectAssetFolder ||--o{ ProjectAssetFolder : contains
    ProjectAssetFolder ||--o{ ProjectAsset : contains
    Project ||--o{ ProjectDocument : has
    User ||--o{ ProjectMember : joins
    Agent ||--o{ ProjectAgent : included
    Asset ||--o{ ProjectAsset : linked
    Project ||--o{ AssetScopeRef : scopes
```

### 关键决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 项目归属 | 必须属于一个团队，不跨团队 | 与现有 `team_id` 数据隔离一致；成员只能来自该团队 |
| 团队管理员权限 | 团队 `owner`/`admin` 可查看并管理团队内全部项目，即使未加入项目 | 避免成员离开后项目失管；与团队管理语义一致 |
| 创建项目时的智能体 | 默认加入该团队当前全部已发布、团队可见的智能体；成员需手动添加 | 对应“团队可用智能体会被加入到项目中”，且智能体是协作资源而非私有数据 |
| 项目删除 | 硬删除，需提交项目名确认；仅项目 owner 或团队管理员 | 项目是容器，回收站会带来资产/文档恢复的复杂度；名称确认足以防误操作 |
| 文档删除 | 软删除（回收站），可恢复 | 文档是主要产出，误删代价高 |
| 文档存储 | `content` 存 BlockNote JSON 快照 + `revision` 乐观锁 | 单人编辑阶段最简可靠；后续 Yjs 时 `content` 仍是物化快照 |
| 项目资产 | 复用 `Asset` + `AssetScopeRef`，新增 `PROJECT` scope 与受保护上传目录 | 复用现有存储、审计、鉴权链路，不另造文件系统 |
| 文档内媒体 | 本阶段不实现，不使用 base64；后续以认证媒体块引用项目资产 | 受保护资产 URL 无法直接用于 `<img>`；认证媒体块与协作阶段一起做，避免返工 |
| 成员角色 | `owner` / `editor` / `viewer`，项目内全部文档共享同一可见性 | 先满足项目协作，文档级权限和评论留到协作阶段 |

## 数据模型

新增 `backend/app/models/colsland.py`，并在 `backend/app/models/__init__.py` 导出。表由现有启动流程 `Tortoise.generate_schemas()` 创建，无需手写 DDL。

### `projects`（`Project`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | |
| `team_id` | FK `teams.id` CASCADE | 项目归属团队 |
| `name` | varchar(100) | 项目名 |
| `description` | varchar(500) null | 项目描述 |
| `icon` | varchar(50) null | emoji 或图标名 |
| `created_by_id` | FK `users.id` SET NULL null | 创建者 |
| `deleted_at` | datetime null | 软删除时间；本阶段删除即写此字段后异步清理 |
| `deleted_by_id` | FK `users.id` SET NULL null | 删除人 |
| `created_at` / `updated_at` | datetime | |

索引：`(team_id, deleted_at, updated_at)`。

> 删除流程先软删除拒绝后续访问，再在事务外清理文档/资产/关联；清理完成后可物理删除项目行。若清理失败，项目保持软删除状态，由管理员重试，不影响权限判断。

### `project_members`（`ProjectMember`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | |
| `project_id` | FK `projects.id` CASCADE | |
| `user_id` | FK `users.id` CASCADE | |
| `role` | varchar(20) | `owner` / `editor` / `viewer` |
| `added_by_id` | FK `users.id` SET NULL null | |
| `joined_at` / `updated_at` | datetime | |

约束：`unique(project_id, user_id)`；索引：`(user_id)`。

### `project_agents`（`ProjectAgent`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | |
| `project_id` | FK `projects.id` CASCADE | |
| `agent_id` | FK `agents.id` CASCADE | |
| `added_by_id` | FK `users.id` SET NULL null | |
| `created_at` | datetime | |

约束：`unique(project_id, agent_id)`。

### `project_asset_folders`（`ProjectAssetFolder`）

树形资产目录。项目根是隐式节点（`parent_id = NULL`），不在表中建根行；部门、分类等子文件夹逐级挂在根下。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | |
| `project_id` | FK `projects.id` CASCADE | 文件夹只能属于一个项目 |
| `parent_id` | FK `project_asset_folders.id` CASCADE null | 空表示项目根下的第一层；子文件夹级联删除 |
| `name` | varchar(100) | 同层内唯一；禁止 `/`、控制字符 |
| `created_by_id` | FK `users.id` SET NULL null | |
| `created_at` / `updated_at` | datetime | |

约束：`unique(project_id, parent_id, name)`；索引：`(project_id, parent_id)`。

> PostgreSQL 中 `parent_id IS NULL` 不参与唯一约束，因此第一层文件夹的同名检查必须由服务端在事务内完成（`name` 精确匹配）。更深层由数据库唯一约束兜底。移动文件夹时同样检查目标层重名。

层级规则：

- 最大深度 8；单层名称最长 100；文件夹总数不设硬上限，由项目删除/移动操作保证完整。
- 不允许把文件夹移动到自身或自己的后代（移动前向上遍历祖先链，带深度上限防环）。
- 项目删除时经 `project_id` 级联删除整棵树。

### `project_assets`（`ProjectAsset`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | 项目内资产引用 id |
| `project_id` | FK `projects.id` CASCADE | |
| `folder_id` | FK `project_asset_folders.id` CASCADE null | 空表示位于项目根 |
| `asset_id` | FK `assets.id` CASCADE | 唯一 |
| `added_by_id` | FK `users.id` SET NULL null | |
| `created_at` | datetime | |

约束：`unique(project_id, asset_id)`；索引：`(project_id, folder_id, created_at)`。

文件名、大小、`content_type`、校验和均读取 `Asset`，不重复存储。

### `project_documents`（`ProjectDocument`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | |
| `project_id` | FK `projects.id` CASCADE | |
| `folder_id` | FK `project_asset_folders.id` SET NULL null | 空表示项目根；文件夹移入回收站时文档随文件夹隐藏 |
| `title` | varchar(255) default `''` | 空标题前端显示“无标题” |
| `content` | JSONB default `[]` | BlockNote `Block[]` 快照 |
| `content_version` | int default 1 | 内容格式版本，供 BlockNote 升级时迁移 |
| `revision` | int default 0 | 每次保存 +1，用于乐观锁 |
| `created_by_id` | FK `users.id` SET NULL null | |
| `updated_by_id` | FK `users.id` SET NULL null | |
| `deleted_at` | datetime null | 回收站 |
| `deleted_by_id` | FK `users.id` SET NULL null | |
| `created_at` / `updated_at` | datetime | |

索引：`(project_id, deleted_at, updated_at)`。

### 文档内容契约

- `content` 是 BlockNote 导出的 `Block[]`；服务端不解释块结构，只做 `list[dict]` 形状与体积校验。
- 单次保存 JSON ≤ 8 MB；`title` 最长 255；空标题允许。
- 保存请求必须携带客户端读到的 `revision`；服务端条件更新。
- 本阶段不处理文档内图片/音视频：编辑器禁用文件、图片、音视频块，避免出现“当前会话有效、刷新失效”的假持久化。后续协作阶段新增认证媒体块（块属性存 `assetId`，渲染时换取 blob URL），复用 `ProjectAsset`。

## 权限模型

### 全局权限码

在 `backend/app/core/permissions.py` 的平台权限段新增：

| 权限码 | 含义 |
|---|---|
| `project:read` | 查看项目、文档、资产列表与内容 |
| `project:create` | 创建项目 |
| `project:update` | 编辑项目、文档、资产、成员、智能体 |
| `project:delete` | 删除项目 |

在 `backend/app/core/init_data.py` 的系统角色中同步：

- `Admin`：全部四项；
- `Member`：全部四项；
- `Team Admin`：继承 Member（自动包含）；
- `Viewer`：仅 `project:read`。

`VIEWER_ALLOWED_PERMISSIONS` 增加 `project:read`，使团队 viewer 在项目内仍然只读。

项目内的 owner/editor/viewer 细分由项目角色表判断，不再拆更多全局权限码，避免权限矩阵爆炸。

### 有效角色

读取端统一走 `check_team_permission(project.team_id, user, "project:read")`，写端走 `"project:update"`。这同时完成：团队成员校验、团队 viewer 只读拦截、全局权限校验。

在此基础上计算有效角色：

| 用户 | 有效角色 |
|---|---|
| superuser | owner |
| 团队成员，团队 owner/admin | owner |
| 项目成员 owner | owner |
| 项目成员 editor | editor |
| 项目成员 viewer | viewer |
| 团队成员但不在项目 | 拒绝 |
| 非团队成员 | 拒绝（沿用团队错误码） |

新增 `backend/app/api/v1/colsland/access.py`：

```python
@dataclass(slots=True)
class ProjectAccess:
    project: Project
    team_role: str | None
    project_role: str | None
    effective_role: Literal["owner", "editor", "viewer"]

async def check_project_access(
    project_id: UUID,
    user: User,
    *,
    write: bool = False,
    manage: bool = False,
) -> ProjectAccess: ...

async def project_access_filter(user: User) -> Q | None: ...
```

规则：

- 不存在的项目、已软删除的项目 → `PROJECT_NOT_FOUND` 404。
- `write` 要求有效角色为 owner/editor；`manage` 要求 owner。
- 成员管理、智能体管理、项目删除均要求 `manage`。
- 列表查询使用 `project_access_filter`：非 superuser 返回
  `Q(team_id__in=admin_team_ids) | Q(id__in=Subquery(ProjectMember.filter(user=user).values("project_id")))`。

### 成员约束

- 添加成员时必须是当前团队成员；离开团队时，`remove_team_member` 同步删除该用户在团队内所有项目的成员关系。
- 每个项目至少保留一个 owner；不能删除/降级最后一个 owner（团队管理员可恢复）。
- 只有 owner 或团队管理员可以变更角色、移除成员。
- 创建者自动成为 owner。
- 团队被删除时，项目经 `team_id` 级联删除。

### 智能体约束

- 加入时必须满足 `agent.team_id == project.team_id`、`status == published`、`visibility != private`。
- 可用智能体列表 = 团队内已发布且团队可见、尚未加入本项目的智能体，支持关键词过滤。
- 智能体被删除时 `project_agents` 级联删除；智能体被下线后保留关联但列表返回其状态，前端标注“已下线”。

## API 设计

新增独立命名空间 `backend/app/api/v1/colsland/`：

- `api.py`：聚合路由，挂载项目/成员/智能体/资产/文档子路由；
- `endpoints/projects.py`：项目、成员、智能体；
- `endpoints/assets.py`：资产文件夹树、资产上传/移动/删除；
- `endpoints/documents.py`：协屿文档；
- `access.py`：`check_project_access` / `project_access_filter`。

在 `backend/app/api/v1/api.py` 只增加一行挂载：

```python
api_router.include_router(colsland_router, prefix="/colsland", tags=["colsland"])
```

最终接口路径为 `/api/v1/colsland/projects/...`。选择独立前缀的原因：

1. 前后端页面与接口共用同一个 `/colsland` 语义根，便于识别功能边界；
2. 后期把协屿作为专业版独有能力时，只需移除这一处路由挂载（以及前端 `/colsland` 路由树），不必在多个现有 router 中逐个摘除；
3. 表、模型、访问助手、前端 API 客户端同样集中在 `colsland` 命名空间下，切割时边界清晰。

统一使用 `deps.PermissionChecker("project:read" | "project:create" | "project:update" | "project:delete")` + `check_project_access` 双重校验；团队与项目 id 均来自服务端查询，不接受客户端提交的 `team_id` 覆盖。

### 项目

| 方法 | 路径 | 校验 | 说明 |
|---|---|---|---|
| GET | `/colsland/projects` | `project:read` | `team_id?`、`keyword?`、分页；按有效可见范围过滤 |
| POST | `/colsland/projects` | `project:create` | `{team_id, name, description?, icon?, member_ids?, agent_ids?}` |
| GET | `/colsland/projects/{project_id}` | `project:read` | 详情，含计数与 `my_role` |
| PATCH | `/colsland/projects/{project_id}` | `project:update` + manage | `{name?, description?, icon?}` |
| DELETE | `/colsland/projects/{project_id}` | `project:delete` + manage | `{confirm_name}` 必须与项目名一致 |

创建语义：

- 事务内创建项目与 owner 成员关系。
- `member_ids` 去重后校验团队成员身份，角色默认 `editor`。
- `agent_ids` 省略时自动加入团队当前全部可用智能体；显式传入时只加入校验通过者。显式传空数组表示“不加入”。
- 返回详情，避免前端二次请求。

### 成员

| 方法 | 路径 | 校验 | 说明 |
|---|---|---|---|
| GET | `/colsland/projects/{project_id}/members` | read | 返回成员与角色 |
| POST | `/colsland/projects/{project_id}/members` | manage | `{user_ids, role?}`；已存在则保留原角色（幂等） |
| PATCH | `/colsland/projects/{project_id}/members/{user_id}` | manage | `{role}`；禁止降级最后一个 owner |
| DELETE | `/colsland/projects/{project_id}/members/{user_id}` | manage | 禁止移除最后一个 owner |

### 智能体

| 方法 | 路径 | 校验 | 说明 |
|---|---|---|---|
| GET | `/colsland/projects/{project_id}/agents` | read | 项目智能体（含 `status`） |
| GET | `/colsland/projects/{project_id}/agents/available` | read | 可加入的团队智能体，`keyword?` |
| POST | `/colsland/projects/{project_id}/agents` | manage | `{agent_ids}` |
| DELETE | `/colsland/projects/{project_id}/agents/{agent_id}` | manage | |

### 资产与文件夹

| 方法 | 路径 | 校验 | 说明 |
|---|---|---|---|
| GET | `/colsland/projects/{project_id}/trash` | trash manager | 回收站中的文件夹、文档、资产 |
| DELETE | `/colsland/projects/{project_id}/trash/{folders|assets|documents}/{id}` | trash manager | 永久删除并清理存储文件 |
| GET | `/colsland/projects/{project_id}/file-tree` | read | 一次返回完整文件夹树、每个文件夹的文档/资产节点与计数；用于左侧文件树 |
| PATCH | `/colsland/projects/{project_id}/documents/{document_id}/move` | write | `{folder_id}`；在文件树中移动文档 |
| GET | `/colsland/projects/{project_id}/assets` | read | `folder_id?`（省略=项目根）、`keyword?`、分页；按创建时间倒序 |
| POST | `/colsland/projects/{project_id}/assets` | write | `multipart/form-data`：`file`、`folder_id?` |
| PATCH | `/colsland/projects/{project_id}/assets/{asset_id}` | write | `{folder_id}`；移动资产，`null` 表示移到项目根 |
| DELETE | `/colsland/projects/{project_id}/assets/{asset_id}` | write | owner/团队管理员，或该文件上传者 |
| GET | `/colsland/projects/{project_id}/folders` | read | 单层文件夹列表（`parent_id?`），供选择器/移动对话框 |
| POST | `/colsland/projects/{project_id}/folders` | write | `{name, parent_id?}` |
| PATCH | `/colsland/projects/{project_id}/folders/{folder_id}` | write | `{name?, parent_id?}`；同级重命名/移动 |
| DELETE | `/colsland/projects/{project_id}/folders/{folder_id}` | write | `recursive?`；非空且非递归时 400 |

文件夹规则：

- `parent_id` 为空表示项目根下的第一层；项目根本身不是可删除节点。
- 创建/重命名/移动时，同层名称精确去空白后不得重复；第一层由服务端事务内检查，深层由唯一约束兜底。
- 移动前加载目标父链，禁止移入自身或后代；深度超过 8 返回错误。
- 删除文件夹必须 `recursive=true`（若非空）：把文件夹标记 `deleted_at`，其子文件夹、文档、资产随父级隐藏；恢复文件夹后内容重新出现。
- 所有操作都校验 `folder.project_id == project_id`，防止跨项目越权。

上传实现：

1. 校验 MIME（图片 + 现有文档白名单 + PPTX）与大小（`PROJECT_ASSET_MAX_FILE_SIZE = 50MB`）；`folder_id` 必须属于当前项目。
2. `save_generated_upload(category="projects", ...)`。
3. `asset_service.register_bytes(team_id=project.team_id, provenance={"project_id": ..., "folder_id": ...})`。
4. 写 `AssetScopeRef(scope_type=PROJECT, scope_id=project_id)` 与 `ProjectAsset(folder_id=...)`。
5. 审计日志记录 `project_asset_upload`（含 `folder_id`）。

受保护文件：

- `PROTECTED_FILE_CATEGORIES` 增加 `"projects"`；
- `AssetScopeType` 增加 `PROJECT = "project"`；
- `authorize_asset_scope` 增加分支：项目存在且 `check_project_access(scope_id, user)` 通过，返回 `project.team_id`；
- 前端下载使用 `downloadAuthenticatedAsset`，预览使用现有 `DocxViewerPreview` / `PptxViewerPreview` / `XlsxViewerPreview` / `PdfViewer`，图片使用 `useAuthenticatedAssetUrl` 换 blob URL。

删除资产：删除 `ProjectAsset`、`AssetScopeRef`，`Asset.status = deleted`，尽力删除存储文件并记录审计；数据库失败不回滚已删文件（文件删除放在最后）。删除文件夹的递归清理走同一服务函数。

### 文档

| 方法 | 路径 | 校验 | 说明 |
|---|---|---|---|
| GET | `/colsland/projects/{project_id}/documents` | read | 摘要列表，不含 `content`；`include_deleted?` 仅 trash 视图 |
| POST | `/colsland/projects/{project_id}/documents` | write | `{title?}`；返回完整文档 |
| GET | `/colsland/projects/{project_id}/documents/{document_id}` | read | 完整文档，含 `revision` |
| PUT | `/colsland/projects/{project_id}/documents/{document_id}` | write | `{title, content, revision}` |
| DELETE | `/colsland/projects/{project_id}/documents/{document_id}` | write | 软删除 |
| POST | `/colsland/projects/{project_id}/documents/{document_id}/restore` | write | 恢复 |

保存实现（乐观锁）：

```python
updated = await ProjectDocument.filter(
    id=document_id,
    project_id=project_id,
    revision=body.revision,
    deleted_at__isnull=True,
).update(
    title=body.title,
    content=body.content,
    content_version=1,
    revision=body.revision + 1,
    updated_by_id=user.id,
    updated_at=now_utc(),
)
```

- `updated == 0` → 409 `PROJECT_DOCUMENT_CONFLICT`，`data` 返回 `current_revision`、`updated_at`、`updated_by`。
- 保存成功返回新的 `revision` 与 `updated_at`。
- 列表/读取均过滤 `deleted_at__isnull=True`（trash 视图除外）。
- 文档内容超过 8 MB → 400 `PROJECT_DOCUMENT_TOO_LARGE`。

### 错误码

新增 6700–6799：

| 码 | 常量 | HTTP | msg_key |
|---|---|---|---|
| 6700 | `PROJECT_NOT_FOUND` | 404 | `project_not_found` |
| 6701 | `PROJECT_ACCESS_DENIED` | 403 | `project_access_denied` |
| 6702 | `PROJECT_DOCUMENT_NOT_FOUND` | 404 | `project_document_not_found` |
| 6703 | `PROJECT_ASSET_NOT_FOUND` | 404 | `project_asset_not_found` |
| 6704 | `PROJECT_MEMBER_NOT_FOUND` | 404 | `project_member_not_found` |
| 6705 | `PROJECT_AGENT_NOT_FOUND` | 404 | `project_agent_not_found` |
| 6706 | `PROJECT_AGENT_NOT_AVAILABLE` | 400 | `project_agent_not_available` |
| 6707 | `PROJECT_MEMBER_NOT_IN_TEAM` | 400 | `project_member_not_in_team` |
| 6708 | `PROJECT_DOCUMENT_CONFLICT` | 409 | `project_document_conflict` |
| 6709 | `PROJECT_LAST_OWNER` | 400 | `project_last_owner_required` |
| 6710 | `PROJECT_DOCUMENT_TOO_LARGE` | 400 | `project_document_too_large` |
| 6711 | `PROJECT_FOLDER_NOT_FOUND` | 404 | `project_folder_not_found` |
| 6712 | `PROJECT_FOLDER_NAME_EXISTS` | 409 | `project_folder_name_exists` |
| 6713 | `PROJECT_FOLDER_MOVE_INVALID` | 400 | `project_folder_move_invalid` |
| 6714 | `PROJECT_FOLDER_NOT_EMPTY` | 400 | `project_folder_not_empty` |
| 6715 | `PROJECT_FOLDER_DEPTH_EXCEEDED` | 400 | `project_folder_depth_exceeded` |

翻译同步步骤：`app/locales/{en,zh}/LC_MESSAGES/messages.po` 增加 msgid 后运行 `uv run python scripts/sync_i18n_legacy.py`，并更新 `app/core/i18n.py` 的 `ResponseCode → msg_key` 映射。

## 前端设计

### 路由与页面

**路由约束：本功能所有新增页面都必须以 `/colsland/` 为根路径，不新增任何顶层页面路由；所有新增接口统一挂在 `/api/v1/colsland/` 下，不散落到现有资源路由。** 入口、登录回跳、项目/文档深链接、空态重定向都保持在 `/colsland/...` 内。

```
/colsland
  page.tsx                              项目主页
/colsland/projects/[projectId]
  layout.tsx                            AuthGuard + TeamProvider + 工作区壳
  page.tsx                              最近文档重定向 / 空态
/colsland/projects/[projectId]/documents/[documentId]
  page.tsx                              文档编辑器
```

- 删除现有 `/colsland/project` 原型路由，把可复用组件迁到 `frontend/app/colsland/_components/`。
- `/colsland` 当前空白页替换为项目主页；右下角机器人保留。
- `components/layout/colsland-transition.tsx` 的 `isPage` 与路径判断改为 `pathname === '/colsland' || pathname.startsWith('/colsland/')`；工作区页面挂载时调用 `registerPage(true)`，卸载 `registerPage(false)`。

### 工作区布局

```
┌──────────────┬──────────────────────────────┬──────────────┐
│ 项目文件树    │         文档编辑器            │  项目信息     │
│ 文档 + 资产   │                              │  成员/智能体  │
│ 文件夹层级    │                              │  项目设置     │
└──────────────┴──────────────────────────────┴──────────────┘
```

- 点击文件树中的文件夹进入目录页 `/colsland/projects/{projectId}/folders/{folderId}`，内容区展示子文件夹、文档和文件列表；点击子项继续导航。
- 左侧使用 shadcn `Sidebar`，紧贴视口左侧、非卡片：固定视口高度，文件夹、协屿文档、资产文件在同一棵树中，文档可拖拽到文件夹；顶部提供新建文档、新建文件夹、上传和回收站入口。
- 侧栏头部为 48px 工具栏；内容区不设顶栏，文档直接显示；不显示“项目根目录”面包屑，当前文件夹通过树节点高亮表示。
- 折叠/展开：侧栏头部提供 `SidebarTrigger`；侧栏折叠后左上角出现独立悬浮按钮，侧栏边缘 `SidebarRail` 也可切换；移动端侧栏以 Sheet 抽屉呈现，悬浮按钮用于打开抽屉。
- 中间为文档编辑器，宽度独立于文件树内容高度。
- 左侧侧栏顶部为项目概览：返回全部项目、项目名、团队、文档/文件/成员/智能体计数、项目设置 Sheet；其下为文件树。
- 移动端：项目概览与文件树收进 Sheet 抽屉，通过左上角悬浮按钮打开；编辑器占满内容区。
- 首页：当前团队的项目卡片网格 + 新建项目对话框；无项目时展示创建引导。

### 组件拆分

| 文件 | 职责 |
|---|---|
| `app/colsland/page.tsx` | 项目主页、团队切换、项目列表、创建入口 |
| `app/colsland/_components/workspace-shell.tsx` | 工作区状态容器：项目详情、权限、刷新函数 |
| `_components/project-card.tsx` | 项目切换、创建、编辑 |
| `_components/document-card.tsx` | 文档列表、新建、重命名、删除/恢复 |
| `_components/asset-card.tsx` | 资产树、文件夹创建/重命名/移动/删除、上传、预览、下载、删除 |
| `_components/project-settings-sheet.tsx` | 成员与智能体管理 |
| `_components/document-editor.tsx` | 标题、保存状态、BlockNote 编辑器、冲突横幅 |
| `_components/rich-editor.tsx` | 接收 `documentId`、`initialContent`、`onChange`；按文档 key 重挂载 |
| `lib/api/colsland.ts` | 全部项目/成员/智能体/资产/文档 API 与类型 |

### 编辑器与自动保存

保存状态机：

```mermaid
stateDiagram-v2
    [*] --> clean
    clean --> dirty: 编辑
    dirty --> saving: 防抖 1000ms
    saving --> clean: 200
    saving --> error: 网络/5xx
    error --> saving: 重试
    saving --> conflict: 409
    conflict --> clean: 加载最新内容
    conflict --> saving: 覆盖保存(使用服务端 revision)
```

- 标题防抖 600ms，正文防抖 1000ms；同一文档同一时刻只允许一个在途保存，后续修改合并为一次待发送快照。
- 保存成功后用返回的 `revision` 更新本地基线。
- 409：暂停自动保存，显示横幅，提供“加载最新内容”和“覆盖保存”；覆盖时重新 GET 取最新 `revision` 后再 PUT。
- 离开页面前：`pagehide`/`visibilitychange` 使用 `fetch(..., {keepalive: true})` 冲刷一次；仍处于 dirty/error 时注册 `beforeunload` 提示。
- 文档切换前若 dirty，先冲刷保存再导航。
- 编辑器只读：项目 viewer 或团队 viewer 不显示保存请求，BlockNote `editable={false}`。

### 资产交互

- 树形面板：项目根为入口，文件夹可展开/折叠；节点显示名称与资产数量；面包屑显示当前位置。
- 文件夹：新建、重命名、移动到其它文件夹、删除；新建时可在模态框中选择父文件夹（项目根或任意层级），默认当前选中文件夹；删除非空文件夹时二次确认并明确“将删除 N 个文件夹、M 个文件”，走 `recursive=true`。
- 移动：文件夹和资产都支持拖拽到目标文件夹；触摸/键盘场景提供“移动到…”对话框（文件夹选择器），不依赖拖拽。
- 新建文档：模态框填写标题并选择目标文件夹（项目根或任意层级），默认当前选中文件夹。
- 上传：点击工具栏上传按钮打开项目内上传模态框，支持一次选择多个文件、拖拽文件到上传区、逐个显示进度与结果；弹窗内可选择目标文件夹（项目根目录或任意子文件夹，默认当前选中文件夹），单文件 50 MB。弹窗展示的类型清单与文件选择器的 `accept`、后端允许的 MIME/扩展名来自同一份分组定义，避免描述与实际可上传类型不一致。
- 列表：图标按 MIME 分流；图片缩略图、PDF/DOCX/PPTX/XLSX 点击打开预览 Dialog，其它类型直接下载。
- 删除：文件夹、文档、资产均移入项目回收站（软删除），可在回收站恢复或永久删除。
- 回收站仅项目创建者、团队 owner/admin、superuser 可见、可恢复、可永久删除；普通项目编辑只能把内容移入回收站。
- 永久删除会同步清理数据库记录与对象存储文件；文档永久删除不涉及文件。
- 受保护 URL 统一走现有认证资产工具，不直接塞进 `<img>`/`<a>`。
- 文件树一次拉取（`file-tree`），包含文件夹、文档与资产节点；展开/折叠和各节点操作均基于同一份快照。

### 国际化

新增 `platform.colslandWorkspace`（工作区通用）、`platform.colslandProjects`（扩展）、`platform.colslandDocuments`、`platform.colslandAssets`、`platform.colslandMembers`、`platform.colslandAgents` 词条，中英同步；运行 `bun run i18n:gen-types`、`bun run i18n:lint`。

## 实施阶段

### 阶段一：模型、权限与访问助手

- **文件**：`backend/app/models/colsland.py`、`backend/app/models/__init__.py`、`backend/app/core/permissions.py`、`backend/app/core/init_data.py`、`backend/app/schemas/response.py`、`backend/app/core/i18n.py`、`backend/app/locales/*/LC_MESSAGES/messages.po`、`backend/app/api/v1/colsland/access.py`。
- **逻辑**：六张新表（项目、成员、智能体、资产文件夹、资产引用、协屿文档）；权限码与角色种子；错误码与翻译；`check_project_access` / `project_access_filter`。
- **验证**：访问矩阵单元测试（superuser、团队 owner/admin、项目 owner/editor/viewer、团队成员非成员、团队 viewer、非团队成员、软删除项目）；SQLite 内存库建表 smoke 检查字段与索引；i18n 同步脚本检查。

### 阶段二：项目、成员与智能体 API

- **文件**：`backend/app/schemas/colsland.py`、`backend/app/api/v1/colsland/api.py`、`backend/app/api/v1/colsland/endpoints/projects.py`、`backend/app/api/v1/api.py`、`backend/app/api/v1/endpoints/teams.py`。
- **逻辑**：项目 CRUD、成员增删改、智能体增删与可用列表、创建时事务写入、团队移除成员时清理项目成员关系。
- **验证**：创建事务回滚、重复添加幂等、最后 owner 保护、跨团队添加成员/智能体被拒、团队移除成员后项目不可访问、列表分页与关键词。

### 阶段三：项目资产与文件夹树

- **文件**：`backend/app/models/asset.py`、`backend/app/services/asset_access.py`、`backend/app/api/v1/colsland/endpoints/assets.py`。
- **逻辑**：`PROJECT` scope、`projects` 受保护目录、文件夹树 CRUD/移动/递归删除、资产上传/移动/列表/删除、50 MB 限制。
- **验证**：上传后无 token 401、无关用户 403/404、项目成员可下载；同层重名、移入自身/后代、跨项目 `folder_id`、超深目录被拒；非空文件夹非递归删除被拒；递归删除后文件与 `ProjectAsset` 均消失且审计记录存在；超大与非法类型被拒。

### 阶段四：文档 API 与乐观锁

- **文件**：`backend/app/schemas/colsland.py`、`backend/app/api/v1/colsland/endpoints/documents.py`、`backend/app/api/v1/colsland/api.py`。
- **逻辑**：文档 CRUD、软删除/恢复、revision 条件更新、体积校验。
- **验证**：两次并发保存只有一次成功、409 返回当前 revision、trash 列表与恢复、超限拒绝、viewer 写入被拒。

### 阶段五：前端 API 客户端与项目主页

- **文件**：`frontend/lib/api/colsland.ts`、`frontend/lib/api/colsland.test.ts`、`frontend/lib/api/index.ts`、`frontend/app/colsland/page.tsx`、相关组件与测试。
- **逻辑**：类型化客户端、项目列表/创建、空态、团队切换、最近文档。
- **验证**：组件测试覆盖加载/空/错误/创建跳转；API 客户端测试覆盖路径、分页、错误；类型检查与 lint。

### 阶段六：工作区与文档持久化

- **文件**：`frontend/app/colsland/projects/[projectId]/layout.tsx`、`page.tsx`、`documents/[documentId]/page.tsx`、`_components/*`、`components/layout/colsland-transition.tsx`、i18n 文件与生成类型。
- **逻辑**：工作区壳（左文件树、中编辑器、右项目信息）、文件树节点与拖拽移动、编辑器接入保存状态机、冲突处理、只读模式、离开冲刷、路由转场注册；本阶段禁用 BlockNote 的文件/图片/音视频块与上传入口（不做假持久化）。
- **验证**：DOM 测试模拟编辑→防抖→保存、409 冲突两分支、只读模式无请求、文档切换冲刷、卸载清理定时器；类型与 lint。

### 阶段七：成员、智能体与资产 UI

- **文件**：`_components/project-settings-sheet.tsx`、`_components/asset-card.tsx`、复用 `components/extend/*` 预览器。
- **逻辑**：成员搜索/角色/移除，智能体添加/移除/下线状态，资产树（文件夹 CRUD、拖拽/对话框移动、上传到当前层、预览/下载/删除）。
- **验证**：权限相关按钮显隐、错误提示、预览加载失败态、删除确认；无浏览器授权时仅做 DOM 与单元验证。

### 阶段八：清理与交付

- **文件**：删除 `frontend/app/colsland/project/`、导航/测试、`CHANGELOG.md`、本计划与 `docs/IMPLEMENTATION_PLAN.md`。
- **逻辑**：移除临时编辑器与占位文案，清理旧翻译；记录 API 变更与已知限制。
- **验证**：后端 `uv run pytest` + `uv run ruff check`；前端 `bun test` + `tsc` + lint + i18n 检查；`bun run build`。不启动服务、不打开浏览器。

## 测试策略

### 后端

- `tests/test_project_access.py`：有效角色矩阵、软删除、跨团队、团队 viewer。
- `tests/test_projects_api.py`：CRUD、创建事务、成员/智能体增删、最后 owner、团队移除联动。
- `tests/test_project_documents.py`：CRUD、revision 冲突、软删除/恢复、体积上限、viewer 只读。
- `tests/test_project_assets.py`：上传、受保护访问、跨项目拒绝、删除清理、类型/大小校验；文件夹 CRUD、同层重名、移动环检测、深度上限、递归删除。
- 沿用现有 ORM fake 方式，不依赖真实 PostgreSQL；若涉及 `JSONField` 行为，使用 SQLite 内存库 smoke。

### 前端

- `lib/api/colsland.test.ts`：路径、参数、错误分支。
- `app/colsland/page.test.tsx`：认证、列表、空态、创建。
- 工作区组件测试：自动保存防抖、保存串行、409 两分支、只读、卸载清理、文档切换。
- 资产卡片：上传失败重试、预览类型分流、删除确认。
- 路由与转场：`/colsland/*` 下机器人保持角落、页面注册/注销。

### 回归

- 现有 `/colsland` 入口波纹与机器人跨路由行为。
- 现有知识库文档上传与 `upload/files` 鉴权（新增 category 不影响旧路径）。
- 团队删除/成员移除、角色权限种子同步。

## 风险与回滚

| 风险 | 缓解 |
|---|---|
| 无实时协作时多窗口保存冲突 | revision 乐观锁 + 显式冲突横幅；覆盖前重新取 revision |
| 文档 JSON 过大导致保存慢 | 8 MB 上限；本阶段禁用文档内媒体，避免大体积内容；后续改认证媒体块 |
| 文件夹移动形成环或跨项目串层 | 移动前校验目标父链与 `project_id`；深度上限；服务端测试覆盖 |
| 递归删除误伤大量资产 | 非空文件夹必须显式确认；前端展示将删除的文件夹/文件数量；删除走统一清理函数 |
| 第一层文件夹同名并发创建 | 服务端事务内检查；`parent_id IS NULL` 不受唯一约束保护，接受极小概率并发重复并在读取时去重提示 |
| 项目资产 URL 泄露 | 新增受保护目录与 `PROJECT` scope，全部读取走鉴权；测试覆盖匿名访问 |
| 团队移除成员后项目失管 | 团队管理员始终可管理团队内项目；项目最后 owner 保护 |
| BlockNote 结构升级 | `content_version` 字段；迁移在读取时按版本转换 |
| 资产删除破坏文档引用 | 删除前明确提示；文档内容仍可编辑修复 |
| 路由改造影响机器人转场 | 统一 `startsWith('/colsland')` 判断并补转场测试 |

回滚：

- 后端新表与新路由独立，移除路由与模型导出即可停止使用；已有表可保留。
- 前端保留旧 `/colsland/project` 直到阶段八，出问题时回退路由。
- 数据无破坏性迁移；软删除文档可恢复。

## 后续协作扩展点

- **多人协作**：新增 `project_document_updates(document_id, seq, payload)` 与 `yjs_state` 二进制快照；WebSocket 按项目+文档鉴权；`content` 定期由 Yjs 状态物化，REST 读取不变；`revision` 继续作为快照版本。
- **评论与提及**：新增 `project_document_comments`，以 `block_id` 定位；复用 `editor-integrations.ts` 已声明的 `comments` 契约。
- **多智能体**：`ProjectAgent` 作为项目内智能体名册；文档事件记录 `actor_type`（user/agent）与 `actor_id`；智能体编辑走同一条保存/事件通道，避免第二套权限路径。
- **项目检索**：文档与资产生成派生文本（复用 `AssetSource.DERIVED_TEXT` 思路），按项目建立检索 scope；智能体在项目内对话时注入项目上下文。
- **版本历史**：在 revision 基础上增加快照表 `project_document_versions`，按时间或手动命名保存。

## 已确认

1. 创建项目时默认自动加入团队全部可用智能体；仍允许创建时显式传空数组跳过。
2. 团队 owner/admin 自动拥有团队内全部项目的管理权。
3. 协屿文档内媒体本阶段不实现，不使用 base64；后续以认证媒体块引用项目资产。
4. 项目资产按树形文件夹组织，项目根下可建部门/分类子文件夹。
5. 文件夹不做独立权限，权限仍以项目为单位。
6. 本功能所有新增页面以 `/colsland/` 为根路径，不新增顶层页面路由。
7. 本功能所有新增接口以 `/api/v1/colsland/` 为根路径，作为独立命名空间，便于后期按版本/版本能力整体挂载或摘除。

## 待确认

无。

## 实施记录

2026-11-07 完成全部阶段：

- 后端：新增 `app/models/colsland.py`、`app/schemas/colsland.py`、`app/api/v1/colsland/`（路由、访问助手、序列化、清理服务）；新增 `project:*` 权限、6700–6715 错误码与中英翻译；`AssetScopeType.PROJECT` 与受保护 `projects` 上传目录；团队成员移除/离开时清理项目成员关系。
- 前端：`/colsland` 项目主页、`/colsland/projects/{id}` 工作区、`/colsland/projects/{id}/documents/{docId}` 编辑器；左侧统一项目文件树（文档 + 资产）与顶部项目概览、项目设置 Sheet、自动保存与 409 冲突处理；删除旧的 `/colsland/project` 原型路由。
- 文档内媒体：按确认本阶段不实现，编辑器移除文件/图片/音视频块，不使用 base64。
- 验证：
  - 后端 `uv run pytest -q`：11366 passed，0 failed，4 skipped。
  - 前端 `bun test --isolate`：3362 passed，0 failed。
  - 前端 `bunx tsc --noEmit --incremental false`、目标 ESLint、`bun run i18n:lint`、`bun run build` 均通过。
  - SQLite 内存库 smoke：新表建表、`ProjectMember.bulk_create` 的 UUID 主键生成、文件夹/文档创建均正常。
- 未启动服务或浏览器，视觉交互仍需授权后人工确认。

### 专业版切割清单补充

除前文列出的路由、目录、权限与前端入口外，还需移除 `backend/app/api/v1/endpoints/teams.py` 中对 `remove_user_from_team_projects` 的导入与两处调用；该清理是尽力而为，移除后不影响团队主流程。
