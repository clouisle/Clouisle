# 协屿文档 @成员：设计与实施计划

> 状态：部分实现中，不可视为可发布功能。已接入候选成员 API、编辑器提及节点/搜索、提及意图 ACK 与原子事件持久化、可恢复通知投递、消息中心导航/团队切换、独立 Colsland 消息入口和目标节点定位；并已在票证、连接 admission 和 mention fan-out 前阻断不识别内联 mention 的旧客户端。协议原子性/重放/worker 行为及授权回归、PostgreSQL 并发与故障切点、浏览器级端到端流程仍须验证；未满足发布条件。

## 背景与目标

### 现状

- 协屿文档使用 BlockNote 0.57 + Yjs。`frontend/lib/collab/document-schema.ts` 目前只扩展了块类型，没有成员提及的行内节点；`rich-editor.tsx` 已使用 `SuggestionMenuController` 处理 `/` 菜单。
- `project_document_y_updates` 是正文权威来源。`DocumentEditor` 的 `content` JSON 是客户端防抖写入的派生快照，可能滞后，也可能因保存失败而缺失；不能据此判断何时通知。
- `GET /colsland/projects/{project_id}/members` 返回显式 `ProjectMember`，但不提供接收者状态或完整读权限信息。`check_project_access` 还会检查团队关系和全局 `project:read`；团队 owner/admin 即使未加入项目也可以访问项目。
- 消息中心按团队展示系统会话。`Notification` 可桥接到 IM，但 `AutoNotificationService.send` 受启用类型控制，且现有桥接会捕获异常；`chat-window.tsx` 不会直接展示 `payload.link_url`。不能仅创建一条通知就宣称提醒已可靠送达或可以跳转。
- 现有协作帧没有逐帧 ACK；客户端把离线的本地更新保留在内存，刷新页面前未同步的内容会丢失。项目内历史恢复也是一次 Yjs 编辑，不能把重放、恢复或同步识别成新的 @。

### 目标与验收标准

1. 可编辑者在正文输入 `@` 后，能搜索并选择该项目内有文档读取权限的其他项目成员；插入可辨识的原子行内提及，同一提及在协作者视图、刷新和历史预览中保持可见。
2. 有效提及生成项目所属团队下、接收者个人的站内消息；消息中心未读数可感知。点击后打开对应文档并定位提及，位置已删除时打开文档并提示位置不可用。
3. 提及不是授权操作。服务端同时校验发起者写权限、接收者当前读权限和文档可用性；越权、伪造接收者、权限撤销均不能泄露文档正文。
4. 同一提及的同步、断线重传、工作进程重启、历史重放和恢复不会产生重复通知；两次主动选择同一人是两个独立提及。事件、通知及 IM 消息处理失败可恢复，避免仅靠 Redis 发布或进程内任务。
5. 只读者能看到提及但不能发起；保留现有多人收敛、撤销/重做、历史和媒体功能。

### 边界与产品语义

- **候选范围**：仅显式项目成员中，账号启用且已审批、属于项目团队并通过 `check_project_access` 读取校验的人；包括项目 viewer，但排除当前操作者。团队管理员若未显式加入项目，不因管理权限而出现在候选中；需要被提及时先加入项目。这是保守范围，不等同于项目的全部潜在访问者。
- **触发时机**：选中成员时立即提交正文与提及事件；通知等待离开该块或编辑停顿，由服务端持久化超时兜底。普通 `@文字`、远端同步、历史恢复、撤销/重做和复制粘贴不产生提及事件。删除后重新从菜单选择是新事件；删除已发出的提及不撤回通知。详见 `docs/plan/colsland-mention-notification-timing.md`。
- 复制到文档外以 `@用户名` 纯文本输出；文档内粘贴也按普通文本处理，不隐式发送通知。用户名改名不改变 `user_id`：节点保留插入时的显示快照；无法解析用户时仍显示快照，禁止将快照作为身份或权限凭据。
- 不做评论、`@所有人`、按团队批量提及、邀请/自动授权、邮件/飞书推送或离线持久化。通知是必要的站内交互，不受现有可关闭的自动通知类型开关影响。

## 总体设计

