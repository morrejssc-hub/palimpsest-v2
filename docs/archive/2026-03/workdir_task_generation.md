# Palimpsest — Runtime、Workdir、Task 与 Generation

> 本文固定当前讨论后达成的目标语义，作为后续事件模型与状态机设计的前置约束。

## 1. 四个一等对象

Palimpsest 后续架构先明确四个一等对象：

1. **Agent Runtime**
2. **Workdir**
3. **Task**
4. **Generation**

它们不是同一层概念，不应混用。

---

## 2. Agent Runtime 是什么

Agent Runtime 是执行主体。

它定义：

- prompt / identity
- tools / handlers
- 调用外部系统的能力
- 单次 job 内的行为方式

Agent Runtime 不是某个具体任务，也不是某个具体代码仓库。

---

## 3. Workdir 是什么

Workdir 是 Agent 当前工作的 git 上下文。

它可以指向：

- 任意 git 仓库
- 任意 branch / tag / ref / commit

Workdir 只描述工作对象与当前 checkout 上下文，不直接承载 task 或 generation 语义。

推荐至少包含：

- `repo_id`
- `checkout_ref`
- `head_ref`
- `workspace_path`
- `policy_id`

---

## 4. Workdir Policy 是什么

Workdir 的权限与推进规则不直接写在 Workdir 本体中，而是抽成独立的 `workdir policy`。

推荐至少包含：

- `writable`
- `commit_allowed`
- `push_allowed`
- `pr_allowed`
- `tag_allowed`
- `auto_submit_allowed`
- `auto_merge_allowed`
- `review_policy`

约束：

- policy 在创建 workdir 时附着
- agent 默认不能自行提升 policy
- 用户或控制面可以替换或升级 policy
- policy 变更本身应作为显式事实记录

---

## 5. Task 是什么

Task 是具体、可验证的工作单元。

它回答的是：

- 当前要完成什么
- 成功标准是什么
- 需要在哪些 workdir 上工作

一个 generation 内可以执行多个 task。

task 完成不等于 generation 切换。

当前阶段只先为 task 搭建骨架，不在本文件中展开复杂评分体系。

---

## 6. Generation 是什么

Generation 绑定在 agent 或系统自身上，表示**可继承能力阶段**。

它回答的是：

- 当前 agent 具备怎样的能力状态
- 该状态是否值得成为后续继承起点

generation 不是某个具体 task。

更准确地说：

- task 是执行单位
- generation 是继承与评估单位

agent 可以在同一代内完成多种不同的 task；只有在发现自身值得改进并形成新的可继承能力状态时，才进入 generation 交替。

---

## 7. Runtime 与 Workdir 必须彻底解耦

Palimpsest 后续必须把 Agent Runtime 与 Workdir 彻底解耦。

含义是：

- agent 可以在任何仓库上工作
- “能不能写”“能不能提交”“能不能推送”“能不能开 PR”“能不能打 tag”都由 workdir policy 决定
- 这些能力不应由“仓库是不是 agent 自己”这种静态判断直接决定

因此，所谓三层治理边界只应被视为：

> **创建 workdir policy 时的一组默认模板**

而不是系统中不可覆盖的硬编码真理。

---

## 8. 默认治理模板

当前仍保留三层治理边界，但它们只是默认 policy profile：

### 1. Self-evolving

默认用于 agent 自身 runtime 相关工作目录。

特点：

- 允许修改
- 允许提交 / 推送 / tag
- 可进入 agent 自我演化路径

### 2. Candidate-change

默认用于 `contracts`、`runtime`、`supervisor`、`eventstore` 等受审查服务仓库。

特点：

- 允许工作
- 默认走 branch / PR / review 路径
- 不因为“能改”就自动进入 generation 继承

### 3. Governance

默认用于 deployment、constitution、制度类对象。

特点：

- 默认强审查
- 不进入 agent 自主演化闭环

这些 profile 只是默认值；真正生效的是具体 workdir 绑定的 policy。

---

## 9. Workdir Flow 优先于 Candidate Change 抽象

当前更重要的不是先定义“候选变更筛选”，而是先把 workdir 的行为流程讲清楚。

优先定义的内容是：

1. workdir 如何创建
2. 基于什么 repo / ref / branch 启动
3. 何时创建工作分支
4. 何时允许 commit / push / PR / merge
5. task 如何绑定一个或多个 workdir
6. task 如何开始和结束

暂不在本文件中展开：

- 一个 task 产生多个 candidate changes 后如何筛选
- 外部 task 完成是否触发 generation 评估
- task 的复杂评估体系

---

## 10. 流程系列

后续架构建议按 5 条流程组织：

1. `Self-Evolution Flow`
2. `Task Flow`
3. `Workdir Flow`
4. `Control Flow`
5. `Evaluation Flow`

其中：

- generation 只属于 `Self-Evolution Flow`
- task 主要属于 `Task Flow`
- git 仓操作主要属于 `Workdir Flow`

---

## 11. 真实来源

Palimpsest 的真实来源仍然以事件与 git 为核心，但需要承认新的领域对象已经出现。

更准确地说：

- EventStore 记录领域事实
- Git 记录代码状态
- `task` 与 `generation` 是 EventStore 中被显式声明和演化的一等对象

这不意味着增加了新的真相存储介质，而是意味着：

> 事件不再只是“裸事件列表”，而是承载了更高层的领域对象状态。

---

## 12. 本文边界

本文只固定：

- runtime / workdir / policy / task / generation 的关系
- 默认治理模板的地位
- 后续流程拆分的基本框架

本文不展开：

- 完整事件类型清单
- 事件与状态变迁映射
- generation 评估细则
- tag / handoff 详细准入规则

这些内容将在后续文档中继续细化。
