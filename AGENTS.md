# ZaoFu 开发约定

ZaoFu 是多 Agent 工程框架。产品名用 `ZaoFu`、`zf`、`zf-cli`。仓库说明、报告、任务和命令摘要默认中文。

## 先判断会话与项目

- **普通会话**按授权开发、评审或排查。引用任务号或示例不触发 Worker 协议。
- **Worker** 仅当派发简报以 `Active task: <task_id>` 开头时执行下方协议。
  Without that marker, do not emit task/workflow events or heartbeats.
- **外部交付**遵循目标项目约定和授权合同，不套用造父的分支、归档或代码布局。

Codex 与 Claude Code 共用本约定。简报只能收窄范围，不能放宽状态归属、安全、验证或 Git 约束。
说明重要假设。歧义影响结果且无安全默认值时先澄清。复杂模糊需求先写 `step -> verify`。只做授权内可验证的最小改动。

## 操作前必读，跨项取并集

- 改源码、配置、UI、Skill、测试或运行验证 → [开发与验证](.claude/rules/code.md)
- 运行时调度、状态、制品、恢复或集成投影（含调用方） → [运行时权责](src/zf/runtime/AGENTS.md)
- 整理候选、执行获批批次、归档或审计 → [任务生命周期](.claude/rules/backlogs.md)
- 写文档、Spec 或改架构、运行时、配置、Web/API、安全及对外行为 → [文档与索引](.claude/rules/docs.md)

## 权威边界

- 以代码和测试为准。Kernel `Orchestrator` owns [dispatch](src/zf/runtime/orchestrator.py) and mechanical transitions. A configured `orchestrator` role agent may advise when enabled. 架构冲突可查本地 `docs/design/142-layered-runtime-authority-and-orchestration-modes.md`。
- `zf.yaml` 是唯一控制面配置。按项目解析 `project.state_dir`，禁止硬编码 `.zf` 或把状态当源码。任务只用 `contract`，禁用 `sprint_contract`。
- Agent 经制品、事件或受控动作提交业务判断，禁止直改权威状态。Web/API 与集成投影默认只读，写入只走令牌鉴权的确定性内核动作。
- 提示词给目标与上下文，Skill 或 profile 提供方法。第一方 Skill 只改 `skills/`，按[发布清单](skills/publication.json)同步镜像。独立 `yoke/` 按声明解析。

## 验证与交付

- 基线取批次起点或目标分支，仅检查未提交改动用 `--base HEAD`。报告范围、结果与未测项，真实 Provider 和主机能力单列。
- 配置、运行时、Schema、Web/API 变更补行为测试。新编排须接入实际入口或注册服务，补调用方测试。macOS 交互验收优先用 Codex 内置浏览器，Playwright 自动化用 Docker。
- 改模型指令时用正反例[对照评估](docs/manual/operations/skill-scope-evaluation.md)。区分可见、读取与行为效果。
- 仅分析不自动提交。未批候选只留本地 `backlogs/`。获批新任务用 `tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md`。回复前聚焦验证、提交实现，再凭证据同名归档到 `tasks/done/` 并提交状态。

## Git 与并行开发

- 仅用 `git add -- <paths>`、`git commit -m "<subject>" -- <paths>` 指定自己的精确路径。提交前查 `git diff --cached --name-only` 和 `git log -1`，有他人暂存立即停止提交并保留原状。仅按用户明确要求 push。
- 标题与正文默认英文。功能及单功能 TDD 用 `feat:`，修复 `fix:`，计划 `docs:`，工具 `chore:`，其余按 `style:`、`refactor:`、`test:` 分类。合并也须带前缀。报告注明分支和工作树。
- 并行用 `wip/<driver>-<utc-date>-<slug>`，仅指定会话合入 `dev`。独占可直提 `dev`，HEAD 意外变化改用工作分支。外部移动 `dev` 后，先确认检出干净且同步再用 Web 或工具。
- 合入 `dev` 前必跑 `bash scripts/dev-premerge-gate.sh`，失败禁止合并。合并回归通过后，合并者按[收尾流程](skills/zf-harness-commit-push/SKILL.md)归档证据、检查交接与占用，再清理本次工作树和已合入分支（用户要求保留除外），无需等 push。受阻报 `merged_not_closed`，禁止强删或清理其他会话、运行时 Worker。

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
