# Web Dashboard 使用指南

[English](06-web-observability-e2e.en.md) · [手册首页](00-index.md)

> 面向使用 ZaoFu 管理 Project、Task、Workflow、Agent 和交付证据的操作者。
> 浏览器测试、真实 Provider smoke 与发布验证已拆到[维护者验证指南](operations/web-maintainer-validation.md)。

## 1. 启动与选择 Project

安装依赖并使用 canonical launcher：

```bash
uv sync --extra dev --extra web
tools/start-webkanban.sh --host 127.0.0.1 --port 8001
```

launcher 统一处理 Web build、action token、Workspace/provider 环境、Codex headless sandbox、
tmux 和重启。只在可信网络为了容器或远程浏览器改用 `--host 0.0.0.0`。

常用生命周期：

```bash
tools/start-webkanban.sh --port 8001 --status
tools/start-webkanban.sh --host 127.0.0.1 --port 8001 --no-build
tools/start-webkanban.sh --port 8001 --stop
```

如果只需查看指定 state dir，可以使用低层入口：

```bash
uv run zf web --state-dir /tmp/zf-run/.zf --host 127.0.0.1 --port 8002
```

低层入口不会补齐 launcher 的 trusted-local provider 环境。需要 Channel/Kanban Agent 的真实
Provider 操作时优先使用 launcher。

页面顶部先选择 Project。Project 是所有 Task、Run、Channel 和 projection 的作用域；切换后
确认 Project 名称、Live 状态和 URL query 同时变化，再开始操作。

按 `Ctrl+K` 或 `Cmd+K` 打开命令面板并搜索。按 `Esc` 关闭面板，焦点回到之前的控件。
从任务详情打开命令面板时，退出面板后仍显示该任务。

## 2. Workspace：完成日常操作

左侧 Workspace 是“我要处理什么”：

| 页面 | 主要用途 | 关键判断 |
|---|---|---|
| Overview | 任务进度、执行动态、待确认请求和已上报 Token | 哪个实例正在执行，哪一步需要关注 |
| Inbox | 需要 owner 裁决的 proposal、异常和通知 | 哪个项目语义或动作需要人决定 |
| Tasks | Kanban、Task contract 和详情 | Goal/PRD/Issue/Refactor 现在在哪一步 |
| Workflows | Needs decision、Active、History | 哪个 exact proposal 可批准，哪个 Run 在执行 |
| 自动化（Automations） | 全部任务、Agent 任务、Workflow 任务、模板中心、执行记录 | 下次触发时间、执行结果、下游和通知回执 |

在 15 秒内返回 **Inbox**、**Work items** 或 **自动化** 时，页面可以先显示上次的列表并恢复滚动位置。ZaoFu 会在后台核对最新数据，核对成功后才能操作这些记录。切换项目或账号会清除暂存的列表。

在 **自动化** 中，「新建任务」默认打开 Agent 配置。在「Workflow 任务」中点击则直接配置 Workflow。需要日报、每周复盘或项目监控时，进入 **模板中心**，点击「使用模板」。草稿默认停用且不发送通知。选择间隔或 Cron 和 IANA 时区，核对未来三次，勾选启用，预览变更再确认保存。仅需手动运行时可选择「手动」。

项目日报默认每天 09:00，每周复盘默认周五 17:00，项目监控默认每 60 分钟。保存前可以切换常用周期，并按任务时区核对计划。**执行记录** 支持按任务、计划日期和状态组合筛选，概览统计全部筛选结果。成功率仅统计完成和失败，待批准和派发另列。无用量上报时显示「—」。

已保存的报告任务仍在「全部任务」中。暂停后在途工作继续，恢复从当前时间计时。立即执行不会重置原周期。删除保留历史。**执行记录 → 历史报告** 按需读取近 14 天由其他入口生成的已存摘要，定时任务产生的记录只在执行列表中显示。原链接 `page=automations` 继续可用。

执行详情显示每个时刻的 UTC 偏移量。秋季回拨时，可以通过偏移量区分重复的本地时间。未来 24 小时统计只计入计划生效后的时间槽。

可写 Dashboard 提供项目定时器。关掉网页后仍然有效。需要独立于 Web 时在项目中运行 `zf workflow schedule --serve`，单次对账用 `zf workflow schedule --tick`。两个入口共用认领记录。服务均停止时不会触发，恢复时按设置合并漏跑。检查「执行记录」中的回执、合并时段及任务修订。遇到结果未知，先核对外部结果。通知失败时只重试通知。

项目所有者通过 `zf.yaml` 的 `workflow.schedule_policy` 授予提示词身份、模板、Bot 和限时流程权限。默认只创建提案，不跳过工作流原审批。执行记录中的用量以执行器回执为准，输出验收上限无法约束供应商实际计费。工作流内的绑定等待仍由原运行时负责。

