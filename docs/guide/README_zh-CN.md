<p align="center">
  <img src="../../imgs/clouisle-light.svg" alt="Clouisle Logo" width="200" />
</p>
# <p align="center">Clouisle（云屿）</p>

<p align="center"><b>面向协同办公的开源 Team Agent 平台</b></p>

<p align="center">
融合可视化 Workflow 编排与生产级 Agent Harness、团队协同知识库与 Memory 沉淀，以及每人专属的 Personal Agent——支持私有化与自托管部署。
</p>

<p align="center">
<img src="https://img.shields.io/badge/Python-3.13-blue?logo=python&logoColor=white" />
<img src="https://img.shields.io/badge/FastAPI-0.135-009688?logo=fastapi&logoColor=white" />
<img src="https://img.shields.io/badge/Frontend-Vite-646CFF?logo=vite&logoColor=white" />
<img src="https://img.shields.io/badge/Bun-1.0-orange?logo=bun&logoColor=white" />
<img src="https://img.shields.io/badge/License-GPLv3-blue.svg" />
<a href="https://github.com/clouisle/Clouisle/actions/workflows/ci.yml">
  <img src="https://github.com/clouisle/Clouisle/actions/workflows/ci.yml/badge.svg" />
</a>
</p>

<p align="center">
<a href="https://clouisle.asia">官方网站</a> ·
<a href="README.md">English documentation index</a> ·
<a href="#功能特性">功能特性</a> ·
<a href="#快速开始">快速开始</a> ·
<a href="#系统架构">系统架构</a> ·
<a href="#文档">文档</a>
</p>

---

## 目录