```mermaid
sequenceDiagram
    participant A as 编辑者
    participant E as BlockNote / Yjs
    participant WS as 协作服务
    participant DB as PostgreSQL
    participant W as 投递任务
    participant IM as 消息中心
    participant B as 被提及者
    A->>E: 输入 @、选择项目成员
    E->>WS: 带提及意图的本地 Yjs 更新
    WS->>WS: 鉴权并验证更新与节点
    WS->>DB: 同事务保存更新和待投递事件
    WS-->>E: 确认已持久化或返回明确失败
    WS-->>E: 按现有协议同步正文给其他协作者
    W->>DB: 恢复待处理事件，复核接收者权限
    W->>DB: 幂等创建个人通知和系统会话消息
    W-->>IM: 更新未读并发布实时事件
    IM-->>B: 展示提醒和文档入口
    B->>E: 打开文档、按 mention_id 定位
```

### 前端内容和交互

- 在 `documentSchema` 用 BlockNote 的行内内容扩展机制注册 `mention`，并用于实时编辑、初始引导和历史视图。示例结构：

  ```json
  {"type":"mention","props":{"mentionId":"<uuid>","userId":"<uuid>","label":"Alice"}}
  ```

  `mentionId` 每次主动选择生成新 UUID，是文档内一次出现的标识，也是通知幂等键的一部分；`userId` 是稳定用户 ID，`label` 为有长度上限的显示快照。节点为不可编辑的行内原子，前后可继续输入，Backspace/Delete、选区删除和撤销遵循编辑器行为。
- 给 `BlockNoteView` 增加 `@` 的 `SuggestionMenuController`，复用现有菜单/头像样式，不重新实现编辑器菜单定位。按用户名搜索；请求防抖、丢弃过期结果，呈现加载、空结果和失败状态。支持方向键、Enter、Escape、鼠标和输入法组合；邮箱地址、代码块及只读/历史预览不误触发。中英文文案齐全。
- 用户确认候选时，为本次选择构造独立 Yjs 插入增量并携带提及意图；不能监听所有 `onChange` 或比较整篇 JSON 来推断发送。不发送操作者 ID 或整个合并后的文档状态；ACK 前的待确认状态与共享正文隔离，避免普通同步帧先传播它。
- 状态反馈区分“本地待确认”和“提及事件已被服务端持久化”。ACK 超时/断开时保留待确认状态并重连重发；服务端拒绝或成员失去权限时明确提示，不显示为已通知。不要为了通知错误撤销其他协作者的正文；短暂等待确认时不把后续依赖该节点的编辑作为已同步内容。
- 通知跳转使用 `/colsland/projects/{project_id}/documents/{document_id}?mention={mention_id}`。加载并同步后按节点属性精确查找并滚动；不把未验证的 query 字符串拼接成 CSS 选择器。节点不存在、文档已删除或权限已撤销时提供明确、无敏感信息的降级提示。

### 候选接口及权限

新增 `GET /api/v1/colsland/projects/{project_id}/documents/{document_id}/mention-candidates?query=&cursor=&limit=`，返回 `{items: [{id, username, avatar_url}], next_cursor}`：

- 调用方须持有 `project:update` 和项目有效写权限，文档存在、未删除且不在回收站文件夹中。只返回必要字段，不暴露邮箱。
- 候选先限定项目的显式 `ProjectMember` 与当前团队成员的交集，再按用户启用/审批及全局 `project:read`、`check_project_access` 等价规则过滤；team viewer 可读项目时可被提及。查询按用户名过滤并稳定分页、限制单页大小，不把所有团队用户返回给客户端。实现时与现有权限 helper 共用规则，并用权限对照测试防止批量过滤和 helper 分叉；避免逐候选 N+1 查询。
- 缓存只用于改善搜索；选择时可能已过期。**服务端在接收提及时重新校验**发起者、目标及文档；投递前再校验目标当前仍能读取文档。项目成员/团队成员移除、禁用、权限降级、文档删除或所在文件夹回收后不投递。
- 被提及者的 `user_id`、事件 ID 和 Yjs 内容都视作不可信输入。目标只可指向经过校验的当前项目成员；操作者由认证连接确定，禁止根据 awareness 的客户端显示名决定身份。

### 协作协议、原子性与恢复