推荐操作顺序：Overview 识别状态 -> Inbox 处理必要裁决 -> Tasks 进入具体交付 -> Workflows
确认启动或运行状态 -> 需要定位执行者时进入「概览 → 执行监控」。

在**项目概览**中，时间线展示当前工作实例最近 30 分钟内的执行区间。缺少开始或等待时间时只显示状态。
列表包含空闲实例，事件视图展示最近的项目事件。选择实例可查看本次尝试的用量并进入任务或 Trace。
在「概览」的**执行监控**页签中，可管理实例，查看上下文、运行信号和心跳历史。
点击实例名称可查看管理操作，点击「本次 Token」数值可查看对应的用量明细并进入 Trace。
旧链接 `page=agents` 和 `page=roles` 会自动打开 `page=project&overview=agents`。
展开「项目详情」可查看任务流、交付、成本与运行健康。

**Token 用量**默认汇总含今天在内的 7 个 UTC 自然日，可按工作流运行、阶段或实例查看。
「当前执行」只统计能精确匹配实例、运行、操作和尝试编号的上报。历史重试仍计入七日总量。
缺少匹配上报时显示「—」。当前状态无法确认时，不将上次记录计作实时运行。

## 3. Tasks：从看板读到证据

Tasks 默认展示 Kanban。选择一张 Task 后，详情按以下层次阅读：

| Tab | 查看内容 |
|---|---|
| Summary | objective、contract、owner、依赖、当前 stage/status |
| Activity | Task timeline、attempt、dispatch、rework 和关键事件 |
| Evidence | artifact refs、测试、git evidence、verdict 和完成依据 |
| Advanced | 原始合同、诊断、引用和低层运行时信息 |

Task 卡片状态不是完成证明。至少把 Goal/Claim、当前 attempt、required artifacts、verification、
terminal verdict 和 git evidence 串起来。需要全链路时从 Task 进入 Delivery 或执行：

```bash
uv run zf kanban show TASK-ID
uv run zf task trace TASK-ID
uv run zf runs for-task TASK-ID
```

新建 Task、选择 Workflow、批准 proposal 是不同动作。Task 存在不代表 Workflow 已启动；
Plan/route 选定也不等于 Approve。

## 4. Workflows：只批准 exact proposal

Workflows 将生命周期分为：

- **Needs decision**：等待 operator 查看 objective、route、parameters 和风险；
- **Active**：已批准的 Run、当前 stage 和等待原因；
- **History**：已关闭、拒绝、失败或被替换的 proposal/Run。

批准前核对 Task、route、objective、input refs 和参数是否与当前需求一致。Approve 只能绑定 exact
proposal；修改任何语义后应生成新 proposal。外部副作用必须通过 action token/trusted session
的受控路径，Provider Agent 不能接触 token。

Workflow 页显示当前 Requirement、已绑定 Task 和 Run；从 Task 链接进入时，优先选择与 Task
身份精确匹配的 Request。大图默认只展示重点节点并明确提示省略数量，可展开完整图；缩略
结构可能隐藏中间关系，不应解读为不存在依赖。节点详情的 Loop 链接携带 Request 和 Run；
Loop 当前只展示最近 Run，若不匹配会提示，不会把它冒充所选 Run。

## 5. Delivery：读完整 Workflow

Monitoring 下的 **Delivery** 以 Feature/交付为作用域，页内有三个 mode：

| Mode | 回答的问题 |
|---|---|
| Overview | 当前 ship readiness、Task/Run 总览和主要 blocker 是什么 |
| Runs | Run graph 如何推进，Task 的 attempt、gate、event、evidence 和 regression 是什么 |
| Graph | Goal -> Claim -> canonical Task 是否在 Plan、Implementation、Verification、Closure 四轴闭合，还有哪些 Gap/currentness 问题 |

先选择正确 Feature，再看状态/ship/drift/replan 指标。Runs 中区分 transport delivery、Worker result、
gate verdict 和 closure；它们不是同一件事。Runs 只有单 Run + Inspector，不再复制
Stage Heatmap 或 delivery synthetic Span waterfall。Graph 只有单一轻量 coverage surface，
不以节点数量代替完成质量。需要 Span Tree/Waterfall 时进入 `Traces`；只有 verified
canonical Trace ref 才会从 Runs 显示深链。

Overview 的 ship readiness 由现有 graph/drift/ship 投影计算。Runs 中的 ship 是
`not_evaluated / summary_only`，即使 Task 全部 done 也不猜测 ready。Delivery v2 不提供
Latest Loop 摘要；查看 behavior/eval/improvement 时直接进入顶层 `Loop`。

