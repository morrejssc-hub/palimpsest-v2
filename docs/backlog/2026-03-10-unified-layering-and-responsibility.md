# Palimpsest 统一分层与责任矩阵

三篇 backlog 文档分别描述了系统的三个不同层次。本文将它们合并为一张统一视图，供后续工程实施时对齐理解。

相关文档：
- [Agent Kernel Architecture](./2026-03-10-agent-kernel-architecture.md) — 执行内核
- [Git Job Mechanism](./2026-03-10-git-job-mechanism.md) — Job 层 git 工作流
- [DAG Task Collaboration](./2026-03-10-dag-task-collaboration.md) — Task/Plan 编排

## 统一分层图

```
┌─────────────────────────────────────────────────────────────┐
│                    Layer 4: Operator                        │
│              手动干预、pause/resume、dispatch                │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│                Layer 3: Plan / Task 编排                     │
│                                                             │
│  Plan Agent 生成 Task DAG → Supervisor 通用 DAG 调度        │
│  task_created / task_completed / task_proposal               │
│  PR 生命周期 (pr_created / pr_merged / pr_closed)            │
│                                                             │
│  文档: dag-task-collaboration.md                             │
└──────────────────────────┬──────────────────────────────────┘
                           │ dispatch job (git coordinates)
┌──────────────────────────▼──────────────────────────────────┐
│                  Layer 2: Job 生命周期                       │
│                                                             │
│  WORKSPACE_INIT ─→ CONTEXT_BUILD ─→ EXECUTING ─→           │
│  WORKSPACE_COMMIT ─→ SUCCEEDED | FAILED                    │
│                                                             │
│  Git 工作流: clone → job 分支 → eager push → merge/abandon  │
│  Read/Write 流程由 target_ref 有无决定                       │
│                                                             │
│  文档: git-job-mechanism.md                                  │
└──────────────────────────┬──────────────────────────────────┘
                           │ KernelRunSpec
┌──────────────────────────▼──────────────────────────────────┐
│                Layer 1: Agent Kernel                         │
│                                                             │
│  ┌─────────┐  ┌───────────┐  ┌──────────────────┐          │
│  │ Domain  │  │  Kernel   │  │    Gateway        │          │
│  │ Layer   │  │  Reducer  │  │ Model / Tool /    │          │
│  │         │  │  State    │  │ TraceTranslator   │          │
│  │         │  │  Machine  │  │                   │          │
│  └─────────┘  └───────────┘  └──────────────────┘          │
│                                                             │
│  IDLE → TURN_ACTIVE → ASSISTANT_STREAMING →                 │
│  TOOL_EXECUTING → TURN_SETTLED → COMPLETED | FAILED         │
│                                                             │
│  文档: agent-kernel-architecture.md                          │
└─────────────────────────────────────────────────────────────┘
```

## 责任矩阵

### 按关注点划分

| 关注点 | 责任层 | 说明 |
|---|---|---|
| DAG 结构定义 | Layer 3 (Plan Agent) | Plan agent 理解需求，生成 task DAG |
| DAG 调度执行 | Layer 3 (Supervisor) | 依赖扫描 + dispatch，不理解业务语义 |
| PR 创建与闭环 | Layer 3 (Supervisor) | Task 完成后创建 PR，合入后闭环 |
| Git 坐标确定 | Layer 3 → Layer 2 | Task 定义坐标，Job 继承执行 |
| Git 分支创建/合并 | Layer 2 (Outer lifecycle) | WORKSPACE_INIT / WORKSPACE_COMMIT |
| Flow type 判定 | Layer 2 (Outer lifecycle) | target_ref 有无 → write/read |
| Clone / Checkout | Layer 2 (WORKSPACE_INIT) | Kernel 启动前完成 |
| Merge / Push (finalize) | Layer 2 (WORKSPACE_COMMIT) | Kernel 结束后完成 |
| Commit + Push (执行中) | Layer 1 (ToolGateway) | git_commit 通过 ToolGateway 执行 |
| LLM 调用 | Layer 1 (ModelGateway) | Kernel 内部，不直接写 EventStore |
| 工具执行 | Layer 1 (ToolGateway) | 统一入口，产出 KernelObservation |
| 事件翻译 | Layer 1 (TraceTranslator) | KernelObservation → Domain Event |
| 崩溃检测 | Layer 3 (Supervisor) | k8s job 状态 + event 缺失 |
| 崩溃恢复决策 | Layer 3 (Supervisor/Task) | 继续 vs 重试，选择 source_ref |
| 崩溃恢复数据 | Layer 2 (git_checkpoint) | 远端 job 分支 = 最后安全状态 |

