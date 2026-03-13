# Ownership Matrix (MVS)

## Purpose

定义当前阶段各仓库的维护边界、默认 owner、以及跨仓库联动规则，减少“改了 A 忘了 B”。

## Repository Ownership

| Repository | Primary Responsibility | Default Owner |
|---|---|---|
| `agent` | Agent prompt、handlers、tools、CI workflow、行为策略实现 | Agent Runtime |
| `supervisor` | 事件路由、job 生命周期、代际仲裁、控制 API | Orchestration |
| `contracts` | 事件常量、payload model、共享 client/schema | Protocol |
| `eventstore` | 事件存储 API、写入校验、查询能力 | Storage |
| `runtime` | clone/checkout/执行通用层、运行时工具 | Runtime Platform |
| `k3s-config` | Flux/k3s manifests、secrets/configmap、部署参数 | Infra |
| `docs` | 执行规范、runbook、阶段总结与归档 | All (maintained by change author) |

## Required Cross-Repo Updates

1. If `contracts` changes event names/payload:
   - Must update: `agent`, `supervisor`, `docs/event_model_foundation.md`.
2. If `supervisor` changes control/event flow:
   - Must update: `docs/k3s_mvs_runbook.md`, `docs/generational_goals.md`.
3. If `agent` changes CI trigger semantics:
   - Must update: `docs/event_model_foundation.md`, `docs/mvs_status_*.md` (if behavior changed).
4. If `k3s-config` changes runtime env or thresholds:
   - Must update: `docs/k3s_mvs_runbook.md`.
5. If succession behavior changes:
   - Must update: `docs/v2_mvs.md`, `docs/generational_goals.md`.

## Change Checklist (PR/Commit)

Before merge:

1. Confirm whether the change modifies runtime behavior or only implementation detail.
2. If behavior changed, update at least one “current truth” document in `docs`.
3. If payload/event shape changed, update `contracts` first (or in same change-set).
4. Add a short “operator impact” note in commit/PR description:
   - deployment impact
   - event model impact
   - rollback note

## Status

This matrix is a living operational document for MVS and should be revised when team ownership changes.
