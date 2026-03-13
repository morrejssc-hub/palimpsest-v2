# Supervisor — 功能规范

> Archived on 2026-03-09. This legacy spec contains outdated semantics (for example merge-oriented succession flow).

> Supervisor 是 Palimpsest V2 的守护者：不做演化决策，只守护规则、传递事件、管理世代。

---

## 核心职责

### 1. 事件路由

Supervisor 内部维护一张路由表，决定哪类事件应唤醒哪个世代的 Agent：

```
event_type → { gen: N, workspace_ref: "refs/tags/gen-N", runtime_image: "palimpsest-agent:stable" }
```

**路由规则**：
- `genesis` → 唤醒 Gen 0（仅首次）
- `ci_result` → 唤醒**同一世代**的 Agent 进行 CI 评估
- `generation_handoff` → 用**新代码锚点**（`repo_ref` / `commit_sha`）敲定 Gen N+1 的启动基线
- 其他外部事件（如 `external_stimulus`）→ 唤醒当前最新 stable 世代

路由表在世代交替后更新。

---

### 2. Job 生命周期管理

当某事件需要路由到 Agent 时，Supervisor 创建一个 k8s Job：

```yaml
# 注入的参数（CLI args 或 env）
--trigger-event-id  <event UUID from EventStore>
--agent-id          agent-gen<N>
--generation        <N>
```

**环境变量**（固定，通过 ConfigMap 注入）：
- `EVENTSTORE_URL`
- `LLM_BASE_URL`
- `LLM_API_KEY`
- `CONSTITUTION_PATH`
- `WORKSPACE_PATH`
- `LLM_MODEL`
- `MAX_TURNS`
- `SHELL_TIMEOUT`

**Volume 挂载**：
- `/constitution/` → 只读 ConfigMap（`identity.md`）
- `/workspace/` → 可读写（Agent 的工作目录）

**MVS 当前建议**：
- runtime image 使用稳定的通用 Agent 镜像
- workspace 通过 git clone + `checkout <repo_ref|commit_sha>` 锚定真实代码状态
- 不要求每次 commit 都构筑新镜像

**Job 完成后**：Supervisor 检查 Job 状态，若失败则写入 `job_failure` 事件到 EventStore。

---

### 3. 世代交替仲裁

世代交替由 CI 结果触发，Supervisor 是唯一的仲裁者：

```
候选 commit/tag 通过 CI
  → 写入 ci_result 事件（由 CI 系统或 webhook 写入 EventStore）
  → Supervisor 检测到 ci_result
  → 创建 Gen N 评估 Job（同世代，读取候选锚点）
  → Agent 评估并写入 generation_evaluation 事件
  → Supervisor 轮询 generation_evaluation：
      approved=true  → 触发 PR merge
                     → 确认下一代代码锚点（repo_ref / commit_sha）
                     → 写入 generation_handoff 事件
                     → 更新路由表
      approved=false → 写入 generation_rejected 事件，不切换
```

> 说明：
> handoff 不是整个世代交替；它是 commit / CI / 评估 / merge 完成后，
> 正式敲定下一代起点的开始信号。

**generation_handoff 事件 data 格式**：
```json
{
  "from_generation": N,
  "to_generation": N+1,
  "repo_ref": "refs/tags/gen-N+1-anchor",
  "commit_sha": "abc123...",
  "runtime_image": "palimpsest-agent:stable",
  "goal_context": "...",
  "unfinished": "...",
  "approved_changes": "..."
}
```

---

### 4. 创世事件

Supervisor 首次启动时，若 EventStore 中无任何事件：
1. 注册自身为 source（`id: supervisor`, `kind: supervisor`）
2. 写入 `genesis` 事件（`source_id: supervisor`）
3. 创建 Gen 0 Job（使用默认 runtime image + 默认 repo ref）

---

### 5. 可观测性

对 Creator 暴露当前系统状态（只读）：

| 指标 | 来源 |
|------|------|
| 当前 stable 世代号 | 路由表 |
| 活跃 Job 列表及状态 | k8s API |
| 最近 N 条事件 | EventStore `/events?limit=N&order=desc` |
| EventStore 统计 | EventStore `/events/stats` |
| Token 消耗趋势 | EventStore `by_type["llm_response"]` |
| LLM 请求频率 | EventStore `by_type["llm_request"]` |

暴露方式：HTTP API 或 Telegram Bot（可选，后续实现）。

---

## Supervisor 不做的事

- **不修改 Agent 代码**：代码修改只能由 Agent 通过 PR 完成
- **不做演化决策**：是否 merge、如何改进，由 Agent + 宪章决定
- **不直接写业务事件**：除 `genesis`、`job_failure`、`generation_handoff` 外，不写入其他事件
- **不持有 LLM 能力**：Supervisor 是纯基础设施，无 LLM 调用

---

## 实现建议

- **语言**：Python（与 Agent/EventStore 统一）或 Go（轻量守护）
- **k8s 交互**：`kubernetes` Python 客户端 或 `kubectl` shell 调用
- **事件检测**：轮询 EventStore `/events?since=<last_seen>&order=asc`（间隔 5s）
- **MVS 阶段可简化**：用本地进程替代 k8s Job（`subprocess.Popen`），以便快速验证

---

## 接口依赖（Agent → Supervisor 的隐式契约）

Supervisor 需要能理解以下 Agent 写入的事件类型：

| 事件类型 | 含义 | Supervisor 动作 |
|----------|------|-----------------|
| `generation_evaluation` | Agent 评估了 CI 结果 | 读取 `approved` 字段决定是否 merge |
| `generation_handoff` | Agent/系统写入了 handoff | 用 `repo_ref/commit_sha` 敲定 Gen N+1 的工作基线 |
| `agent_end` | Agent 完成一次运行 | 记录 Job 为完成 |