1. 在现有本地事务/编辑会话帧旁新增明确版本的“带提及的本地事务”帧，包含一次插入的独立 Yjs update、operation-group ID 和有界提及列表。只有用户从菜单确认的插入才附带意图；普通同步帧和版本恢复帧绝不生成意图。保留已有帧语义，不能把 sync step-2/别人的合并状态冒充本地事务。
2. 服务端复用现有连接身份、payload 限制和本地事务 client-ID 归属判断；在发起提及的写入路径上重新核对写权限。核验 `mentionId`/`userId` 的真实节点来源，不能只查当前状态中是否存在该 ID，否则用户可以拿别人的旧节点伪造提醒。声明仅证明认证用户提交了提及意图；Yjs client-ID 归属仍不是密码学作者证明。
3. 事件与该 Yjs 更新在**同一个数据库事务**提交：已有 `append_update` 的热日志与持久化 actor 去重必须覆盖新帧，不能先发布更新、再尽力创建事件。使用稳定 `(document_id, mention_id)` 唯一约束及原始 operation ID；重发相同帧返回同一结果，不追加事件或通知。带提及的更新持久化完成后，才 ACK 并按现有链路广播；不改变普通键入的落库/广播顺序。
4. 不能让握手或跨标签页把尚未确认的提及增量先作为普通同步内容传播：服务端会把先到的 client ID 标为“已观察但无主”，现有 `classify_local_transaction` 此后不会让任何人认领它。计划使用**提及专用的临时 Y.Doc** 从当前状态生成插入和新的 client ID；该提及只在本地作待确认展示，ACK 前不进入主文档/广播/step-2，后续编辑以保守方式等待该提及确认。服务端基于已提交权威状态验证此增量引入的节点、位置及目标，确保不是引用既有节点；同事务绑定 ID、写更新和事件。节点及位置的因果依赖尚未提交时暂不 ACK，等待前序更新或提示重试；专用文档的 state-vector、临时 editor、undo 与远端并发变更能否满足该约束，必须在实施阶段先以真实双客户端 PoC 验证，不能仅凭本次 XML 格式测试断定。
5. ACK 带 operation ID 与确定结果；失败时保留待确认意图，重连重发相同帧。服务端先以 operation ID 查已提交事件，重发返回原 ACK，无须当前文档仍有该节点（它可能后来被删除）。如果 ID 已被无主观察或无法证明节点由该增量新引入，拒绝并明确提示，不事后认领或猜测作者。多标签页、多 worker、ACK 丢失、无因果依赖与权限变化须有真实协议用例。
6. 通知投递由数据库事件驱动，不在 WebSocket 写路径同步调用 IM/外部渠道。投递失败或 worker 崩溃时由定时扫描重新领取；领取使用数据库行锁/租约并考虑并发与过期，最终以数据库唯一约束去重，Redis、SSE 只做缓存和实时加速。
7. 与现有离线语义一致：断网时本地普通内容仍可编辑，提及保持待确认状态；恢复连接后发送。页面在未收到持久化 ACK 前刷新或关闭，内存中的未同步编辑和提及仍可能丢失，不能承诺离线持久送达；界面必须显示未同步状态。

### 数据与通知投递

新增 `ProjectDocumentMentionEvent`（位于 `backend/app/models/colsland.py`，以现有模型注册及部署初始化约定建表）：

| 字段 | 用途 |
|---|---|
| `id` | 事件 UUID 主键 |
| `document_id`、`project_id`、`team_id` | 权限和消息中心归属；文档/项目删除时级联清理 |
| `mention_id`、`recipient_id`、`actor_id` | 出现标识、目标和认证操作者；删除用户时按 FK 策略保留/清理，不能把姓名快照当用户 |
| `operation_id`、`through_update_id` | 关联已提交的本地 Yjs 操作和重建边界；历史归档不应让待处理事件无法验证 |
| `status`、`attempts`、`next_attempt_at`、租约字段 | `pending` / `processing` / `delivered` / `cancelled`；支持 worker 失效恢复及有限退避 |
| `notification_id`、时间戳 | 已创建通知的稳定关联和处理时间 |

