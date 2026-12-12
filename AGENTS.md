# ZaoFu 开发约定

ZaoFu 是多 Agent 的 harness engineering 工程框架，包含可执行的内核、运行时、CLI、测试与 Web。
产品名使用 `ZaoFu`、`zf`、`zf-cli`。面向仓库的说明、报告、任务拆分和命令摘要默认用中文。

## 先区分场景

- 这些规则适用于所有 Codex 和 Claude Code 会话。任务简报只可缩小范围，不得放宽状态归属、安全、验证和 Git 约束。
- Worker Protocol applies only when the current dispatch briefing starts with `Active task: <task_id>`.
  Without that marker, do not emit task/workflow events or heartbeats just because this file contains the protocol.
- 开发、评审、排障按用户授权开展。先说明重要假设。歧义会改变结果且无安全默认值时先澄清。
  非简单的模糊需求先写出 `step -> verify`。只做与需求直接相关且可验证的最小改动，避免顺手重构或扩展。
- 下表是本文件的强制分项规则。所有提供方均须在相应操作前读取并遵循匹配项。跨领域任务取并集。

| 操作 | 必读规则 |
| --- | --- |
| 修改源码、配置、UI、Skill、测试或运行验证 | [开发、分层验证、Docker 与临时模拟](.claude/rules/code.md) |
| 整理候选、执行已批准批次、归档或审计任务 | [任务生命周期](.claude/rules/backlogs.md) |
| 编写文档、Spec 或改变架构、运行时、配置、Web/API、安全及对外行为 | [文档分类、审批与索引](.claude/rules/docs.md) |

## 架构与状态归属

- 以当前代码和测试为准。入口依次为 [启动](src/zf/cli/start.py)、[EventWatcher](src/zf/runtime/watcher.py)、
  [调度](src/zf/runtime/orchestrator.py)和[受控动作](src/zf/runtime/control_actions.py)。本机有设计资料时，
  架构冲突结合 `docs/design/142-layered-runtime-authority-and-orchestration-modes.md` 核对，
  `docs/design/00-index.md` 用于导航。历史设计只作背景。
- `zf.yaml` 是唯一控制面配置。通过项目上下文解析 `project.state_dir`，禁止硬编码 `.zf` 或将运行状态当作源码。
- The Kernel `Orchestrator` owns dispatch and mechanical transitions. A configured `orchestrator` role agent
  may advise where enabled. Product Flow keeps normal dispatch in the kernel. Legacy safe-team may enable Layer 2 decisions.
- Agent 判断业务含义、适用性、计划与质量，Skill 提供方法，提示词给出目标与上下文。
  扫描策略、任务切分、项目等价性和产品验收优先由 Agent 与 Skill 表达。可复用方法先沉淀为通用 Skill 或 profile。
- 内核确定性校验身份、授权、版本、结构、证据绑定、路径、密钥和预算，负责状态转换、生命周期、重放恢复和外部副作用。
  Agent 通过制品、事件或受控动作提交决策，禁止直接改写权威状态。仅用任务字段 `contract`，禁止另建 `sprint_contract`。
- `events.jsonl` 只追加发生、次序、因果、裁决与引用，使用 `EventWriter` / `EventLog`。
  当前状态由 `TaskStore`、`FeatureStore`、`SessionStore`、`RoleSessionRegistry` 各自更新。
  必需制品与 sidecar 保存完整语义和大证据，使用指定写入器原子持久化并绑定引用与摘要，禁止当缓存清理。
- Web/API、看板、Inbox、Trace/Graph/Loop 和集成投影默认只读。写操作只走确定性、令牌鉴权的内核动作。
  集成不得直写业务状态或耦合调度器内部。飞书出站投影同步、入站意图及引用均经 `EventWriter` 或受控动作。
- `skills/` 是 Skill 唯一源码，按发布范围同步 `.codex/skills/` 和 `.claude/skills/`，禁止单独维护副本。

## 验证与完成

- 先按实际批次起点或目标分支选验证基线。仅检查本地未提交改动用 `--base HEAD`。按影响范围跑测试并报告实际层级。
  浏览器验收使用 Docker 镜像 `mcp/playwright:latest`。真实 Provider 和主机能力验证须单列。
- 配置、运行时、Schema、Web/API 变更补行为测试。新编排组件必须接入实际入口或注册服务并有调用方测试。
- 未批准的候选只留本地。用户明确批准执行的批次须在回复前完成聚焦验证、提交实现和任务状态。
  新任务用 `tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md`，完成后同名归档至 `tasks/done/`。
  旧文件保留原位。无真实实现提交及验证证据不得标记完成。
