# Palimpsest V2 — 真实来源、世代锚点与交接语义

> 本文用于固定 V2 当前的核心语义，避免实现再次漂移。

---

## 1. 什么才是真实来源

Palimpsest V2 当前只有两类真实来源：

1. **EventStore 中的历史事件**
2. **Gitea 中被批准的代码状态**

也就是说：

- EventStore 记录“系统发生了什么”
- Gitea 记录“当前可被继承的代码长什么样”

镜像不是主要真实来源；镜像只是运行这些代码的环境载体。

---

## 2. 一代（Generation）是什么

一代不应简单理解为“一个镜像版本”。

更准确地说：

> **Generation = commit/tag anchor + runtime environment + EventStore 中可继承的历史**

其中：

- `commit/tag anchor`：下一代工作空间实际 checkout 的代码状态
- `runtime environment`：通用 Agent 运行镜像、依赖和容器环境
- `EventStore history`：本代继承的历史、上下文与制度轨迹

---

## 3. 为什么不把镜像当世代锚点

V1 已表明 Agent 的稳定工作模式是：

- 小步
- 多次 commit
- 多次测试/修正
- 在若干 commit 后，才自然形成一个值得继承的锚点

因此：

- 不是每次 commit 都值得构建镜像
- 不是每次 commit 都代表一个新世代
- 真正重要的是：**哪个 commit / tag 被评估并批准，成为下一代起点**

所以当前 MVS 的推荐语义是：

- **固定 runtime image**
- **用 git ref/tag/commit SHA 锚定代码状态**

后续如果有稳定镜像仓库，可以让 tag 再驱动镜像构建，但那是分发优化，不是代际本体。

---

## 4. handoff 的真正含义

handoff 不是整个世代交替本身。

更准确地说：

- 世代交替从候选 commit 进入评估流程时就已经开始
- Agent 可能经历多个 commit / 测试 / CI 往返
- 通过评估并满足交接条件后，才出现“下一代起点已被正式敲定”这件事
- `generation_handoff` 记录的正是这个敲定动作

因此：

> **handoff = 世代交替流程中，正式敲定下一代起点的开始信号**

而不是：

> “整个世代交替已经完成”的同义词

---

## 5. 推荐的 handoff payload

当前推荐至少包含：

```json
{
  "from_generation": 3,
  "to_generation": 4,
  "repo_ref": "refs/tags/gen-4-anchor",
  "commit_sha": "abc123def456",
  "runtime_image": "palimpsest-agent:stable",
  "goal_context": "...",
  "unfinished": "...",
  "approved_changes": "..."
}
```

说明：

- `repo_ref`：优先的人类可理解锚点（tag / branch）
- `commit_sha`：不可歧义的代码身份
- `runtime_image`：当前运行环境，可固定不变

---

## 6. 哪些东西“不可变”

“不可变”在这里不是物理上绝对不可改，而是：

> **不允许未经审查的自动 PR 改动**

因此当前更准确的分层是：

### 默认可自动演化层
- `agent` 仓库

### 默认受审查层
- `supervisor` 仓库
- `eventstore` 仓库
- `infra` / k8s manifests
- constitution 的更新流程

这意味着：

- 这些层未来当然可以改
- 但不能像 agent 一样默认由系统自动推进到 stable

---

## 7. 事件命名语义

为了更贴近 runtime 结构，当前推荐 Agent 细粒度事件命名为：

- `llm_request`
- `llm_response`
- `tool_exec`
- `tool_result`

而不是：

- `tool_exec_start`
- `tool_exec_end`

原因：

- 这样更接近“请求 / 结果”的结构语义
- 更适合后续做中间件化或统计聚合
- 与 pi 风格的 runtime lifecycle 借鉴也更一致

---

## 8. 对 K8sJobExecutor 的含义

K8s 上的推荐执行模式是：

1. 使用固定的 Agent runtime image
2. init container clone repo
3. checkout `repo_ref` 或 `commit_sha`
4. 主容器运行 Agent

也就是说：

- Pod 的工作空间由 git 锚定
- Pod 的运行能力由 runtime image 提供
- 二者分离

---

## 9. 一句话定义

如果必须用一句话概括当前语义：

> **Palimpsest V2 的世代不是镜像谱系，而是“被批准的代码锚点”在稳定运行环境中的继承谱系。**