Goal Dossier 把 Goal -> Claim -> Task -> Evidence -> Verdict 汇总为 owner 可验收结论。关闭交付前，
重点查看 mandatory Claim 覆盖、terminal Task、缺失 evidence、最新 generation 和 owner decision。

## 6. Loop、Traces 与 Operations

**Loop** 展示系统如何围绕反馈收敛，而不只是事件列表。它可包括 plan/execute/verify/rework、
GAN/critic、recovery、autoresearch 或 profile 定义的其他 loop。判断重点是每轮 gap 是否缩小、
证据是否增加，以及是否命中 no-progress/budget/replan 边界。

Loop 只加载自身的 scoped projection，不会为了这个页面额外读取 Delivery feature 列表。Task 有大量
attempt 时，drawer 首批展示 100 条并通过 **Load more** 继续展开；计数、Timeline、Completion
Promise 和 Business Loops 仍基于完整投影，不会把首窗误报成完整历史。semantic event 会有界刷新，
heartbeat/tick 等机械 pump 不触发页面请求。

Timeline 的 Observed attempts 只计入有 `attempt_id` 的内核或历史开始记录，终态按 Task 和
Attempt 身份配对；未经配对或其他运行时事件单独展示，不等同任务失败。历史事件窗口可能
缺少开始记录，数值是已观测下界，不是完整次数。旧版接口无该投影时显示 Legacy records。
Plan vs actual 仅比较当前 Run 中有引用和摘要的内核准入 Task Map 与已观察尝试；没有可信的
计划耗时和成本基线时，不计算进度偏差、ETA 或费用预测。

**Traces** 是低层因果诊断的 canonical 入口。列表按 Task、actor、status、duration、role 或
backend 筛选；选择一行后才并行读取 bounded detail 与 lifecycle spans。宽幅详情先显示可证明
的 Span Tree/Waterfall 和选中 Span Inspector，再保留 ZaoFu 的 Execution Route 与 Event
evidence；Raw 只在选中 evidence 后按需读取。当前 Span 仅来自 allowlisted kernel/runtime
started/terminal lifecycle pair，并明确 source、truth class、coverage 与 degraded 原因；它不把
Event、stage、causation 或 Delivery synthetic span 伪装成 provider-native LLM/tool Span。没有
可信 pair 时页面会说明 coverage 并回退到 Execution/Events。直接打开
`?page=traces&project=...&trace_id=...&span_id=...` 时，请求保持 project scoped，不会先加载
完整 dashboard snapshot；首窗外 Span 由同一 bounded response 定位，列表中的 `Load earlier
spans` 再按 cursor 展开历史。

Events、Event Logs、Runs、Fanouts、Candidates、Integration 和 Repair 是低频兼容诊断页。
Operations 继续提供 provider capability、OTLP exporter、SSE 与运行健康摘要，旧链接可用
`?page=observability&obs_tab=operations` 打开。Runtime Logs 不再有独立 Web panel，但已脱敏、
轮转的 store 和有界 HTTP API 保留；Raw 只在具体对象详情中按需展开。

正常验收优先使用 Tasks、Delivery 和 Goal Dossier；Traces/Operations 用于解释“为什么没继续”
或“哪个 projection/attempt 出了问题”。

### 可选的 OTLP、Provider telemetry 与 Operations

OTLP exporter 默认关闭，只有 `zf start` 的 runtime tick 会调度它；单独运行 `zf web` 只读取
已有状态，不会创建 exporter、collector 或额外后台线程。启用时只把环境变量名写进 `zf.yaml`
的 `ZfConfig.spec`（legacy 单文档则在根级）中：

```yaml
observability:
  otlp_exporter:
    enabled: true
    endpoint_env: ZF_OTLP_ENDPOINT
    headers_env: ZF_OTLP_HEADERS  # 可选：JSON object 的环境变量名
    batch_size: 64
    healthy_sample_rate: 0.1
  alerts:
    enabled: true
    cooldown_seconds: 300
```

endpoint/header 值只由受控 runtime 环境提供，例如 `ZF_OTLP_ENDPOINT` 与
`ZF_OTLP_HEADERS`；不要把 URL、Bearer token 或 header JSON 提交到 YAML、事件或截图。Operations
显示 health、backlog、上次成功/失败、采样/丢弃/脱敏计数和 SSE gap 摘要。它导出的是 ZaoFu
synthetic、脱敏 span，不在 Web 中回读 provider 原文 waterfall，也不改变 Delivery Graph、Gate 或
Task 状态。完整的操作、metrics token gate、Runtime Logs API、Provider 支持矩阵、canary 与回退见
[Metrics、Observability 与 Operations](21-metrics-observability-operations.md) 和
[Provider Native Telemetry 与 OTLP](22-provider-native-telemetry.md)。