- 唯一约束 `(document_id, mention_id)`；索引支持领取到期 pending 事件和回收过期租约。事件去重记录至少保留至文档删除，避免历史恢复或归档后重发；可清理租约/错误细节，但不可提前删除唯一键。待处理事件依赖的更新不能先被历史保留任务清除；归档后必须仍能读取验证。
- 校验通过后事务内按事件唯一性创建 `Notification(scope=user, team_id=项目团队, user_id=接收者, type=colsland.document_mention, source=biz)` 并关联事件；禁用自动通知开关不影响该个人站内通知。新类型不需要接入外部渠道。
- 复用系统会话和现有 IM 展示，但要补齐**该类型**的可靠桥接：不可使用吞异常的 `bridge_notification_to_im` 返回值作为成功依据。事件领取、通知关联、消息写入必须有明确可重试状态；消息使用由事件/通知确定的稳定身份，并通过数据库唯一性及事务保证消息和事件状态一致。避免现有实时桥接与 `sync_legacy_notifications_for_user` 同时回填同一通知；为该类型统一处理入口或在会话锁内做同一幂等校验。
- `send_system_message` 当前写消息、会话摘要、Redis 未读和广播并非同一事务；实施时需让该类型的消息和会话状态具备可重试的原子提交，Redis 未读失败时失效/按数据库重建，SSE 发布失败不丢持久消息。禁止用“查到已有消息就返回”跳过对半完成会话/未读状态的恢复。
- 消息内容只含通用“有人在文档中提及了你”和内部入口，不携带文档正文、标题或其他敏感快照；因此接收者之后失权也不会从已经送达的 IM 消息中读到文档内容。展示/跳转文档时重新鉴权；文档不存在或无权时使用统一不可用提示。
- 消息中心按 `team_id` 展示：必须让用户能从全局未读入口切换到项目所属团队并看到该消息。`MessageCenterDialog` 当前只读取 `currentTeam`、自身没有团队选择器；在对话框内复用已有 `TeamSwitcher`，用户可主动切换，不在进入项目时覆盖其他团队上下文。在独立 `/colsland` 的项目布局内复用已有 `MessageCenterLauncher` 和 `TeamProvider`，不依赖仅存在于平台布局的顶栏；入口应同时显示项目团队归属。
- `chat-window.tsx` 针对该业务类型渲染可访问的站内跳转按钮，只接受由服务端结构化 project/document/mention UUID 构造的内部路径，不直接信任任意 `link_url`；点击后关闭弹窗并导航。

### 新旧客户端与部署

新增行内节点会改变协作文档 schema；旧编辑器遇到未知节点可能删除或破坏内容，不能只检查现有 `unsupportedBlockTypes`。采用两步上线：

1. 先部署能识别 `mention` 的所有前端、协作协议和后端，发提及入口保持关闭。引导/快照检测同时覆盖未知的**行内**类型；服务端票证/连接记录客户端 schema 能力，缺省按旧版处理。
2. 确认所有 API worker 已升级后再开启插入。开启前关闭或阻止仍在编辑的旧能力连接，之后旧客户端不能获得可读写的协作票证并提示刷新升级；新旧 schema 不能同时向含提及的同一文档写入。需覆盖滚动发布、多标签旧页面、过期缓存和回滚。

回滚前先关闭新提及入口并阻断不认识行内节点的旧编辑器；保留新 schema 读取能力、事件表、已有通知和 Yjs 日志。**不能直接回滚到不识别 `mention` 的旧前端后继续编辑**；如需彻底回退，先在维护窗口备份并迁移提及节点为可读纯文本，再验证无未知节点后放行旧客户端。

滚动期间必须让**票证请求与 WebSocket 都落在已升级实例**（或先排空旧实例）。实测旧实例签发的 ticket 不含 `mention` claim，落到新实例后在含提及文档上直接 HTTP 403（关连接先于 accept）；新旧实例经负载均衡同时接客会出现成批失败，且旧实例仍可能向 legacy 客户端下发含提及状态。

### 上线门禁实施与验证

