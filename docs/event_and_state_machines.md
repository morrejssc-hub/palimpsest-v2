# Palimpsest — 事件与状态机

> 本文定义系统的状态机与驱动状态变迁的事件。
>
> 基于 `architecture_principles.md` 原则 2：
> "系统的关键事实与状态变迁必须通过完整、可追溯、只读的事件记录表达。"
>
> 组织方式：第 1–2 章按部署单元（pod / job）定义各组件自身的状态机；第 3–4 章定义跨组件的协调协议与逻辑对象的状态机。各状态机之间不重叠。

---

## 1. Agent Process

### 1.1 组件说明

- **部署形态**：k8s Job（一次性 pod），由 Supervisor 通过 executor 启动。
- **进入时机**：executor 创建进程 / pod。
- **退出时机**：进程退出（exit 0 或 non-zero）。
- **职责**：执行一次完整的 agent 工作循环。

### 1.2 四个阶段

| 阶段 | 含义 |
|------|------|
| **Workspace Init** | 准备 git 工作区，建立快照起点 |
| **Context Build** | 获取历史事件、构建 prompt、准备执行上下文 |
| **Agent Loop** | ReAct 循环：LLM 推理 + 工具执行，包含多个 turn |
| **Workspace Commit** | 将工作结果提交/推送到 git，声明工作区终态 |

### 1.3 状态机

```
WORKSPACE_INIT ──→ CONTEXT_BUILD ──→ EXECUTING ──→ WORKSPACE_COMMIT ──→ SUCCEEDED
      │                  │                │                │
      └──────────────────┴────────────────┴────────────────┘
                                  ↓
                               FAILED
```

- 初始状态：WORKSPACE_INIT（进程启动即进入）。
- 终态：SUCCEEDED 或 FAILED。
- FAILED 可从任意阶段进入。

### 1.4 事件

事件成对出现，标记边界或包裹内部操作。

#### 边界事件（嵌套结构）

```
job_started                                          ← 进程级
  workdir_initialized                                ← 工作区级
    turn_start                                       ← 迭代级
      llm_request / llm_response                     ← 调用级
      tool_exec / tool_result                        ← 调用级
    turn_end
    ... (更多 turn)
  workdir_finalized
job_succeeded | job_failed
```

#### 事件清单

| 事件对 | 层级 | 阶段边界 | 说明 |
|--------|------|---------|------|
| `job_started` / `job_succeeded` \| `job_failed` | 进程 | → WORKSPACE_INIT / → SUCCEEDED \| FAILED | 包裹整个进程生命周期 |
| `workdir_initialized` / `workdir_finalized` | 工作区 | → CONTEXT_BUILD / → (SUCCEEDED 前) | 包裹工作区生命周期；initialized 声明快照起点，finalized 声明提交终点 |
| `turn_start` / `turn_end` | 迭代 | 首个 → EXECUTING | 包裹每次 ReAct 迭代；首个 turn_start 标记进入 EXECUTING |
| `llm_request` / `llm_response` | 调用 | — | 包裹单次 LLM 调用，EXECUTING 内部 |
| `tool_exec` / `tool_result` | 调用 | — | 包裹单次工具执行，EXECUTING 内部 |

### 1.5 废弃事件

| 事件 | 替代 | 原因 |
|------|------|------|
| `agent_start` / `agent_end` | `workdir_initialized` + `turn_start` / `turn_end` | 与 turn 边界重复，被 4 阶段模型取代 |
| `workspace_snapshot_saved` | `workdir_finalized` | 语义合并 |

### 1.6 备注

1. `workdir_initialized` 声明快照起点：repo、ref、起始 commit。
2. `workdir_finalized` 声明提交终点：branch、最终 commit、变更状态（committed / no_change / wip）。
3. Agent 运行的代码与 Agent 工作的目标是两个不同的 git 上下文。前者由启动参数决定，后者由 `workdir_initialized` 声明。
4. `job_failed` 可从任意阶段发出，payload 应标识失败阶段。

---

## 2. Supervisor

### 2.1 组件说明

- **部署形态**：k8s Deployment（长驻 pod）。
- **进入时机**：pod 启动，FastAPI lifespan 开始。
- **退出时机**：收到 SIGTERM，graceful shutdown。
- **职责**：事件观测、job 派发与观测、运行模式管理、代际仲裁。

### 2.2 状态机

```
STARTING ──→ RUNNING ⟷ PAUSED
```

| 状态 | 含义 |
|------|------|
| STARTING | 连接 EventStore、重建运行时状态、注册 webhook |
| RUNNING | 主循环活跃，可派发 job |
| PAUSED | 主循环活跃但抑制派发（连续失败或人工暂停） |