- 仅分析或未批准候选不自动提交。仅在用户明确要求时 push。

## Git 与并行开发

- 仅对自己负责的精确路径执行 `git add -- <paths>` 和 `git commit -m "<subject>" -- <paths>`。
  禁止 `git add -A`、`git add .`、`git commit -a` 或无路径提交。提交前检查 `git diff --cached --name-only`，
  发现他人文件立即停止提交，不得改动他人的暂存内容。
- Git 标题与正文默认英文。使用 `feat:`、`fix:`、`docs:`、`style:`、`refactor:`、`test:` 或 `chore:`。
  用户功能和修复用 feat/fix，单功能 TDD 用 feat，纯工具用 chore，计划用 docs。
  合并提交也要用上述前缀说明落地内容，禁用 Git 默认合并标题，分支和工作树信息放入操作报告。
- 多会话各自在 `wip/<driver>-<utc-date>-<slug>` 提交，只有指定会话合入 `dev`。独占时可直提 `dev`，
  提交前立即复核 `git log -1`。HEAD 意外变化按并发处理，改用工作分支。
- 合入 `dev` 前必跑 `bash scripts/dev-premerge-gate.sh`，失败禁止合并，通过后仍要完成对应回归。
  若其他工作树从外部移动 `dev` 引用，运行 Web 或工具前确认实际检出干净且已同步，禁止基于陈旧工作树操作。

## 开发 Worktree 合并收尾

- 日常开发工作树合入 `dev` 且合并后验证通过，合并者须清理本次对应的工作树和已完全合入的本地分支。
  正常清理包含在合并授权中，不依赖 push。用户明确要求保留时例外。遵循 `zf-harness-commit-push`。
- 先将报告、截图、trace、回放归档至实际 `dev` 检出的 `reports/worktree-archives/<UTC时间>-<分支标识>/`。
  校验清单与哈希，记录源分支、源 HEAD、合并 SHA。报告链接指向归档，历史回放保留原路径。
- 确认源 HEAD 已合入，没有未提交或未跟踪的待开发内容，没有活跃 Agent、tmux 或服务占用。
  未归档 backlog 和候选代码须先交接。阻塞或归档失败时处理并报告 `merged_not_closed`，禁止强删或宣称完成。
- 从源工作树外执行 `git worktree remove`、`git branch -d` 并核实删除。禁止 `--force`、`branch -D`、
  批量清理其他会话或运行时 Worker。下次开发从最新 `dev` 新建工作树。

<!-- ZF:START -->
## Worker Protocol (managed by ZaoFu — do not edit between markers)

Regenerate this block with `zf update agents-md --write`.

### Scope guard

This protocol applies only when the current ZaoFu dispatch briefing begins
with `Active task: <task_id>`. In an ordinary interactive development, review,
or operator session without that marker, do not emit task/workflow events or
heartbeats merely because this block is present.

### Active task pin

Every worker event MUST reference the task ID on the first line of the
briefing. Never substitute a user-supplied ID. If the ID is missing or
mismatched, stop dispatch work.

See `src/zf/runtime/injection.py::generate_task_briefing`.

### Event emission channel

Workers report state-change intent through
`zf emit <event-type> --task <task_id>`. Do NOT write directly to
`kanban.json` / `feature_list.json` / `progress.md` / `memory/`. Use sanctioned
`zf` CLI commands or kernel actions.

### Self-declared completion prohibition

Workers MUST NOT emit terminal completion events (`*.passed`, `*.approved`,
`task.done`) on their own role's behalf without supporting gate evidence.
The kernel verifies evidence and routes rejections to bounded rework.

### Sub-agent recursion guard

Under `## Recursion Guard (强制)`, follow only the parent briefing. Do NOT
dispatch same-role sub-tasks. Changes to `tasks/`, `feature_list.json` or
`kanban.json` require an explicit parent request. The prohibition on direct
state writes still applies. See `src/zf/runtime/injection.py::_render_recursion_guard`.

### Inline-override audit

When `workflow.inline_overrides.enabled` is true, only a matching human
`user.message` qualifies. The kernel records the audit event. Workers MUST NOT
invent an override, emit its audit event, or treat a phrase as permission
to skip a stage. See `src/zf/runtime/inline_overrides.py::scan_inline_overrides`
and `Orchestrator._scan_inline_overrides`.

### Heartbeat

Only while an active task marker is present and the task is `in_progress`,
follow the exact `worker.heartbeat` command and cadence rendered in that task's
briefing. Never invent or reuse a task id, and never emit a heartbeat from an
ordinary repo-maintenance session.
<!-- ZF:END -->
