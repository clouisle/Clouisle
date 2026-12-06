# Clouisle Harness：抽核、插件化与独立运行

## 目标与验收标准

- Agent Harness 抽成可独立安装的 Python 项目 `clouisle-harness`（导入名 `clouisle_harness`），Clouisle 生产 worker 直接使用同一份 Core 状态机。
- Core 与官方默认运行路径（CLI、默认上下文策略、OpenAI adapter、本地工具）不依赖 LangChain。
- 插件契约原生：`ModelAdapter` / `ToolProvider` / `ContextStrategy` / `RunObserver` / `CheckpointStore`，通过 entry point 发现，显式配置启用。
- 产品行为等价：审批暂停、恢复、工具调度、压缩、停止/限流、观测写入时序与现有实现一致；滚动升级前创建的 waiting payload 可继续恢复。
- 独立 CLI 能在无 Clouisle 安装、无 LangChain 的 Python 3.13 环境中 `run` / `resume`，工具只在显式授权的工作目录内工作。
- Terminal-Bench 2.0 的固定三题子集可用两条 Clouisle 路径与 Codex / Claude Code 对照，产物可离线核验；无隔离环境或凭据时只交离线接入证明。

## 模块与数据流

```
backend/app/services/harness_runtime.py     (产品适配：模型 / 工具 / 上下文 / 历史 / SSE / 观测)
            │  构造 EngineHost
            ▼
backend/packages/clouisle-harness/src/clouisle_harness/
    types.py    核心数据契约（无 Any / Pydantic / ORM）
    ports.py    ModelAdapter / ToolProvider / ContextStrategy / CheckpointStore / RunObserver
    engine.py   唯一状态机 + 公开 Harness SDK
    context.py  build_token_budget / BudgetedContextStrategy
    plugins.py  entry point 发现与校验
    runtime.py  本地文件检查点、事件分发
    adapters/openai.py
    tools/local.py
    cli.py
```

数据流：worker payload → `harness_runtime.AgentLoopContext` → `Harness.run`（Core）→ 语义事件 → 产品 `_RunFormatter` / `AgentRunStream`；工具执行、审批、身份、sandbox 边界仍在产品侧。

## 阶段

### 阶段 1：锁定生产行为

- 新增 `backend/tests/services/test_harness_cutover.py`：旧 waiting payload 恢复、批准后原调用仅执行一次、拒绝不执行副作用、`tool_call → waiting → tool_result → terminal` 顺序、不重复消费 pending suffix。
- 先让原实现通过，再随实现切换跑到同一 fixture 上。

验证：`uv run --locked pytest --no-cov tests/services/test_harness_cutover.py` 及既有 loop/worker 用例。

### 阶段 2：抽取状态机与产品适配

- 新建 `backend/packages/clouisle-harness`：`types.py`、`ports.py`、`engine.py`、`context.py`、`plugins.py`。
- 新建 `backend/app/services/harness_runtime.py`：产品模型适配、工具提供器、上下文策略、历史编码、SSE 编码、观测。
- 同一提交删除 `backend/app/services/agent_loop.py`，无 re-export、无开关。
- `chat_context._build_token_budget` 迁入 `clouisle_harness.context.build_token_budget`。
- 后端依赖加入 `clouisle-harness==0.1.0` path source；镜像 builder 在 `uv sync` 前复制包。
- 许可证策略为 first-party `clouisle-harness==0.1.0` 增加精确例外；检查读取 `License-Expression`。
- CI 增加独立 wheel 检查；pytest 覆盖率同时纳入 `clouisle_harness`。

验证：切换前后同一组窄范围测试；裸 wheel 安装后 `unittest` 跑 core 用例，断言无不带 `extra` 标记的 `Requires-Dist`、未加载 `app` / `langchain` / `pydantic` / `harbor`。

### 阶段 3：CLI、默认组件与插件

- `context.py` 默认 `BudgetedContextStrategy`、`adapters/openai.py::OpenAIModelAdapter`、`tools/local.py::LocalWorkspaceProvider`、`plugins.py`、`cli.py`。
- 命令行：`run --config FILE --workspace DIR --prompt TEXT [--checkpoint-dir DIR]`、`resume ... --run-id --tool-call-id --result-json`；退出码 0/2/3/1/130。
- 独立插件 fixture 发行包 `tests/fixtures/example_plugins/`，验证 entry point 显式启用、同名冲突拦截、未启用 entry point 不执行。

验证：临时 cli-env 安装 `clouisle-harness[openai]` + fixture 发行包跑 `test_cli_*`；离线 transport 验证流式增量、usage、上下文插件标记；`local_workspace` 拒绝 `../outside`、symlink、非普通文件与 256 KiB+1。

### 阶段 4：Terminal-Bench 2.0 子集

- 独立评测项目 `benchmarks/terminal-bench/`（`harbor==0.28.0`、`clouisle-harness[openai]`、`mcp==2.3.0`）。
- `tb2/selection.toml` 固定三题；`tb2/prepare.py` 只从只读 checkout 暂存 allowlist 三题，唯一配置差异是 `[agent] network_mode`。
- `tb2/standalone.py` / `tb2/product.py` / `tb2/workspace.py` / `tb2/bridge.py` / `tb2/report.py`。
- 产品 trial 一次独立 Harbor job（`-n 1 -k 1`），bridge token 每 trial 独立，撤销后排空在途写入。

验证：`uv run --project benchmarks/terminal-bench --locked python -m unittest discover -s benchmarks/terminal-bench/tests`；有 Docker/题集/凭据时先跑第一题，报告 `expected/valid/passed/task_timeout/infrastructure_error` 分列。

## 正常 / 异常 / 回归测试

- 正常：两轮工具 + steering + 最终回答；压缩事件在循环位置；CLI 读写回读。
- 异常：provider 输入窗口超限（最多两次、payload 严格变小）；保护区超预算无模型调用、无错误摘要写入；工具失败后模型继续；截止后不开始新调用；检查点 ID/schema/身份不匹配在任何 I/O 前失败。
- 回归：既有 worker lifecycle、approval resume、steering/stop、context checkpoint、tool batch scheduler、parity characterization。

## 实施状态

- 阶段 1-3 已完成。`test_harness_cutover.py` 在切换前后通过；`agent_loop.py` 已删除，无 re-export。
- 裸 wheel（无 Clouisle 安装）通过 `test_core_*`；安装 `[openai]` 与 fixture 发行包的 CLI 环境通过 `test_cli_*`。
- 后端全量测试通过；覆盖率门槛按来源执行：产品 `app` 95% line/branch，`clouisle_harness` 90% line/branch（合并门槛会要求 adapter/CLI 错误分支接近全覆盖，反而掩盖产品回归）。许可证检查与 `ruff` 检查通过；镜像构建未在本地执行。
- 阶段 4 的离线接线、prepare/report/安全约束已通过独立测试；真实 Harbor 运行等待具备 Docker、只读题集和短期模型/产品凭据的隔离评测机，未伪造成绩。

## 风险与回滚

- 风险：状态机搬迁导致持久化/事件时序漂移。缓解：同一 fixture 在切换前后各跑一次；窄范围测试逐阶段通过。
- 风险：滚动升级期间 waiting payload 不兼容。缓解：不改 `worker_payload` 形状，无数据库迁移；失败则保持旧版发布线。
- 回滚：回到旧版本代码与锁文件即可；无数据库迁移、无外部服务状态。