- 初始状态：STARTING（进程启动即进入）。
- 无显式终态：进程收到 SIGTERM 后退出。

### 2.3 事件

#### 边界事件

```
supervisor_started                               ← 进程启动
  supervisor_state_rebuilt                        ← 状态重建完成，进入 RUNNING
  ...
  supervisor_paused / supervisor_resumed          ← 模式切换（可多次）
  ...
supervisor_stopped                               ← 进程退出
```

| 事件对 | 层级 | 转换 | 说明 |
|--------|------|------|------|
| `supervisor_started` / `supervisor_stopped` | 进程 | → STARTING / → (退出) | 包裹整个进程生命周期 |
| `supervisor_paused` / `supervisor_resumed` | 模式 | RUNNING → PAUSED / PAUSED → RUNNING | 包裹暂停周期 |

#### 内部事件

| 事件 | 说明 |
|------|------|
| `supervisor_state_rebuilt` | STARTING → RUNNING 的一次性转换标记 |
| `supervisor_checkpoint` | 周期性心跳，RUNNING 和 PAUSED 均发出 |
| `supervisor_recovery_failed` | 启动阶段恢复重试耗尽 |

#### Job 观测事件

| 事件对 | 说明 |
|--------|------|
| `turn_dispatched` / `job_observed_succeeded` \| `job_observed_failed` | 派发一次 job 与观测其终态 |

`turn_dispatched` 是 Supervisor 决定执行的事实记录。`job_observed_*` 是 Supervisor 通过 executor 轮询补全的终态——当 Agent 进程异常退出未写入终态时由 Supervisor 补全。

#### 代际观测事件

| 事件 | 说明 |
|------|------|
| `generation_handoff_observed` | Supervisor 检测到代际交接并自动补全的兜底事件，与 `job_observed_*` 对称 |

`generation_handoff_observed` 是 Supervisor 的自动交接兜底机制：当评估阶段结束后 Supervisor 通过轮询检测到交接条件（而非依赖 Agent 显式写入 `generation_handoff`），由 `reduce_auto_handoff` 产出此事件。payload 结构与 `generation_handoff` 相同。

#### 干预事件

| 事件对 | 说明 |
|--------|------|
| `operator_intervention_started` / `operator_intervention_ended` | 包裹一次人工干预的执行周期 |

`operator_intervention`（干预请求本身）由 operator 身份写入，不属于 Supervisor 事件。Supervisor 消费该事件后派发 job，并发出 `started` / `ended` 追踪执行过程。

### 2.4 内嵌子状态：Arbiter

Arbiter 是 Supervisor 内部的子组件，负责代际评估的编排。其状态机与事件在第 3 章（Generation）中完整定义。

Arbiter 同时维护以下**域状态字段**，这些字段通过事件回放（reducer 模式）从 EventStore 重建，不依赖运行时内存：

| 字段 | 类型 | 说明 |
|------|------|------|
| `paused` | bool | 是否处于暂停模式（连续失败或人工暂停触发） |
| `consecutive_failures` | int | 当前代际连续 job 失败计数 |
| `last_job_status` | str | 最近一次 job 的终态（`succeeded` / `failed`） |
| `last_job_exit_ts` | str | 最近一次 job 退出时间戳（ISO 格式） |
| `last_ci_result_ts` | str | 最近一次 CI 结果时间戳，用于计算 idle 时长 |

Supervisor 的 `/status` API 直接读取这些字段，而非运行时缓存变量。

---

## 3. Generation（代际）

### 3.1 定义

Generation 是系统的可继承能力阶段，主要锚定在 agent 仓库的 commit/tag 上。

一个 Generation 由以下要素标识：

- **generation number**：单调递增的代际编号。
- **repo_ref / commit_sha**：代码锚点。
- **runtime_image**：执行环境。

Agent 对 agent 仓库外的仓库没有直接合并权限。Generation 主要描述 agent 自身代码的演化阶段。

### 3.2 代际继承（Succession）

代际继承是将系统从 Gen N 推进到 Gen N+1 的协调协议。由 Supervisor 内部的 Arbiter 编排，涉及多个参与方。

#### 参与方

| 参与方 | 角色 |
|--------|------|
| External CI | 触发者，产生 `tag_ci_result` |
| Supervisor (Arbiter) | 编排者，驱动状态转换，发出协议事件 |
| Agent (Gen N+1) | 候选方，执行冒烟测试 |
| Agent (Gen N) | 裁决方，评估候选并决定是否交接 |

#### Arbiter 状态机

```
IDLE ──→ SMOKE_TESTING ──→ EVALUATING ──→ IDLE
               │                │
               └────────────────┘
                       ↓
                 IDLE (rejected)
```

