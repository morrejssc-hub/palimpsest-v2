# Supervisor 域逻辑下沉 + generation_handoff_observed

## Context

当前 supervisor 的 `arbiter.py` 已实现 succession/evaluation 主路径的 reducer 模式，但 `main.py`（1041行）中仍有大量域逻辑：GENERATION_HANDOFF 消费验证、job terminal 后的状态更新（consecutive_failures/paused）、auto handoff 触发条件等。这些都是域决策，不应散落在编排层。

此外，`generation_handoff` 改为由 agent 显式发出。supervisor 作为兜底发出独立的 `generation_handoff_observed`（observe pattern，与 `job_observed_succeeded` 对称）。`generation_handoff_observed` 不是每次都发，只有在 supervisor 观察到流程应推进但 agent 未显式发出 `generation_handoff` 时才发出。supervisor 对 `generation_handoff` 与 `generation_handoff_observed` 都应幂等消费。

目标：
- 将 main.py 中的域语义收进 reducer
- 引入 `generation_handoff_observed` 事件
- 扩展 `ArbiterContext` 统一承载域状态
- 基础 reducer 测试

## 变更范围

### Step 1: contracts — 新增 `generation_handoff_observed` 事件

**`contracts/src/palimpsest_contracts/events.py`**
- 新增常量 `GENERATION_HANDOFF_OBSERVED = "generation_handoff_observed"`

**`contracts/src/palimpsest_contracts/models.py`**
- 在 `register_default_event_payload_schemas()` 中注册：
  ```python
  register_event_payload_schema(
      GENERATION_HANDOFF_OBSERVED, GenerationHandoffData, source="supervisor"
  )
  ```
- 复用 `GenerationHandoffData` payload model

**`contracts/src/palimpsest_contracts/__init__.py`**
- 确认 `GENERATION_HANDOFF_OBSERVED` 通过 `from .events import *` 正确导出

### Step 2: supervisor/arbiter.py — 扩展域状态和 reducer

**2a. 扩展 ArbiterContext**

在现有字段后新增 5 个域状态字段（可从事件流重放还原）。本次继续复用 `ArbiterContext` 作为最小迁移方案；其语义正在向更完整的 supervisor domain state 收敛，命名调整暂不作为本阶段目标：

```python
paused: bool = False
consecutive_failures: int = 0
last_job_status: str = ""
last_job_exit_ts: str = ""
last_ci_result_ts: str = ""
```

注意：`last_checkpoint_at` 和 `startup_dispatched` 是编排状态，不进入 ArbiterContext。

**2b. 修改 `_idle_context` 辅助函数**

增加 `preserve_from: ArbiterContext | None = None` 参数，在回到 IDLE 时保留上述 5 个运行字段。更新所有 existing callers（`reduce_smoke_test_result`、`reduce_generation_evaluation`、`reduce_handoff_consumed`）传入 `preserve_from=ctx`。

**2c. 新增 reducer 函数**

| Reducer | 职责 |
|---------|------|
| `reduce_generation_handoff(ctx, payload)` | 校验 handoff 合法性（优先校验 `to_generation == active_generation + 1`、`from_generation` 是否匹配、candidate 元数据是否明显冲突）；当前阶段即使校验不通过也先记录 warning/anomaly 并允许推进，随后清除评估状态并发出 `EVALUATION_END` |
| `reduce_generation_handoff_observed(ctx, payload)` | 委托到 `reduce_generation_handoff`（同逻辑，协议声明中是不同的 consumed event） |
| `reduce_job_terminal(ctx, event_type, event_ts, trigger_event_type)` | 更新 consecutive_failures/last_job_status/last_job_exit_ts；如果是 succession trigger 成功且未发过 handoff → 发出 `GENERATION_HANDOFF_OBSERVED` |
| `reduce_pause(ctx)` | 设置 paused=True |
| `reduce_resume(ctx)` | 设置 paused=False, consecutive_failures=0 |
| `reduce_ci_result_timestamp(ctx, ts)` | 更新 last_ci_result_ts |

注意：是否属于当前 startup window 的过滤仍留在 `main.py` orchestration 层，不进入 reducer 输入；reducer 只处理已经被纳入当前域决策窗口的 terminal event。

**2d. 修改 `reduce_auto_handoff`**

发出的事件从 `GENERATION_HANDOFF` 改为 `GENERATION_HANDOFF_OBSERVED`。

**2e. 扩展 SUCCESSION_PROTOCOL**

```python
consumed_events 新增:
  GENERATION_HANDOFF → TransitionRule(EVALUATING, IDLE)
  GENERATION_HANDOFF_OBSERVED → TransitionRule(EVALUATING, IDLE)

produced_events 修改:
  (EVALUATING, EVALUATING) → (GENERATION_HANDOFF_OBSERVED,)  # 从 GENERATION_HANDOFF 改
```

**2f. 更新 Arbiter 类**

新增 property 访问器：`paused`（含 setter）、`consecutive_failures`（含 setter）、`last_job_status`、`last_job_exit_ts`、`last_ci_result_ts`。

新增兼容方法：`handle_generation_handoff(event_data)`、`handle_job_terminal(...)`、`handle_pause()`、`handle_resume()`、`handle_ci_result_timestamp(ts)`。

### Step 3: supervisor/main.py — 域逻辑替换

**3a. 简化 `runtime_state` dict（~920行）**