![同一 playgroud 交付在 Delivery、Graph、Loop 与 Observability 间的观测路径](assets/observe-delivery.webp)

## 7. Channels：讨论不等于执行

从 Project rail 的 Channel 入口打开群组协作。Channel 支持人、Provider Agent、persona、
owner delegate 和 observer 在同一上下文中澄清模糊需求。

- 普通消息保持 conversation，不自动 fanout；
- 显式 Discuss 才进入 multi-lens relay/critique/synthesis；
- Finalize 生成 draft/canonical candidate，Owner confirm 才成为 Task/PRD 来源；
- 只有具备 `propose_workflow` 能力的 exact leader 可以提出 Workflow handoff；
- handoff 仍需独立审批，不会因讨论结束自动执行。

完整合同见 [Channel 协作](15-channel-collaboration.md)和
[Channel 到 PRD](workflows/channel-to-prd.md)。

## 8. Live、Degraded 与写操作

Web 是读取投影和受控动作表面，不是 canonical state owner：

- **Live**：SSE/轮询与当前 Project 正常同步；
- **Reconnecting**：保留已知快照，等待补齐 gap；
- **Degraded**：明确显示 projection/sidecar 缺失，不把旧数据伪装成实时；
- freshness 不满足时，先执行 projection/refs/doctor，再决定是否恢复 Run。

创建 Task、Channel member、Workflow apply、maintenance prepare、runtime resume 等写操作必须走
token/passcode/trusted-session gated controlled action，并留下审计事件。UI 成功 toast 之后仍应从
Task/Event/Workflow readback 确认动作已生效。

## 9. 交付签收路线

```text
Tasks: contract and current state
  -> Delivery: stages, attempts, and dependencies
  -> Goal Dossier: Claim coverage and evidence
  -> Inbox: unresolved owner decisions
  -> Observability: only when diagnosis is needed
```

终端交叉核验：

```bash
uv run zf kanban --board
uv run zf task trace TASK-ID
uv run zf refs verify
uv run zf metrics snapshot
uv run zf doctor
```

浏览器功能验证和真实 E2E 见[Web 维护与 E2E 验证](operations/web-maintainer-validation.md)。

### 新建与切换对话

- 新对话的输入框位于项目名下方。选择「了解项目」「评审改动」「拆解需求」或「讨论方案」会填入一份可以修改的草稿。输入文字或添加附件后，快捷操作会收起。发送第一条消息后，输入框移到对话下方。
- 旧版卡片上的 L1、L2、L3 是示例分类。选择快捷操作不会改变权限或启动交付。输入 `@` 引用文件、`/` 查看命令、`$` 查找技能。「讨论方案」会在草稿中加入 `$zf-committee`，发送前可修改。
- 首次进入时，对话列表默认收起。点击标题左侧的 **＋** 新建项目对话，点击旁边的下拉箭头，选择「新建临时对话」即可进入 Scratch。
- 点击标题旁的对话列表图标，项目导航、对话列表和聊天正文会并排显示。搜索、切换对话或输入消息时，列表保持展开。再点一次同一图标即可收起。刷新后列表默认收起。
- 图标上的圆点表示有未读更新，数字表示待你处理的对话数。空间不足时，右侧面板与对话列表轮流显示。手机上选择对话后自动返回正文。

### 对话的项目权限

Linux 本地 Codex 和 Claude Code 通过 Bubblewrap 执行命令，使用独立的临时目录，无法访问宿主网络。「完全访问」可以免确认执行命令和修改当前检出目录。「只读规划」只允许运行只读命令。「询问」通过只读命令检查项目，对允许的文件修改逐次请求批准。Dashboard 主机需要安装 Bubblewrap 和 Claude Agent SDK。隔离不可用时，命令无法执行。依赖外部网络或其他工作树的操作可能需要操作者另行执行。

如需读取其他目录，在消息中写明绝对路径。审批时核对目录和命令。「仅允许一次」只批准一条只读命令。「本会话允许读取」允许当前助手会话后续读取该目录。可拒绝请求，或在权限菜单撤销后续访问。撤销不会删除已经返回的文本，也不会中止已启动的命令。终端和工作流 Worker 使用各自的权限策略。

### 在对话中审核需求和跟踪工作流