| 状态 | 含义 |
|------|------|
| IDLE | 无评估进行中 |
| SMOKE_TESTING | Gen N+1 候选正在冒烟测试，验证能否实际运行 |
| EVALUATING | Gen N 对候选进行评估裁决 |

#### 完整事件流程

```
阶段          发射方               事件                          Arbiter 状态
────          ──────               ────                          ────────────
触发          External CI          tag_ci_result (passed=true)   (consumed)

开始          Supervisor           evaluation_started            IDLE → SMOKE_TESTING

冒烟测试      Supervisor           turn_dispatched (Gen N+1)
              Agent (Gen N+1)      job_started
              Agent (Gen N+1)      ... (标准 4 阶段执行)
              Agent (Gen N+1)      job_succeeded | job_failed
              Supervisor           job_observed_*
                                     │
                                     ├─ failed ─────────────────→ (rejection path)
                                     │
评估          Supervisor           turn_dispatched (Gen N)       SMOKE_TESTING → EVALUATING
              Agent (Gen N)        job_started
              Agent (Gen N)        ... (评估工作)
              Agent (Gen N)        generation_evaluation
              Agent (Gen N)        job_succeeded
              Supervisor           job_observed_*
                                     │
                                     ├─ rejected ───────────────→ (rejection path)
                                     │
交接          Supervisor           generation_handoff            EVALUATING → IDLE
              Supervisor           (更新路由，active_generation → N+1)
              Supervisor           generation_handoff_observed   （兜底路径：Supervisor 自动检测，reduce_auto_handoff 产出）

收束          Supervisor           evaluation_end

──────────────────────────────────────────────────────────────────────────────
rejection:    Supervisor           generation_rejected           → IDLE
              Supervisor           evaluation_end
```

#### 边界事件

| 事件对 | 发射方 | 说明 |
|--------|--------|------|
| `evaluation_started` / `evaluation_end` | Supervisor | 包裹整个继承周期 |

#### 内部事件

| 事件 | 发射方 | 说明 |
|------|--------|------|
| `generation_evaluation` | Agent (Gen N) | Gen N 的裁决结果（approved / rejected + reason） |
| `generation_handoff` | Supervisor | 交接完成，携带新代的 repo_ref、commit_sha、runtime_image |
| `generation_handoff_observed` | Supervisor | 自动交接兜底事件（`reduce_auto_handoff` 产出），与 `job_observed_*` 对称 |
| `generation_rejected` | Supervisor | 候选被拒绝（冒烟失败或评估未通过） |

#### 备注

1. `tag_ci_result` 是触发条件，不属于继承协议自身的事件。只有 `passed=true` 才启动继承。
2. 冒烟测试阶段的 Agent (Gen N+1) 执行的是标准 Agent Process 生命周期（第 1 章），Arbiter 依据其 job 终态判断冒烟是否通过。
3. 评估阶段的 Agent (Gen N) 在执行过程中写入 `generation_evaluation`，这是 Agent 在继承协议中唯一的专属事件。
4. Gen N 是裁决方，拥有最终决定权。Supervisor 不替代 Gen N 做评估判断。
5. `generation_handoff` 触发 Supervisor 更新路由（subscriptions、workspace_ref、runtime_image），使后续 job 派发到 Gen N+1。
6. 当前阶段冒烟测试与评估按顺序执行。目标形态允许 Gen N 与 Gen N+1 在共存窗口内并行验证。

---

## 4. Plan 与 Task

### 4.1 定义

**Plan** 是一次目标导向的工作计划，由 plan agent 在接收外部刺激后产出。Plan 包含目标、成功标准，以及何时进行阶段性评估的判断逻辑。

**Task** 是具体、可验证的工作单元，由 plan agent 在 plan 生命周期内逐步产出。Task 不可变——创建时即确定目标与成功标准，此后只有完成或放弃。

### 4.2 状态机

Plan 与 Task 共享一个状态机，体现 plan agent 与 exec agent 之间的交替控制：

```
                        plan_created + task_created
(stimulus) ──→ PLANNING ─────────────────────────────→ EXECUTING
                  ↑                                        │
                  │    task_completed                       │
                  │    task_abandoned                       │
                  │    task_proposal                        │
                  ├────────────────────────────────────────←┘
                  │
                  ├──→ COMPLETED  (plan_completed)
                  └──→ ABANDONED  (plan_abandoned)
```

| 状态 | 活跃角色 | 含义 |
|------|---------|------|
| PLANNING | Plan Agent | 创建 task、评估结果、决定继续/replan/收束 |
| EXECUTING | Exec Agent | 执行当前 task（对应一次 Agent Process，第 1 章） |
| COMPLETED | — | 整体目标达成 |
| ABANDONED | — | 整体目标放弃 |

