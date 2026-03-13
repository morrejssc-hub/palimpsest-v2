# MVS Status (2026-03-09)

## Scope Statement

本阶段的判定标准是：

1. `tag_ci_result` 能启动代际评估流程。
2. 主链路可闭环：`tag_ci_result -> evaluation_started -> generation_evaluation -> generation_handoff -> evaluation_end`。
3. 至少一次真实代际提升成功（`active_generation` 前进）。
4. 提供可控人工干预入口，不需要直接篡改 EventStore。

## What Has Been Completed

1. CI 事件语义拆分完成：
   - `commit_ci_result`：同代修复/普通开发验证。
   - `tag_ci_result`：代际评估启动入口。
2. Supervisor 代际链路落地：
   - 消费 `tag_ci_result` 后进入评估态并发出 `evaluation_started`。
   - 消费 `generation_evaluation`。
   - 接收显式 `generation_handoff`，或在 MVS 下由 Supervisor 自动补发 fallback handoff。
   - 完成后发出 `evaluation_end`。
3. 干预链路落地：
   - `POST /control/intervene`
   - 事件链：`operator_intervention -> operator_intervention_started -> operator_intervention_ended`
   - `operator_intervention_ended` 包含最终输出。
4. 至少一轮交替完成并进入 Gen2（运行态已观测）。

## Current Capabilities

1. 可用 tag 显式触发代际评估，不依赖普通 commit。
2. 可通过 supervisor API 主动干预并拿回结果。
3. 可通过 `/status` + EventStore 事件尾部追踪当前状态和推进节点。
4. continuation 计时基准已调整为“最近一次 CI 结果事件时间”优先（而非仅 job 结束时间）。

## Open Issues / Next Problems

1. CI 稳定性问题仍在：网络波动时 `pip/pytest` 仍可能拖慢或失败。
2. `commit_ci_result` 噪声会影响 tag 路径时效，仍需节流策略（如仅关键分支、去抖、优先级）。
3. 代际评估语义已跑通，但“同代共存窗口 + N+1 smoke + 父代裁决”仍未实现。
4. 需要进一步统一 agent 在 detached HEAD / branch push 场景下的提交策略。

## Recommended Next Phase

1. CI 稳定化：降低外网依赖，提供可靠缓存/镜像源。
2. 评估门禁增强：把 `generation_handoff` 从 MVS fallback 过渡到更严格的显式准入。
3. 共存与 smoke：实现 Gen N + Gen N+1 的短窗口验证编排。
4. 观测增强：整理按类型过滤、按评估链路聚合的监控视图。