1. 请 Main Agent 把讨论结果整理成 PRD。登记成功后，原回复下出现待审卡。普通聊天和工作区里的 Markdown 文件不会自动成为待审版本。也可以在对话顶部的「更多对话操作」（⋯）里手动发布或查看历史。
2. 点「查看需求」进入专注阅读。初稿默认显示全文，有可信的上一版时可直接看变化，点击「查看上下文」回到对应章节。引用本节或同一节内的选文只会追加到输入框。可以按 Esc 返回，保留草稿。版本变更时请重新引用。
3. 「确认需求并匹配」建立或关联任务。原回复保留版本、确认人、时间和任务链接。可以预览、更换或暂缓选择路线。没有匹配项时，补齐所需信息后点「重新匹配」。这些操作均不会启动执行。
4. 生成执行方案后核对步骤、角色、交付与验收。选择「请 Agent 调整」或明确批准启动。已有提案可以从原回复或「工作流历史」继续审阅。「创建任务」与「从想法创建产品」也使用这套方案，无须先建 PRD 或打开 Raw YAML。
5. 配置变更型方案会先应用配置并在项目本地 Git 提交，再提交运行。参数型方案不改配置。关联新稿会暂停尚未启动的旧方案，撤回新稿后要重新审阅。已经提交的运行沿用当时的快照。
6. 提交受理后，等待运行记录。点击原回复的回执跟踪同一请求，打开「项目操作」查看阻塞与证据。完成后在对话里查看交付记录。

如果只缺需求来源和开发目录，核对项目内的需求清单与目标目录，按需选择「修改」，然后点「确认并生成方案」。也可以改用文字回答。文件内容或版本变化后，请刷新并重新核对。

工作流还在等待补充信息时，打开请求就能回答问题。「查看与编辑需求」可修改目标、目录和验收标准。同一版本内，查看活动记录或详情再返回，未提交的回答仍会保留。回答完成后先审阅方案，确认启动才会提交运行。

执行方案展示计划步骤。完整 PRD 启用「验证后扫描」时，该步骤列在验证之后、最终验收之前。运行中的并行任务和实际流转请查看执行图。任务图会核对当前批次的验收事件。若子任务已完成但显示「缺少证据」，请核对对应批次及最终验收回执。

选择交付候选版本时，「交付物」在启动前说明计划交付的代码变更。完成后，只有当前运行的完成记录与交付结算、验收声明和候选提交对应时，才会显示目标分支及实际交付提交的短哈希。悬停可查看完整哈希。缺少匹配凭据时，请在「交付」页核对。报告类工作流仍列出声明的交付物。

### 终端登录与重连

全局 Web Terminal 用于管理项目终端。要在选定工作树接续当前对话，请从对话的 ⋯ 选择“在终端继续对话”。没有可匹配的原生会话时，菜单会显示“在当前工作树新建终端”，新终端不带入聊天记录。

账号登录后，全局终端和对话中的终端共用工作台登录状态。只读工作区无法连接终端。只有沿用旧授权方式的工作区才需要输入操作令牌或工作区口令。

如果终端未接受当前登录会话，请确认工作台和终端请求指向同一服务，再点「重新连接」。重连会为已有终端申请新票据。新建或接管操作失败后，请先检查终端列表，再决定是否重新操作。登录失效时，工作台会返回登录页。

角色正在执行回合或已由本地接管时，网页接管返回 HTTP 409。请等当前回合或接管结束后重试。通过 API 交还角色控制权时，把接管成功时返回的正整数 `lease_generation` 作为 `expected_generation` 提交。缺失或无效时返回 HTTP 400。若接管已结束或代次已变更，返回 HTTP 409，当前持有人保持不变。请先核对活跃会话，再决定是否重新接管。

### 回复中继续发送

输入框右下角只有一个主按钮。空闲时点击 ↑ 发送。回复中，空输入框显示 ■，点击可停止。输入文字或添加附件后会恢复 ↑。按 Esc 也能停止，草稿会保留。输入法和已打开的菜单优先处理按键。

- 默认按 Enter 将消息排到下一轮。按 ⌘ Enter 或 Ctrl Enter 把文字追加到当前轮。按住修饰键可预览本次操作。Shift Enter 换行。在「设置 → 对话输入」可交换两种发送方式。
- 附件或暂不支持即时追加的会话会提示并使用下一轮。代码审查意见与页面批注需等本轮结束再发。审批和问题仍在各自的卡片处理。
- 排队成功后才会出现队列。可以拖动手柄排序，也可聚焦手柄后按 ↑ 或 ↓。点击编辑可修改消息，Enter 保存，Esc 取消。编辑锁有效期为两分钟。若页面异常关闭，锁到期后队列可继续发送上次保存的内容。移出队列会取消待发送的消息。
- 可用时，点击队列项的“立即追加到本轮”，或按 ⌘ Shift Enter 或 Ctrl Shift Enter 追加队首文字并保留输入框草稿。当默认排队且输入框为空时，也可直接按 ⌘ Enter 或 Ctrl Enter 追加队首。
- 明确拒绝后可核对草稿或队列。若显示送达待确认，请先检查结果和执行记录，避免重复发送。确认收到仅表示输入已交给当前轮。

### 查看单轮进度与变更