状态转换事件：

| 转换 | 驱动事件 | 说明 |
|------|---------|------|
| → PLANNING | (external stimulus) | 外部刺激触发 plan agent |
| PLANNING → EXECUTING | `plan_created` + `task_created` | plan agent 产出计划与首个 task |
| PLANNING → EXECUTING | `task_created` | plan agent 产出后续 task |
| EXECUTING → PLANNING | `task_completed` | plan agent 判定 task 完成，重获控制权 |
| EXECUTING → PLANNING | `task_abandoned` | plan agent 判定 task 放弃 |
| EXECUTING → PLANNING | `task_proposal` | exec agent 无法继续，交回控制权 |
| PLANNING → COMPLETED | `plan_completed` | 整体目标达成 |
| PLANNING → ABANDONED | `plan_abandoned` | 整体目标放弃 |

### 4.3 事件

所有事件由 Agent 发出，source 一致。

#### 边界事件

| 事件对 | 层级 | 说明 |
|--------|------|------|
| `plan_created` / `plan_completed` \| `plan_abandoned` | 计划 | 包裹整个计划生命周期 |
| `task_created` / `task_completed` \| `task_abandoned` | 任务 | 包裹单个任务生命周期；task 不可变 |

#### 内部事件

| 事件 | 发射角色 | 说明 |
|------|---------|------|
| `plan_evaluation` | Plan Agent | 阶段性评估，判断整体进展并决定下一步；时机由 plan 自身逻辑决定 |
| `task_proposal` | Exec Agent | 执行中遇到阻塞，将控制权交回 plan agent |

### 4.4 事件流程

```
(external stimulus)
  plan_created + task_created (1st)               ← plan agent
    (exec agent job: 标准 4 阶段执行)
  task_completed → task_created (2nd)             ← plan agent, 常规推进
    (exec agent job)
  task_completed                                  ← plan agent
  plan_evaluation                                 ← plan agent, 按需评估
    ├─ task_created (next) → ...                  ← 继续
    ├─ replan: task_abandoned + task_created (new) ← 方向调整
    └─ plan_completed | plan_abandoned            ← 收束
```

#### Exec agent 提案

```
  (exec agent job, 遇到阻塞)
  task_proposal                                   ← exec agent
    → plan agent job 被触发
    → plan_evaluation
      ├─ replan: task_abandoned + task_created     ← 换方向
      └─ plan_abandoned                            ← 无法解决
```

### 4.5 嵌套结构

```
plan_created                                      ← 计划级
  task_created                                    ← 任务级
    (job_started ... job_succeeded|job_failed)     ← job 级（第 1 章）
  task_completed | task_abandoned
  plan_evaluation                                 ← 按需
  task_created (next)
    ...
  task_completed (final)
  plan_evaluation                                 ← 最终
plan_completed | plan_abandoned
```

### 4.6 与 Job 的关系

Plan、Task、Job 是三个不同粒度的概念：

| 概念 | 粒度 | 说明 |
|------|------|------|
| Plan | 目标 | 一次完整的工作计划 |
| Task | 步骤 | 计划中的一个可验证步骤 |
| Job | 尝试 | 一次 agent 进程执行（第 1 章） |

- 一个 plan 包含一到多个 task（顺序产出）。
- 一个 task 可能经历多次 job（失败重试）。
- 所有为同一 task 派发的 job 携带 task_id，通过 EventStore 关联。
- Supervisor 将 `task_created` 作为 trigger event 路由和派发，机制与其他 trigger event 一致。

### 4.7 Plan-Act 角色

| 角色 | 职责 |
|------|------|
| Plan Agent | 接收刺激，产出 plan 和 task；评估 task 结果；决定继续、replan 或收束 |
| Exec Agent | 接收 task，执行具体工作；遇到阻塞时通过 `task_proposal` 交回控制权 |

两者都是标准 Agent Process（第 1 章），区别在于触发事件与 handler。不是不同组件，是同一组件的不同角色。

### 4.8 备注

1. Plan 包含何时进行 `plan_evaluation` 的判断逻辑，由 plan agent 自行决定评估时机——可以在每个 task 之后，也可以在若干 task 之后，也可以只在最终收束时。
2. 常规推进（task_completed → 下一个 task_created）不需要 `plan_evaluation`，plan agent 直接链接。
3. Task 不可变，方向变更通过 abandon + 创建新 task 实现。
4. 工作续接由 git 保证：workdir 在 task 之间保持，commits 不可变。
5. `task_proposal` 不改变 task 状态——由 plan agent 在后续评估中决定处置方式。
6. Job 失败不等于 task 失败。Task 保持 CREATED，Supervisor 可再次派发 job。