- **设计**：新增后端环境变量 `COLLAB_MENTIONS_ENABLED`，默认关闭，仅拒绝新提及意图；已提交意图重放仍必须获得 ACK，已有 mention 节点、同步及历史恢复保持可读。前端票证响应包含该能力，未明确启用时不显示提及菜单。服务端始终复核开关，不能信任前端。
- **部署**：首次混合部署期间所有新 worker 保持默认关闭，全部旧 worker 下线且新客户端已部署后，统一开启所有新 worker；回退前先统一关闭并保留支持 mention 的后端和编辑器。该开关不阻止旧后端或任意普通 Yjs 更新写入 mention，不能作为绕过维护窗口、数据迁移或信任边界的保证。
- **验证**：覆盖默认关闭、新提及拒绝、已提交意图重放、开启后允许，以及前端隐藏菜单；在隔离环境分别启动旧版和新版 worker，检查关闭阶段及切换阶段行为。真实 provider ACK 故障、Celery 崩溃和浏览器恢复继续单独验证。
- **演练结果**（隔离 PostgreSQL/Redis，`HEAD` 旧版 18002、门禁关闭 18003、门禁开启 18004、无门禁新进程 18000/18001）：关闭态票证 `mentions_enabled=false` 仍可读可编辑，新意图收到错误 ACK 且不落库，重放已提交意图仍返回 accepted 且不重复；开启态允许。含提及文档的旧能力票证在 18003/18004 均为 HTTP `426`，旧 socket 在普通同步、mention 专用帧两类路径上均于内容下发前收到 `4406`，旧票证打到新 worker 握手 HTTP 403。
- **混合部署真实缺口**：旧 worker（18002）对含提及文档仍签发 200 票证、接受旧 socket 并下发含提及的 Yjs 状态；它不识别 mention 总线帧，新 worker 提交的节点不会到达其房间，其客户端连接保持。无门禁的新进程会无条件接受新意图。因此安全顺序必须是“先部署支持 mention 的前后端（门禁关闭）→ 重启**全部** worker → 旧 worker 全部下线 → 统一开启门禁”，门禁不能替代该顺序、维护窗口或数据迁移。
- **前端限制**：已用真实浏览器补验。门禁关闭时在文档开头输入 `@ali` 不出现候选菜单（`menuCount=0`），门禁开启时同一位置出现候选 `mention_alice`，两者均已截图确认。接收者消息中心出现“新的文档提及”，点击“打开文档”后消息中心关闭、URL 带上 `mention=<id>`、节点获得 `2px solid var(--primary)` 高亮，节点状态为 `delivered`。
- **Gunicorn + 负载均衡演练**（nginx:alpine，两个 Gunicorn 实例各 4 个 UvicornWorker）：6 条 WebSocket 经 nginx 交替落到两个实例，跨进程/跨实例文本与 mention 全部收敛，mention ACK 正常，事件落库。单实例优雅退出（SIGTERM）时其 4 条连接收到 1012，经代理首次重连全部成功，重连后全量状态完整、无内容丢失或重复。
- **混合版本的额外边界**：旧实例签发的 ticket 不含 `mention` claim；文档含提及时，新实例对该 ticket 在握手阶段返回 **HTTP 403**（关连接先于 accept，无法用 426/4406 表达）。经 nginx 轮询时实测 4/4 同类握手失败。因此滚动期必须把 ticket 请求与 WebSocket 都路由到已升级实例（或先排空旧实例），不能新旧实例同时承接同一批客户端。旧实例仍会向 legacy 客户端下发含 mention 的完整状态，且不消费 `M` 总线帧，跨版本 room 会分叉且不关闭旧连接。
- **环境既有问题**：直接以 `gunicorn -w 4` 冷启动时，4 个 worker 的 lifespan 并发执行 schema 初始化会触发 PostgreSQL 死锁（`DeadlockDetectedError`，`Worker failed to boot`）；本次演练用 `-w 1` 启动后再 `SIGTTIN` 扩到 4。该问题与本次提及改动无关，属于既有的启动期 schema/seed 并发问题，需单独提取为一次性初始化任务。

## 实施计划

### 阶段 1：内容模型与兼容上线

- **文件**：`frontend/lib/collab/document-schema.ts`、新增行内提及实现与测试、`frontend/lib/collab/use-collaborative-document.ts`、`backend/app/api/v1/colsland/endpoints/documents.py`、`backend/app/collab/auth.py`、`channel.py`、`server.py`。
- **逻辑**：注册提及原子节点及纯文本导出；编辑、Yjs bootstrap、历史视图使用一致 schema；识别未知行内类型并拒绝破坏性编辑。票证/连接携带 schema 能力，提供上述两步上线门槛与旧连接阻断。
- **验证**：真实 BlockNote JSON → Yjs → JSON 保留身份和标签；历史/只读渲染；不识别提及的旧客户端无法写入；普通历史文档无需迁移即可打开。

### 阶段 2：候选成员与权限

- **文件**：`backend/app/api/v1/colsland/endpoints/documents.py` 或同目录提及端点、`backend/app/api/v1/colsland/access.py`、`backend/app/schemas/colsland.py`、`frontend/lib/api/colsland.ts`、对应后端测试。
- **逻辑**：实现限定当前文档/项目的候选搜索、稳定分页和最小响应；复用权限定义，限制本人及失效账号。服务端分别在请求、写入、投递时按职责检查权限。
- **验证**：owner/editor/viewer、项目外同团队用户、未加入项目的团队管理员、跨团队、停用和无全局读权限用户，逐一对照真实 `check_project_access`；越权与不存在的文档不泄露信息。