- 回复上方显示当前状态。计时从第一次开始执行算起，包含中途等待和重试。结束后点击耗时行可展开本轮操作记录。等待确认、失败和中断会分别提示。
- 回复失败后，点击“加入草稿”会将上一条问题放在现有草稿前，保留未发送的内容。核对后再发送。如果询问模式的沙箱未能启动，请先在宿主机运行 `zf doctor provider --backend codex` 并修复报告的问题。
- 有代码变更时，点击回复下方的“查看变更”，查看该轮开始和结束之间的文件差异。读取文件不会增加修改数量，二进制文件也不计入增删行数。缺少快照时不会估算。
- 将鼠标移到原问题上，或用键盘聚焦消息操作，选择“从这里重新编辑”。没有可用快照时只能把原问题放回输入框。⋯ 中的“历史快照”也可以手动创建快照。
- 工作流卡片中可展开“执行步骤”核对最近的执行角色和状态，最多显示 24 项。仅已开始的角色实例计入运行数。回复结束后，工作流可能仍在执行。
- 在同一个浏览器标签页切换对话，其他对话的新回复和交付会标记为未读。打开对应对话即可清除标记。刷新页面后仍可回到上次查看的对话。

### 对话工作树与分支

输入框下方显示当前目录和本地分支。多个工作树时，可点击目录切换。点击分支名可搜索和切换分支、新建分支并创建工作树、查看变更，或进入“管理工作树”查看主机和目录。选中已检出的分支会进入其现有工作树，其他本地分支会在项目状态目录的 `chat-worktrees/` 下建立独立工作树。“新建分支并创建工作树”从所选工作树的 HEAD 开始。每个对话单独记住当前浏览器中的选择。

在“设置 → 集成”绑定仓库后，打开分支菜单选择 Pull 或 Push。核对拉取来源或推送目标、远端分支和提交列表，预览后再确认执行。

下一条消息、排队消息、文件预览和差异都绑定到相应工作树。若目录被移除或其分支被外部切换，重新选择后即可继续。

### 预览回复中的文件

点击回复中的文件链接或「预览」。工作树发生变化时，选择「预览最新版本」读取当前工作树的同一路径，或选择「查看历史版本」打开该轮结束时的快照。在同一个标签页里可以来回切换，刷新会保留所选版本。查看历史版本不会恢复或修改文件。

HTML 在隔离窗口中运行。Markdown（`.md`、`.markdown`）支持阅读和源码视图，代码与纯文本以源码显示。缺失或无法校验的历史文件不会用当前文件替代。若回复中有多个文件，可从「查看变更」逐个打开。

项目里的 HTML 可引用相对路径的脚本、样式表和图片。预览使用同一版本的资源；历史快照缺少资源时，请明确选择最新版。预览不会联网获取依赖。需要构建工具的应用，请先生成单文件 HTML，再从「文件」打开。

「文件」也会列出 `dist/`、`build/`、`out/` 下可预览的构建产物。内容完全匹配时，预览会优先使用独立 HTML 包。若产物未保存到快照，请选择「预览最新版本」。没有历史版本的文件不会显示历史入口。

支持缩放 PNG、JPEG、GIF、WebP、静态 SVG 和 PDF，PDF 可以翻页。图片和 PDF 上限为 8 MiB。HTML 入口上限为 200,000 字节，可引用 48 个本地资源，组合后的页面上限为 2 MiB。

### 在当前工作树修复页面问题

1. 在输入框下选好工作树和分支，点击“预览”或运行中的端口号。没有启动脚本时，从分支菜单进入“管理工作树 → 工作树服务”。先检查目录、脚本来源和命令。准备和启动会以当前用户权限运行项目代码，只确认你信任的命令。可以临时记住当前版本的选择，切走工作树或代码发生变化后需要重新确认。
2. 项目可在 `zf.yaml` 中配置 `project.scripts.setup`。需要检查环境占用的准备脚本依赖 Linux procfs。启动使用所选工作树的 `package.json` 中的 `scripts.dev` 或 `scripts.start`。服务须在前台运行并使用应用分配的 `HOST=127.0.0.1` 和 `PORT`。若地址未确认，先检查日志。没有启动命令仍可编辑代码。
3. 点击“打开”，选中服务首页显示错误的文字，填写预期行为。默认读取静态文字。需要执行页面脚本时可用本地 Docker 镜像 `mcp/playwright:latest` 离线渲染。先检查脱敏布局，选择是否附带地址、定位和局部截图，再把批注添加到原对话并发送。不要在说明中填写凭据。
4. 在 Diff 中切换累计改动和有完整快照的单轮改动。点击删除行可按旧行号批注。确认运行选中的 Node 或 pytest 测试会在本机执行项目代码，可能改动文件。建议在修复前后各跑一次相同测试。旧版本的结果会标明过期。
5. 重新打开同一服务，点击“复测上次批注”，分别核对页面变化、源码差异与测试结果。复测只读取首页，不会登录、支付或重放点击。服务、工作树或上下文改变后请重新选择。
6. 需要撤回时，从 ⋯ 中的“历史快照”打开回退预览。仅回退对话会保留所有文件。恢复文件前请先停止这棵树的服务并结束写入，核对将覆盖的路径。恢复保留暂存区和检查点后新增的文件。预览过期时需重新查看。

