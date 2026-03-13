# Palimpsest 代际演化目标（最终目标与当前阶段）

## 1. 文档目的

本文定义两件事：

1. 最终希望达到的代际演化能力。
2. 当前阶段已经完成和下一步要补齐的内容。

说明：当前项目仍未到完整产品阶段，不使用 `v1/v2` 叙事。

## 2. 最终目标（Target State）

### 2.1 核心原则

1. `passed=false` 必须唤醒当代 Agent（Gen N）修复，不允许流程空转。
2. `passed=true` 不等于立即交接，需有下一代候选验证。
3. 允许短暂共存窗口：Gen N 与 Gen N+1 并行存在。
4. Gen N 是裁决代，拥有最终 `generation_handoff` 发起权。
5. 只有在验证通过后，才允许切换主路由到 Gen N+1。

### 2.2 最终目标流程

1. Gen N 产出候选改动并进入 CI。
2. CI 写入结果事件。
3. 失败：回到 Gen N 修复。
4. 成功：启动 Gen N+1 候选验证。
5. Gen N 评估候选结果并决策。
6. 通过：Gen N 发起 `generation_handoff` 并切代。

## 3. 当前阶段（截至 2026-03-09）

### 3.1 已完成

1. CI 语义拆分：`commit_ci_result`（同代）与 `tag_ci_result`（代际）。
2. 代际主链路跑通：
   - `tag_ci_result -> evaluation_started -> generation_evaluation -> generation_handoff -> evaluation_end`
3. 至少一次真实切代成功，系统进入 Gen2。
4. 干预链路可用：`/control/intervene` 与 `operator_intervention_*` 事件闭环。

### 3.2 当前规则

1. `commit_ci_result`：用于同代修复，不触发代际仲裁。
2. `tag_ci_result`：触发代际评估入口。
3. MVS 允许 Supervisor 在未收到显式 handoff 时补发 fallback handoff，防止流程停滞。

### 3.3 仍未完成

1. 同代共存窗口（Gen N + Gen N+1）未实现。
2. 下一代 smoke/回归编排未实现。
3. 更严格的 handoff 准入门禁未实现。

## 4. 下一阶段建议

1. 优先把“fallback handoff”收敛为“显式评估通过后 handoff”。
2. 引入共存窗口与 smoke test 编排。
3. 增强评估可观测性（按评估链路聚合视图）。