- [为什么选择 Clouisle](#为什么选择-clouisle)
- [功能特性](#功能特性)
- [文档](#文档)
- [快速开始](#快速开始)
- [系统架构](#系统架构)
- [配置说明](#配置说明)
- [使用场景](#使用场景)
- [路线图](#路线图)
- [参与贡献](#参与贡献)
- [贡献者](#贡献者)
- [许可证](#许可证)

---

## 文档

按主题浏览用户、管理员、部署运维和 API 文档。以下链接均指向仓库中现有页面；部分页面目前仅提供英文版本。本页同时保留中文产品概览；英文文档导航入口为 [README.md](README.md)。

### 入门
- [介绍](getting-started/introduction_zh-CN.md)
- [快速开始](getting-started/quick-start_zh-CN.md)
- [开发环境](getting-started/development_zh-CN.md)
- [基本概念](getting-started/basic-concepts_zh-CN.md)

### 用户指南
- [登录与注册](user-guide/authentication/login-register_zh-CN.md)
- [密码管理](user-guide/authentication/password-management.md)
- [单点登录](user-guide/authentication/sso-user-guide.md)
- [个人资料设置](user-guide/profile/profile-settings.md)
- [通知](user-guide/profile/notifications.md)
- [团队](user-guide/teams/joining-teams.md)
- [团队协作](user-guide/teams/team-collaboration.md)
- [团队角色](user-guide/teams/team-roles.md)
- [知识库](user-guide/knowledge-base/browsing-kb.md)
- [上传文档](user-guide/knowledge-base/uploading-documents.md)
- [微信 iLink](user-guide/knowledge-base/wechat-collection_zh-CN.md)
- [文档管理](user-guide/knowledge-base/document-management.md)
- [知识库搜索](user-guide/knowledge-base/searching.md)
- [文档元数据](user-guide/knowledge-base/document-metadata.md)
- [知识库设置](user-guide/knowledge-base/kb-settings.md)
- [Agent 配置](user-guide/agents/agent-configuration.md)
- [嵌入与分享 Agent](user-guide/agents/embed-and-share.md)
- [与 Agent 对话](user-guide/chat/chatting-with-agents.md)
- [会话管理](user-guide/chat/conversation-management.md)
- [聊天文件上传](user-guide/chat/file-uploads.md)
- [工作流构建器](user-guide/workflows/workflow-builder.md)
- [工作流节点](user-guide/workflows/workflow-nodes.md)
- [运行工作流](user-guide/workflows/running-workflows.md)
- [工作流历史](user-guide/workflows/workflow-history.md)
- [API 密钥管理](user-guide/api-keys/managing-api-keys.md)
- [API 密钥作用域](user-guide/api-keys/api-key-scopes.md)
- [技能中心与记忆图谱](user-guide/settings/skills-and-memories.md)
- [通知偏好](user-guide/settings/notification-preferences.md)
- [团队设置](user-guide/settings/team-settings.md)

### 管理指南
- [用户管理](admin-guide/users/user-management.md)
- [团队管理](admin-guide/teams/team-management.md)
- [知识库管理](admin-guide/knowledge-base/kb-management.md)
- [Agent 管理](admin-guide/agents/agent-management.md)
- [工作流管理](admin-guide/workflows/workflow-management.md)
- [模型管理](admin-guide/models/model-management.md)
- [工具管理](admin-guide/tools/tool-management.md)
- [工具系统](admin-guide/tools/TOOLS_zh-CN.md)
- [MCP 连接与审批](admin-guide/tools/mcp-connections-and-approvals_zh-CN.md)
- [权限](admin-guide/permissions/PERMISSIONS_zh-CN.md)
- [权限管理](admin-guide/permissions/permission-management.md)
- [系统设置](admin-guide/settings/system-settings.md)
- [集成与 SSO 设置](admin-guide/settings/SSO_zh-CN.md)
- [自动通知](admin-guide/settings/AUTO_NOTIFICATIONS_zh-CN.md)
- [角色权限、安全与系统可观测性](admin-guide/settings/roles-security-observability.md)
- [审计日志](admin-guide/audit-logs/audit-log-management.md)

### API 参考
- [概览](api-reference/overview.md)
- [快速开始](api-reference/quick-start.md)
- [认证](api-reference/authentication.md)
- [响应格式](api-reference/response-format.md)
- [错误码](api-reference/error-codes.md)
- [错误处理](api-reference/error-handling.md)
- [分页](api-reference/pagination.md)
- [筛选](api-reference/filtering.md)
- [批量操作](api-reference/batch-operations.md)
- [排序规则](api-reference/sorting.md)
- [Agents API](api-reference/endpoints/agents.md)
- [API 密钥 API](api-reference/endpoints/api-keys.md)
- [认证与登录 API](api-reference/endpoints/auth.md)
- [对话 API](api-reference/endpoints/chat.md)
- [协屿 API：待办与文档](api-reference/endpoints/colsland.md)
- [会话统计 API](api-reference/endpoints/conversations.md)
- [投递记录 API](api-reference/endpoints/deliveries.md)
- [外部免登嵌入 API](api-reference/endpoints/embed.md)
- [知识库 API](api-reference/endpoints/knowledge-bases.md)
- [记忆 API](api-reference/endpoints/memories.md)
- [模型 API](api-reference/endpoints/models.md)
- [通知 API](api-reference/endpoints/notifications.md)
- [飞书 Agent 对话 API](api-reference/endpoints/feishu-agent.md)
- [资源包 API](api-reference/endpoints/packages.md)
- [智能 Prompt 生成 API](api-reference/endpoints/prompts.md)
- [设置 API](api-reference/endpoints/settings.md)
- [技能 API](api-reference/endpoints/skills.md)
- [SSO 与集成 API](api-reference/endpoints/sso.md)
- [团队模型 API](api-reference/endpoints/team-models.md)
- [团队 API](api-reference/endpoints/teams.md)
- [工具 API](api-reference/endpoints/tools.md)
- [双因素认证（TOTP）API](api-reference/endpoints/totp.md)
- [用户 API](api-reference/endpoints/users.md)
- [工作流版本与模板 API](api-reference/endpoints/workflow-versions.md)
- [工作流 API](api-reference/endpoints/workflows.md)
- [速率限制](api-reference/rate-limiting.md)
- [文件上传](api-reference/file-uploads.md)
- [SSE 流式传输](api-reference/sse-streaming.md)
- [WebSocket API](api-reference/websocket-api.md)
- [Webhook](api-reference/webhooks.md)
- [Webhook 指南](api-reference/webhooks-guide.md)
- [SDK 示例](api-reference/sdk-examples.md)
- [API 最佳实践](api-reference/api-best-practices.md)
- [端点参考目录](api-reference/endpoints/)

### 概念
- [系统架构](concepts/architecture_zh-CN.md)
- [多租户](concepts/multi-tenancy_zh-CN.md)
- [RAG 说明](concepts/rag-explained_zh-CN.md)
- [Agent 与工作流](concepts/agent-vs-workflow_zh-CN.md)
- [代码沙箱](concepts/code-sandbox_zh-CN.md)
- [向量嵌入](concepts/vector-embeddings_zh-CN.md)

### 最佳实践
- [提示词工程](best-practices/prompt-engineering_zh-CN.md)
- [知识库优化](best-practices/kb-optimization_zh-CN.md)
- [工作流模式](best-practices/workflow-patterns_zh-CN.md)
- [性能调优](best-practices/performance-tuning_zh-CN.md)

### 部署与运维
- [部署指南](deployment/DEPLOYMENT_zh-CN.md)
- [Docker Compose](deployment/docker-compose.md)
- [Kubernetes](deployment/kubernetes.md)
- [环境变量](deployment/environment-variables.md)
- [高可用](deployment/high-availability.md)
- [扩展](deployment/scaling.md)
- [生产检查清单](deployment/production-checklist.md)
- [备份与恢复](deployment/backup-recovery.md)
- [备份与恢复（运维手册）](operations/backup-restore_zh-CN.md)
- [监控](operations/monitoring_zh-CN.md)
- [升级](operations/upgrading_zh-CN.md)
- [故障排查](deployment/troubleshooting.md)
- [安全检查清单](operations/security-checklist_zh-CN.md)

### 测试
- [Agent UI 自动化](testing/agent-ui-automation.md)

### 发布说明
- [更新日志](CHANGELOG_zh-CN.md)

---


## 为什么选择 Clouisle？

个人用 AI 已经很快，但团队协同依然断层：知识散落在个人聊天记录里、未经管控的个人 AI 带来数据外泄风险、传统编排工具也往往停留在“只会回答的对话 Demo”，很难真正交付业务结果。

**Clouisle 围绕协同办公构建三大核心能力**：

- **可视化 Workflow 编排 + 生产级 Agent Harness**：告别只会聊天的 Demo——将直观的可视化 Workflow（19 种节点、嵌套 `sub_workflow` 与 `agent` 节点）与生产级 Agent Harness 融合，内置 Bubblewrap 沙箱隔离执行、`SKILL.md` 技能包、MCP 与只读数据库工具、文件交付（Artifacts）、持久化状态与 Human-in-the-Loop 人工审批。
- **团队协同知识库与 Memory 沉淀**：将分散在文档、表格以及飞书/微信中的业务资料沉淀为团队共享知识库与实体关系 Memory Graph，结合 `auto` / `agentic` 混合 RAG、重排、检索评估实验室与团队级权限隔离，让团队经验持续复用、可追溯。
- **Personal Agent：每人一个专属 Agent，代表本人参与协作**：打通个人提效与团队治理。团队每位成员拥有懂自己上下文与 Memory 的专属 Personal Agent，不仅处理日常事务，更能代表本人参与跨人交接与多 Agent 团队协作。

同时提供**企业级安全与自托管底座**：多租户团队隔离、细粒度 RBAC、SSO（OIDC/OAuth2/SAML2/CAS 及飞书登录）、TOTP 2FA、字段级审计日志、23 家模型供应商接入以及 `.clouisle` 标准化迁移包。

---

## 功能特性

### AI Agent 与多智能体协同

- **多智能体编排**：工作流通过 `agent` 与 `sub_workflow` 节点调用已发布的 Agent，将其组合为多智能体流水线
- **多模型支持**：使用已配置的 LLM 提供商、模型、参数和思考/推理模式配置 Agent
- **人机交互与持久化运行**：支持基于原生 `ask_user` 工具的结构化用户提问、选项与自由输入、运行挂起与断点恢复，以及显式跳过
- **RAG 集成**：支持 off（关闭）、auto（自动检索）和 agentic（Agent 自主检索）模式，并可绑定知识库
- **流式与思考**：实时流式响应，支持推理/思考内容展示
- **对话管理**：多轮对话，支持分支版本、手动停止、Token 用量追踪与长期记忆（实体/关系图谱 + 语义检索）
- **媒体生成**：对话中支持文生图与文生视频（音频生成位于模型/适配器层）
- **工具系统与 Skills**：内置工具（站点托管的网页搜索、计算器、网页抓取、RSS、文件解析等）、自定义 HTTP/代码/数据库工具、可复用 Skill 技能包和 MCP 协议集成
- **上下文压缩**：长会话自动摘要——每次模型调用前预估请求规模，达到上下文上限的 90% 以上时用生成的摘要替换较早的历史，并保留最近一段原文
- **可见性控制**：私有或团队可见性，受 RBAC 约束（`public` 仅为保留的枚举值，不可选择）
### 可视化工作流构建器

- **无代码界面**：拖拽式工作流创建，实时节点配置
- **19 种节点类型**：LLM、媒体生成、决策、Agent、条件、问题分类、代码执行、知识检索、文件转 URL、Tool、子工作流、Iteration、Loop、暂停/审批、模板、变量赋值、变量聚合、参数提取与 Answer
- **执行触发方式**：手动、Webhook 或 API。工作流可以保存 Cron 触发配置，但定时执行需要在部署中注册调度任务，默认不运行
- **版本管理**：草稿/发布生命周期，支持版本历史和回滚
- **实时监控**：流式执行，节点级实时状态更新
- **调试模式**：逐步测试，部署前查看变量状态
- **子工作流**：将工作流嵌套复用为子工作流节点
- **性能分析**：执行性能和节点延迟分析，并提供可用的 Token、重试等运行指标

### 知识库系统

- **多格式支持**：通过 MarkItDown 支持 PDF、DOCX、XLSX、Markdown 等格式
- **混合搜索**：向量相似度（Qdrant）+ BM25 全文检索（pg_search），支持 Reciprocal Rank Fusion 融合排序
- **检索实验室**：用真实查询并行对比两组配置（A/B），并查看召回、重排、融合与最终排名的分阶段诊断
- **可配置分块**：自定义分块大小、重叠和分隔符，支持预览与失败分块重试
- **重排序**：可选的重排序管道，提升检索准确度
- **嵌入管理**：可配置的嵌入模型和向量维度
- **异步处理**：通过 Celery 后台处理文档，支持状态追踪与批量操作
- **全文检索**：基于 PostgreSQL 的全文搜索，支持中文分词（jieba）
- **搜索模式**：仅向量、仅全文或混合模式，支持权重调节
### 模型与提供商

模型提供商和模型由管理员在模型管理中配置。平台通过统一适配接口连接已启用的提供商，也支持 OpenAI 兼容端点；可用模型、能力和参数以当前部署配置为准，不在此固定列出供应商或模型清单。

模型配置可覆盖对话、嵌入、重排序和已启用的媒体模型。连接测试、能力标记、默认参数和加密凭据等选项也取决于具体模型配置。

### 模型管理

- **多提供商**：集中管理已配置的模型提供商和模型，使用标准化接口
- **模型注册**：注册和管理对话、嵌入、重排序和媒体模型
- **团队授权**：细粒度的按团队模型访问控制，支持日/月 Token 和请求配额
- **连接测试**：部署前内置模型连通性测试
- **默认参数**：可配置的模型级默认参数（温度、top_p、max_tokens、思考模式等）
- **能力标记**：标记模型能力（视觉、函数调用、流式等）
- **加密凭据**：API 密钥加密存储

### 企业功能

- **多租户**：基于团队的资源隔离，精细的模型授权和配额追踪
- **RBAC**：基于角色的权限系统，支持自定义角色和权限预设
- **SSO**：支持 OIDC、OAuth2、SAML 2.0 和 CAS 单点登录
- **双因素认证**：TOTP 双因素认证，增强账户安全
- **审计日志**：关键操作追踪，支持变更前后字段级差异快照和用户归属信息
- **管理后台可观测性**：集中查看平台用量、Token 消耗、延迟、错误率与系统监控
- **Clouisle 资源包**：标准化的 `.clouisle` 资产包，支持零明文凭据安全导出/导入与跨环境迁移（智能体、工作流、工具与知识库）
- **通知系统**：应用内通知，以及邮件、通用 Webhook 或飞书外部投递
- **消息集成**：可选接入飞书与微信 iLink，用于私聊 Agent 会话与知识采集，支持用户身份绑定与面向运维的投递记录
- **API 密钥管理**：作用域 API 密钥，支持过期时间、用量追踪以及 Agent/工作流绑定
- **站点设置**：可配置的站点设置，支持本地化（英文/中文）
- **密码策略**：可配置的密码过期、历史记录和复杂度要求

### 工具系统

- **内置工具**：时间/日期、计算器、单位换算、站点托管的网页搜索（Tavily/博查/DeepSeek/SearXNG）、网页抓取、RSS 阅读器、文件解析（MarkItDown），以及沙箱中的 artifact/bash/read/write/edit
- **自定义工具**：支持多种认证方式（API Key、Bearer、Basic）与变量映射的 HTTP API 工具、沙箱代码工具，以及 PostgreSQL/MySQL/Redis/MongoDB 只读数据库工具
- **MCP 集成**：模型上下文协议，实现标准化的工具能力和资源访问
- **沙箱执行**：安全隔离的 Python/Node.js 代码执行环境，基于 Bubblewrap 用户与挂载命名空间、按任务资源限制与出网白名单
- **工具管理**：集中管理工具配置、凭据和可用范围

## 快速开始

### 前置条件

- 单机部署需要 Docker 和 Docker Compose v2
- Kubernetes 部署需要 `kubectl` 和 Helm 3

### 1. 运行引导式安装脚本

```bash
curl -fsSL https://raw.githubusercontent.com/clouisle/Clouisle/main/deploy/install.sh | bash
```

根据提示选择单机 Docker Compose、Kubernetes Helm，或 Kubernetes 单文件 manifest（仅生成）。Docker 模式会交互式选择安装目录，默认为 `/opt/clouisle`；脚本会生成必要的随机密钥，并在启动前验证部署配置。选择单文件 manifest 时，脚本默认在当前目录生成权限为 `0600` 的 `./clouisle-k8s.yaml`（可通过 `CLOUISLE_K8S_MANIFEST` 指定路径），不会自动执行 `kubectl apply`；请先审阅生成文件，再使用实际生成路径运行 `kubectl apply -f <manifest-path>`；未设置 `CLOUISLE_K8S_MANIFEST` 时使用 `./clouisle-k8s.yaml`。

### 2. 访问应用

- **前端**：http://localhost:3000
- **API 文档**：http://localhost:8000/docs

> 如需从源码搭建本地开发环境（后端 + 前端），请参考 [开发指南](getting-started/development_zh-CN.md)。

---

## 系统架构

```
┌─────────────────────────────────────────────────────────────────┐
│                         前端 (React SPA)                         │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐ │
│  │  管理后台 │  │  用户平台 │  │   聊天   │  │  认证 (SSO/登录) │ │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌─────────────────────────────────────────────────────────────────┐
│                        后端 (FastAPI)                            │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐ │
│  │  Agent   │  │  工作流  │  │  知识库  │  │   用户与团队     │ │
│  │   引擎   │  │   引擎   │  │         │  │     管理        │ │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘ │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐ │
│  │   LLM    │  │   工具   │  │  审计    │  │     通知        │ │
│  │  适配器  │  │   系统   │  │   日志   │  │     服务        │ │
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
                                  │
                    ┌─────────────┼─────────────┐
                    ▼             ▼             ▼
             ┌──────────┐  ┌──────────┐  ┌──────────┐
             │PostgreSQL│  │  Redis   │  │  Qdrant  │
             │  (数据库) │  │  (缓存)  │  │ (向量库) │
             └──────────┘  └──────────┘  └──────────┘
```

### 技术栈

**后端**
- 框架：FastAPI (Python 3.13)
- ORM：Tortoise ORM + AsyncPG
- 任务队列：Celery + Redis
- 向量数据库：Qdrant
- LLM 框架：LangChain

**前端**
- 框架：React 与 React Router；开发和构建使用 Vite 与 Bun
- 生产环境：Nginx 提供静态文件，不运行 Node.js
- UI：shadcn/ui + Tailwind CSS
- 语言：TypeScript

---

## 配置说明

### 环境变量

关键配置选项（完整列表请查看 `.env.example`）：

| 变量 | 说明 |
|------|------|
| `DATABASE_URL` | PostgreSQL 连接字符串（未设置时由各字段自动拼接） |
| `POSTGRES_SERVER` / `POSTGRES_PORT` / `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | PostgreSQL 连接信息 |
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_PASSWORD` | Redis 连接 |
| `QDRANT_URL` / `QDRANT_API_KEY` | Qdrant 向量数据库 |
| `SECRET_KEY` | JWT 签名密钥 |
| `API_BASE_URL` | 后端内部服务 URL，不用于对外展示 |
| `TAVILY_API_KEY` | 旧配置首次迁移导入站点搜索；后续通过管理端配置 |

### 站点设置

通过管理后台配置：

- **通用**：站点名称、描述、品牌、主题色
- **安全**：密码策略、会话超时、登录限制，以及三张网络白名单及独立开关
- **注册**：启用/禁用、需要审批、邮箱验证
- **集成**：SSO 登录身份源、邮件、Webhook、飞书与微信 iLink
- **通知**：自动通知规则与外部渠道（邮件、Webhook、飞书）
- **存储**：本地上传或 S3 兼容对象存储
- **记忆**：后台记忆提取模型、冷却时间与待处理轮次阈值

---

## 使用场景

| 使用场景 | 说明 |
|----------|------|
| **企业问答** | 部署基于内部知识的 AI Agent，通过混合搜索和重排序提供准确的上下文感知答案 |
| **工作流自动化** | 构建结合 LLM 推理、API 集成、代码执行和条件分支的无代码工作流 |
| **客户支持** | 创建支持知识库访问、对话记忆和升级工作流的智能支持 Agent |
| **内容生成** | 通过 Agent 和媒体生成节点自动执行文本、图像和视频生成流程 |
| **数据分析** | 将 Agent 连接到内部数据库和 API，实现自然语言数据查询和报表生成 |
| **合规与风险** | 自动化合同、政策和监管要求的文档分析，附带审计追踪 |
| **工程生产力** | 通过 RAG Agent 即时访问文档和团队知识，加速新人入职

---

## 路线图

- [x] 多提供商 LLM 支持（支持 23 个提供商，包括自定义提供商）
- [x] 可视化工作流构建器（支持人工审批与调试）
- [x] 带检索实验室的混合 RAG 知识库
- [x] 企业 SSO（OIDC、SAML、CAS、OAuth2）
- [x] 多渠道通知
- [x] 字段级审计快照与日志追踪
- [x] 管理后台可观测性与性能监控
- [x] 标准化 `.clouisle` 资产包（跨环境迁移）
- [x] 构建并编排 AI 智能体团队 —— 工作流通过 `agent` 与 `sub_workflow` 节点组合已发布的 Agent
- [ ] 自主的点对点 Agent 协作（不在工作流编排下、由 Agent 相互协商）
- [ ] 行业特定 Agent 模板
- [ ] 插件与工具市场
- [ ] 移动应用
---

## 参与贡献

我们欢迎贡献！请查看 [贡献指南](../../CONTRIBUTING.md) 了解详情。

开发环境搭建和命令（代码检查、测试、构建等）请参考 [开发指南](getting-started/development_zh-CN.md)。

## 贡献者

感谢所有为 Clouisle 做出贡献的人：

<a href="https://github.com/clouisle/Clouisle/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=clouisle/Clouisle" />
</a>


---

## 许可证

Clouisle 采用 [GPL v3](../../LICENSE) 许可证开源。

---

## 致谢

Clouisle 基于许多优秀的开源项目构建——从后端的 FastAPI、LangChain，到前端的 React、Vite、shadcn/ui，再到 PostgreSQL、Redis、Qdrant 等基础设施支柱。

查看 [ACKNOWLEDGMENTS.md](../../ACKNOWLEDGMENTS.md) 获取完整列表。

---

## Star 历史

<a href="https://star-history.com/#clouisle/Clouisle&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=clouisle/Clouisle&type=Date&theme=dark" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=clouisle/Clouisle&type=Date" />
  </picture>
</a>

---

<p align="center">
<b>在 GitHub 上给我们 Star</b> 支持项目<br>
欢迎 PR · 一起构建企业 AI 的未来
</p>