### 从原对话恢复和交接

在发起需求的对话里查看交付消息。已准备的工作流可以从「对话工作流」继续审核。已受理、执行中、要求修正回执和交付就绪分别显示。刷新页面会重新读取进度，不能用申请回执代替完成凭据。

- **试玩已验版本** 对支持的静态项目，点击交付卡上的试玩按钮。检查提交短号，打开的是该提交的入口和脚本。要查看未提交改动，请点击输入框下方的“预览”或运行中的端口号。隔离预览不会保存跨次游戏进度。
- **反馈与迭代** 从试玩窗口反馈会带入版本和预览尺寸。「提出增量需求」可以填写新增行为、保留项和回归项。两者都只加入当前对话的草稿，请核对基线后自行发送。刷新前请暂存需要保留的草稿。
- **恢复** 原运行仍可恢复时先查看执行记录和允许的重试。已终止且存在冻结候选时，操作员可先核对接续条件，确认后才创建关联的新运行。没有合格候选时，保留已有成果并由负责人决定下一步。

打开对话右上角的侧栏，选择「项目操作」。先在输入框下确认当前分支和工作树。

- **运行进度** 从「待我处理」回到原问题，核对请求版本后再答复。查看各执行者的阻塞、改动和已上报成本。对支持重试的步骤，先阅读将重复的动作。验证重试保留实现，返工会再次执行实现与检查。收到申请回执后仍需查看实际结果。断线后先在原浏览器核对回执，未知时不要重复派工。
- **证据** 输入工单号或完整 PR 链接，区分明确关联与聊天提及。「历史经验」可查过往命令、版本和测试输出。环境变化后重测。「清理预览」仅说明哪些工作树需保留。「项目记忆」显示新对话可引用的当前项目摘录及来源。
- **变更分析** 输入需求变化或执行目标，选择影响分析或执行模式。当前支持 Codex 和 Claude 的只读分析，调用可能计费。请审阅理由、文件、任务和建议测试，再加入草稿。工作树或证据变更后重新分析。
- **缺陷复现** 填写实际表现、期望和已知步骤，可主动附带输入框中的截图或本次页面批注。先清除敏感内容。复现建议只写入草稿。在差异面板单独确认测试，再比较同一测试的修复前后结果。
- **交付前核对** 位于「运行进度」。分别看需求状态、独立测试、CI、待处理请求和风险。任务完成或 CI 通过都不能代替人工验收。

两位操作者都须有项目权限。双方在原对话和同一工作树的「交接」获取本机交接编号。当前写入方先独占写入，再填接收方编号和下一步。结束活动回合、队列、终端、服务和测试后发起交接。接收方刷新，核对目标、目录、改动与测试后接手。变更后需重新发起。交接只限制受控 Web 写入，审批仍按原权限核验。外部 CLI 和编辑器不受此锁限制。更换浏览器或清除站点数据前请先释放或完成交接。

将对话交给 IssueFlow 前，请核对文件范围和任务类型。任务创建成功后，原对话输入框立即变为只读提示。点击提示中的任务编号，前往接收任务准备工作流方案。交接后仍需单独审阅并批准执行。交接包含未提交修改时，在 `zf.yaml` 中将 `runtime.workdirs.enabled` 设为 `true`，将 `runtime.workdirs.mode` 设为 `worktree`。系统在生成方案前检查这两项配置，确保执行者可以在独立工作树中恢复补丁。

审批通过后若项目运行环境未能启动，工作流页面会标明阻塞，保留原审批记录。先检查启动日志，再恢复执行。

窗口宽度不超过 920 像素时，线程列表和项目操作各自占据聊天区域。按 Esc 或关闭按钮可回到原草稿。把建议加入草稿后，先检查内容，再决定是否发送。

只读分析沿用聊天选择的模型与推理等级。更换模型后重新生成建议。在「历史经验」中展开同一测试的修复记录，选择「与当前工作树对比」。需要保留原始失败记录、修复后的通过记录和改动差异。Agent 会对照当前版本与环境提出复测建议。历史测试通过不代表新版本通过。

交付摘要分别列出并行实现、工作流验证、裁决与未提交文件。上一提交的结果保留在「历史 CI 检查」。同一工作树、仓库、步骤和检查名在当前提交尚无结果时仍会告警。同一提交有多次运行时，任何未决或失败的结果都需要核对。

