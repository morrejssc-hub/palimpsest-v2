# Palimpsest 事件模型基础（统一语义与扩展方式）

## 1. 目的

本文定义两件事：

1. 事件流程的统一语义（避免同名事件多义）。
2. 事件 payload model 的扩展方式（便于后续新增）。

说明：当前项目仍在产品前期阶段，不使用 `v1/v2` 分层。

## 2. 事件设计原则

1. 一个事件名只表达一种语义。
2. 一个流程必须有明确起点和终点。
3. 触发事件与结果事件分离，避免“请求”和“最终事实”混用。
4. 代际交替必须由显式信号启动，不由普通 commit 隐式触发。

## 3. CI 事件拆分（当前语义）

CI 拆分为两类：

1. `commit_ci_result`：普通开发验证，同代修复路径，不启动代际评估。
2. `tag_ci_result`：代际评估入口事件。

`ci_result` 仅保留兼容语义，不作为新流程设计入口。

## 4. 代际评估流程（当前已跑通链路）

当前主链路：

1. `tag_ci_result` 到达（通常要求 `passed=true` 才启动评估态）。
2. Supervisor 写入 `evaluation_started`（携带 `evaluation_id`）。
3. Supervisor 路由事件，触发 `turn_dispatched`（Gen N）。
4. Gen N 完成评估后写入 `generation_evaluation`。
5. Gen N 显式写入 `generation_handoff`；若未显式写入，MVS 阶段可由 Supervisor fallback 自动补发。
6. Supervisor 消费 `generation_handoff`，提升 active generation 并更新路由。
7. Supervisor 写入 `evaluation_end` 收束本轮评估。

说明：同代共存与 smoke test 暂不纳入本阶段强制范围。

## 5. MVS 基线（已达成）

1. 明确区分“同代 CI”与“代际 CI”。
2. 代际事件链可稳定跑通并闭环。
3. 失败后系统可继续推进，不长期停在 checkpoint 空转。
4. 提供人工干预事件链（`operator_intervention`）用于可控触发。

## 6. Payload Model 扩展规范

`contracts` 提供统一注册机制：

1. 注册表：`EVENT_PAYLOAD_SCHEMAS`
2. 注册函数：`register_event_payload_schema(event_type, payload_model)`
3. 校验入口：`EventCreate` 按事件类型校验并标准化 payload

新增 payload model 的步骤：

1. 在 `contracts/src/palimpsest_contracts/models.py` 定义 `BaseModel`。
2. 在 `register_default_event_payload_schemas()` 注册事件名与模型。
3. 在 `contracts/src/palimpsest_contracts/events.py` 增加事件常量。
4. 在 Supervisor/Agent/CI 侧只传模型字段，避免自由 JSON 漂移。

## 7. 后续建议

1. 将关键流程从“fallback handoff”逐步收敛到“显式准入 handoff”。
2. 继续推进关键事件 schema 强约束（拒绝无 schema 事件写入）。
3. 维护一份 `event_type -> source -> payload_model -> 状态转换` 的单一清单。
