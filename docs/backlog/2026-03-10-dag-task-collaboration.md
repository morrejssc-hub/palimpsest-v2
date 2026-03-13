# DAG Task Collaboration Mechanism

Task 层的协作编排设计。定义 plan 如何分解为 task、task 之间如何协调、如何与 git job 机制配合。

本文档依赖 [git-job-mechanism](./2026-03-10-git-job-mechanism.md) 中定义的 job 层能力。

## 核心思想

**Supervisor 不理解业务语义，只做通用 DAG 调度。**

Plan-task 的编排逻辑不硬编码在 supervisor 中。Supervisor 是一个通用的 DAG 执行器 — 接收 DAG、扫描依赖、调度就绪节点。至于 DAG 的形状、节点的含义（分析、实现、测试、验证），都由 plan agent 决定。

## 概念模型

```
Plan = 一个有向无环图（DAG），节点是 Task，边是依赖关系

Plan agent 的职责: 理解需求 → 生成 DAG
Supervisor 的职责:  接收 DAG → 调度执行
```

### Plan

目标的载体。包含一个 task DAG。

```
Plan:
  plan_id
  description        # 目标描述
  tasks: [Task]      # DAG 节点
```

### Task

DAG 的一个节点。每个 task 最终通过一个或多个 job 来执行。

```
Task:
  task_id
  plan_id
  description         # 做什么
  dependencies: []    # 前置 task_id 列表（DAG 边）
  git_target:          # 给 job 的 git 坐标模板
    repo_url
    source_ref         # 可以引用其他 task 的产出分支
    target_ref         # 可选 — 缺失则为 read 流程
  prompt_ref           # 指向 prompt/handler 的引用
  retry_policy         # 失败时的重试策略
```

### Task 与 Job 的关系

```
Task (做什么) → Job (尝试做)

一个 task 可能产生多个 job:
  - job 1: 失败 → 分支保留
  - job 2: 崩溃 → 分支保留
  - job 3: 成功 → merge 到 task 分支
```

Task 创建一个 `task/<task-id>` 分支作为 target_ref 传给 job。Job 不知道这是 task 分支 — 它只看到一个 target_ref。

## DAG 调度

### Supervisor 的 DAG 能力

Supervisor 作为通用 DAG 调度器，需要以下能力：

| 能力 | 说明 |
|---|---|
| DAG 构建 | 从 task_created 事件构建内存中的 DAG |
| 依赖扫描 | 持续扫描哪些 task 的前置都已完成 |
| Job 调度 | 对可执行的 task dispatch job |
| 状态更新 | job 结果 → task 状态，重新扫描 DAG |
| 重试处理 | task 的 job 失败时，根据 retry_policy 决定重试或标记 task 失败 |
| DAG 完成检测 | 所有 task completed → 标记 plan completed |

### 调度循环

```
on task_created event:
  将 task 加入 DAG

on task_completed / task_failed event:
  更新 task 状态
  扫描 DAG:
    对每个 pending task:
      如果所有依赖 task 都已 completed → dispatch job
  如果所有 task 都已 completed → emit plan_completed
  如果关键 task 失败且无法重试 → emit plan_failed
```

这个循环和现有的 supervisor 事件驱动 + reducer 模式完全一致。

## Git 坐标与 DAG 的映射

DAG 结构天然定义了分支拓扑。Plan agent 在生成 DAG 时同时确定每个 task 的 git 坐标。

### 独立 task（可并行）

```
         ┌─ task A: GitTarget(source=main, target=task/A)
plan ────┤
         └─ task B: GitTarget(source=main, target=task/B)
                                               ↓
                               各自独立 PR → main
```

Task A 和 B 从同一基准分出，互不影响。

### 依赖 task（串行）

```
plan ── task A: GitTarget(source=main, target=task/A)
            └── task B: GitTarget(source=task/A, target=task/B)
                    └── task C: GitTarget(source=task/B, target=task/C)
```

B 基于 A 的结果工作，C 基于 B 的结果。形成 stacked branches。

### 混合拓扑

```
         ┌─ task A (分析, read) ──────────────┐
plan ────┤                                     ├─ task D (验证, read)
         └─ task B (实现) → task C (测试) ────┘
```

task D（验证）依赖 A、B、C 全部完成后才执行，是 DAG 的汇聚节点。从 job 的视角看，它只是一个 read 流程的 job。

## PR 与 Task 闭环

PR 不是 job 的职责，是 task 完成后的编排行为。

```
Task 的所有 job 成功 → task completed
  → Supervisor（或 task coordinator）创建 PR: task/<task-id> → target_branch
  → emit pr_created

PR 审核通过 → merge
  → emit pr_merged → task 真正闭环

PR 被拒 → 可选：
  a. 创建新 job 在 task 分支上修复 → 更新 PR
  b. 放弃 task → 关闭 PR → emit pr_closed
```

### PR 事件

| 事件 | source | 触发时机 | 用途 |
|---|---|---|---|
| `pr_created` | supervisor | task 完成后创建 PR | 进入 review |
| `pr_merged` | supervisor/webhook | PR 合入 | task 闭环 |
| `pr_closed` | supervisor | task 放弃 | task 失败闭环 |

## DAG 存储：EventStore

DAG 定义通过事件存储在 EventStore 中，不引入额外的状态存储。

```
EventStore:
  plan_created   {plan_id, description}
  task_created   {task_id, plan_id, deps, git_target, prompt_ref, ...}  × N
  task_completed {task_id, plan_id, git_result}
  task_failed    {task_id, plan_id, reason}
  plan_completed {plan_id}
  plan_failed    {plan_id, reason}
```

Supervisor 重启时从 EventStore replay 这些事件重建 DAG 状态。与现有的 arbiter reducer 模式一致。

## 演进方向：动态 DAG

当前设计中 DAG 在 plan 创建时确定。未来的演进方向是允许 agent 在执行中修改 DAG。

### task_proposal 事件

```
Agent 执行 task A 后发现需要额外工作:
  → emit task_proposal {
      plan_id,
      proposed_tasks: [{description, deps, git_target}],
      reason
    }

Supervisor 收到 task_proposal:
  → 可选：自动接受 / 交由 plan agent 评审 / 需要人工确认
  → 接受后 emit task_created → DAG 扩展 → 继续调度
```

这使得协作流程本身也是可演进的 — 新的协作模式不需要修改 supervisor 代码，只需要 agent 生成不同形状的 DAG。

## 与现有事件体系的关系

Plan/task 事件在现有 event spec 中已经定义：

- `plan_created` / `plan_completed` / `plan_abandoned`
- `task_created` / `task_completed` / `task_abandoned`
- `plan_evaluation`
- `task_proposal`

本设计在现有事件基础上：
1. 为 `task_created` 增加 `git_target` 和 `dependencies` 字段
2. 为 `task_completed` 增加 `git_result` 字段
3. 新增 PR 生命周期事件（`pr_created`, `pr_merged`, `pr_closed`）
4. DAG 调度逻辑由 supervisor 的 reducer 实现

不引入新的状态机层 — DAG 调度是现有 supervisor 事件循环的扩展。