**托管环境升级前**，请先释放旧版仍在持有或交接中的工作树。新版同时校验已认证的网关用户和浏览器身份。切换账号后需要重新登记，无法从旧版浏览器凭据推断用户归属。

### 在会话中等待 CI

选择「项目操作」中的 CI，展开「等待 CI 回传」，登记仓库、运行 ID、步骤和检查名。登记会绑定当前工作树的 HEAD。仅向可信运行器传递面板给出的 POST 地址和专用的 `X-ZF-CI-Token` 请求头。令牌仅在创建时返回，有效期 24 小时。复制后可从面板移除。不要将项目凭据写入日志或对话。

运行器向该地址提交 JSON，前五项须与登记值完全一致，示例中的 HEAD 应替换为完整提交号。

```json
{
  "repository": "shop/orders",
  "head": "<full-commit-id>",
  "run_id": "run-6",
  "step": "verify",
  "check": "integration",
  "result": "failed",
  "summary": "Order total mismatch",
  "source_ref": "orders/6/log",
  "failed_tests": ["total.test.cjs"]
}
```

`result` 支持 `passed`、`failed` 和 `needs_input`。缺少摘要或来源时返回 422，可补齐再投递。完全相同的重复投递只记录一次，冲突结果返回 409。刷新 CI 后可请求失败分析。此入口只更新原会话的检查，不自动修复、批准或发布。

CI 面板显示登记时间与回传时间。看到「待补证」时，补齐 `summary` 和 `source_ref`，重新回传同一项检查后刷新。

#### 用 GitHub Actions 上报一次检查

将审核过的 [上报脚本](../../scripts/report-github-actions.py) 固定安装到专用、一次性的受信运行器上，确保仓库代码不可改写它。以下示例假设已有受保护的 `main` 分支和独立的 `verify` 作业。将 `report` 加到工作流的 `jobs` 下，按项目修改分支、运行器标签和可信服务地址。请在 GitHub 侧限制运行器组和环境只供受信工作流、受保护分支使用。上报作业无需检出仓库，也不执行 PR 脚本或读取测试制品。详见 [GitHub Actions 安全指南](https://docs.github.com/en/actions/reference/security/secure-use)。

1. 在受保护的 `zf-ci-report` 环境启用人工审批。启动工作流，核对[本次运行的内置变量](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)。在 ZaoFu 登记 `GITHUB_REPOSITORY`、数字 `GITHUB_RUN_ID`、步骤 `verify` 和检查 `integration`。当前工作树 HEAD 必须与完整 `GITHUB_SHA` 相同。
2. 在批准上报作业前，将完整 POST 地址和本次检查令牌分别保存为环境密钥 `ZF_CI_CALLBACK_URL` 和 `ZF_CI_TOKEN`。仅在上报步骤注入。按次隔离凭据，避免并发作业共用，完成后删除。将 `ZF_CI_TRUSTED_ORIGIN` 独立固定为 HTTPS 服务地址，包含非默认端口，末尾不加斜杠。仅本机验收允许使用回环 IP，例如 `http://127.0.0.1:8002`。
3. 批准后刷新原会话的 CI。脚本只上报[依赖作业结果](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#needs-context)中的 `success` 和 `failure`，分别对应 `passed` 和 `failed`，并附上摘要和具体运行次数的链接。跳过、取消或未知结果保持待确认。

```yaml
jobs:
  # 保留原有的 verify 作业，它不需要回传凭据。
  report:
    needs: verify
    if: >-
      ${{ !cancelled() && github.event_name == 'push' &&
          github.ref == 'refs/heads/main' &&
          (needs.verify.result == 'success' || needs.verify.result == 'failure') }}
    permissions: {}
    runs-on: [self-hosted, zf-ci-report]
    environment: zf-ci-report
    steps:
      - name: Report CI to ZaoFu
        env:
          ZF_CI_TRUSTED_ORIGIN: https://zf.example.org
          ZF_CI_CALLBACK_URL: ${{ secrets.ZF_CI_CALLBACK_URL }}
          ZF_CI_TOKEN: ${{ secrets.ZF_CI_TOKEN }}
          ZF_CI_STEP: verify
          ZF_CI_CHECK: integration
          ZF_CI_RESULT: ${{ needs.verify.result }}
        run: python3 -I /opt/zaofu/scripts/report-github-actions.py
```

上报成功时脚本退出码为 0，输出检查 ID、状态和重复标记。测试失败也可以成功上报。脚本拒绝重定向，投递失败或回执不符时返回非零。重新运行同一 GitHub 工作流会沿用运行 ID 并改变 `GITHUB_RUN_ATTEMPT`。已有结果时，另起一次新运行并重新登记，保留原有证据。
