# 工具指南

本指南介绍如何使用 Clouisle 的工具功能来扩展 Agent 能力。

---

## 目录

- [概述](#概述)
- [工具类型](#工具类型)
  - [内置工具](#内置工具)
  - [HTTP 工具](#http-工具)
  - [代码工具](#代码工具)
  - [数据库工具](#数据库工具)
  - [MCP 工具](#mcp-工具)
- [代码沙箱](#代码沙箱)
  - [可用模块](#可用模块)
  - [编写代码](#编写代码)
  - [限制说明](#限制说明)
- [创建工具](#创建工具)
- [测试工具](#测试工具)
- [在 Agent 中使用工具](#在-agent-中使用工具)

---

## 概述

工具允许 Agent 执行文本生成之外的操作，例如：

- 搜索网页
- 调用外部 API
- 使用自定义代码处理数据
- 与数据库和文件系统交互（通过 MCP）

## 工具类型

- [内置工具](#内置工具)
- [记忆工具](#记忆工具)
- [HTTP 工具](#http-工具)
- [代码工具](#代码工具)
- [数据库工具](#数据库工具)
- [MCP 工具](#mcp-工具)

### 内置工具

系统预置的工具，无需配置即可使用。

| 工具 | 描述 | 分类 |
|------|------|------|
| `get_current_time` | 获取指定时区的当前时间 | 时间 |
| `format_datetime` | 格式化日期时间字符串 | 时间 |
| `calculate` | 计算数学表达式 | 数学 |
| `unit_convert` | 单位转换 | 数学 |
| `web_search` | 站点统一配置的网页搜索（Tavily／博查 API Key，或自建 SearXNG 实例） | 搜索 |
| `fetch_webpage` | 获取并提取网页内容 | 网页 |
| `rss_feed_reader` | 抓取并解析 RSS 或 Atom 订阅源，返回结构化文章列表 | 网页 |

### 记忆工具

启用 Agent 记忆后，模型可以使用用户记忆图的读写工具。关闭自动提取时，读取工具仍然可用；写入工具受 Agent 记忆配置控制。

| 工具 | 用途 | 限制与行为 |
|------|------|------|
| `search_memory` | 查找相关的用户记忆实体 | 支持 `top_k`（限制在 1-10）、可选时间窗口和实体类型筛选 |
| `get_memory_subgraph` | 读取搜索结果关联的关系 | 最多接受 5 个种子 ID 或精确名称，遍历深度为 1-3，可按 `incoming`、`outgoing` 或 `both`（默认 `both`）方向遍历，并可筛选关系类型 |
| `update_memory_entity` | 更新或重命名记忆实体 | 使用搜索结果中的实体 ID 或精确名称；名称不唯一时必须使用 ID。重命名保留实体关系，并拒绝同类型实体已有的名称。 |

先使用 `search_memory` 找到候选实体；只有回答依赖实体关系时再使用 `get_memory_subgraph`。仅把返回的关系视为事实，不要推断结果中没有返回的边。

### HTTP 工具

调用外部 REST API，支持灵活配置请求。

**功能特性：**
- 支持 GET、POST、PUT、PATCH、DELETE 方法
- URL 路径或 URL 字符串、查询参数、请求头和请求体模板支持变量替换；候选变量来自工具参数与已声明的连接字段
- URL 模板在发送请求前渲染，最终 URL 会经过 SSRF 校验
- 安全的凭证存储
- 响应路径提取

**配置示例：**

```json
{
  "method": "POST",
  "url": "https://api.example.com/translate",
  "headers": {
    "Authorization": "Bearer {{api_key}}",
    "Content-Type": "application/json"
  },
  "body_template": "{\"text\": \"{{input}}\", \"target\": \"{{language}}\"}",
  "timeout": 30,
  "response_path": "data.translation"
}
```
> **重要：** URL 字段支持 `{{变量名}}` 占位符。发送请求前会用工具参数与已声明的连接字段渲染，最终 URL 再经过 SSRF 校验。每个占位符都必须解析出值；缺少值会让调用失败，而不会静默丢弃路径或查询片段。占位符按原值直接插入，若路径或查询值可能包含保留字符，请自行进行 URL 编码。在编辑器中输入 `{{` 会提示可用变量。

### 代码工具

在安全沙箱中执行自定义 JavaScript 或 Python 代码。

**功能特性：**
- 支持 JavaScript (Node.js) 和 Python
- 可访问标准库模块
- 通过 `params` 对象注入参数
- 通过每次执行独立的 `credentials` 映射读取所选个人/团队连接字段
- 捕获 console.log/print 输出
- 30 秒超时保护

代码编辑器的“运行”是不使用连接的代码预览。保存工具后，在能力列表中使用“测试”选择连接，验证依赖凭据的行为。代码可以主动返回或打印获得的凭据，输出不会自动脱敏。

### 数据库工具

使用内置的 `postgresql_query`、`mysql_query`、`redis_query` 或 `mongodb_query` 查看结构和执行只读操作。为 Agent 工具或工作流节点选择个人/团队连接，不再创建自定义数据库工具。

数据库地址、账号、查询超时和返回条数上限保存在加密连接字段中，不是模型参数或工具定义配置。访问内网数据库需先在站点网络策略中放行目标。

### MCP 工具

通过 [Model Context Protocol](https://modelcontextprotocol.io/) 连接外部工具服务器。

身份连接、OAuth、审批与实时资源订阅见 [MCP 连接与审批](mcp-connections-and-approvals_zh-CN.md)。

MCP HTTP/SSE 请求头值和 stdio 环境变量值支持使用 `{{字段名}}` 引用已声明的连接字段。输入 `{{` 可选择字段名称；编辑器不会显示连接中保存的值。URL、命令和参数不支持此类引用。实际凭据应保存在连接中，不要写入工具定义。

**支持的传输协议：**

| 协议 | 描述 | 使用场景 |
|------|------|----------|
| `stdio` | 启动子进程，通过 stdin/stdout 通信 | 本地 MCP 服务器 |
| `sse` | Server-Sent Events | 远程服务器 |
| `http` | Streamable HTTP | 远程服务器 |

**常用 MCP 服务器：**

| 服务器 | 命令 | 描述 |
|--------|------|------|
| Filesystem | `npx -y @modelcontextprotocol/server-filesystem /path` | 文件操作 |
| SQLite | `uvx mcp-server-sqlite --db-path /path/db.sqlite` | 数据库查询 |
| GitHub | `npx -y @modelcontextprotocol/server-github` | GitHub API 访问 |
| Slack | `npx -y @modelcontextprotocol/server-slack` | Slack 集成 |

---

## 代码沙箱

代码沙箱提供安全的代码执行环境。

### 可用模块

#### Python

所有 Python 标准库模块均可使用：

| 模块 | 用途 |
|------|------|
| `json` | JSON 解析/序列化 |
| `re` | 正则表达式 |
| `math` | 数学函数 |
| `datetime` | 日期时间处理 |
| `collections` | 数据结构（Counter、defaultdict 等） |
| `itertools` | 迭代器工具 |
| `functools` | 函数工具 |
| `random` | 随机数生成 |
| `string` | 字符串常量和模板 |
| `base64` | Base64 编解码 |
| `hashlib` | 哈希算法（MD5、SHA 等） |
| `urllib.parse` | URL 解析 |
| `csv` | CSV 文件处理 |
| `uuid` | UUID 生成 |
| `statistics` | 统计计算 |
| `decimal` | 精确小数运算 |
| `html` | HTML 转义 |
| `textwrap` | 文本换行 |
| `difflib` | 差异比较 |

**默认不可用：** `requests`、`numpy`、`pandas`、`httpx` 或其他第三方包。但代码工具可以声明第三方依赖（Python 用 `python_packages`，JavaScript 用 `js_packages`），沙箱会将其安装到隔离的缓存环境中。每个包必须固定精确版本（如 `requests==2.32.3`），自定义包索引 / npm registry URL 必须是纯 `http(s)://` URL 且不能内嵌凭证。

#### JavaScript

内置对象（无需 require）：

| 对象 | 用途 |
|------|------|
| `JSON` | JSON 解析/序列化 |
| `Math` | 数学函数 |
| `Date` | 日期时间处理 |
| `Array` | 数组方法 |
| `Object` | 对象方法 |
| `String` | 字符串方法 |
| `RegExp` | 正则表达式 |
| `Promise` | 异步处理 |
| `Map` / `Set` | 集合数据结构 |
| `Buffer` | 二进制数据处理 |

Node.js 核心模块（需要 require）：

| 模块 | 用途 |
|------|------|
| `crypto` | 加密函数 |
| `url` | URL 解析 |
| `path` | 路径操作 |
| `querystring` | 查询字符串解析 |
| `util` | 工具函数 |
| `http` / `https` | HTTP 请求 |

**默认不可用：** `axios`、`lodash`、`moment`、`dayjs` 或其他 npm 包。与 Python 相同，`js_packages` 可以声明固定精确版本的 npm 包（如 `axios@1.7.9`），执行时会安装到隔离的缓存环境中。

### 编写代码

#### 基本规则

1. **使用 `return` 输出结果** - 返回值将成为工具输出
2. **通过 `params` 访问参数** - 输入参数在 `params` 对象中
3. **使用 `console.log` / `print` 记录日志** - 输出会被捕获并显示在日志中

#### Python 示例

```python
# 简单计算
result = params['a'] + params['b']
return result
```

```python
# 数据处理
import json
from collections import Counter

data = json.loads(params['json_string'])
words = data['text'].split()
counts = Counter(words)
return dict(counts.most_common(10))
```

```python
# 日期计算
from datetime import datetime, timedelta

start = datetime.fromisoformat(params['start_date'])
end = start + timedelta(days=int(params['days']))
return end.isoformat()
```

```python
# 生成 UUID
import uuid
return str(uuid.uuid4())
```

#### JavaScript 示例

```javascript
// 简单计算
const result = params.a + params.b;
return result;
```

```javascript
// 数据处理
const data = JSON.parse(params.json_string);
const words = data.text.split(/\s+/);
const counts = words.reduce((acc, word) => {
  acc[word] = (acc[word] || 0) + 1;
  return acc;
}, {});
return Object.entries(counts)
  .sort((a, b) => b[1] - a[1])
  .slice(0, 10);
```

```javascript
// 日期计算
const start = new Date(params.start_date);
start.setDate(start.getDate() + parseInt(params.days));
return start.toISOString();
```

```javascript
// 使用 crypto 的异步操作
const crypto = require('crypto');
const hash = crypto.createHash('sha256')
  .update(params.text)
  .digest('hex');
return hash;
```

### 限制说明

| 限制 | 详情 |
|------|------|
| **超时** | 最长执行时间 30 秒 |
| **第三方包** | 可选；必须固定精确版本（`requests==2.32.3`、`axios@1.7.9`），安装到隔离的缓存环境 |
| **文件系统访问** | 仅限任务的 `/workspace` 目录。平台内置的 `bash`、`read`、`write`、`edit`、`artifact` 工具只在 `/workspace` 内操作；写入 `/workspace` 之外的文件会被拒绝 |
| **无持久状态** | 每次执行相互隔离；工作区是临时的，运行结束后清理 |
| **受限环境** | 仅有最小环境变量（PATH、HOME、LANG） |

---

## 创建工具

### 通过 Web 界面

1. 进入团队的**工具**页面
2. 点击**创建工具**
3. 选择工具类型：
   - **HTTP 工具**：配置 API 端点和请求格式
   - **代码工具**：编写 JavaScript 或 Python 代码
   - **MCP 工具**：配置 MCP 服务器连接
4. 定义工具接受的参数
5. 使用示例输入测试工具
6. 保存工具

### HTTP 工具配置

| 字段 | 描述 |
|------|------|
| 方法 | HTTP 方法（GET、POST、PUT、PATCH、DELETE） |
| URL | 端点 URL；支持来自工具参数和连接字段的 `{{变量名}}` 占位符，渲染后再进行 SSRF 校验 |
| 请求头 | 请求头，支持 `{{variable}}` 替换 |
| 查询参数 | URL 查询参数 |
| 请求体模板 | POST/PUT/PATCH 的请求体 |
| 超时 | 请求超时时间（秒） |
| 响应路径 | 从响应中提取的 JSON 路径（如 `data.result`） |

### 代码工具配置

| 字段 | 描述 |
|------|------|
| 语言 | `javascript` 或 `python` |
| 代码 | 要执行的代码 |
| 参数 | 输入参数定义 |

### 数据库工具配置

选择对应引擎的内置工具，再创建或选择连接。以下字段属于连接，URL 与主机/端口是可替代的配置方式。保存后通过工具“测试”执行只读结构查询，验证连接。

| 字段 | 描述 |
|------|------|
| 引擎 | 由所选内置工具固定 |
| 主机 / 端口 | 服务器地址（Redis/MongoDB 改用 `url`） |
| 数据库 | 数据库名称（Redis 用 `db` 序号，MongoDB 用 `auth_source`） |
| 用户名 / 密码 | 连接凭证 |
| SSL | TLS 配置 |
| 超时 | 查询超时时间（秒，默认 15） |
| 最大条数 | 最大返回记录数（默认 100） |

### MCP 工具配置

| 字段 | 描述 |
|------|------|
| 传输协议 | `stdio`、`sse` 或 `http` |
| 命令 | 要运行的命令（仅 stdio） |
| 参数 | 命令参数（仅 stdio） |
| URL | 服务器 URL（仅 sse/http） |
| 请求头 | HTTP 请求头（仅 sse/http） |
| 环境变量 | 环境变量 |

---

## 测试工具

在 Agent 中使用工具之前，先测试确保其正常工作。

### 测试面板

1. 打开工具详情
2. 点击**测试**标签
3. 输入测试参数值
4. 点击**运行**
5. 查看结果、日志和执行时间

### 代码编辑器

对于代码工具，可使用**代码编辑器**页面：

1. 进入**工具 > 代码编辑器**
2. 选择语言（JavaScript 或 Python）
3. 编写代码
4. 在右侧面板定义测试参数
5. 点击**运行**执行
6. 查看结果和日志
7. 准备好后点击**保存为工具**

---

## 在 Agent 中使用工具

### 分配工具

1. 打开 Agent 设置
2. 进入**工具**部分
3. 选择要为此 Agent 启用的工具
4. 保存更改

### Agent 如何使用工具

当 Agent 需要执行操作时：

1. Agent 根据任务决定调用哪个工具
2. Agent 生成所需的参数
3. 系统执行工具
4. 工具结果返回给 Agent
5. Agent 将结果整合到回复中

### 最佳实践

- **清晰的描述**：编写清晰的工具描述，让 Agent 知道何时使用
- **明确的参数**：定义具有清晰名称和描述的参数
- **错误处理**：工具应返回有意义的错误信息
- **充分测试**：在生产使用前用各种输入测试工具

### 自定义工具命名规范与对话状态展示

Agent 在对话过程中调用工具时，顶部的**思考折叠栏无需展开**即可自动识别并展示当前工具的操作意图。为了让前台展示最自然、直观，建议遵循以下工具命名规范：

#### 1. 命名规范与推荐动词前缀

| 操作类型 | 推荐命名动词/词根示例 | 折叠栏外层直观感知效果 |
| :--- | :--- | :--- |
| **数据/信息查询** | `query_`、`fetch_`、`get_`、`search_`、`find_`、`check_`、`查_`、`获取_` | `正在查询：{工具名称}...` |
| **发送与通知** | `send_`、`post_`、`push_`、`notify_`、`mail_`、`发_`、`推送_` | `正在发送：{工具名称}...` |
| **创建与新增** | `create_`、`add_`、`insert_`、`new_`、`build_`、`建_`、`新增_` | `正在创建：{工具名称}...` |
| **外部接口请求** | `api_`、`http_`、`rest_`、`request_`、`接口_`，或参数含 `url`/`endpoint` | `正在请求接口：{工具名称}...` |
| **计算与分析** | `calc_`、`math_`、`count_`、`analyze_`、`计算_`、`统计_` | `正在计算与分析...` |
| **产物收集与导出** | `artifact`、`artifacts`、包含 `生成下载链接` | `正在收集产物...` |
| **文件与文档操作** | `read_`、`write_`、`open_file`、`save_file` | `正在读取/编辑文件...` |
#### 2. 展示名称（Display Name）建议

- **优先设置中文展示名称**：创建工具时，若填写了友好的展示名称（如 `查询股票行情`、`发送飞书通知`），前端外层状态栏将直接优先展示该名称（如 `正在查询：查询股票行情...`）。
- **英文标识符自动美化**：若工具仅有标识符（如 `fetch_user_orders` 或 `syncCrmAccount`），系统会自动转换为自然单词组并应用到状态中（如 `正在查询：Fetch User Orders...`）。
- **并发调用智能聚合**：当 Agent 在一轮思考中同时并发执行多个工具时，外层折叠栏会自动聚合为 `正在并行调用 {N} 个工具...`，保持界面整洁。
