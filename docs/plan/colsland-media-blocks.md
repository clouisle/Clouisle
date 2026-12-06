# 协屿媒体块支持设计

## 背景与目标

协屿文档目前只允许文本类 block（`documentBlockSpecs` 过滤掉 `image/audio/video/file`）。媒体块的数据形态早已确定：block 的 `props.url` 存引用，文件本体在 `Asset` + `ProjectAsset`，URL 为受保护的 `/api/v1/upload/files/projects/{yyyy}/{mm}/{filename}`。协作引导检测到媒体块会明确报错。

本阶段目标：

1. 在协作编辑器中正常插入、渲染、播放/下载四类媒体块。
2. 文档只存稳定引用，不存 base64、不存短期签名 URL。
3. 受保护资产的鉴权在浏览器端成立（`<img>`/`<video>` 无法带 Bearer 头）。
4. 历史文档中的媒体块可以直接进入协作模式，不再被引导拦截。
5. 删除/移到回收站的资产在文档中显示可理解的占位，不丢引用。

## 非目标

- 评论、媒体块级历史、附件内联预览（PDF/DOCX 等已有独立文件预览体系）。
- 外部 URL 媒体的自动转存（涉及下载外链、版权与 SSRF，需单独设计）。
- 跨文档资产引用去重与"被 N 篇文档引用"的反查（后续）。
- 服务端签名 URL / CDN 直出（作为 v2 性能优化，见末尾）。

## 实施状态（2026-11-09）

- 阶段 1-5 已实施：项目资产允许 audio/video；编辑器 `uploadFile` 走项目资产；媒体块使用稳定 URL + 可选 `assetId`；渲染优先签名 URL、回退鉴权 blob；外部 URL 默认拦截并提供导入；文档快照同步资产引用，删除资产前提示引用数；签名 TTL 可配置。
- 与原计划的差异：签名 URL 绑定的是「storage_key + 有效期」而不是用户/项目（浏览器缓存友好，按短时 bearer 链接对待）；引用统计基于 JSON 快照写（最多滞后一个快照周期），不是实时 Yjs 状态。
- 追加需求（同日实施）：拖拽/粘贴多个文件时插入一个 `mediaRow` 块，从左到右排布，不再一个文件一个块；块内可逐项移除。侧边栏资产、回收站资产与编辑器文件块统一复用知识库的 `FileTypeIcon`；编辑器上传/导入后立即刷新侧边栏文件树。
- 验证：后端 `tests/api tests/core tests/collab` 全量通过；前端 `tsc`、`bun test --isolate`、ESLint、i18n lint、生产构建通过。

## 关键事实（现状）

| 事实 | 位置 |
|---|---|
| 项目资产上传返回受保护 URL | `POST /api/v1/colsland/projects/{id}/assets`，`serialize_asset` → `asset_url(storage_key)` |
| 文件读取需要 Bearer 或 API Key | `GET /api/v1/upload/files/...` → `authorize_protected_asset`；`projects` 属于受保护分类 |
| 媒体块 props | `image`: `url/caption/name/showPreview/previewWidth/…`；`audio/video`: 同前无 `previewWidth`；`file`: `url/caption/name` |
| 上传限制 | `MAX_PROJECT_ASSET_SIZE = 50 MiB`；`ALLOWED_IMAGE_TYPES ∪ ALLOWED_DOCUMENT_TYPES`，**不含 audio/video** |
| BlockNote `uploadFile` | `(file, blockId?) => Promise<string | Record<string, unknown>>`，可一次设置多个 props |
| 现有鉴权媒体渲染 | `knowledge-bases.ts` / `packages.ts` 已使用「带 Bearer 的 fetch → blob URL → revoke」模式 |

## 总体设计

### 1. 数据模型

- 文档（JSON 与 Yjs）继续只存 **稳定的受保护 URL**：
  `props.url = /api/v1/upload/files/projects/2026/11/<unique>.<ext>`
- 不写入 blob URL、不写入会过期的签名参数。
- v1 不新增 `assetId` prop；storage_key 可从 URL 推出。若后续需要资产生命周期反查，再以 **可选 prop** 形式加入（旧文档不受影响）。

### 2. 上传流程

编辑器级 `uploadFile(file, blockId)`：

1. 校验 `canEdit`（viewer 直接拒绝）。
2. 客户端预检大小（≤50 MiB）与 MIME。
3. `FormData` 调 `POST /projects/{id}/assets`（可带当前文件夹 `folder_id`）。
4. 返回 `{ url, original_name, content_type, size }`；返回对象同时设置 `url` 与 `name`（BlockNote 支持返回多字段）。
5. 失败时 toast 使用后端 `msg_key`（类型/大小/权限）。

