# ZaoFu 开发约定

ZaoFu 是多 Agent 工程框架，产品名用 `ZaoFu`、`zf`、`zf-cli`。仓库说明、报告、任务和命令摘要默认中文。
本约定适用于 Codex 和 Claude Code，任务简报只能缩小范围，不能放宽状态归属、安全、验证与 Git 约束。
Worker Protocol applies only to dispatch briefings starting with `Active task: <task_id>`.
Without that marker, do not emit task/workflow events or heartbeats.

## 按操作读取规则

先说明重要假设。歧义会改变结果且无安全默认值时澄清。非简单的模糊需求先写 `step -> verify`。
只做用户授权、直接相关、可验证的最小改动。操作前必读以下匹配项，跨领域取并集。

- 修改源码、配置、UI、Skill、测试或运行验证，读[开发与分层验证](.claude/rules/code.md)。
- 整理候选、执行获批批次、归档或审计任务，读[任务生命周期](.claude/rules/backlogs.md)。
- 写文档、Spec 或改架构、运行时、配置、Web/API、安全及对外行为，读[文档审批与索引](.claude/rules/docs.md)。

## 权威边界

- 以当前代码和测试为准。沿 [启动](src/zf/cli/start.py)、[Watcher](src/zf/runtime/watcher.py)、[调度](src/zf/runtime/orchestrator.py)、[受控动作](src/zf/runtime/control_actions.py) 核对。若有本地设计，查 `docs/design/00-index.md` 和 `142-layered-runtime-authority-and-orchestration-modes.md`，历史仅作背景。
- `zf.yaml` 是唯一控制面配置。按项目解析 `project.state_dir`，禁止硬编码 `.zf` 或将运行状态当源码。任务只用 `contract`，禁止另建 `sprint_contract`。
- Kernel `Orchestrator` owns dispatch and mechanical transitions. A configured `orchestrator` role agent may advise where enabled. Product Flow keeps dispatch in the kernel. Legacy safe-team may enable Layer 2 decisions.
- Agent 判断业务、扫描、切分、等价性和质量，Skill 或 profile 承载可复用方法，提示词提供目标与上下文。只通过制品、事件或受控动作提交决策。
- 内核确定性校验身份、授权、版本、结构、证据绑定、路径、密钥和预算，负责生命周期、恢复和外部副作用。禁止直改权威状态。
- `events.jsonl` 只经 `EventWriter` / `EventLog` 追加发生、次序、因果、裁决与引用。当前状态由 `TaskStore`、`FeatureStore`、`SessionStore`、`RoleSessionRegistry` 各自更新。制品与 sidecar 用指定写入器原子保存完整语义和大证据，绑定摘要与引用，禁止当缓存清理。
- Web/API、看板、Inbox、Trace/Graph/Loop 和集成投影默认只读，写操作只走令牌鉴权的确定性内核动作。集成禁止耦合调度器内部，飞书出站同步、入站意图及引用经 `EventWriter` 或受控动作。
- `skills/` 是唯一源码。按 [发布清单](skills/publication.json) 同步两个开发镜像。显式方法和角色依赖查 [Skill 索引](skills/INDEX.md)。

## 验证与交付

- 按批次起点或目标分支验证，仅本地未提交改动用 `--base HEAD`。按影响范围报告实际层级。macOS 交互验收优先用 Codex 内置浏览器，Playwright 自动化用 Docker。真实 Provider 与主机能力单列。
- 配置、运行时、Schema、Web/API 变更补行为测试。新编排组件须接入真实入口或注册服务并有调用方测试。
- 未批准候选只留本地，仅分析不自动提交。获批批次回复前完成聚焦验证、实现提交与状态提交。新任务用 `tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md`，有真实实现提交和验证证据后同名移至 `tasks/done/`，旧文件保留原位。

## Git 与并行开发

- 仅对自己的精确路径执行 `git add -- <paths>` 和 `git commit -m "<subject>" -- <paths>`。禁用 `git add -A`、`git add .`、`git commit -a` 和无路径提交。先查 `git diff --cached --name-only`，有他人文件立即停止提交，保留其暂存内容。
- Git 标题与正文默认英文，前缀用 `feat:`、`fix:`、`docs:`、`style:`、`refactor:`、`test:` 或 `chore:`。功能和修复用 feat/fix，单功能 TDD 用 feat，纯工具用 chore，计划用 docs。合并也用此前缀，禁用默认合并标题。分支与工作树写入报告。仅用户明确要求才 push。
- 并行会话各用 `wip/<driver>-<utc-date>-<slug>`，仅指定会话合入 `dev`。独占可直提 `dev`，提交前复核 `git log -1`，HEAD 意外变化改用工作分支。外部移动 dev 后，运行 Web 或工具前确认检出干净且同步。
- 合入 `dev` 前必跑 `bash scripts/dev-premerge-gate.sh`，失败禁止合并，通过后仍须回归。
- 合并验证通过后，除非用户要求保留，合并者按 [zf-harness-commit-push](skills/zf-harness-commit-push/SKILL.md) 收尾本次工作树与完全合入的本地分支，不依赖 push。
- 先向实际 dev 的 `reports/worktree-archives/` 归档报告、截图、trace 与回放，核对清单、哈希、分支、源 HEAD 和合并 SHA。报告链接指向归档，历史回放保留原路径。
- 确认已合入、检出干净、无未交接候选、无活跃 Agent、tmux 或服务。受阻报告 `merged_not_closed`，禁止强删或清理其他会话及运行时 Worker。在源树外用 `git worktree remove`、`git branch -d` 并核实删除。下次从最新 dev 新建。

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
