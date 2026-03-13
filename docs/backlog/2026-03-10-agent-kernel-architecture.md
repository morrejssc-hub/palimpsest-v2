# Agent Kernel Architecture With Vendored Pi Core

本文记录一个后续可推进的架构方向：将 `pi-agent-core` 的低层 agent loop 语义拆入系统内部，形成 Palimpsest 自有的 agent kernel，而不是长期以外部 SDK 形态依赖它。

说明：
- 本文件是 backlog，不要求一次实现完。
- 本文件描述目标架构与边界，不展开迁移成本与分步实施计划。
- 本文件只讨论 agent 的执行内核，不改变系统外层的 `Supervisor -> Agent Job -> EventStore` 基本结构。

## 1. 目标判断

在“agent 需要持续演化自身”这个前提下，长期更合适的方向不是“深度适配外部 coding agent runtime”，而是：

- 系统自己拥有 agent 的语义边界
- 外部项目只提供可吸收的低层执行算法
- 事件、状态机、追踪协议始终由系统自己定义

据此，`pi-coding-agent` 不适合作为宿主 runtime；更合适的对象是 `pi-agent-core` 的低层 loop、消息模型与事件流语义。

## 2. 核心决策

目标架构采用以下原则：

1. 保留外层现有 Agent Process 四阶段状态机：
   - `WORKSPACE_INIT`
   - `CONTEXT_BUILD`
   - `EXECUTING`
   - `WORKSPACE_COMMIT`
2. 将新的 kernel 作为 `EXECUTING` 阶段内部的一个小型状态机。
3. `pi-agent-core` 只作为实现素材，不作为系统边界或长期主依赖。
4. EventStore 中的事实事件继续使用 Palimpsest 自己的协议，不直接暴露 Pi 的事件命名。

## 3. 为什么是拆入 `pi-agent-core`

选择拆入 `pi-agent-core`，而不是保留 `pi-coding-agent` 或“重 hook 接入”，主要出于以下判断：

- 当前 job 是无状态的，一次 job 内只需要完成一次有限执行循环，不需要 session runtime 成为宿主。
- 系统最重要的是“事实事件”和“可重建状态机”，而不是外部 agent UI/runtime 的完整能力。
- `pi-agent-core` 已经提供了最需要的低层抽象：
  - `AgentMessage`
  - `transformContext`
  - `convertToLlm`
  - agent loop
  - tool execution lifecycle
  - fine-grained event stream
- `pi-coding-agent` 更适合作为参考实现，用于借鉴其对 context、extensions、provider hooks 的组织方式，而不是直接成为系统内部主 runtime。

## 4. 总体分层

目标结构建议分为四层：

### A. Domain Layer

系统自有的 agent 领域层，负责：

- trigger 解释
- plan / task / generation / evaluation 语义
- EventStore 事实事件定义
- 外层 lifecycle 边界

这一层不直接依赖 Pi 的类型。

### B. Kernel Layer

系统自有的执行内核层，负责：

- 单次 agent run 的 reducer / state machine
- assistant/tool 循环的状态推进
- 内部观察事件的归一化
- 最终结果产出

这一层是新引入的核心层，也是未来 agent 自演化应主要作用的地方。

### C. Gateway Layer

位于 kernel 与外部依赖之间，负责：

- `ModelGateway`：包裹 provider 调用
- `ToolGateway`：包裹工具执行
- `TraceTranslator`：将 kernel observation 翻译为 EventStore 事件

这一层保证可观测性来自系统主干，而不是第三方 hook。

### D. Pi-derived Loop Implementation

最底层保留/吸收 `pi-agent-core` 的低层执行语义：

- 消息到 LLM 的转换边界
- assistant streaming 消费
- tool call 执行循环
- turn 完结判定

这一层不直接写 EventStore，不直接表达系统 domain 语义。

## 5. 两类“事件”必须分开

为避免概念混乱，架构上必须区分三种东西：

1. Domain Events
- Palimpsest 的事实事件
- 写入 EventStore
- 例如：`turn_start`、`llm_request`、`tool_exec`、`generation_evaluation`

2. Kernel Observations
- 内核运行时观测
- 例如：assistant 开始流式输出、tool 执行开始/结束、run 完成
- 它们用于驱动 kernel reducer，但不等于最终 domain event

3. Kernel Commands
- 外层对内核的控制命令
- 例如：`BeginRun`、`AbortRun`

`pi-agent-core` 本身既消费输入、也产出事件，这没有问题；问题只在于不能让它直接定义系统的 domain event 语义。