后端补充：

- 允许 audio/video 类型（`mp4/webm/mov/mp3/wav/ogg/m4a`）。
- 保持 50 MiB 上限；后续可按类型给更小的上限（如音频 20 MiB）。
- 上传即为项目资产，出现在文件树中；即使最终未插入文档也会保留（用户可手动删除）。

### 3. 渲染：默认渲染 + 鉴权 blob

`<img src="/api/v1/upload/files/...">` 无法携带 Bearer。方案是 **包装默认 block 渲染**：

```
base = defaultBlockSpecs.image
spec = {
  ...base,
  implementation: {
    ...base.implementation,
    render: (block, editor) => {
      const result = base.implementation.render(block, editor)
      resolveProtectedUrl(block.props.url).then(blobUrl => {
        const media = result.dom.querySelector('img, video, audio, a')
        if (media) media.src/href = blobUrl
      })
      return result  // 保留 captions、resize、拖拽等默认交互
    },
  },
}
```

- **URL 策略**：只解析同源、以 `/api/v1/upload/files/` 开头的 URL，或显式配置的可信域名；其它 URL（历史外部链接）渲染为「外部媒体已禁用」占位，不发请求。
- **缓存**：模块级 `Map<storage_key, {url, refs}>`。同一文档多个块/多个 render 只 fetch 一次；组件卸载时 `refs--`，归零后 `revokeObjectURL` 并删除缓存；缓存设上限（如 32 项，LRU）。
- **失败态**：401/403/404（已删/回收站/无权限）→ 用占位元素替换媒体元素并显示「文件不可用」，保留 block props。
- **file 块**：默认渲染的下载链接改为先鉴权 fetch，再以 `download=original_name` 触发保存。
- **video/audio**：同样替换 `src`；`blob:` 支持拖动进度、Range 不再必要（整个文件一次加载，受 50 MiB 上限约束）。
- **SVG**：只作为 `<img>` 渲染，不提供在新窗口直接打开 blob 的入口。

### 4. schema 与协作

- `documentSchema` 不再过滤四类媒体 block；`EXCLUDED_MEDIA_BLOCKS` 删除或改为显式白名单。
- `blocksToYDoc` 使用同一 schema → 历史文档可正常播种；Yjs 中它们就是普通 ProseMirror 节点，URL 是字符串属性，参与 CRDT。
- `unsupportedBlockTypes` 改为「schema 不认识的类型」检测（用于未来自定义块），媒体块不再命中。
- 并发编辑同一媒体块 URL/说明文字由 Yjs 合并；资产文件本身不可变，无冲突。

### 5. 权限与可见性

- 上传：`project:update`（editor/owner）；viewer 界面不可见且 `uploadFile` 拒绝。
- 查看：沿用文件路由的 scope 授权；项目 viewer 可以 fetch。
- 资产移入回收站：文件仍可能存在（软删），v1 以实际 fetch 结果为准；永久删除后显示不可用占位。
- 跨团队：项目资产 scope 为 project，非项目成员 fetch 返回 403/404，文档里只显示占位（不泄露内容）。

### 6. 限制与观测

- 单资产 50 MiB；单文档媒体块数量由 8 MiB 的 Yjs 状态上限间接约束（URL 很小，实际上限很高）。
- 日志/指标：上传失败原因、blob fetch 失败次数、URL 策略拦截次数。
- 不改变协作消息大小上限：媒体永远不会进入 Yjs 消息，只有 URL/说明文字。

## 分阶段实施

### 阶段 1：后端媒体类型

- **文件**：`backend/app/api/v1/endpoints/upload.py`（扩展允许类型集合）、`backend/app/api/v1/colsland/endpoints/assets.py`（使用新的媒体类型集合与错误文案）。
- **逻辑**：新增 `ALLOWED_AUDIO_TYPES` / `ALLOWED_VIDEO_TYPES`；上传校验使用并集；扩展名映射补齐；保持 50 MiB。
- **验证**：mp3/mp4/webm 上传成功；exe 被拒；超限被拒；i18n 错误文案。

### 阶段 2：前端媒体 block 与上传

- **文件**：`frontend/lib/collab/document-schema.ts`、`frontend/app/colsland/_components/rich-editor.tsx`、新增 `frontend/lib/collab/media.ts`、`frontend/lib/api/colsland.ts`。
- **逻辑**：
  - `uploadFile` 调项目资产接口，返回 `{url, name}`；viewer 拒绝。
  - 用默认 spec 包装 render，替换 `src/href` 为鉴权 blob。
  - URL 策略、缓存/引用计数、失败占位。
