# Git-Based Job Mechanism

Job 层的 git 工作流设计。定义 job 如何获取代码、如何保存成果、如何处理失败和崩溃。

Job 是最底层的执行单元，不感知上层编排（task/plan）。它只知道：从哪来、到哪去。

## Git 坐标

每个 job 启动时携带 git 坐标：

```
GitCoordinates:
  repo_url        # work repo 的 git 地址
  source_ref      # 基准点（分支名、tag、commit SHA）
  target_ref      # 合入目标（可选 — 缺失则为 read 流程）
```

- `source_ref` 可以是 main、某个 task 分支、上一个 job 的分支 — job 不关心语义
- `target_ref` 存在 → write 流程；缺失 → read 流程
- 坐标由上层（supervisor/task/手动）在 dispatch 时确定

### 默认坐标

未显式指定时的默认值：

```
repo_url:    agent repo（自演进场景）
source_ref:  main
target_ref:  main
```

## 两种流程

### Write 流程（target_ref 存在）

输出到 git — 代码修改、bug 修复、功能实现。

```
1. Clone repo
2. Checkout source_ref
3. 创建 job/<job-id> 分支
4. 执行（每次 commit 立即 push 到 job 分支）
5. 成功 → fast-forward merge job 分支 → target_ref，push target_ref
6. 失败 → job 分支保留，target_ref 不受影响
```

### Read 流程（target_ref 缺失）

输出到 EventStore — 代码分析、review、评估。

```
1. Clone repo
2. Checkout source_ref（只读）
3. 执行（分析、评审等）
4. 结果作为 event payload 写入 EventStore
5. 无分支创建、无 push
```

## 分支模型

```
target_ref (如 main 或 task/xxx):
  │
  └── job/<job-id>     ← job 的工作分支
        ├── commit A (pushed)
        ├── commit B (pushed)
        └── commit C (pushed)

job 成功 → merge 回 target_ref，删除 job 分支
job 失败 → job 分支保留供诊断，target_ref 不变
```

Job 分支命名：`job/<job-id>`，全局唯一。

### Eager Push

**每次 commit 后立即 push** — 这是崩溃恢复的基础。

git_commit 工具的行为变更为 commit + push 不可分。远端 job 分支始终反映最新状态。代价是远端会有 WIP commit，但这些 commit 在 merge 时可以 squash，或者在 job 分支删除后自然消失。

## 崩溃恢复

### 从 job 的视角

Job 本身没有特殊的崩溃恢复逻辑。它只是从 source_ref 开始工作。如果 source_ref 恰好是上一个崩溃 job 的分支，那工作自然延续。

### 从 supervisor 的视角

```
1. 检测 job 崩溃（k8s job failed/timeout，无 job_succeeded/job_failed event）
2. 查询最后一次 git_checkpoint event → 得到 job 分支名 + 最后 push 的 SHA
3. 决策：
   a. 从崩溃点继续 → dispatch 新 job，source_ref = job/<crashed-job-id>
   b. 从头重试     → dispatch 新 job，source_ref = 原始 source_ref
4. 决策依据：崩溃 job 的 commit 数量、失败阶段、重试策略等
```

关键：崩溃恢复的智能在 supervisor/task 层，不在 job 层。Job 只需要诚实地 push 每次 commit。

## 状态机融合

现有 agent 状态机不变，职责扩展：

```
WORKSPACE_INIT → CONTEXT_BUILD → EXECUTING → WORKSPACE_COMMIT → SUCCEEDED|FAILED
```

| 阶段 | 现有职责 | Git 扩展 |
|---|---|---|
| WORKSPACE_INIT | 进程启动 | + clone repo, checkout source_ref, 创建 job 分支 (write) 或 checkout (read) |
| EXECUTING | ReAct 循环 | git_commit 工具变为 commit+push |
| WORKSPACE_COMMIT | 清理 | Write: merge job → target_ref, push; Read: no-op |

## 事件

### 新增事件

| 事件 | source | 触发时机 | 用途 |
|---|---|---|---|
| `git_workspace_ready` | agent | clone + 分支就绪 | Supervisor 知道 git 拓扑 |
| `git_checkpoint` | agent | 每次 push 后 | 崩溃恢复 — 最后已知安全状态 |
| `branch_merged` | agent | job 分支 merge 到 target_ref | 上层知道 target_ref 已更新 |
| `branch_abandoned` | agent | job 失败，保留 job 分支 | 上层知道有残留分支可供诊断 |

### 现有事件元数据扩展

```
job_started:
  + git_coordinates: {repo_url, source_ref, target_ref}
  + flow_type: "write" | "read"

job_succeeded:
  + git_result: {job_branch, last_commit_sha, target_ref_sha}

job_failed:
  + git_state: {job_branch, last_pushed_sha}
```

### Write 流程完整事件序列

```
job_started (git_coordinates, flow=write)
  → git_workspace_ready (repo, job_branch, base_sha)
    → workdir_initialized
      → [turn_start → ... → tool_exec(git_commit) → git_checkpoint(sha) → turn_end] × N
    → workdir_finalized
  → branch_merged (job_branch → target_ref)
job_succeeded (git_result)
```

### Read 流程完整事件序列

```
job_started (git_coordinates, flow=read)
  → git_workspace_ready (repo, source_ref, read_only=true)
    → workdir_initialized
      → [turn_start → ... → turn_end] × N
    → workdir_finalized
job_succeeded (result as event payload)
```

### 崩溃场景事件序列

```
job_started (git_coordinates, flow=write)
  → git_workspace_ready (repo, job_branch, base_sha)
    → workdir_initialized
      → turn_start → git_checkpoint(sha_1) → git_checkpoint(sha_2)
        → [crash — 无后续事件]

Supervisor 检测到 job 超时/失败:
  → job_observed_failed (git_state: {job_branch, last_checkpoint: sha_2})
  → 决策: dispatch 新 job
```

## 分支清理

| 场景 | 处理 |
|---|---|
| Job 成功 | job 分支 merge 后删除 |
| Job 失败 | job 分支保留，设定保留期（如 7 天）后清理 |
| Job 崩溃且被恢复 | 崩溃 job 的分支被新 job 使用后，由新 job 处理 |
| Job 崩溃且被放弃 | 同失败处理，保留后定期清理 |