## 6. Kernel 小状态机

建议的 kernel 状态机如下：

```text
IDLE
  -> RUN_PREPARED
  -> TURN_ACTIVE
  -> ASSISTANT_STREAMING
  -> TOOL_EXECUTING
  -> TURN_SETTLED
  -> COMPLETED | FAILED | ABORTED
```

说明：

- `RUN_PREPARED`
  - 已拿到本次 run 的 system prompt、context、tools、limits
- `TURN_ACTIVE`
  - 当前 turn 已开启，等待 assistant 产出
- `ASSISTANT_STREAMING`
  - 正在接收模型输出
- `TOOL_EXECUTING`
  - 正在执行某个 tool call
- `TURN_SETTLED`
  - 本 turn 的 assistant message 与 tool result 已完整落定
- `COMPLETED`
  - 本次 run 正常收束
- `FAILED`
  - provider/tool/internal error 导致失败
- `ABORTED`
  - 被系统或 operator 显式取消

这个小状态机与系统已有 reducer 风格一致：
- 有显式状态
- 有输入事件
- 有 effect executor
- 可单独测试

## 7. 推荐的 kernel 接口

推荐定义系统自有接口，而不是直接暴露 Pi 的 API：

### `KernelRunSpec`

至少包含：

- `run_id`
- `system_prompt`
- `context_messages`
- `initial_user_message`
- `tools`
- `model_config`
- `limits`
- `metadata`

### `KernelObservation`

至少包含：

- `run_started`
- `turn_started`
- `assistant_started`
- `assistant_delta`
- `assistant_finished`
- `tool_started`
- `tool_progress`
- `tool_finished`
- `turn_finished`
- `run_finished`
- `run_failed`
- `run_aborted`

### `KernelResult`

至少包含：

- `final_output`
- `final_message`
- `stop_reason`
- `tool_summary`
- `usage_summary`
- `failure`

## 8. Gateway 设计

### `ModelGateway`

负责：

- provider 请求发起
- request/response 统计
- provider error 标准化

重要原则：
- `llm_request` / `llm_response` 由系统通过 gateway 语义化地产出
- 不要求直接复用 Pi 事件名字

### `ToolGateway`

负责：

- 统一工具调用入口
- 工具执行前后发出标准观察
- 统一错误包装
- 对 domain-affecting 工具进行显式边界控制

重要原则：
- domain event 的写入必须通过显式工具或显式 effect 完成
- kernel 不应绕过 gateway 直接触碰 EventStore

### `TraceTranslator`

负责：

- 将 `KernelObservation` 翻译为当前 contracts 中已有的追踪事件
- 避免把 Pi 的内部事件直接固化为系统协议

## 9. 不推荐“以 hook 为主”

hooks 不是不能用，而是不应该成为主干。

可接受的用法：

- 修改 provider payload
- 注入额外上下文
- 加额外 telemetry

不建议的用法：

- 用 hook 承担核心状态推进
- 用 hook 作为主要追踪机制
- 用 hook 决定 domain fact 何时写入 EventStore

结论：
- hook 只能是边缘增强
- reducer + observation + gateway 才是主干

## 10. 对当前系统意味着什么

按目标架构看：

- 保留当前 `agent` 外层 lifecycle 与 EventStore 协议
- 弃用当前较薄的 `loop.py` 作为长期执行内核
- 引入系统自有 `kernel` 子系统
- 让 `pi-agent-core` 的价值沉淀到内部实现，而不是长期主导系统形状

## 11. 后续待明晰问题

后续建设时仍需继续明确：

1. 是否保留 `pi-ai` 作为长期 provider transport 依赖，还是继续下沉为更薄的 provider gateway。
2. `assistant_delta` 是否需要落 EventStore，还是只保留 `llm_request` / `llm_response` 粗粒度追踪。
3. kernel reducer 是否需要 replay 能力，还是只要求单 run 内可测、可解释。
4. tool result 的持久化粒度是否区分”用户可见输出”和”调试细节”。
5. kernel 通过 ToolGateway 执行的 git_commit 工具如何与外层 git 生命周期协调（参见 `2026-03-10-git-job-mechanism.md`）。

## 12. 当前结论

当前更优的长期方向不是“把 Pi 接进系统”，而是：

- 系统自己拥有 kernel 边界
- `pi-agent-core` 被拆入为内部实现素材
- `pi-coding-agent` 主要作为参考实现
- 所有可追踪事实与状态推进继续由 Palimpsest 自己定义

