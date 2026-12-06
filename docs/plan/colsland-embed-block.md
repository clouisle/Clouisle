# 协屿网页嵌入块设计

## 背景与目标

文档需要嵌入网页与视频（B 站等），但打开文档即请求第三方页面会带来隐私、追踪与性能问题。目标是：块内可嵌入任意 http(s) 页面与常见视频站，默认不产生任何第三方请求，阅读者显式点击后才加载，并用沙箱限制 iframe 能力。

## 高层设计

- 新增 BlockNote 块 `embed`，props 仅保存 `url` 与 `title`，协作与历史都按普通原子块持久化。
- 已知视频站自动转换为官方播放器地址（B 站 `BV…`、YouTube、Vimeo），其他站点按原 URL 作为 iframe。
- 渲染分两态：
  1. 占位卡片：显示域名、链接、外部打开与“加载页面”按钮，提示文案作为卡片内 URL 下方的 10px 灰色小字，不请求第三方；
  2. 加载态：插入 iframe。
- iframe 固定 `sandbox="allow-scripts allow-same-origin allow-popups allow-presentation"`、`allow="autoplay; fullscreen; picture-in-picture; encrypted-media"`、`allowfullscreen`、`referrerpolicy="strict-origin-when-cross-origin"`、`loading="lazy"`；不授予 `allow-top-navigation`、`allow-forms`、`allow-modals`、`allow-downloads`。
- 只接受 `http:`/`https:`；`javascript:`、`data:`、`ftp:` 等直接拒绝并提示。
- 历史预览沿用同一视图：默认仍是占位，只读时隐藏“修改链接”。
- 增量日志中 `embed` 属于内容承载类型，删除后保留遮罩墓标。

## 实施计划

### 阶段 1：块与渲染
- **文件**：`frontend/lib/collab/embed-view.tsx`、`embed-view.css`、`document-schema.ts`。
- **逻辑**：自定义 render 挂载 React 视图；空块提供 URL 输入；提交后用本地状态立即切换为占位卡片，同时 `updateBlock` 持久化。
- **验证**：B 站/YouTube/Vimeo/普通站点解析正确；危险协议不生成 iframe；未点击前无第三方请求。

### 阶段 2：编辑器接入
- **文件**：`rich-editor.tsx`（slash menu 标签）、`history-diff-extension.ts`（内容承载类型）。
- **逻辑**：支持直接粘贴 `<iframe>` 标签：编辑器粘贴与块内 URL 输入都会提取 `src`（协议相对地址补 `https:`、解码 `&amp;`、拒绝非 http(s)），编辑器粘贴时插入新的 embed 块。关闭默认斜杠菜单，改用 `SuggestionMenuController` 注入“嵌入网页”项（别名 embed/iframe/web/网页），选中后替换触发段落；删除的 embed 块保留遮罩。
- **验证**：真实 BlockNote 编辑器插入/编辑/删除；历史预览显示墓标与占位卡片。

### 阶段 3：部署与安全
- **文件**：部署 CSP（`frame-src`）、反向代理说明。
- **逻辑**：允许目标站点被 frame；未列入 CSP 的站点会由浏览器拦截，属预期行为。
- **验证**：CSP 生效时 iframe 正常加载白名单站点，非白名单站点被拒绝且页面不报错。

## 测试策略

- 单元：URL 解析、危险协议拒绝、沙箱属性、点击前后 iframe 是否存在。
- 集成：编辑器插入空块后粘贴链接；历史预览删除墓标；媒体/预览回归。
- 回归：文档 schema 支持类型、历史空块过滤、协作同步不影响既有块。

## 风险与缓解

- 站点禁止被嵌入（X-Frame-Options/CSP）：占位卡片提示“该网站可能不允许被嵌入”，不伪造加载成功。
- 第三方 Cookie 与追踪：默认占位，点击后才加载；不自动带凭据。
- 同源 iframe 风险：若用户嵌入本应用地址，`allow-same-origin` 会赋予其自身源权限；如需更严格可限制为外域白名单。
- CSP 未放行：iframe 空白；在部署文档明确需要配置 `frame-src`。

## 回滚

- 移除 `embed` 块 spec 会使其变为不支持类型，含该块的文档将按既有规则拒绝打开；回滚前应先导出或清理这些块。
