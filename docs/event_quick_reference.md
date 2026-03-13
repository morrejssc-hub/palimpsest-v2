# 事件速查表

> 本文从 `contracts/events.py` 和 `contracts/models.py` 提取所有已注册事件，供快速查阅。
>
> 完整语义与状态机定义见 `event_and_state_machines.md`。
>
> 事件 payload schema 见 `contracts/src/palimpsest_contracts/models.py`。

---

## Agent Process 事件（§1）

| 事件 | source | payload 关键字段 | 触发条件 | 所属章节 |
|------|--------|-----------------|---------|---------|
| `job_started` | agent | `turn_id`, `job_id`, `generation`, `trigger_event_id`, `agent_id` | Agent 进程启动 | §1.4 |
| `job_succeeded` | agent | `turn_id`, `job_id`, `generation`, `phase`, `detail`, `final_output` | Agent 进程正常退出 | §1.4 |
| `job_failed` | agent | `turn_id`, `job_id`, `generation`, `phase`, `detail` | Agent 进程异常退出 | §1.4 |
| `workdir_initialized` | agent | `generation`, `job_id`, `turn_id`, `workspace_ref`, `commit_sha`, `repo` | 工作区准备完成，声明快照起点 | §1.4 |
| `workdir_finalized` | agent | `generation`, `job_id`, `turn_id`, `outcome`, `branch`, `commit_sha`, `detail` | 工作区提交完成，声明提交终点 | §1.4 |
| `turn_start` | agent | — | 每次 ReAct 迭代开始，首个标记进入 EXECUTING | §1.4 |
| `turn_end` | agent | — | 每次 ReAct 迭代结束 | §1.4 |
| `llm_request` | agent | — | 单次 LLM 调用开始 | §1.4 |
| `llm_response` | agent | `model`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `cost`, `content_preview`, `turn` | 单次 LLM 调用完成 | §1.4 |
| `tool_exec` | agent | — | 单次工具执行开始 | §1.4 |
| `tool_result` | agent | — | 单次工具执行完成 | §1.4 |
| `max_turns_reached` | agent | — | ReAct 循环达到最大迭代次数 | §1.4 |

---

## Supervisor 事件（§2）

| 事件 | source | payload 关键字段 | 触发条件 | 所属章节 |
|------|--------|-----------------|---------|---------|
| `supervisor_started` | supervisor | `startup_id` | Supervisor 进程启动 | §2.3 |
| `supervisor_state_rebuilt` | supervisor | `startup_id`, `active_generation`, `subscriptions`, `pending_turn_ids` | 状态重建完成，进入 RUNNING | §2.3 |
| `supervisor_stopped` | supervisor | — | 进程收到 SIGTERM 退出 | §2.3 |
| `supervisor_paused` | supervisor | `startup_id`, `active_generation`, `consecutive_failures`, `reason` | 连续失败达阈值或人工暂停 | §2.3 |
| `supervisor_resumed` | supervisor | — | 人工恢复或条件解除 | §2.3 |
| `supervisor_checkpoint` | supervisor | `startup_id`, `active_generation`, `active_job_ids`, `consecutive_failures`, `last_job_status`, `last_job_exit_ts`, `idle_seconds`, `action` | 周期性心跳（RUNNING/PAUSED 均发出） | §2.3 |
| `supervisor_recovery_failed` | supervisor | `startup_id`, `active_generation`, `failed_attempts`, `reason` | 启动阶段恢复重试耗尽 | §2.3 |
| `turn_dispatched` | supervisor | `turn_id`, `job_id`, `generation`, `trigger_event_id`, `trigger_event_type`, `agent_id`, `workspace_ref`, `runtime_image`, `startup_id`, `attempt` | Supervisor 决定派发一次 job | §2.3 |
| `job_observed_succeeded` | supervisor | `turn_id`, `job_id`, `generation`, `phase`, `detail` | Supervisor 轮询补全 job 成功终态 | §2.3 |
| `job_observed_failed` | supervisor | `turn_id`, `job_id`, `generation`, `phase`, `detail` | Supervisor 轮询补全 job 失败终态 | §2.3 |
| `generation_handoff_observed` | supervisor | `from_generation`, `to_generation`, `repo_ref`, `commit_sha`, `runtime_image`, `subscriptions` | Supervisor 自动检测到代际交接（兜底机制） | §2.3, §3 |
| `operator_intervention_started` | supervisor | `intervention_event_id`, `generation`, `turn_id`, `job_id`, `requested_by`, `purpose` | Supervisor 开始处理人工干预请求 | §2.3 |
| `operator_intervention_ended` | supervisor | `intervention_event_id`, `generation`, `turn_id`, `job_id`, `status`, `terminal_event_type`, `detail`, `final_output` | 人工干预执行完成 | §2.3 |