从 7 个字段缩减为 2 个编排字段：

```python
runtime_state = {
    "last_checkpoint_at": time.time(),
    "startup_dispatched": False,
}
```

域字段全部改为从 `arbiter` 读取。

**3b. 替换 GENERATION_HANDOFF 内联处理（~724-748行）**

- 增加 `GENERATION_HANDOFF_OBSERVED` 到消费分支
- 域逻辑（gen 校验、状态清除、generation 推进）改为 `arbiter.handle_generation_handoff(event.data)`
- 路由/webhook 更新保留在 main.py（side-effect）

**3c. 替换 job terminal 域状态更新（~711-713行, ~795-807行）**

当前 startup window 的判断保留在 `main.py`。只有通过 `_is_current_startup_job(...)` 过滤后，才调用 reducer wrapper。

两处 `runtime_state["last_job_status"] = ...` / `runtime_state["consecutive_failures"] = ...` 替换为：
```python
arbiter.handle_job_terminal(
    event_type=..., event_ts=...,
    trigger_event_type=matched_job.get("trigger_event_type", ""),
)
```

**3d. 移除显式 auto_handoff 调用（~692-696行, ~788-791行）**

两处 `arbiter.auto_handoff_if_needed()` 调用移除。auto handoff 逻辑已整合到 `reduce_job_terminal` 中。

**3e. 替换 pause/resume 处理（~470行, ~484行）**

`runtime_state["paused"] = True` → `arbiter.handle_pause()`
`runtime_state["paused"] = False; runtime_state["consecutive_failures"] = 0` → `arbiter.handle_resume()`

**3f. 替换 CI timestamp 更新（~717行）**

`runtime_state["last_ci_result_ts"] = event.ts` → `arbiter.handle_ci_result_timestamp(event.ts)`

**3g. 更新所有 `runtime_state` 读取引用**

所有 `runtime_state.get("paused")` → `arbiter.paused`
所有 `runtime_state["consecutive_failures"]` → `arbiter.consecutive_failures`
所有 `runtime_state.get("last_job_status")` → `arbiter.last_job_status`
所有 `runtime_state.get("last_job_exit_ts")` → `arbiter.last_job_exit_ts`
所有 `runtime_state.get("last_ci_result_ts")` → `arbiter.last_ci_result_ts`

涉及函数：`_should_dispatch_continuation`、`_maybe_retry_startup_dispatch`、`emit_checkpoint`、`_supervisor_loop`

**3h. 调整 `rebuild_runtime_state`（~183-249行）**

- handoff 查询同时查 `GENERATION_HANDOFF` 和 `GENERATION_HANDOFF_OBSERVED`，取较新者
- 将扫描得到的域字段恢复到 `arbiter` 上；本阶段允许通过 `replace` 方式回填 `_ctx`，但语义上这是显式 rebuild，而不是新的隐式运行态来源
- 返回的 `runtime_state` 只含编排字段

**3i. 更新 `BOOTSTRAP_SUBSCRIPTIONS`（~107行）和 `_webhook_event_types`（~121行）**

新增 `"generation_handoff_observed"` 到订阅和 webhook 事件类型列表。

### Step 4: supervisor/api.py — /status 端点

`runtime_state.get("paused")` → `arbiter.paused`
`runtime_state.get("consecutive_failures")` → `arbiter.consecutive_failures`
`runtime_state.get("last_job_status")` → `arbiter.last_job_status`

### Step 5: 测试

本阶段测试目标保持最小闭环：只保留支撑本轮重构与后续 agent 自进化所需的基础测试，不额外扩展完整 replay / integration 测试矩阵。

**`supervisor/tests/test_arbiter.py`** — 新增 reducer 测试：

1. `test_reduce_generation_handoff_advances_generation` — 验证 gen 推进 + EVALUATION_END 发出
2. `test_reduce_generation_handoff_ignores_non_advancing` — 验证 non-advancing 被忽略
3. `test_reduce_job_terminal_success_resets_failures` — 成功清零
4. `test_reduce_job_terminal_failure_increments_failures` — 失败递增
5. `test_reduce_job_terminal_succession_success_emits_handoff_observed` — 发出 GENERATION_HANDOFF_OBSERVED
6. `test_reduce_pause_and_resume` — paused + consecutive_failures 清零
7. `test_reduce_ci_result_timestamp` — 时间戳更新
8. `test_succession_protocol_includes_handoff_events` — 协议声明验证

**`supervisor/tests/test_main.py`** — 调整现有测试中的 `runtime_state` 引用。

### Step 6: agent — 无代码变更

CIResultHandler 已指导 agent 通过 events_api 发出 `generation_handoff`。Agent 不需要知道 `generation_handoff_observed` 的存在。

## 实施顺序

1. contracts（被依赖，先行）
2. supervisor/arbiter.py（核心 reducer 扩展）
3. supervisor/main.py（域逻辑替换）
4. supervisor/api.py（引用更新）
5. supervisor/tests/（新增 + 调整测试）

每个 repo 独立 commit。

## 验证

- `cd contracts && pytest` — 确认新事件注册正常
- `cd supervisor && pytest` — 确认新 reducer 测试通过 + 现有测试不回归
- 检查 main.py 中不再有 `runtime_state["paused"]`、`runtime_state["consecutive_failures"]` 等域字段引用
