# Event And State Architecture Follow-ups

本文对照 `2026-03-10-event-state-architecture-design.md`，记录当前实现已完成部分与后续可继续收敛的优化项。

## Current Status

当前迁移已完成的部分：

1. `contracts`
   - 已引入 `EventSpec`
   - payload schema 校验入口已明确绑定到 `type`
2. `supervisor`
   - 已将 succession / evaluation 主路径迁移到 declarative protocol + reducer + Decision
3. `agent`
   - 已将 lifecycle 迁移到 reducer / protocol 模型
4. `runtime`
   - 已删除 `runtime.state_machine`

这些改动已经完成了架构迁移的主干，但距离 design 文档里描述的“统一 domain reducer architecture”仍有继续收敛空间。

## Remaining Optimization Areas

### 1. Expand `supervisor` from succession reducer to full domain reducer

当前 `supervisor/src/supervisor/arbiter.py` 已覆盖 succession / evaluation 主路径，但还不是完整的 `SupervisorDomainState` 模型。

仍散落在 `supervisor/src/supervisor/main.py` 中的 domain semantics 包括：

- `GENERATION_HANDOFF` 消费后的 generation 推进
- job terminal event 处理
- operator intervention 相关流程
- paused / checkpoint / recovery 决策

建议：

- 定义统一的 `SupervisorDomainState`
- 将更多 supervisor 语义从 `main.py` 收口进 reducer
- 把 `main.py` 降为 orchestration / polling / IO 层

### 2. Make `Decision.side_effects` real command objects

当前 `Decision.side_effects` 已有结构，但大多仍是占位。现在主要还是 wrapper 直接执行 `eventstore.append(...)`。

建议把 side effects 提升为显式命令对象，例如：

- `AppendEvent`
- `UpdateRouterSubscriptions`
- `RegisterWebhook`
- `DeleteWebhook`
- `MarkJobRunning`
- `EmitCheckpoint`

这样更符合 design 文档中“command executor”与“可重试的 Decision 单元”要求。

### 3. Unify replay with a reconstructable supervisor state

design 文档要求 domain state 必须可以通过事件回放重建。

当前可回放的主要是 `ArbiterContext`，但 supervisor 的整体状态仍分散在：

- `arbiter`
- `router`
- `active_jobs`
- `runtime_state`
- `main.py` 流程变量

建议：

- 定义统一的 `rebuild_supervisor_state(events)`
- 把活跃 job、暂停状态、失败计数、intervention 状态纳入可回放 domain state
- 让 live handling 与 replay handling 使用同一 reducer

### 4. Split `contracts` specs by source namespace

当前 `contracts` 已有可工作的集中式注册表，但 design 文档建议使用 per-source modules + merged registry。

建议按 source 拆分，例如：

- `agent`
- `ci`
- `supervisor`
- `succession`
- `operator`

好处：

- ownership 更清晰
- 新增事件时改动范围更小
- 更接近文档中“protocol layer lives in contracts”的组织形式

### 5. Tighten schema enforcement progressively

当前未注册事件仍可透传，这是迁移期允许的做法，但长期建议逐步收紧。

建议分阶段推进：

1. 先补齐当前真实使用事件的注册
2. 对未注册事件增加 warning / telemetry
3. 最后将关键路径升级为 hard fail

### 6. Make reducer tests the default testing shape

当前 `supervisor/tests/test_arbiter.py` 与 `agent/tests/test_lifecycle.py` 已部分采用 reducer 级测试，但仍混合 wrapper + mock 风格。

建议明确区分三层测试：

- reducer tests：state + input event -> Decision
- executor tests：Decision commands 如何执行
- integration tests：wrapper / main loop / poller / router 联动

这会更贴合 design 文档要求的统一测试契约。

### 7. Reduce semantic load in `supervisor/main.py`

`supervisor/src/supervisor/main.py` 仍承载大量：

- polling
- routing
- recovery
- active job bookkeeping
- handoff handling
- intervention handling
- continuation timer
- checkpoint emission

建议后续按层拆分：

- domain：protocol / state / reducer / commands
- executor：command execution
- runtime：polling / queue / webhook / loop

### 8. Extend `agent` beyond lifecycle if needed

当前 `agent` 已完成 lifecycle reducer 化，但如果继续严格对照 design 文档，还可以进一步评估：

- 是否将更多 handler 边界纳入显式 agent protocol
- 是否让更多 agent 内部事件统一通过 Decision 发出
- 是否将 trigger -> execution 的关键状态进一步声明化

这不是当前阻塞项，但属于更完整落实 architecture 的方向。

### 9. Make protocol metadata more inspectable

当前 `SUCCESSION_PROTOCOL` 已能表达 consumed / produced events，但仍可继续增强可读性，例如增加：

- transition descriptions
- idempotency notes
- event ownership comments
- duplicate absorption strategy annotations

这样协议会更接近“文档即代码”。

### 10. Add explicit replay APIs

当前 `supervisor` 有 `rebuild_runtime_state(...)`，但它还不是完全 reducer-fold 风格的回放入口。

建议补充：

- `rebuild_arbiter_state(events)`
- 或更完整的 `rebuild_supervisor_domain_state(events)`

使重建入口与 live reducer 处理共享同一语义模型。

## Recommended Next Order

如果继续按 design 文档收敛，建议顺序如下：

1. 将 `supervisor/main.py` 中的 domain semantics 继续抽进 reducer
2. 把 `Decision.side_effects` 升级为显式 command 对象
3. 定义统一 `SupervisorDomainState` + replay API
4. 将 `contracts` 拆分为 per-source spec modules
5. 逐步强化未注册事件的 schema enforcement

## Summary

当前实现已经完成了迁移主干：

- `contracts`：`EventSpec` + `type` 驱动校验
- `supervisor`：succession / evaluation reducer 化
- `agent`：lifecycle reducer 化
- `runtime`：移除通用 state machine

最大的剩余优化点在 `supervisor`：仍有相当一部分 domain semantics 还停留在 `main.py` 的 orchestration 逻辑中，尚未完全收口进统一的 domain reducer / replay 模型。
