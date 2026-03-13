# Palimpsest V2 — 架构评审与控制/数据流梳理

> Archived on 2026-03-09. This document is kept for historical review context and is not the current execution spec.

> 基于 `agent`、`supervisor`、`eventstore` 当前实现的阅读整理。

---

## 一句话总结

> 更新说明：本文最初有一部分偏向“image-centric succession”叙述。
> 当前正式语义应以 **EventStore 历史 + Gitea 代码状态** 作为真实来源；
> 一代更准确地说是 `commit/tag anchor + 所处环境`，handoff 只是世代交替流程中正式敲定下一代起点的开始信号。

Palimpsest V2 已经形成了一个清晰的三层结构：

- **Agent**：一次性被唤醒的认知/执行进程
- **Supervisor**：不可变控制层，负责路由、串行化执行、世代仲裁
- **EventStore**：append-only 记忆与事件分发基座

其中最有辨识度的设计是：

1. **细粒度 agent lifecycle events**
2. **上下文重建与共享 agent loop 分离**
3. **以 EventStore 为唯一共享事实源**
4. **以 Supervisor 作为制度层而非智能层**

---

## Agent / Supervisor / EventStore 的职责边界

### Agent

Agent 是一次性 Job：

1. 读取触发事件
2. 根据事件类型选择 handler
3. handler 查询 EventStore、重建上下文
4. 调用共享 `loop.run()` 执行 ReAct 闭环
5. 将生命周期、LLM、工具、代际判断等结果写回 EventStore
6. 退出

### Supervisor

Supervisor 是长期驻留的控制层：

1. 从 EventStore 获取新事件（poll + webhook）
2. 基于订阅和当前世代决定是否路由
3. 保证同一世代同一时刻只运行一个 Agent Job
4. 处理 `ci_result -> generation_evaluation -> merge -> generation_handoff` 仲裁链路
5. 对外暴露健康状态与运行状态

### EventStore

EventStore 是系统的共享事实层：

1. source 注册
2. append-only event 写入
3. 多维查询
4. webhook 分发
5. 基础 stats
6. 对高价值事件进行结构化提升（如 `llm_response`）

---

## 关键借鉴点：来自 pi-agent / pi-coding-agent 的 runtime 结构观

### 1. 细粒度事件控制

`agent.loop` 将一次运行拆成：

- `agent_start`
- `turn_start`
- `llm_request`
- `llm_response`
- `tool_exec`
- `tool_result`
- `turn_end`
- `max_turns_reached`
- `agent_end`

这不是单纯日志，而是把 agent loop 的结构边界显式化，使其可观察、可回放、可作为后续记忆检索与评估素材。

### 2. 上下文重建与 agent loop 分离

当前实现中：

- `handlers/*` 负责：**按 trigger type 查询上下文 / 组装初始消息**
- `context.py` 负责：**组装 system prompt**
- `loop.py` 负责：**共享 ReAct runtime**

这使得：

- loop 保持稳定、足够小
- context retrieval 可按事件类型独立演化
- 后续可替换/增强上下文策略，而无需修改 loop 本身

### 3. 工具注入式设计

loop 本身不关心工具细节，只消费 `build_tools()` 产出的 registry。这使工具系统和 runtime 解耦，也为后续演化工具集合留下空间。

---

## 完整控制流（Control Flow）

### 1. 创世流程

```text
Supervisor 启动
  -> 查询 EventStore stats
  -> 若 total_events == 0
      -> register_source(supervisor)
      -> append(genesis)
      -> 发现 Agent subscriptions
      -> 启动 Gen 0 Agent Job
```

### 2. 普通事件处理流程

```text
外部系统 / CI / Agent
  -> append event to EventStore
  -> EventStore 写入成功后触发 webhook
  -> Supervisor webhook 收到通知
  -> Supervisor poller 拉取完整事件
  -> Router 根据订阅判断是否入队
  -> 若该世代当前无运行中 Job，则 dispatch
  -> Executor 启动 Agent
  -> Agent 读取 trigger event
  -> 选 handler 查询上下文并组装 messages
  -> 进入共享 loop.run()
  -> 写回事件到 EventStore
  -> Job 完成，Supervisor 解锁该世代
```

### 3. 世代交替流程

```text
Agent/CI 产生 ci_result
  -> Supervisor Arbiter.handle_ci_result()
  -> Arbiter 进入 EVALUATING
  -> Router 将 ci_result 路由给当前代 Agent
  -> Agent 评估后写 generation_evaluation
  -> Supervisor Arbiter.handle_generation_evaluation()
      -> approved = false
           -> append(generation_rejected)
           -> 回到 IDLE
      -> approved = true
           -> merge PR
           -> WAITING_ANCHOR
           -> approved repo_ref / commit_sha confirmed
           -> append(generation_handoff)
  -> Supervisor 看到 generation_handoff
      -> active_generation = N+1
      -> 更新 subscriptions
      -> 更新 webhook
      -> 后续事件路由给新世代
```

---

## 完整数据流（Data Flow）

### 1. 事实写入

