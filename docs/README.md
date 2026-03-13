# Palimpsest 文档

## 当前文档

- [`architecture_principles.md`](architecture_principles.md) — 上位设计原则与设计判断标准
- [`event_and_state_machines.md`](event_and_state_machines.md) — 事件与状态机完整规约（Agent、Supervisor、Generation、Plan）
- [`event_quick_reference.md`](event_quick_reference.md) — 事件速查表（所有事件的 source、payload、触发条件）
- [`workspace_and_ownership.md`](workspace_and_ownership.md) — 工作区组织、依赖管理与仓库职责矩阵
- [`deployment_guide.md`](deployment_guide.md) — 系统组件概览、部署方式与运维指南

## 参考资料

- [`references/symphony_validation_and_review.md`](references/symphony_validation_and_review.md) — OpenAI Symphony validation/review 外部参考（仅供参考，非执行规范）

## 待办

- [`backlog/`](backlog/) — 已识别但未实施的优化方向

## 归档

- [`archive/`](archive/) — 历史文档，仅供追溯，不作为当前执行规范

## 权威来源

- 事件与状态机：本目录 `event_and_state_machines.md`
- 事件 payload 与 schema：`contracts`
- 运行时与调度行为：`supervisor` / `runtime` / `agent`
- 部署配置：`k3s-config`（Flux）