### 阶段 3：提及事件和协作协议

- **文件**：`backend/app/models/colsland.py`、`backend/app/models/__init__.py`、`backend/app/collab/{protocol,channel,server,store,mentions}.py`、`frontend/lib/collab/local-transaction.ts`、相关测试。
**进展**：意图帧、ACK、原子持久化和旧客户端阻断已接入。真实 WebSocket 在两个独立 API worker 之间通过 Redis 同步提及，同一操作重放收到 ACK，PostgreSQL 仅保留一条事件。真实权限查询中发现并修复 `values_list().first()` 不受支持导致的 1011 错误。
**剩余验证**：实际滚动发布期间的混合版本与并发删除。
**本轮验证**：真实 `y-websocket` provider 与 BlockNote 在隔离 PostgreSQL/Redis、两个新 API worker（`COLLAB_MENTIONS_ENABLED=true`）上验证：双向普通编辑跨 worker 收敛；`connect:false` 第二标签页只经 BroadcastChannel 收到初始文档；pending mention 的 fork 增量在确认前不进入主文档、BroadcastChannel 或另一 worker；连续丢弃两个真实 ACK 后同一 224 字节意图帧原样重发，断开重连后第三次重发获得 accepted；最终数据库恰有 1 条事件和 1 条 `local_transaction` 更新。
**本轮修复**：ACK 单独丢失而连接保持健康时，原实现只在重连时重发，界面会永久 pending。`installMentionDelivery` 现按 3 秒周期原样重发未确认意图并在 settle/dispose 时停表；新增 fake-timer 回归，协作相关前端测试 29 项通过。
- **验证**：隔离 PostgreSQL、Redis、两个 API worker 和真实 WebSocket 已执行跨 worker 同步、提交后断开并向另一 worker 重发同一操作、单事件去重；未读取原 ACK 模拟客户端未收到确认。旧能力连接跨 worker 收到 4406，随后重连被拒。该测试不等于真实浏览器 provider 的重连测试或旧版本服务滚动部署演练。

### 阶段 4：个人通知与可靠 IM 投递

- **文件**：`backend/app/tasks/document_mentions.py`、`backend/app/core/celery.py`、`backend/app/services/{im_system_bridge,im_service}.py`、`backend/app/core/init_data.py`、`backend/tests/tasks/test_document_mentions.py`、双语消息目录。
- **进展**：事件租约重试、投递前接收者授权复核、通知/IM/会话事务写入、数据库序号分配、未读缓存刷新、旧通知回填排除和 Celery 周期扫描已实现。事件投递和项目成员候选接口测试已运行通过。
- **剩余验证**：真实 broker 可见性超时重投已完成（见下）。旧数据中已经存在的重复系统会话仍需单独评估修复，当前变更不合并历史会话。
**本轮验证**：独立 Celery worker（`-Q mentioncrash`）在真实代码边界 `SIGKILL` 自身，覆盖领取后、事务内、提交后刷新前、刷新中、`_mark_delivered` 前、`delivered` 后、刷新失败、租约被抢占的双投递、事务异常、重试预算和批量领取后崩溃。所有提交后切点最终为恰好一次通知/消息，`client_msg_id` 与 `(conversation_id, seq)` 无重复；批量用例序号 1,2,3 且 `latest_seq=3`；预算用例 attempts=9 转 `failed` 且无通知。
**本轮修复**：租约被其他 worker 回收后，落后尝试的 `_reschedule_event`/`_cancel_event` 会先读后写并把 `delivered` 覆盖回 `pending`/`failed`/`cancelled`。新增 `_set_status_unless_terminal`（`exclude(status__in=TERMINAL_STATUSES)` 条件更新）供两者使用；新增终态不可回退回归，投递任务测试 10 项通过。
**真实 broker 重投**：隔离 Redis（独立 db/队列）上把 `visibility_timeout` 设为 15s，worker A 领取后阻塞；未做任何显式投递，broker 自动把同一 task id 重投给 worker B。重投发生在业务租约仍有效时，B 的领取被租约过滤为 `claimed=0`，不写业务行、不增加 attempts；租约到期后由 beat 的正常任务 reclaim 并交付。最终 1 条通知、1 条消息、`latest_seq=1`，无重复。可见性超时是“可恢复资格”，实际恢复受 kombu `restore_visible` 节流影响（本次约 90s），不能当作重投 SLA。
**通知可读性**：提交意图时从 `current_state + intent.update` 提取提及**直接所在块**的纯文本（不含子块/子段落，最多 200 字，空白折叠），存入事件 `excerpt` 列；投递时再取提及者用户名与当前文档标题，生成“{actor} 在《{document}》中提到了您：\n\n“{excerpt}”\n\n打开文档查看相关内容。”。历史事件 `excerpt` 为空时回退到原文案。内容只投递给通过的接收者，不再刻意省略标题/正文。
- **验证**：隔离 PostgreSQL 上四路并发领取 12 条事件无重复；并发投递同一用户的两条事件产生一个系统会话和序号 1、2。真实停止 Redis 后事件保持待重试，恢复后投递成功且无重复。真实 Celery worker 已在领取事件后、消息事务阻塞时被强制终止，测试人为加速租约到期后恢复投递并确认一条消息；该验证不涵盖提交后的所有崩溃切点。前端 `tsc --noEmit` 发现提及候选类型、发送帧类型及重复翻译类型错误，修复后通过。
- **重连验证**：在真实浏览器打开系统会话，使用网络离线模拟断开 SSE，离线期间通过隔离 PostgreSQL/Redis 投递提及通知；恢复网络后，无需关闭对话框即可看到新通知。消息中心测试覆盖同一路径（21 项通过），SSE 客户端测试单独运行 3 项通过。混合运行两类测试时 Bun 模块 mock 相互污染，合计运行失败，须隔离执行。
- **已读保护**：重连补取不依据可能过期的未读数自动标记整个会话已读，避免遗漏窗口外消息；消息中心回归测试 21 项通过。

