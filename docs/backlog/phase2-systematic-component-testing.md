# Phase 2: Systematic Component Testing (Backlog)

本文定义一个**二阶段交付目标**：让 agent 可以系统性地完成系统内各代码组件的测试功能。

说明：
- 本文件是 backlog：会随着建设逐步明晰与补全，不追求一次写完。
- 本文件只覆盖 **5 个代码组件**：`agent/`、`contracts/`、`eventstore/`、`runtime/`、`supervisor/`。
- 不在本文件范围内：`docs/`（非代码）、`k3s-config/`、`symphony/`。

## 1. 二阶段交付目标（Goal）

Agent 具备一种稳定、可重复的方式：
- 发现并执行每个组件的标准测试入口（unit/reducer 为主）
- 在必要时执行最小冒烟/集成入口（可控范围内）
- 汇总结果并输出**可行动**的失败定位（组件 + 测试层级 + 失败摘要）

## 2. Scope（组件清单）

本阶段覆盖：
- `agent/`
- `contracts/`
- `eventstore/`
- `runtime/`
- `supervisor/`

## 3. 最小交付物（Per-Component Requirements）

对每个组件，逐步补齐以下三类入口（允许先占位，后续补实）：

1) 标准测试入口（必需）
- 入口命令：TODO
- 预期：在干净环境中可重复运行；失败能给出可读错误

2) 最小冒烟/集成入口（可选，但建议逐步补齐）
- 入口命令：TODO
- 预期：验证“能跑起来/关键路径不回归”，不追求全量端到端

3) 失败输出规范（必需）
- 失败时至少输出：组件名、测试层级、失败用例/阶段、关键错误片段

## 4. 测试分层约定（Testing Shape）

本阶段默认三层（只定义形状，不强行一次补齐覆盖）：

- reducer tests：`state + input -> decision`（纯语义、无 IO）
- executor/command tests：decision 的 side effects / command 执行语义（可 mock 外部依赖）
- integration/smoke：跨模块联动的最小链路验证（受控、可重复）

## 5. DoD（验收标准）

当满足以下条件时，认为“二阶段交付目标”达成：

1. Agent 可以按组件清单逐个执行测试入口（至少覆盖“标准测试入口”）。
2. Agent 可以生成一份汇总报告，至少包含：
   - 每个组件：PASS/FAIL
   - FAIL 时：测试层级 + 失败摘要 + 下一步建议（最小可修复路径）
3. 出现失败时，结果能稳定定位到“哪个组件的哪一层测试失败”，而不是只给出泛化错误。

## 6. 逐步明晰策略（How This Doc Evolves）

后续按最小增量持续补齐：
- 为每个组件补全入口命令（先标准测试入口，后冒烟入口）
- 增补“失败分类与常见修复路径”（只记录高频、负担小的规则）
- 逐步将“冒烟/集成入口”从可选提升为关键路径必需（若系统演化需要）