- **验证**：四类块插入/拖拽/粘贴；第二个客户端能看到并播放；刷新后仍在；资产删除后显示占位。

### 阶段 3：协作引导与历史文档

- **文件**：`document-schema.ts` 的排除逻辑、`use-collaborative-document.ts` 的 `unsupportedBlockTypes` 检查、`document-schema.test.ts`。
- **逻辑**：媒体块不再被引导拦截；schema 不认识的自定义块仍报错。
- **验证**：含 image 块的历史文档可播种并在两个客户端渲染；种子 round-trip 保留 `props.url/caption/name`。

### 阶段 4：测试与文档

- 单元：schema 注册、URL 策略、缓存引用计数与 revoke、上传参数。
- 集成：两客户端插入图片并渲染；viewer 只读；资产回收站/永久删除后的占位。
- 文档：`endpoints/colsland.md` 增加媒体块说明与限制；`environment-variables.md` 若新增配置；CHANGELOG。
- 回归：`tests/api tests/core tests/collab`、前端 `tsc/bun test/eslint/build`。

### 阶段 5（v2，可选）：性能与生命周期

- 签名媒体 URL（短期、scope 绑定）替代 blob：浏览器可缓存、减少每客户端完整下载；文档仍只存稳定 URL，渲染时换取签名地址。
- 媒体块 `assetId` 可选 prop + 「被 N 篇文档引用」提示 + 删除前警告。
- 外部 URL 一次性转存工具（显式确认、限制域名与大小）。

## 当前实现补充：文档内自定义媒体视图

- `frontend/lib/collab/media-view.tsx` 提供图片、音频、视频的统一 React 视图：自行绘制播放/暂停、进度、时间、静音、倍速菜单（0.5×–2×）与视频全屏，自行处理加载/失败/外部拦截状态，不再输出浏览器原生 `controls`。
- 块渲染由 `media-specs.ts` 替换默认 render 并挂载上述视图，保留默认 propSchema（`caption`、`showPreview`、`previewWidth` 等），旧文档可继续加载；`showPreview: false` 渲染紧凑入口。媒体行复用同一视图。
- 认证 URL 解析（签名刷新、blob 引用计数）统一走 `useMediaSource`，与原 `bindMedia`/`applyMediaSource` 行为一致。
- 视频容器无画面轨道（仅有音轨的 MP4）在 `loadedmetadata` 后按 `videoWidth/videoHeight === 0` 判定，直接复用 `colsland-media-audio` 音频卡片结构与样式（文件名按钮 + 控制条 + 间距），与 `.m4a` 预览一致；媒体元素解码失败（`error`）显示明确失败提示，不保留卡死的播放器。
- 预览页中同类型容器使用更高优先级的音频卡片样式，避免预览的全屏黑色布局覆盖无画面判定。
- 会跳转详情页的媒体（文件块、图片、音频、媒体行条目）采用两步点击：首次点击选中所在块（`selectEditorBlock`），同一目标再次点击才打开；普通视频画面单击仍是播放/暂停。
- 自定义媒体块 DOM 保留 `data-url` / `data-name` / `data-asset-id`，编辑器右键“查看文件”与文件跳转依赖这些属性解析目标；缺失时菜单不展示可查看入口。
- 只读历史预览通过 `setMediaReadOnly` 信号把已挂载播放器的 `preload` 切换为 `none`，打开历史不再发起媒体元数据/字节请求；媒体行音频同样延迟到点击播放。成员名册按项目缓存 60 秒，避免历史切换时重复请求。
- 内联格式工具栏颜色弹层的文字/背景列各追加一个与预设项一致的「自定义」入口：彩色 A 预览、右侧选中勾号与系统取色器；选中文本可直接应用任意十六进制。hex 样式存入 BlockNote mark，按值生成 CSS 规则渲染，历史预览同样生效。
- 图片/视频/音频/文件/embed 块的拖拽菜单「颜色」使用自定义色板（在当前菜单内展开，避免 hover 子菜单在指针移入时关闭）：文字与背景各有预设色块、系统取色器（任意十六进制）与「默认」清除项；颜色存入 `customTextColor`/`customBackgroundColor` 并以内联样式应用到块，绕开 BlockNote 的固定枚举色板。
- 图片/视频块支持编辑态拖拽右侧手柄调整宽度（最小 160px），宽度写入块属性 `previewWidth`，协作者与历史预览沿用；居中为独立的块配置 `previewCentered`（块拖拽菜单「居中显示/取消居中」切换，仅图片/视频；菜单项图标统一 16px，删除项使用垃圾桶图标），仅当同时设置了宽度且开启居中时通过 `margin-inline: auto` 生效；缩放本身不再隐式居中，只读历史隐藏手柄。
- 图片使用 `loading="lazy"` + `decoding="async"`，文档打开时只加载视口附近的图片；签名 URL 换取仍按块进行（廉价 JSON），URL-only 旧媒体的 Blob 获取仍是挂载即下载。
- 媒体样式只引用项目中已定义的颜色变量（`--muted` 等）；此前使用的 `--surface` 未定义，导致卡片背景透明。
- 视频控制条以底部渐变遮罩叠加在画面上（白色控件），不再作为独立白条贴在文档背景上；音频卡片增加 1px 边框，避免与白色文档背景融为一体。
- 倍速通过 `playbackRate` 同步与 `ratechange` 事件回显；小尺寸媒体行隐藏倍速入口，避免控制条拥挤。
- 媒体行（多文件块）由横向滚动改为 `flex-wrap` 自动换行；文件卡改用 `flex: 1 1 200px` 且 `max-width: calc((100% - 16px) / 3)`，一行最多三张并随容器收缩，条目 `max-width: 100%` 避免裁切。
- 媒体样式拆分到 `lib/collab/media-view.css`，由 `media-view.tsx` 引入，使文档块、媒体行与预览详情页无需加载编辑器样式即可使用。
- 预览详情页（`components/file-preview/file-preview-panel.tsx`，Colsland 资产页与知识库预览共用）的图片/音频/视频改为同一套自定义视图：视频全屏铺满面板、控制条浮底，音频居中卡片，图片保留缩放视口。视频/音频不再包进缩放视口，避免无画面 MP4 的音频卡片被整体放大、控件尺寸失控。
- 视频全屏以媒体容器（画面 + 控制条）为单位：`:fullscreen` 下画面 `object-fit: contain` 铺满黑底，控制条浮于底部；按钮在 `fullscreenchange` 后切换为退出全屏；不支持容器全屏时降级到 `webkitEnterFullscreen`，`requestFullscreen` 缺失或返回非 Promise 不再抛错。
- 验证：`media-blocks.test.ts` 覆盖签名图片、视频/音频无原生 controls、自定义播放按钮触发 `play()`、媒体行视频、无画面 MP4 的音频式布局与解码失败提示、媒体行换行样式、全屏容器请求与 iOS 降级、预览音频卡片优先级；`file-preview-panel.test.tsx` 断言预览无原生 controls；三者与协作测试合计 140 项通过；文件块/图片/媒体行条目均验证首次点击只选中块、第二次才请求详情页。

