# Supervisor Follow-up Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 supervisor 中剩余的 handoff / terminal / pause / resume 域语义继续下沉到 reducer，并引入 `generation_handoff_observed` 作为 handoff observe 兜底事件。

**Architecture:** 先在 `contracts` 中补齐新事件协议；再扩展 `supervisor/arbiter.py` 的 reducer 与可重建域状态；随后将 `main.py` 的域状态读写替换为 arbiter wrapper，只保留 orchestration 字段在 `runtime_state` 中。测试保持最小闭环，只覆盖本轮收口所需的基础 reducer 与引用更新。

**Tech Stack:** Python, pytest, pydantic, dataclasses

---

## Chunk 1: contracts protocol update

### Task 1: 新增 `generation_handoff_observed` 协议

**Files:**
- Modify: `contracts/src/palimpsest_contracts/events.py`
- Modify: `contracts/src/palimpsest_contracts/models.py`

- [ ] **Step 1: 写新增事件的最小测试或校验点**

确认 `register_default_event_payload_schemas()` 能注册 `generation_handoff_observed`，并复用 `GenerationHandoffData`。

- [ ] **Step 2: 运行相关测试确认当前失败或缺失**

Run: `cd contracts && pytest -q`
Expected: 如无覆盖则至少确认当前无该事件常量/注册。

- [ ] **Step 3: 最小实现**

在 `events.py` 新增 `GENERATION_HANDOFF_OBSERVED` 常量；在 `models.py` 注册：

```python
register_event_payload_schema(
    GENERATION_HANDOFF_OBSERVED,
    GenerationHandoffData,
    source="supervisor",
)
```

- [ ] **Step 4: 运行测试**

Run: `cd contracts && pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add contracts/src/palimpsest_contracts/events.py contracts/src/palimpsest_contracts/models.py
git commit -m "feat: add generation handoff observed event"
```

## Chunk 2: arbiter domain expansion

### Task 2: 扩展 `ArbiterContext` 与 reducer

**Files:**
- Modify: `supervisor/src/supervisor/arbiter.py`
- Test: `supervisor/tests/test_arbiter.py`

- [ ] **Step 1: 先补 reducer 测试骨架**

增加以下测试：
- handoff 推进 generation 并发 `EVALUATION_END`
- non-advancing / anomalous handoff 先记录但仍可推进
- terminal success/failure 更新 failures 与 last job 字段
- succession success 发 `GENERATION_HANDOFF_OBSERVED`
- pause/resume 更新 paused 与 failures
- ci timestamp 更新
- protocol 包含 handoff / handoff_observed consumed 声明

- [ ] **Step 2: 运行单测确认失败**

Run: `cd supervisor && pytest supervisor/tests/test_arbiter.py -q`
Expected: FAIL

- [ ] **Step 3: 最小实现 context 与 reducer**

在 `ArbiterContext` 增加：
```python
paused: bool = False
consecutive_failures: int = 0
last_job_status: str = ""
last_job_exit_ts: str = ""
last_ci_result_ts: str = ""
```

新增/修改：
- `_idle_context(..., preserve_from=None)`
- `reduce_generation_handoff`
- `reduce_generation_handoff_observed`
- `reduce_job_terminal`
- `reduce_pause`
- `reduce_resume`
- `reduce_ci_result_timestamp`
- `reduce_auto_handoff` 改发 `GENERATION_HANDOFF_OBSERVED`
- `SUCCESSION_PROTOCOL` 增加 handoff consumed 规则
- `Arbiter` wrapper 增加对应 property / handler

注意：startup window 过滤不进入 reducer。

- [ ] **Step 4: 运行单测**

Run: `cd supervisor && pytest supervisor/tests/test_arbiter.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add supervisor/src/supervisor/arbiter.py supervisor/tests/test_arbiter.py
git commit -m "feat: expand supervisor arbiter domain state"
```

## Chunk 3: main/api orchestration replacement

### Task 3: 收缩 `runtime_state` 并改为从 arbiter 读取域字段

**Files:**
- Modify: `supervisor/src/supervisor/main.py`
- Modify: `supervisor/src/supervisor/api.py`
- Test: `supervisor/tests/test_main.py`

- [ ] **Step 1: 写/补最小测试或断言点**

覆盖：
- `/status` 从 arbiter 读取 paused / failures / last_job_status
- `runtime_state` 仅保留 `last_checkpoint_at` 与 `startup_dispatched`
- `GENERATION_HANDOFF_OBSERVED` 加入 bootstrap/webhook 事件列表

- [ ] **Step 2: 运行相关测试确认失败**

Run: `cd supervisor && pytest supervisor/tests/test_main.py -q`
Expected: FAIL 或需补最小断言后失败

- [ ] **Step 3: 最小实现**

在 `main.py` 中：
- 收缩 `runtime_state`
- terminal / pause / resume / ci timestamp 改走 arbiter handler
- handoff 消费支持 `GENERATION_HANDOFF` 与 `GENERATION_HANDOFF_OBSERVED`
- 移除显式 `auto_handoff_if_needed()` 调用点
- rebuild 同时恢复 handoff 与 arbiter 域字段
- bootstrap subscriptions / webhook types 加入 `generation_handoff_observed`

在 `api.py` 中：
- `/status` 改读 `arbiter.paused`
- `/status` 改读 `arbiter.consecutive_failures`
- `/status` 改读 `arbiter.last_job_status`

- [ ] **Step 4: 运行测试**

Run: `cd supervisor && pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add supervisor/src/supervisor/main.py supervisor/src/supervisor/api.py supervisor/tests/test_main.py
git commit -m "refactor: move supervisor domain state out of runtime_state"
```

## Chunk 4: final verification

### Task 4: 最终验证与实现检查

**Files:**
- Modify: `docs/superpowers/specs/2026-03-10-followup-implement.md` (only if implementation drift requires note)

- [ ] **Step 1: 全量运行验证**

Run:
```bash
cd contracts && pytest -q
cd ../supervisor && pytest -q
```
Expected: PASS

- [ ] **Step 2: 检查 `main.py` 中不再直接保存这些域字段**

Run:
```bash
rg 'runtime_state\["(paused|consecutive_failures|last_job_status|last_job_exit_ts|last_ci_result_ts)"\]' supervisor/src/supervisor/main.py
```
Expected: no matches

- [ ] **Step 3: 如实现与 implement 文档有轻微偏差，补充说明**

只记录必要偏差，不扩展范围。

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/specs/2026-03-10-followup-implement.md
git commit -m "docs: sync followup implementation notes"
```
