# 2026-03-11 — TASK_ABANDONED 完整接入 & 代码审查修复

## 背景

代码审查发现多处实现与 `event_and_state_machines.md` 规范存在偏差，本次变更完成全部修复，并补充配套测试（TDD）。

---

## contracts

**commit `a05d582`**

- 新增 `EventType.TASK_ABANDONED = "task_abandoned"` 和 `PLAN_ABANDONED = "plan_abandoned"`
- 新增 `TaskAbandonedData(BaseModel)`：字段 `task_id`、`plan_id`、`reason`
- 在 `register_default_event_payload_schemas()` 中注册上述两个事件的 payload schema

---

## supervisor

**commits `b19fe2f`, `f519a0a`**

### dag.py
- 新增 `TaskStatus.ABANDONED = "abandoned"`
- 新增 `mark_abandoned(task_id, *, reason)` 方法：将任务标记为 ABANDONED（而非失败）
- `plan_completed()` 排除 ABANDONED 任务：只要所有非 ABANDONED 任务完成即视为 plan 完成，支持动态 DAG 调整（plan agent replan 不是状态机回环，而是放弃旧任务、注入新任务）
- `ready_tasks()` 对孤儿依赖输出 `logger.warning` 而非静默阻塞

### executor.py
- **修复生产 bug**：`K8sJobExecutor.launch()` 缺少 git 环境变量
- 补齐 `GIT_REPO_URL`、`GIT_SOURCE_REF`、`GIT_TARGET_REF`、`GIT_FLOW_TYPE`、`GIT_JOB_BRANCH`（与 `SubprocessExecutor` 对齐）

### main.py
- 删除所有 `try/except ImportError` 兼容代码（contracts 为必选依赖）
- `_dispatch_ready_task_if_any()` 新增 `external_active_jobs` 参数，避免外部 job 存活时重复调度
- 修复合成触发事件 `ts` 字段：从空字符串改为当前 UTC 时间
- 新增 `_handle_task_abandoned(client, task_graph, event)`
- **TASK_ABANDONED 完整接入**（三处）：
  1. `_webhook_event_types()` required set 中加入 `TASK_ABANDONED`，确保 supervisor 订阅该事件
  2. `rebuild_runtime_state()` 重放 `TASK_ABANDONED`，重启后正确恢复 DAG 状态
  3. `_supervisor_loop()` 接收到 `TASK_ABANDONED` 时调用 `_handle_task_abandoned()`

---

## agent

**commit `4473d36`**

- `reduce_begin_context_build()` 修复：从 `git_coordinates` 中读取 `repo_url` 并写入 `WorkdirInitializedData.repo`，与规范中 `workdir_initialized` 必须携带 `repo` 字段的要求一致

---

## 设计说明：动态 DAG vs 状态机回环

Plan agent 的 replan 路径不是状态机的回环，而是 DAG 的动态调整：

1. Plan agent 对当前任务发出 `task_abandoned`
2. Supervisor 将该任务标记为 ABANDONED（不计入失败统计）
3. Plan agent 发出新的 `task_created`，注入替代任务
4. `plan_completed()` 仅要求所有非 ABANDONED 任务完成

这样 plan 的完成判定保持简洁，同时支持任意次数的 replan。

---

## 事后修正（交叉审查）

**contracts `572168d`、supervisor `7a47b1b`**

### Critical — 修复 TASK_ABANDONED 无限事件回环

`_handle_task_abandoned` 在处理 plan agent 发来的 `task_abandoned` 后，又通过 `client.append(TASK_ABANDONED, ...)` 将同类型事件写回 EventStore。由于 poller 使用 cursor 持续拉取新事件，supervisor 会再次消费自己写入的事件，触发第二次处理，再次写入，形成无限回环。

修复：删除 `_handle_task_abandoned` 中的 `client.append` 调用。plan agent 写入的 `task_abandoned` 已是 EventStore 中的唯一权威记录，supervisor 只负责更新内部 DAG 状态（调用 `mark_abandoned`）。

### High — 修复 external_active_jobs 抑制未接入主循环

`_dispatch_ready_task_if_any` 已新增 `external_active_jobs=` 参数并在函数内判断，但主循环调用时始终未传该参数，导致外部 job 抑制逻辑形同虚设。

修复：调整主循环执行顺序，改为：

```
job cleanup → _discover_external_active_jobs → _dispatch_ready_task_if_any(external_active_jobs=...)
```

将 job cleanup 前移至 dispatch 之前，使 `active_jobs` 在调度决策时保持最新状态，`external_active_jobs` 结果也能正确传入抑制逻辑。

### Medium — 修正 contracts 中 TASK_ABANDONED 的来源归属

将 `TASK_ABANDONED` 的 `source` 从 `"supervisor"` 改为 `"plan_agent"`。规范明确该事件由 plan agent 发出；修复 Critical 问题后，EventStore 中的 `task_abandoned` 记录来源也将全部为 plan agent。

### Follow-up — 验收收尾对齐

**contracts `44e6d1a`、supervisor `8b7379b`**

- `contracts/tests/test_events.py`：将 `TASK_ABANDONED` 的注册来源断言更新为 `plan_agent`，并将示例 `EventCreate.source_id` 改为 `plan-agent`，与 schema 注册语义一致。
- `supervisor/src/supervisor/main.py`：更新 `_handle_task_abandoned` 注释，明确 supervisor 仅更新 DAG 状态，不会重发 `TASK_ABANDONED` 事件，避免与修复后的实际行为不一致。