---

## Generation 代际事件（§3）

| 事件 | source | payload 关键字段 | 触发条件 | 所属章节 |
|------|--------|-----------------|---------|---------|
| `tag_ci_result` | ci | `passed`, `pr_number`, `branch`, `repo_ref`, `commit_sha`, `runtime_image`, `subscriptions`, `test_output` | 外部 CI 完成（tag 触发） | §3 |
| `commit_ci_result` | ci | 同 `tag_ci_result` | 外部 CI 完成（commit 触发） | §3 |
| `ci_result` | ci | 同 `tag_ci_result` | 外部 CI 完成（通用） | §3 |
| `evaluation_started` | succession | `evaluation_id`, `generation`, `trigger`, `pr_number`, `repo_ref`, `commit_sha` | 代际继承评估开始，IDLE → SMOKE_TESTING | §3 |
| `evaluation_end` | succession | `evaluation_id`, `generation`, `status`, `reason`, `repo_ref`, `commit_sha`, `trigger`, `pr_number` | 代际继承周期结束 | §3 |
| `generation_evaluation` | agent | `approved`, `reason`, `repo_ref`, `commit_sha` | Gen N 评估裁决（Agent 在继承协议中的专属事件） | §3 |
| `generation_handoff` | succession | `from_generation`, `to_generation`, `pr_number`, `repo_ref`, `commit_sha`, `runtime_image`, `subscriptions`, `goal_context`, `unfinished`, `approved_changes` | 代际交接完成，EVALUATING → IDLE | §3 |
| `generation_rejected` | succession | `reason`, `pr_number`, `repo_ref`, `commit_sha` | 候选被拒绝，EVALUATING/SMOKE_TESTING → IDLE | §3 |

---

## 干预事件

| 事件 | source | payload 关键字段 | 触发条件 | 所属章节 |
|------|--------|-----------------|---------|---------|
| `operator_intervention` | operator | `instruction`, `purpose`, `requested_by`, `target_generation`, `metadata` | 人工干预请求（由 operator 写入） | §2.3 |
| `external_stimulus` | — | — | 外部刺激（触发 Plan 流程） | §4 |

---

## Plan 与 Task 事件（§4）

| 事件 | source | payload 关键字段 | 触发条件 | 所属章节 |
|------|--------|-----------------|---------|---------|
| `plan_created` | agent | — | Plan Agent 产出计划 | §4.3 |
| `plan_completed` | agent | — | 整体目标达成 | §4.3 |
| `plan_abandoned` | agent | — | 整体目标放弃 | §4.3 |
| `plan_evaluation` | agent | — | Plan Agent 阶段性评估 | §4.3 |
| `task_created` | agent | — | Plan Agent 产出任务 | §4.3 |
| `task_completed` | agent | — | Plan Agent 判定任务完成 | §4.3 |
| `task_abandoned` | agent | — | Plan Agent 判定任务放弃 | §4.3 |
| `task_proposal` | agent | — | Exec Agent 遇阻，交回控制权 | §4.3 |

---

## 废弃事件

以下事件在 contracts 中保留常量但已被替代，不应在新代码中使用：

| 事件 | 替代 | 原因 |
|------|------|------|
| `agent_start` / `agent_end` | `workdir_initialized` + `turn_start` / `turn_end` | 与 turn 边界重复，被 4 阶段模型取代 |
| `workspace_snapshot_saved` | `workdir_finalized` | 语义合并 |
| `tool_exec_start` / `tool_exec_end` | `tool_exec` / `tool_result` | 命名统一 |
| `job_failure` | `job_failed` / `job_observed_failed` | 统一到 job lifecycle 模型 |

---

## 系统事件

| 事件 | source | 说明 |
|------|--------|------|
| `genesis` | — | 系统初始化事件，EventStore 首次启动时写入 |
