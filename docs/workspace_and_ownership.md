# 工作区与仓库职责

## 1. 仓库组织

Palimpsest v2 采用**多仓库工作区**，不是单一 monorepo。根目录主要用于统一查看、协同开发与跨仓库文档管理。

每个一级子目录基本都是**独立的 Git 仓库**，有各自的分支、提交历史、远端与发布节奏。

当前工作区包含：

- `agent/`
- `contracts/`
- `docs/`
- `eventstore/`
- `k3s-config/`
- `runtime/`
- `supervisor/`
- `symphony/`

日常操作约定：

- 进入对应子目录后再执行 `git status`、`git commit`、`git pull`
- 不要把根目录当成一个总仓库使用
- 跨仓库改动需要分别检查、提交与验证

## 2. 依赖管理与 uv 用法

项目统一使用 **uv** 管理 Python 环境与依赖。

常见用法：

```bash
cd contracts
uv sync
uv run pytest
```

```bash
cd supervisor
uv sync
uv run pytest
```

建议约定：

- 每个子仓库使用自己的 `.venv`
- 使用 `uv sync` 同步锁定依赖
- 使用 `uv run ...` 执行测试、脚本与开发命令
- 不混用全局 Python 环境
- 开发依赖需要：`uv sync --extra dev`

## 3. 仓库职责矩阵

| 仓库 | 主要职责 | 默认负责方 |
|------|---------|-----------|
| `agent` | Agent prompt、handlers、tools、CI workflow、行为策略实现 | Agent Runtime |
| `supervisor` | 事件路由、job 生命周期、代际仲裁、控制 API | Orchestration |
| `contracts` | 事件常量、payload model、共享 client/schema | Protocol |
| `eventstore` | 事件存储 API、写入校验、查询能力 | Storage |
| `runtime` | clone/checkout/执行通用层、运行时工具 | Runtime Platform |
| `k3s-config` | Flux/k3s manifests、secrets/configmap、部署参数 | Infra |
| `docs` | 执行规范、runbook、阶段总结与归档 | All（由变更作者维护） |

## 4. 跨仓库联动规则

1. `contracts` 变更事件名称或 payload：
   - 必须同步更新：`agent`、`supervisor`、`docs/event_and_state_machines.md`
2. `supervisor` 变更控制流或事件流：
   - 必须同步更新：`docs/deployment_guide.md`、`docs/event_and_state_machines.md`
3. `agent` 变更 CI trigger 语义：
   - 必须同步更新：`docs/event_and_state_machines.md`
4. `k3s-config` 变更运行时参数或阈值：
   - 必须同步更新：`docs/deployment_guide.md`
5. 代际继承行为变更：
   - 必须同步更新：`docs/event_and_state_machines.md`

## 5. 变更检查清单

合并前确认：

1. 确认改动是否修改了运行时行为，还是仅变更了实现细节。
2. 如果行为变更，至少更新 `docs/` 中一份"当前事实"文档。
3. 如果 payload / 事件结构变更，先更新 `contracts`（或在同一变更集中）。
4. 在 commit/PR 描述中写明影响范围：
   - 部署影响
   - 事件模型影响
   - 回滚说明

## 6. 工作方式与安全约定

建议按下面的顺序工作：

1. 先确认要修改的是哪个仓库
2. 在该仓库内更新代码并检查工作区状态
3. 在该仓库内实现和验证改动
4. 如涉及多个仓库，分别提交，保持提交原子性

安全约定：

- 不要硬编码密钥或令牌
- 变更前先阅读上下文，保持最小修改
- 完成后在对应仓库内运行测试或验证命令
- 如果某个仓库已有未提交改动，先确认再继续操作