### 按数据流划分

| 数据 | 写入方 | 存储位置 | 消费方 |
|---|---|---|---|
| Plan/Task DAG | Plan Agent (Layer 3) | EventStore | Supervisor (Layer 3) |
| Git 坐标 | Task 定义 (Layer 3) | EventStore (task_created) | Job (Layer 2) |
| Job 分支 commit | Agent (Layer 1→2) | Gitea | Supervisor 崩溃恢复 (Layer 3) |
| git_checkpoint | ToolGateway (Layer 1) | EventStore | Supervisor (Layer 3) |
| KernelObservation | Kernel (Layer 1) | 内存（不持久化） | TraceTranslator (Layer 1) |
| Domain Event | TraceTranslator / Outer lifecycle | EventStore | 所有层 |
| 代码变更 | Agent (Layer 1→2) | Gitea (分支) | PR review, 下游 task |
| 分析/评审结果 | Agent (read flow) | EventStore | Plan Agent, Supervisor |

### 按事件源划分

| 事件 | Source | 产生层 |
|---|---|---|
| plan_created, task_created | plan agent | Layer 3 |
| task_completed, task_failed | supervisor | Layer 3 |
| pr_created, pr_merged, pr_closed | supervisor | Layer 3 |
| task_proposal | agent (exec) | Layer 1 → Layer 3 |
| job_started, job_succeeded, job_failed | agent | Layer 2 |
| git_workspace_ready | agent | Layer 2 |
| branch_merged, branch_abandoned | agent | Layer 2 |
| git_checkpoint | agent (via ToolGateway) | Layer 1 → Layer 2 |
| turn_start, turn_end | agent (via TraceTranslator) | Layer 1 |
| llm_request, llm_response | agent (via TraceTranslator) | Layer 1 |
| tool_exec, tool_result | agent (via TraceTranslator) | Layer 1 |

## 边界规则

以下规则在工程实施中必须遵守：

1. **Kernel 不直接写 EventStore** — 所有 domain event 通过 Gateway 或 TraceTranslator 产出
2. **Kernel 不碰 git 分支操作** — clone/checkout/merge/branch 由 outer lifecycle (Layer 2) 处理
3. **Supervisor 不理解业务语义** — 只做 DAG 依赖扫描 + job 调度，不区分"分析"、"实现"、"验证"
4. **Job 不感知 task/plan** — 只知道 git 坐标 (repo_url, source_ref, target_ref)
5. **Git 是代码真实，EventStore 是执行真实** — 两者不重叠，通过 git_target 指针连接
6. **Flow type 由 target_ref 有无决定** — 不是额外的配置项，是 git 坐标的自然推导

## 实施顺序建议

三层相互独立，可以分别推进，但建议自底向上：

```
Phase 1: Layer 2 — Git Job Mechanism
  先让 job 能正确地创建分支、eager push、merge/abandon
  这是其他一切的基础

Phase 2: Layer 1 — Agent Kernel
  在已有 git 工作流上引入 kernel 内核
  ToolGateway 包裹 git_commit，TraceTranslator 产出 git_checkpoint

Phase 3: Layer 3 — DAG Task Collaboration
  在已有 job 能力上构建 task DAG 调度
  Supervisor 扩展为通用 DAG 执行器
```

每个 phase 内部可以进一步拆分为更小的实施步骤。