### 阶段 5：消息入口、混合版本安全、端到端回归与文档

- **文件**：`frontend/components/im/{chat-window,message-center-dialog,message-center-launcher}.tsx`、`frontend/app/colsland/_components/{workspace-frame,document-editor,rich-editor}.tsx`、协作票证/能力检查、用户/API 文档与中英文 changelog。
**进展**：消息中心支持手动切换团队；独立 `/colsland` 工作区有消息中心入口。文档提及消息只用结构化 UUID 构造内部链接，点击关闭消息中心并导航，文档同步后定位节点，节点缺失显示提示。不识别内联 mention schema 的客户端在提及文档创建票证时被拒绝，旧连接在房间 admission、提及应用前、跨 worker fan-out 及周期性重验中关闭。Colsland API 参考现已记录候选搜索权限/分页参数、票证 `mention_schema` 能力声明、旧客户端 HTTP 426 与 WebSocket 4406 拒绝条件。
- **验证**：两个独立来源分别登录不同用户后在同一文档编辑并看到双方内容；编辑者从候选菜单插入提及后，两端观察到相同 mention UUID。接收者从其他团队打开消息中心，切换到项目团队，点击提及通知后进入正确文档，URL 中 mention UUID 与文档节点一致。真实 provider 在两个新 worker 上完成并发编辑、pending 隔离、ACK 丢失重连与跨 worker 收敛（本轮专项）。
- **前端能力回归**：协作钩子测试验证票证缺省时关闭、明确启用时开放（7 项通过），TypeScript 检查通过；`@` 菜单在关闭态不挂载由 `mentionEnabled` 代码路径约束，未做浏览器视觉验收。
- **普通同步防护**：普通同步及跨 worker 普通更新在房间 admission 锁内检查合并后的 Yjs 状态，含提及时先关闭旧 schema 客户端，再应用更新；本地 `SYNC_STEP2`/`SYNC_UPDATE` 不再交由 `YRoom` 在锁外应用。本地与跨 worker 单元回归通过；真实 PostgreSQL/Redis、两个新 API worker 的 WebSocket 复测中，`SYNC_STEP2` 和 `SYNC_UPDATE` 均使另一 worker 的旧客户端在收到 mention 前以 4406 关闭。旧版 worker 混合部署已演练，结论见“上线门禁实施与验证”。
- **部署风险**：`COLLAB_MENTIONS_ENABLED` 默认关闭；票证告知前端是否显示入口，服务端拒绝新的提及意图但允许已提交意图重放。关闭/开启/重放与票证能力的后端回归通过；前端 TypeScript 与协作钩子测试通过（含门禁开/关）。隔离环境已演练旧版、门禁关闭、门禁开启三种 worker：新代码对旧连接的保护成立，但**旧 worker 对含提及文档仍可读写**，无门禁的新进程也会接受新意图。安全顺序为“部署支持 mention 的前后端（门禁关闭）→ 重启全部 worker → 旧 worker 下线 → 统一开启”；不能将新旧 worker 混合运行视为安全，也不能直接回滚到不识别 mention 的旧版本。

