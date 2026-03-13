# Palimpsest Workspace Management

Palimpsest v2 采用**多仓库工作区**，不是单一 monorepo。根目录主要用于统一查看、协同开发与跨仓库文档管理。

## 仓库组织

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

## Python 与依赖管理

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

## 工作方式

建议按下面的顺序工作：

1. 先确认要修改的是哪个仓库
2. 在该仓库内更新代码并检查工作区状态
3. 在该仓库内实现和验证改动
4. 如涉及多个仓库，分别提交，保持提交原子性

## 文档与设计

架构设计、重构说明与规范文档主要放在 `docs/` 仓库中。

本轮重构参考：

- `docs/superpowers/specs/2026-03-10-event-state-architecture-design.md`
- `docs/superpowers/specs/2026-03-10-event-state-architecture-followups.md`

当前迁移顺序：

1. `contracts`：引入 `EventSpec` 注册模型，并让 schema 校验入口明确绑定到 `type`
2. `supervisor`：将 succession / evaluation 流程迁移为 declarative protocol + reducer + Decision
3. `agent`：将 agent lifecycle 迁移到同一模型
4. `runtime`：最后删除 `runtime.state_machine`

## 安全与协作

- 不要硬编码密钥或令牌
- 变更前先阅读上下文，保持最小修改
- 完成后在对应仓库内运行测试或验证命令
- 如果某个仓库已有未提交改动，先确认再继续操作