## 测试策略

**Happy path**

- 上传 png/mp4/pdf 各一次，四类块正确渲染；caption/name 跨客户端同步。
- 刷新、断网重连后媒体仍可播放/下载。
- 引用计数：同一 URL 两个块只 fetch 一次，卸载后 revoke。

**错误路径**

- 非项目成员获取媒体 URL → 403/404，文档显示占位，不泄露内容。
- 资产永久删除 → 占位；恢复资产后刷新恢复。
- 外部 `http(s)` URL → 被策略拦截并显示「外部媒体已禁用」。
- 超 50 MiB、非允许类型 → 上传失败 toast。

**回归**

- 纯文本文档的协作、快照、导出、列表不受影响。
- 媒体块不进入 Yjs 消息体积（检查 update 大小）。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 包装 BlockNote 默认 render 依赖其内部 DOM 结构，升级可能失效 | 固定 0.57.x；renderer 只查 `img/video/audio/a`；升级时跑媒体交互测试 |
| 多客户端重复下载同一资产 | v1 用 HTTP/内存缓存缓解；v2 签名 URL + 浏览器缓存 |
| blob 泄漏内存 | 引用计数 + LRU 上限 + unmount revoke |
| 历史外部 URL 带来跟踪/隐私风险 | 默认拦截，不自动请求；只允许同源受保护路径或白名单 |
| SVG 作为图片的脚本风险 | 只以 `<img>` 渲染，不提供直接打开 |
| 软删资产仍可读取 | 以文件路由实际授权/状态为准；永久删除后占位 |

## 回滚

- 前端可将四类媒体重新加入排除集合，回到「明确报错」状态；已播种的 Yjs 文档仍保留节点，文本编辑不受影响。
- 后端允许类型扩展是加法，回滚不影响已有资产。
- 不涉及数据库结构变更。