**环境**：隔离 PostgreSQL、Redis、Qdrant、两个 API worker、Celery worker/beat 和本地前端；未对已有服务或生产数据注入故障。

## 测试策略

- **正常路径**：文本/列表/表格中选择多名成员；同一个人被主动选择两次；两协作者不同位置并发编辑；接收者在另一团队时切换到正确系统会话；重开页面后节点仍保持目标 ID。
- **错误与边界**：无候选、异步搜索乱序、中文输入法、邮箱和代码块；被提及人/操作者权限变化、跨团队、停用或未审批账号；文档/文件夹删除；异常 update、大小超限、伪造标签或 ID。
- **一致性**：更新已落库但 ACK 丢失；ACK 前重连/多 worker/跨标签页、无主 ID 冲突；事件已提交但通知或 IM 尚未写入；IM 已写入但 Redis/SSE 故障；后台任务重复与租约过期；历史归档期间投递恢复。断网刷新导致尚未同步的内存编辑丢失应有明确反馈，不能当作已送达。
- **回归**：多端 Yjs 收敛、原有作者归属和会话边界、历史预览及恢复、撤销重做、媒体和嵌入块、普通通知/审批消息及未读统计。新旧 schema 混用和部署回滚单独测试。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 派生快照滞后、同步重放被误当成新提及 | 事件只来自明确的本地提及意图，与 Yjs 更新同事务落库；按出现 ID 幂等 |
| 权限变化导致通知泄密 | 仅允许当前项目成员；发起和投递各复核；通知只投递给有权限的接收者，内容包含提及者、文档标题与提及所在段落摘要；打开时再次鉴权 |
| 多 worker、握手顺序或崩溃丢/重通知 | ACK、持久化事件、数据库唯一键及可恢复投递；覆盖普通同步先行、ID 无主冲突和不同故障切点 |
| IM 双路径重复或未读缓存错误 | 该类型统一桥接去重；消息/会话写入事务化，Redis 故障按数据库恢复 |
| 旧编辑器破坏新行内节点 | 票证签发和 WebSocket 授权都会检查权威 Yjs 状态；房间 admission 关闭 legacy 连接，提及在本地 apply 前及跨 worker apply 前关闭 legacy socket，定期重验覆盖错过 Redis fan-out 的连接；部署仍须遵循先部署识别 schema 的版本、后开放提及的门槛。 |
| 数据库锁/重试无法由 SQLite 单测证明 | 已在隔离 PostgreSQL 上完成并发领取、租约过期、真实 worker `SIGKILL` 各切点、Redis 故障恢复和双 worker 收敛验证；SQLite 单测仅作回归。 |
| 长期事件与历史归档增量成本 | 每次实际选择仅一条事件而非每次键入一条；去重键随文档生命周期保留，待处理事件保护其依赖数据 |

## 已完成的方案可行性检查

这部分 PoC 仅验证客户端 Y.Doc/editor 隔离、示例并发插入收敛和 ACK 后的撤销顺序，不等同于真实 provider/server 协议验证。当前代码已实现提及 schema、候选搜索、独立提及意图帧与 ACK、更新和提及事件原子持久化、耐久通知/IM 投递、消息入口、导航及定位；文档/代码里的旧客户端检测、连接阻断和明确升级提示也已实现。相关后端测试及前端提及 hook、消息/导航测试已通过。普通协作 `append_update` 曾缺少 `observe_client_ids` 导入；对此新增存储测试不仅暴露该缺陷，也暴露测试夹具使用固定团队名导致同文件多例冲突，两处均已修复，之后存储测试 16 项通过。
后续专项已在隔离 PostgreSQL/Redis、两个 API worker、真实 provider/BlockNote 和真实 Celery worker 上补齐：提交前 fork 隔离、BroadcastChannel 隔离、连续丢 ACK 后原样重发与重连恢复、跨 worker 收敛、提交后各崩溃切点恰好一次投递、Redis 故障重试，以及旧版/门禁关闭/门禁开启三种 worker 的滚动升级演练。性能与 SSE 重连路径见阶段 4。仍未做浏览器视觉验收，也未在真实负载均衡与 Gunicorn 多 worker 下演练；发布须遵守“全部 worker 重启后再开启门禁”的顺序。
