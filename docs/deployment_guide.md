# 系统组件与部署指南

## 1. 系统组件概览

| 组件 | 部署形态 | 仓库 | 职责 |
|------|---------|------|------|
| EventStore | Deployment（长驻） | `eventstore` | 事件存储与查询，append-only |
| Supervisor | Deployment（长驻） | `supervisor` | 事件路由、job 派发、代际仲裁、控制 API |
| Agent | Job（按需创建） | `agent` | 执行一次完整的工作循环 |
| Runtime | 基础镜像 | `runtime` | 执行环境与工具，agent job 的基础层 |

所有组件运行在同一 k3s 集群的 `palimpsest` namespace 下，通过 Flux 从 `k3s-config` 仓库持续部署。

## 2. 部署方式

- **GitOps 工具**：Flux v2
- **集群**：k3s
- **配置源**：`k3s-config/clusters/k3s`（Flux 监听并应用）
- **应用 manifest 路径**：`k3s-config/apps/base/palimpsest/`

Flux 持续同步 `k3s-config` 仓库，变更推送后自动应用到集群。手动强制同步命令见第 4 节。

## 3. 配置参数

主要参数来自 `k3s-config/apps/base/palimpsest/supervisor.yaml`：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `SUPERVISOR_CHECKPOINT_INTERVAL` | `60.0` 秒 | Supervisor 发出 checkpoint 心跳的间隔 |
| `SUPERVISOR_CONTINUATION_IDLE_SECONDS` | `120.0` 秒 | 触发 continuation 派发所需的空闲时长 |
| `SUPERVISOR_FAILURE_PAUSE_THRESHOLD` | `3` | 连续失败达此次数后自动暂停 |

运行时行为说明：

- Supervisor 大约每 60s 发出一次 `supervisor_checkpoint`。
- Continuation 派发条件：无活跃 job、未处于暂停状态、最近 job 成功、空闲时长超过阈值。
- 空闲计时器优先以最近 CI 结果事件时间戳为锚点，回退到最近 job 退出时间戳。

其他关键配置：

- **runtime 基础镜像**：`palimpsest-runtime-base:mvs1`
- **constitution ConfigMap**：`k3s-config/apps/base/palimpsest/constitution-configmap.yaml`
- **system prompt**：`agent/system.md`
- **identity prompt**：`agent/identity.md`

## 4. 运维命令

### 强制 Flux 同步

```bash
kubectl -n flux-system annotate gitrepository flux-system \
  reconcile.fluxcd.io/requestedAt="$(date -u +%FT%TZ)" --overwrite
kubectl -n flux-system annotate kustomization flux-system \
  reconcile.fluxcd.io/requestedAt="$(date -u +%FT%TZ)" --overwrite
```

### 重启关键 Deployment

```bash
kubectl -n palimpsest rollout restart deploy/palimpsest-supervisor
kubectl -n palimpsest rollout restart deploy/eventstore
```

### 查看当前状态

```bash
kubectl -n palimpsest get pods,jobs,pvc
kubectl -n palimpsest logs deploy/palimpsest-supervisor --tail=200
kubectl -n palimpsest logs deploy/eventstore --tail=200
```

## 5. 健康检查与故障排查

### 健康状态指标

- `eventstore` 和 `supervisor` Pod 均为 Ready。
- checkpoint 事件持续出现（每 60s 左右）。
- 队列最终清空（`/status.queue_length` 在流量峰值后归零）。

### 若 job 持续失败

1. 读取最近 `job_observed_failed.detail` 字段。
2. 检查是否已发出 `supervisor_paused` 事件。
3. 查看对应 Pod/Job 日志与 runner 网络健康状态。
4. 定位根本原因后再手动重试，避免无效循环。

### 若代际继承停滞

1. 验证最近 `tag_ci_result` payload（`passed` 是否为 true）。
2. 验证 `evaluation_started` 是否存在。
3. 验证 `generation_evaluation` 和 `generation_handoff`（或 `generation_handoff_observed`）的顺序。
4. 验证 `evaluation_end` 是否出现以及 `active_generation` 是否递进。

## 6. 当前限制

- CI 稳定性依赖 runner 网络与 package index 可达性。
- commit 触发的 CI 在高频提交时可能引入队列噪声。
- 共存窗口（Gen N 与 Gen N+1 并行验证）尚未实现，冒烟测试与评估仍顺序执行。