所有关键行为都尽量经由 EventStore：

- Supervisor：`genesis`、`job_failure`、`generation_handoff`
- Agent：`agent_start/end`、`turn_*`、`llm_request/llm_response`、`tool_exec/tool_result`
- CI/外部系统：`ci_result`、`external_stimulus`
- Agent 判断：`generation_evaluation`、`generation_rejected`

### 2. 事实读取

读取路径主要有两类：

#### Supervisor 读取
- poller 增量拉取新事件
- stats 判断是否创世
- webhooks 注册/删除

#### Agent 读取
- `get_event(trigger_event_id)` 获取本次唤醒原因
- handler 根据 trigger type 用 `query()` 检索上下文

### 3. 数据提升（Data Promotion）

`llm_response` 除保留原始事件外，还被提升到 `llm_responses` 表。这说明 EventStore 不仅是日志仓库，也在逐步成为分析友好的观测底座。

---

## 当前实现的架构优点

### 1. 三层分工清晰

Agent / Supervisor / EventStore 的职责边界相对干净，没有明显相互侵入。

### 2. 协议统一

`eventstore.types` 和 `eventstore.client` 被多方共享，避免事件语义漂移。

### 3. append-only 设计正确

对代际评估、审计、回放、研究长期演化行为都非常关键。

### 4. Supervisor 作为“制度层”而非“智能层”

Supervisor 不持有 LLM 能力，不做内容决策，只做治理和仲裁。这一点非常重要。

### 5. Context reconstruction 已经具备独立演化入口

不同 handler 可逐步发展出更复杂的事件检索和压缩策略，而不会污染 loop。

---

## 当前最值得关注的 5 个风险点

### 风险 1：Supervisor 状态仍主要存在内存中

当前如下状态未持久化：

- `arbiter.state`
- `arbiter.active_generation`
- `arbiter.current_candidate_pr`
- `router._queue`
- `router._active_job_generation`

影响：

- Supervisor 重启后，可能丢失当前仲裁上下文
- 代际状态可能回退为默认值
- 某些事件可能重复消费或错过消费

### 风险 2：Poller 目前只按 timestamp 前进

`Poller` 仅保存 `_last_seen_ts`，而 EventStore 已支持 cursor（`ts|id`）。

影响：

- 在同 timestamp 多事件边界下存在重复/遗漏风险
- 不利于将来做可靠恢复

### 风险 3：Webhook 目前只是“提醒去 poll”

Webhook handler 只 ACK，不直接入队 event id。

影响：

- 实时性依赖 poll interval
- webhook 与 poll 目前未形成严格的去重与协同机制

### 风险 4：Supervisor 重启时 active generation 恢复逻辑不足

非创世启动时目前默认订阅 `generation=0`，尚未从历史 `generation_handoff` 推导最新 stable 世代。

影响：

- 一旦发生重启，可能把事件继续路由给旧世代
- 这对真正跨代运行会造成问题

### 风险 5：代际/CI payload 契约容易漂移

例如当前代码中就曾出现 `ci_result.success` 与 `ci_result.passed` 的命名不一致。

影响：

- 代际交接链路容易在系统间对接时失效
- 这类问题会直接影响 MVS 闭环

---

## 当前最有潜力的 5 个演化方向

### 方向 1：让 Supervisor 状态可由 EventStore 回放重建

目标：Supervisor 成为“可崩溃、可恢复”的 control plane。

### 方向 2：将 Poller 切换为 cursor-based 增量消费

目标：避免边界遗漏，为未来 HA/恢复打基础。

### 方向 3：将 context reconstruction 进一步分层

可逐步拆为：

- retrieval
- filtering
- summarization
- message formatting

### 方向 4：扩展 Data Promotion

除 `llm_response` 外，未来可考虑：

- `tool_result`
- `generation_evaluation`
- `generation_handoff`
- `job_failure`

做结构化提升，便于分析与治理。

### 方向 5：让 event contracts 显式 schema 化

将关键事件 payload 变为共享 schema（Pydantic/JSON Schema），减少 Agent / Supervisor / CI 之间的契约漂移。

---

## 哪些是 MVS 必须解决的，哪些可以后置

### 直接影响 MVS 闭环

1. `ci_result` payload 字段兼容问题（`success` / `passed`）
2. Supervisor 启动阶段的明显运行时错误
3. 代际交接主链路上的事件类型/字段一致性

### 可以后置到 MVS 之后

1. Supervisor 状态持久化与回放恢复
2. Poller 切换为 cursor
3. webhook 更实时的队列化消费
4. 更丰富的数据提升与分析表
5. context reconstruction 的高级优化

---

## 评审结论

Palimpsest V2 当前已经不是“一个 coding agent 工具”，而是一个：

- **被事件流驱动**
- **由不可变控制层治理**
- **以 append-only 记忆为基础**
- **具备代际演化结构**

的系统。

如果只说最关键的架构价值，我会总结为：

> 你们已经把 agent 从“会话程序”提升成了“运行在事件事实流上的演化进程”。

这也是该项目与一般 coding agent 的根本差异。
