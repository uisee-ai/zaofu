# Changelog / 版本记录

本文件记录 ZaoFu 的公开版本。完整发布说明以对应版本文档和 GitHub/GitLab
Release 页面为准；内部研发标签与运行记录不构成公开兼容承诺。

## Unreleased

- 暂无。

## v0.0.8 - 2026-12-31

[Release notes · 中文 / English](https://github.com/uisee-ai/zaofu/releases/tag/v0.0.8)

Start in Main Agent, review a single edit in chat or hand a larger change to a team,
then check the delivered commit against the version that passed verification.

### Added

- Review individual source edits, preview HTML replies in a sandbox and compare temporary copies.
- Use `/assign`, `/swarm lite` or `/swarm` for individual review, quick synthesis or independent verification.
- Propose work with `zf workflow run`, inspect launch impact and preview targeted recovery with `zf resume`.
- Schedule project reports, prompts and authorized workflows in Automations.

### Changed

- Revisit decisions from Inbox and trace attempts, rework and delivery through Loop and Traces.
- Install with `./install.sh --mode standalone`. Projects use private tmux sockets by default.
  Use `zf attach` and review the upgrade notes before migrating an existing Dashboard login.

### Fixed

- Load chat and Inbox faster, keep approvals visible after legacy events with null payloads
  and reconcile confirmed workflow results after a timeout.
- Include the HTTP client required by the base CLI so that a minimal wheel installation can start.

## v0.0.7 - 2026-08-21

Release notes: [中文](docs/releases/v0.0.7.md) |
[English](docs/releases/v0.0.7.en.md)

Developer Preview Web Terminal 版本，在保留 Kernel 权威边界的前提下，将真实 Coding Agent
PTY、多客户端控制、断线重连和逐 Terminal 用量证据带入 Dashboard，并简化 Delivery、Trace
和 Loop 的日常诊断界面。

### Added

- 基于 Herdr 的 Project-scoped Web Terminal，支持多 Session、一次性 attachment ticket、
  Observe/Control/Take over、Rename、Stop 和 full/delta 恢复。
- Project effective Provider 派生、独立 Terminal usage ledger，以及 Agents 页逐 Tab
  provider/model/context/token/cost 投影。
- 新的 Delivery/Trace 服务端投影和独立 Traces 页面，补齐 work、lifecycle、run、span 与
  regression action 的回读路径。

### Changed

- Web Terminal 在 Dashboard host 默认开启但可显式关闭；依赖不合格时 fail closed 为 typed
  unavailable，且不会自动安装 Herdr、启动 Provider 或扩大 Project 权限。
- Delivery、Trace、Loop 与 Observability 页面收敛重复视图和样式，保留 Event/Store/Artifact
  作为 canonical truth。
- Terminal 字节与 Workflow budget 隔离；交互内容不写入 EventLog，也不能推进 Task/Gate。

### Validation

- fake-Herdr focused、Web unit/typecheck/build、Docker Playwright 和真实 Herdr/Codex 资格证据
  记录在双语 release notes 中。
- 最终 deterministic run 为 10,750 passed / 20 skipped / 19 deselected，另有 21 个节点全部在
  detached `v0.0.6` 原样复现；serial、Web、workflow release gate、pre-merge sentinel 和 flow
  smoke 通过。外部 Provider 和目标宿主仍需独立 qualification。

## v0.0.6 - 2026-08-20

Release notes: [中文](docs/releases/v0.0.6.md) |
[English](docs/releases/v0.0.6.en.md)

Developer Preview 受控运维与能力演进版本，进一步收口 Channel/Kanban Agent 的人工决策与
流式合同边界，新增默认关闭的 Provider/OTLP/Operations 可观测面，并建立受证据和环境准入
约束的自我进化闭环。

### Added

- Provider capability、脱敏 Runtime Logs、Operations、低基数 Prometheus metrics 和
  OTLP/HTTP synthetic span exporter。
- 基于 immutable attempt、冻结环境、sealed evaluator、独立 canary 和 receipt-bound
  transition 的 Evolution 生命周期。
- Operator Inbox Decisions、Channel discussion attention，以及受控的 Kanban Agent
  plan/action interaction。
- `zf-find-simplifications` 和 `zf-record-browser-demo` 开发辅助 Skills。

### Changed

- Channel 可见 Markdown、typed contribution 和 owner decision 分层投影，Provider 不完整输出
  通过有界 continuation 收口。
- Run Manager 仅能从预批准静态 catalog 选择一次有界 execution-route switch，不动态发明
  Provider、模型、权限或工具范围。
- 自我进化资产按风险区分自动保留与 proposal-only，且不直接修改 Task/Delivery truth。

### Validation

- Provider/OTLP、Channel interaction 和 Evolution 环境准入的 focused、Web、mock E2E 与
  pre-merge 证据记录在双语 release notes 中。
- 发布提交的版本/配置闭包为 167 passed；排除 22 个在 `dev` 同节点复现的公开投影/宿主基线项
  后，deterministic 为 10,616 passed / 19 skipped，serial 为 10 passed。Web build、manual
  docs、pre-merge sentinel 和 flow smoke 通过；外部 Provider/Collector/Feishu tier 仍需按
  部署环境独立执行。

## v0.0.5 - 2026-08-17

Release notes: [中文](docs/releases/v0.0.5.md) |
[English](docs/releases/v0.0.5.en.md)

Developer Preview 对话体验版本，将 Channel Group 与 Kanban Agent 收敛到共享 Conversation
Surface，并降低长历史、长回复和诊断详情的首屏成本。

### Added

- Channel conversation projection 和轻量 conversation API，支持 `before` 分页、`has_more`
  和 `next_before`。
- Channel Group / Kanban Agent 共用的 `AgentSessionTimeline` 展示层和 Kanban Agent
  interaction policy。
- 人类可读 Markdown、结构化 contribution card、tool/artifact/AskUserQuestion 状态和 lazy
  diagnostics 的统一投影。

### Changed

- 主聊天时间线隐藏原始 `channel_contribution` JSON、重复 preview 和 sidecar truncated 提示。
- 长历史滚动保留 anchor；active run 持续增长同一条回复，settled turn 降低布局成本。
- v0.0.4 正式 release 元数据和 public export 边界在本轮 merge 后重新校准。

### Validation

- Conversation / export / prompt / Web server 回归：271 passed, 1 skipped。
- Web conversation projection / state / Kanban session 单测通过。

## v0.0.4 - 2026-08-14

Release notes: [中文](docs/releases/v0.0.4.md) |
[English](docs/releases/v0.0.4.en.md)

Developer Preview 运行时权威与恢复版本，将 v0.0.3 后的 Task Pipeline、成本预算、
Task Contract Authority 和 Kanban 可观测性改动收口为公开 release。

### Added

- Task Pipeline orchestration runtime、Task workspace、Stage Worker、Candidate integration
  和 Orchestrator Agent 受控语义 checkpoint。
- Provider usage / pricing catalog / hard budget enforcement、Long-Run Truth、Recovery Case
  和 retention inventory。
- Task Contract Authority、current execution target、stale result fail-closed 和对应 doctor。
- Kanban Agent turn delta/timing observability、Web cost/resource projections 和 interaction policy。

### Changed

- Goal Closure、Reader/Writer fanout、workflow resume/rework 和 terminal convergence 统一绑定
  current generation、artifact ref、digest 与 execution target。
- Web Dashboard 更清晰地区分 current truth、历史 attempt、raw event 和需要关注的终态事实。

### Validation

- 分批 focused validation：268 passed、627 passed、261 passed、198 passed / 1 skipped。
- Web unit validation 覆盖 Channel action、Kanban session、cost precision、task display、
  page load policy 和 Kanban Agent interaction policy。

## v0.0.3 - 2026-08-08

Release notes: [中文](docs/releases/v0.0.3.md) |
[English](docs/releases/v0.0.3.en.md)

Developer Preview Feishu 协作版本，将 v0.0.2 的 Channel、PRD、Task 和受控 Workflow
路径延伸到 Project 级 Feishu 协作群。

### Added

- Project-scoped Feishu collaboration group binding、成员回读、route index 和 workspace
  bridge lease。
- Kanban Agent / Run Manager 的群消息路由、项目状态回复、Plan 审批卡、进度卡和交付卡。
- Feishu Project group、bridge lease、catch-up、stream convergence 和 controlled workflow
  start 的回归测试。

### Changed

- Feishu 入站消息、卡片回调和流式回复统一回到 EventWriter、controlled action 和
  auditable artifact 边界。
- 文档补充 Feishu AI-native direct bridge、Automation / Kanban sync、CLI command index 和
  capability coverage。

### Validation

- 目标 Feishu / Project group 回归：209 passed。

## v0.0.2 - 2026-08-05

Release notes: [中文](docs/releases/v0.0.2.md) |
[English](docs/releases/v0.0.2.en.md)

Developer Preview 稳定性版本，重点闭合 Channel 到 PRD、三类 Ask User Question、
任务交接、长程恢复和 Goal Closure 的真实运行缺口。

### Added

- Kanban、Channel 和 Workflow 共用的持久化 Ask User Question 交互，包括分批回答、
  revision/digest CAS、刷新恢复和 stale submission 拒绝。
- Channel 多角色讨论到 Owner-confirmed PRD、Task provenance 和受控 Workflow proposal
  的完整产品路径。
- 面向真实产品交付的 Codex + Docker Playwright E2E 证据包。

### Changed

- Writer、Reader、fanout、semantic replan 和 candidate handoff 统一使用当前 attempt、
  revision、lineage、checkpoint 与 source/contract 引用。
- Goal completion、verification discovery 和 Goal Dossier 只消费当前运行权威证据，
  避免历史或其他 Run 的信号污染终态。
- Web Channel/Workflow 问卷、Loop 投影和运行诊断交互更加一致。

### Fixed

- Channel 路由竞争、重复问题、终态失败重复投递和 PRD delivery admission 缺口。
- 丢失 dispatch 的 redrive、provider generation fence、stale contract、terminal replay、
  replan continuation、task-ref repair 和恢复预算问题。
- pytest workspace 预热、Web event cache、Codex hook 环境和 Autoresearch subprocess
  mock 的测试隔离问题。

### Validation

- 当前 `dev` 确定性测试：9261 passed、19 skipped、18 deselected。
- 串行测试 10 passed；Web typecheck/unit、49 个 pre-merge sentinel 和 7 个 flow smoke
  均通过。
- 真实 Codex 候选产品：17 个产品测试、构建和 Docker Playwright 11/11 通过。

### Known Limitations

- 完整 release run 仍需独立人工 WCAG 证据，Agent 不会代签人工验收。
- 目标项目 Playwright gate 需要显式绑定 Docker runner 或声明宿主依赖。
- 已知一个低风险 favicon 404；Observability 页面仍是较慢的 Web 页面。
- OpenCode provider SPI 在本版本仍是设计，不是已发布实现。

## v0.0.1 - 2026-07-30

Release notes: [中文](docs/releases/v0.0.1.md) |
[English](docs/releases/v0.0.1.en.md)

首个公开 Developer Preview。

### Added

- PRD、Issue 与 Refactor 产品 Controller。
- Codex 与 Claude Code 多 Agent、lane fanout/fan-in 和持久化接力。
- 外层 lane 与 provider-native sub-agent 组合的受控双层蜂群执行。
- TaskContract、独立 Verify、Thin Judge 和证据门控 Goal Closure。
- Supervisor、Run Manager、Autoresearch 与 controlled action 恢复闭环。
- Web Dashboard、CLI、Kanban Agent、Channel、Inbox 与 Feishu/ChatOps。
- Artifact、sidecar、EventLog、canonical stores 和 SQLite read model 分层真相。

### Status

- Developer Preview；1.0 前公共 API、事件 schema、Controller profile 和部分 CLI
  仍可能调整。
- 真实运行依赖目标项目 quality gates，以及已认证的 Codex CLI 或 Claude Code CLI。
