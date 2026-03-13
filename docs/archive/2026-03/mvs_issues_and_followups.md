# Palimpsest V2 — MVS 问题与后续改进清单

> Archived on 2026-03-09. Items here are historical snapshots; use `mvs_status_2026-03-09.md` for current status.

> 本文将问题分为两类：
>
> 1. **影响 MVS 闭环，需优先处理**
> 2. **不阻塞 MVS，可后续迭代**

---

## 一、影响 MVS 闭环的问题

> 语义更新：
> 当前 MVS 以 **通用 runtime image + git ref/tag/commit 锚定代码状态** 为主。
> handoff 不代表整个世代交替，而是评估通过后正式敲定下一代锚点的开始信号。

### 1. `ci_result` payload 字段存在命名漂移

#### 现象

当前代码中存在两种命名：

- `agent.handlers.ci_result` 使用 `passed`
- `supervisor.arbiter.handle_ci_result` 原先使用 `success`

这会导致：

- Agent 认为 CI 已通过
- Arbiter 却将事件视为失败，停留在 `IDLE`

#### 影响

这是**直接影响代际交接链路**的问题，会阻断：

```text
ci_result -> evaluation -> merge -> handoff
```

#### 已处理

已在 `supervisor/src/supervisor/arbiter.py` 做兼容：

- 优先读取 `success`
- 若不存在，则回退读取 `passed`

并补充测试：

- `tests/test_arbiter.py::test_arbiter_ci_result_accepts_passed_alias`

#### 后续建议

长期应该统一为一个字段名，并将关键事件 schema 显式化。

---

### 2. `supervisor.main` 启动时存在 `os` 未导入问题

#### 现象

`lifespan()` 中使用：

```python
if os.environ.get("KUBERNETES_SERVICE_HOST"):
```

但原文件顶部未导入 `os`。

#### 影响

这会导致 Supervisor 启动时直接报错，属于**阻塞 MVS 启动**的问题。

#### 已处理

已在 `supervisor/src/supervisor/main.py` 增加：

```python
import os
```

---

### 3. 关键事件 payload 仍缺少单一事实来源

#### 现象

虽然 `eventstore.types` 已统一事件名称，但关键 payload（如 `ci_result`, `generation_handoff`, `generation_evaluation`）仍主要靠“约定俗成”。

#### 影响

MVS 阶段最容易出现：

- 名称没错，但字段错了
- 字段在一个仓库更新后，另一个仓库未同步

#### 当前建议

即使暂不做完整 schema 系统，也建议至少在 docs 中固定这些 payload 最小契约：

##### `ci_result`

```json
{
  "pr_number": 123,
  "passed": true,
  "branch": "feature/...",
  "test_output": "...",
  "build_log": "..."
}
```

##### `generation_evaluation`

```json
{
  "approved": true,
  "reason": "...",
  "pr_number": 123
}
```

##### `generation_handoff`

```json
{
  "from_generation": 0,
  "to_generation": 1,
  "repo_ref": "refs/tags/gen-1-anchor",
  "commit_sha": "abc123...",
  "runtime_image": "palimpsest-agent:stable",
  "pr_number": 123,
  "goal_context": "...",
  "unfinished": "...",
  "approved_changes": "..."
}
```

---

## 二、不阻塞 MVS，但建议后续优先改进

### 1. Supervisor 状态恢复

#### 问题

当前 Supervisor 的以下状态是内存态：

- 当前 arbiter state
- active generation
- current candidate PR
- router queue
- generation lock

#### 风险

Supervisor 一旦重启：

- 可能不知道当前是在评估、等待锚点确认还是交接阶段
- 可能重新从 Gen 0 开始订阅
- 可能造成重复调度或错误路由

#### 建议

后续通过 EventStore 回放恢复：

- 最新 `generation_handoff` -> active generation
- 最新未完成 `ci_result` / `generation_evaluation` -> arbiter state
- 未完成 job -> reconciliation

---

### 2. Poller 应切换到 cursor 模式

#### 问题

当前 Poller 仅记录 `_last_seen_ts`。

#### 风险

多个事件共享相同 timestamp 时，可能产生边界重复或遗漏。

#### 建议

改为直接持有 `X-Next-Cursor`：

- 首次从 `cursor=None` 开始
- 后续按 cursor 前进
- 将来可把 cursor 持久化到文件/事件中

---

### 3. webhook 仅作为唤醒信号

#### 问题

当前 webhook API 只是 ACK，实际事件仍由 poller 拉取。

#### 优点

- 实现简单
- 避免把 webhook 直接做成关键事实通道

#### 不足

- 延迟仍受 poll interval 影响
- webhook 未携带真正调度收益

#### 建议

后续可以演化为：

- webhook 收到 `event_id`
- 直接入本地待处理队列
- worker 再用 `get_event(event_id)` 拉全量内容

---

### 4. active generation 启动恢复逻辑

#### 问题

非 genesis 启动时，目前 Supervisor 默认按 Gen 0 初始化订阅。

#### 风险

在真正跑到多代后，一次重启就可能把后续事件重新派发给旧代。

#### 建议

启动时查询最近一条 `generation_handoff`：

- 若存在，则 `active_generation = to_generation`
- 若不存在，则默认为 0

---

### 5. 事件 contract 共享 schema 化

#### 问题

目前只有 `llm_response` 在 EventStore 侧被强校验；其他关键事件 mostly free-form。

#### 建议

后续可以新增一个共享模块，例如：

- `eventstore/contracts.py`
- 或单独 `palimpsest-events` 包

统一定义：

- `CIResultData`
- `GenerationEvaluationData`
- `GenerationHandoffData`
- `JobFailureData`

这样 Agent / Supervisor / CI 侧都能共用。

---

### 6. Data Promotion 可继续扩展

当前只有 `llm_response -> llm_responses`。

后续高价值提升对象：

- `tool_result`
- `generation_evaluation`
- `generation_handoff`
- `job_failure`

作用：

- 更方便做 dashboard
- 更方便做选择压力分析
- 更方便对代际结果做回顾

---

### 7. Context reconstruction 可进一步模块化

当前 handler 已经承担按 trigger type 重建上下文的职责，这是正确方向。

后续若上下文复杂度上升，可进一步拆分：

- retrieval
- filtering
- summarization
- formatting

这样能让“记忆查询策略本身可演化”这件事更清晰。

---

## 三、建议的优先级

### P0（已处理 / 应立即确认）

- [x] 修复 `supervisor.main` 中 `import os` 缺失
- [x] 修复/兼容 `ci_result.success` 与 `ci_result.passed`
- [ ] 在文档中固定关键事件 payload 最小契约

### P1（MVS 跑通后优先）

- [ ] Supervisor 启动时恢复 active generation
- [ ] Poller 改为 cursor-based
- [ ] 关键事件 schema 共享化

### P2（稳定后优化）

- [ ] Supervisor 状态可回放重建
- [ ] webhook 直接触发更即时的事件拉取
- [ ] 扩展 Data Promotion
- [ ] 上下文重建流水线进一步模块化

---

## 四、已修改文件

本次已直接修改：

- `supervisor/src/supervisor/main.py`
- `supervisor/src/supervisor/arbiter.py`
- `supervisor/tests/test_arbiter.py`

---

## 五、结论

当前系统的主架构方向是对的，MVS 最大风险不在“架构错误”，而在：

1. 跨仓库事件契约漂移
2. Supervisor 的恢复能力尚弱
3. 增量消费机制仍偏简化

其中真正会卡住 MVS 闭环的，已经处理了两个最直接的问题。其余大多可以放到 MVS 之后逐步增强。
