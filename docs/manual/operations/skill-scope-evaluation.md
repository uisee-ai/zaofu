# 核对开发与外部项目的 Skill

[返回手册](../00-index.md) · [发布清单](../../../yoke/publication.json)

需要查阅原始规格时，在完整开发检出的 `docs/spec/approved/` 中按文件名查找。公开导出包只包含操作说明。

分发范围（`skill-scope-evaluation.md`） · 阶段验收（`skill-stage-alignment.md`） · 闭环与独立评审（`workflow-closure-and-channel-evaluation.md`）

## 统一源码和旧路径

在 [yoke 目录](../../../yoke/INDEX.md) 维护全部 57 个包，包括 52 个第一方包和 5 个独立方法。开发镜像仍使用 `.codex/skills/` 和 `.claude/skills/`。仓库根目录已移除旧的 `skills/` 链接。52 个第一方包中，12 个允许自动匹配，4 个需要显式调用，另外 36 个按角色或任务提供。两个开发镜像各分发同一组 16 个包。目录总数、可发现数、必读数和实际读取数要分开核对。
新建项目按角色与依赖安装到项目的 `yoke/`。各控制器保留原来的角色、必读策略和来源名称。受控讨论的 `skills/<name>/SKILL.md` 是逻辑引用，实际路径由解析和摘要绑定决定。
现有项目继续使用各自的配置和真实本地覆盖。历史实验从所选提交取包和附件，旧提交使用 `skills/`，新提交使用 `yoke/`。从 Git 直接取文件时按该提交是否存在 `yoke/publication.json` 判断。

## 先区分使用者

造父自身的评审、验证、Git 和任务生命周期约定从开发镜像发现。12 项可自动发现，4 项须显式调用。模型能否看到描述取决于客户端版本及配置。
代码简化、跨项目复用审计、明确要求录制的浏览器演示和工作流路线规划进入自动发现范围。
跨提供方顾问、委员会、动态工作流和研究扇出保留显式入口。显式限制适用于客户端自动发现，
运行时绑定或其他方法声明的依赖仍能提供对应方法。选择方法不授权启动工作流或发布录像。
交付项目的角色和 Channel 从实际配置解析包及其依赖。固定研究的 risk_critic 判断目标项目的风险和反证，
启用独立规划评审的旧版流程由 plan-critic 审查任务图和交付责任。外部项目不需要复制控制器的代码布局和运维流程。
内核仍然校验授权、来源、版本与证据。用户为项目配置的方法由其配置决定。

### Main Agent skill delivery

Use `$living-scenarios Design a braking simulation` or `Design a braking simulation $living-scenarios` to include the method in the current turn. Separate selectors with spaces. Quote a name in backticks to discuss it. Mid-sentence mentions, conversation history and summaries do not select methods. The existing `$zf-document-reading` binding still supplies the document method for sources, plans and role requirements.

Local Codex and Claude SDK project chats see a short description index. The model may skip every optional method. It can use `list_skills` to see additional descriptions and `read_skill` with a name to request a method. After that it can request a Markdown guide such as `references/driving.md` with the same name and a relative `path`. Other native project providers receive explicit text only through this mechanism. Text-only chat, reviewed cloud files, Team, task, Channel and Workflow sessions keep their existing boundaries.

The selected checkout takes priority. Only methods opted into `main_agent_delivery` in the installation's `yoke/publication.json` are available across projects. This subset of `role_or_on_demand` currently contains `living-scenarios`. It does not install developer mirrors, change role bindings or grant permissions. A missing or invalid selection is reported to the model. The composer can find a delivery method by typing the beginning of its name after `$`.

### Evaluate observed reads

Export one project's events or reply payloads as JSONL. Keep raw exports private. Label the expected methods per turn before looking at reads. Use an empty list for an unrelated request. Review the resulting work independently before adding optional helpfulness judgments.

```json
{
  "turn-a": {"expected": ["living-scenarios"], "helpful": {"living-scenarios": true}},
  "turn-b": {"expected": []}
}
```

```bash
python scripts/eval-main-agent-skills.py replies.jsonl --labels review.json
```

The evaluator uses `kanban.agent.reply` payloads with `telemetry.main_agent_skills`. It separates index exposure, inline methods, on-demand reads and reference reads. Multiple reads of a method in one turn count once for relevance. Automatic precision excludes inline selections. The false-positive rate uses labeled negative turns. Failed turns and unlabeled outcomes cannot count as successful matches. Missing denominators produce `null`.

Estimated skill tokens use one token per four UTF-8 bytes for guidance and successful tool payloads. The estimate excludes tool definitions and provider overhead. Provider-reported turn input includes other context. A read proves delivery to a prompt or tool response. Assess task impact separately with reviewed outputs or matched ablations.

普通计划讨论仍会携带文档方法。只有主对话中未回答、全部选项仅用于继续讨论、没有其他绑定的有效计划，才会缩短 Channel 与 Handoff 两节，并保留完整指南路径。空通道投影允许走这条路径。已有任务、通道 PRD、修订动作、已提交答案或无法识别的结构沿用完整指南。短稿不改变确认和权限。

## 选择 PRD 5.2

在新目录显式安装 5.2，安装命令会生成项目配置和角色使用的方法包。下例不注册工作区，也不启动任务。

```bash
zf project init --kind prd --name parcel --root ./parcel --create --git-init \
  --controller zaofu-prd-v5-2-production-codex --no-workspace-register
```

项目初始化 API 支持同名 `controller_id`。仪表盘默认仍用 `zaofu-prd-v5-production-codex`（5.1）。
已有项目沿用当前配置。切换已有工作流时，重新生成提案并核对版本、摘要及审批范围。

5.2 完整版（`prd-oa-only-v52.md`）收到 `prd.requested` 后直接进入 `prd-plan`。只有 OA（`orchestrator`）参与规划。
OA 读取绑定的需求，查阅相关代码、契约和测试，自查验收覆盖、文件归属、依赖和可执行的验证命令。规划失败仍交给 OA。
原始需求按 `full` 生成完整计划和任务图。已批准且带验收编号的 PRD 默认按 `task_map_only` 编译。跳过扫描不代表已批准。
新模板移除 `product-scan`、`tech-scan`、`planner` 和 `plan-critic`。包含研究角色在内共 25 个角色实例，绑定 8 种技能，
其中 19 处绑定自动注入。保留任务图准入、可配置的人工审批、独立 Verify 和最终 Judge。
已有项目需要通过新提案切换，旧版 5.1 沿用原有规划角色。
选择 `task-scoped-v1` 时，每个任务须提供 `evidence_contract.plan_input_selection`。实施与任务验收各自声明输入，
两者至少选择本包中的 `execution_spec` 或 `task_execution_input` 之一。完整矩阵仍交给独立验收。

## 启用 Issue 和轻量 PRD 5.2

`zf project init --kind issue` 默认安装 `zaofu-issue-v5-2-production-codex`。轻量 PRD 5.2 需要显式选用下方的控制器。
保留 5.1 路线时，使用 `--kind issue --tier standard` 或 `--kind prd --tier light`。同时指定档位与控制器时，两者必须一致。
Web 初始化接口传入相同的 `kind` 和 `controller_id`。模板版本均为 5.2.0，适用于可由一名实施者完成的单任务。

```bash
zf project init --kind issue --name cart-fix --root ./cart-fix --create --git-init \
  --no-workspace-register
zf project init --kind prd --name cart-export --root ./cart-export --create --git-init \
  --controller zaofu-prd-light-v5-2-production-codex --no-workspace-register
```

| 入口 | 首次派发 | 独立验证 | 终审 | 交付策略 |
| --- | --- | --- | --- | --- |
| Issue Light | `fix-lane-0` | `verify-lane-0` | `judge-issue` | `report_only` |
| PRD Light | `dev-lane-0` | `verify-lane-0` | `judge-prd` | `ship_candidate` |

两者保留提案审阅、配置授权和启动确认。内核从确认的输入生成单任务图，跳过 Scan、Plan 和 Plan Critic。
工作流预览按所选路由展示阶段。要求人工审核 Plan 的需求应使用支持该阶段的模板。
编排角色仅处理异常，按需读取 `zf-yoke-orchestrator-role-context`。实施、验证和终审分别绑定
`zf-yoke-dev-worker-role-context`、`zf-yoke-test-evaluator-role-context` 和 `zf-goal-closure-judge-contract`。
旧版显式 `fanout` 流程和运行中的快照保持原有行为。

## 主对话浏览器检查

本仓库和三个 5.2 模板在 `ZfConfig.spec` 中设置 `browser: {enabled: true}`。已有项目切换控制器时保留显式浏览器策略。
关闭时设为 `browser: {enabled: false}`，重新加载项目配置。服务进程需要可执行的 `agent-browser`、Docker、
本地 `mcp/playwright:latest` 镜像以及录制用的 `zf-browser-ffmpeg` 或 `ffmpeg`。无需在宿主机安装 Chromium。

先在主对话中预览并确认工作目录、冻结文件和检查范围。执行器在断网容器内运行，默认失败留录像。
主执行器为 `agent-browser`，独立重放使用 Playwright。仅依赖缺失等允许降级的启动失败可触发回退。
当前支持静态看板及 `browser.journey` 声明的四步静态检查。开启执行器不会自动运行浏览器，也不会把
`zf-browser-e2e-contract` 变成每个任务的必读方法。完整 Web 应用仍按项目端到端测试方案验收。

Docker 沙箱配置来自 [Playwright v1.61.0](https://github.com/microsoft/playwright/blob/v1.61.0/utils/docker/seccomp_profile.json)
（Copyright Microsoft Corporation，Apache-2.0），随 Python 包提供。按[官方容器说明](https://playwright.dev/docs/docker#recommended-docker-configuration)
以非 root 用户启动 Chromium。执行器检查 PID 命名空间和 Seccomp-BPF，校验失败时停止。

## 规划工作与讨论

任务的 `skills_required` 只列所有阶段都需要的方法。单阶段方法写在 `stage_skills_required` 下。
例如仅实施方需要 TDD，验证方负责浏览器验收时，Task Map 中对应行可写为

```yaml
skills_required: []
stage_skills_required:
  impl: [tdd-evidence]
  verify: [zf-browser-e2e-contract]
```

也支持单列已配置的 `acceptance_review`。新绑定中，任务和当前阶段的明确要求覆盖角色的按需默认值。找不到声明的方法时，等待可用的角色和方法。
角色、资源池或工作者配置提供可用范围，其他方法沿用其加载策略。重试沿用已冻结的策略，历史任务不会自动升级。
方法索引只给出名称、描述与要求。必读要求 Worker 在执行阶段工作前调用或读取正文。

Channel 单个成员可以直接声明最多 8 项。依赖扩展后最多 64 项，正文总预算为 96 KiB，裁剪前检查整个包的摘要和预算。
两个内置控制器使用 `channel.skill_guidance_policy: phase-v2`。下表适用于使用内置模板且角色和整个方法包版本符合要求的多视角讨论。

| 阶段 | 交付内容 |
| --- | --- |
| 独立发言与下一轮盲答 | 给专业方法，无专用方法时给参与者协议。保留同伴意见隔离及工具限制 |
| 问题去重 | 去掉文档写作和浏览器验收方法，保留原有问题归并约束 |
| 交叉评审 | 去掉通用综合和浏览器验收方法 |
| 综合 | 保留完整方法包 |
| 共识 | 保留原有核查方法，去掉通用综合方法 |

已核定的通用参与者协议只提供当前阶段适用章节。盲答包含独立分析、冻结规则、权限红线和成员缺口判断，
去重和交叉评审去掉已结束阶段的指令。节选记录完整正文的 `source_sha256` 与实际交付内容的 `sha256`。
内置 quick-change 新版本的盲答保留角色视角、匹配与冲突、单侧缺失、双向对照和权限边界，
仅省略综合专用的验收清单。综合阶段仍收到完整清单。旧快照按原版本回放。
普通会话仍由成员引用提供方法。自定义角色或方法、混合阶段、未核定的新版本不做上述裁剪，盲审保留原有隔离。
未指定策略的项目沿用 `full`，原 `phase-v1` 仍可用。需要回退时为新成员绑定选择 `full`。
已有绑定与回放按保存的快照处理。

## 重放 Codex 目录

在检出根目录用同一套开发方法对照 CLI 默认值和显式展示描述的配置。脚本调用本地 `codex debug prompt-input`，
临时隔离 HOME 和项目，不发送推理请求。升级前保存第一份输出，升级后使用第二条命令核对变化。

```bash
.venv/bin/python scripts/probe-codex-skill-catalog.py > catalog-before.json
.venv/bin/python scripts/probe-codex-skill-catalog.py --baseline catalog-before.json
for arm in current core explicit; do
  .venv/bin/python scripts/probe-codex-skill-catalog.py --arm "$arm" --base HEAD > "catalog-$arm.json"
done
```

`listed`、`descriptions` 和 `body_prefixes` 分别记录目录名称、完整描述和匹配到的正文前缀。
`row_bytes` 仅统计目录行的 UTF-8 字节，不含换行。`changed_fields` 忽略临时路径长度。
`--model` 可指定模型配置。省略 `--arm` 时读取当前工作目录，指定后从 Git 提交构造历史任务的三种目录之一，
实际条目偏离预期时退出。结果只说明该 CLI 组装了哪些输入，无法证明模型选择、阅读或遵循了方法。

## 解释进化评估

已有方法比较移除组、当前组和候选组。新增方法只比较移除组与候选组。先看 `skill_verdicts` 中的分组比较，
再看 `adoption_eligible` 与 `blocking_reasons`。候选需要按同一评估策略胜过移除组和已有版本。
例如移除组 95、当前组 70、候选组 90，升级有收益，持续采纳仍被阻止。停用建议交给负责人审核。

`paired_lifts.comparisons` 按用例和重复编号配对。`rescued_pairs` 记录从失败转为通过的样本，
`regressed_pairs` 记录相反变化，后者会阻止持久采纳。净通过率变化为两者数量之差除以匹配样本数。
缺失配对列在 `unmatched_pairs`，重复记录会使配对失效。每组 `usage` 只汇总全体观测均有记录的指标。
缺少美元费用时保留未知。采纳资格仍须经过原有授权、灰度和回退流程。

## 先做离线验证

在含开发依赖的检出根目录运行。用批次起点的提交或独立完整检出作为基线，输出目录必须尚不存在。

```bash
.venv/bin/python scripts/eval-skill-inventory.py --config zf.yaml --json
.venv/bin/python scripts/eval-skill-inventory.py --config zf-prd-v5.2.yaml --json
.venv/bin/python scripts/eval-developer-skills.py selection
.venv/bin/python scripts/eval-developer-skills.py selection --catalog descriptions
.venv/bin/python scripts/eval-developer-skills.py behavior
.venv/bin/python scripts/eval-developer-skills.py selection --compare-root "$BASE_CHECKOUT"
.venv/bin/python scripts/eval-skill-stages.py --config zf-prd-v5.2.yaml
.venv/bin/python scripts/eval-oa-skill-loading.py --prepare-only --output "$FRESH_OA_OUTPUT"
.venv/bin/python scripts/eval-channel-skill-protocol.py --prepare-only --candidate-policy phase-v2 \
  --output "$FRESH_CHANNEL_OUTPUT"
.venv/bin/python scripts/eval-skill-content.py --prepare-only \
  --original-root "$BASE_CHECKOUT" --candidate-root "$PWD" --output "$FRESH_OUTPUT"
```

目录检查会验证内置配置的实际安装包和外部空项目中的 Channel 模板。查看 `hygiene_issues`、`tier3_footprint.issues` 和 `delivery_scope.issues`。
检查范围是已识别的本地资源路径和已知退役名，不能代替全部语义审查。
字词重叠仅作提示。只有传入由项目上下文解析的 `--state-dir` 才统计本机观察，缺少观察记为未知。

用 `lifecycle.entries` 对照每个包的发布范围、入口摘要、必读和按需角色。必读槽位字节数反映选定配置重复投递正文的规模，实际调用量还取决于派发和模型行为。
`matching_groups` 和 `unmatched_groups` 是同份报告中 `tier4_live_reads.dispatch_observations.groups` 的零起始下标。只有同名、相同入口摘要的观测才计入当前版本。附件与环境需另行核对。
`unknown` 表示无匹配观测，`no_header_observed` 表示有派发但没观察到文件头，`observed_header` 仅证明观察到文件头。按模型、角色、版本与投递模式查看原组，不用路径提及推断实际使用。

维护者先查依赖、显式入口和强制绑定，再决定是否做消融。保留负例、盲评依据、逐项退步和用量。遇到模型、客户端或协议变更时按新版本分组复测。只有排除必要用途、核对替代路径、通过独立迁移题并准备回退后，才向负责人提议退役。评估脚本不会发布、降级或删除技能。

安装 `skillevaluator`、Codex 和 Claude Code 后可选跑 `scripts/eval-skill-compatibility.py`。
默认检查 PRD v5 的规划、验证和使用 `--changed-skill` 指定方法的角色。未绑定的方法按单包检查。
静态预测按角色单独物化目录，`catalog_count` 统计角色实际解析的方法，避免把整个共享源码目录算到每个角色。
静态预测单列，不能证明实际读取。

开发选择题默认展示名称和相对路径。用 `--catalog descriptions` 比较完整描述，
用 `--minimal` 生成只留名称或最小合同的对照。判分时保留同样参数并加 `--answers` 指定答案文件。
现有双语题包括 50 个选择输入与 28 个行为输入。比较目录时报告描述字节及题目需要但目录未提供的方法次数。
`--compare-root` 只给操作员做诊断。向模型分别提供单独的 `selection --root` 输出，在相同题目上检查误触、漏触和方法选错。
行为题在给定方法正文后考查决策。
交付题 v2 在两个检出中按同一版本分别物化，加入不带可选方法的空包对照。三组都受同一只读约束。
`templates.json` 记录安装文件摘要和读法，`prompts.json` 是双语输入。题目答案在被测项目外的 `suite.json`。
默认完整 PRD 5.2 把规划题交给 OA，省略独立计划评审题，20 个场景共 120 个输入。
轻量与 Issue 各保留 9 个实施和验证场景，共 54 个输入。省略项记录在 `suite.json`。
历史 5.1 用 `--controller zf-prd-v5.yaml`，21 个场景共 126 个输入。指定历史题集时保留原绑定。
准备不调用模型，不计作通过。
新题是开发与回归样本。发布前另留未见任务，按任务计算差异，避免重复计算双语样本。

## 核对交付与人工评审

阶段、OA 和投递表面脚本用 `--config`，交付题用 `--controller` 选择同名模板。
默认完整 PRD 5.2，也可指定 `zf-prd-light-v5.2.yaml` 或 `zf-issue-v5.2.yaml`。
Issue 实施角色为 `fix-lane-0`。OA 对照默认用 5.1 作基线，历史基线可用
`--baseline-config` 指向带有相应配置依赖的检出。查看 `plans` 了解 OA 是否负责规划。
OA 上下文按需可用。研究分支的风险分析角色和独立计划评审分别核算。

`eval-skill-stages.py` 对照共享和分阶段的任务声明，并在临时外部项目中将六个模板分别切换到多视角模式。
它对 25 个成员位置逐一构造六个阶段，对照 `full` 和 `phase-v2` 的正文、隔离、来源、账本和提示体积。
`eval-channel-skill-protocol.py --prepare-only` 另行生成真实回复合同格式的中英文去重与交叉评审对照输入。
用 `--candidate-policy phase-v1` 可对照旧策略。上述命令使用合成场景，实际业务质量需要另外的端到端回执。

可用 `--reviews reviews.json` 汇总独立评审完成并解盲后的配对样本。输入为 JSON 数组，每项包含
`id`、`reviewer`、事前确定的关键点 ID 列表 `points` 和冲突 ID 列表 `conflicts`，
以及 `arms.original` 与 `arms.candidate`。每组包含相对于清单目录的独立回执文件 `receipt` 及
`sha256`、所有成员独立发现的关键点列表 `independent`（保留重复）、识别的冲突 `detected`、
综合保留的关键点 `retained`、首次验收通过布尔值 `first_pass` 和返工次数 `rework`。
独立覆盖、重复率、冲突召回、综合遗漏按同一任务逐组计算。没有分母的比率为未知。
工具核对文件摘要和标签范围，标签是否符合源材料由独立评审负责。没有回执时 `outcomes` 为 null。

## 解读真实试验

真实运行仅限获准的隔离 Codex 评估。在相同参数上去掉 `--prepare-only`，显式指定
`--model`、`--reasoning-effort` 和足以覆盖全部试验的 `--max-provider-calls`，并使用新的输出目录。
本机须有匹配的 CLI、授权、Docker 镜像和可执行环境。其他提供方不能以 Codex 结果代替。
工具记录请求的模型与档位。真实模型身份、费用与不可见缓存需要提供方回执，不从入口字节估算。

用 `scripts/eval-skill-content.py --replay --output "$RUN"` 重核已执行的试验。
默认按归档版本选择 v1 或 v2 原题，使用自定义题包时提供相同的 `--suite`。保留 v1 旧题和回放约定。
`replay.json` 将决策、读取和总断言分开。读取只证明工具返回过目标文件头。
`paired` 分别对照原版与空包，列出补救、回退、双方正确、双方错误和未完成的题目。
读取证据缺失不能计入整体通过。超时和无用量的运行单列，档案缺失或被修改则拒绝回放。
不得仅凭公开题、短输入或重复验证减少就自动推广，也不能从这些结果推断完整交付成功率。

## 实测配对与首次交付

沿用 `scripts/eval-skill-stages.py --reviews reviews.json`。旧清单可回放。新的实测清单在每项增加
`project`、正整数 `repeat`、`input_sha256` 和预先登记的 `expected_skills`，按项目、任务 ID 和轮次配对。
开发场景用 `kind=discovery`，只比较读取。没有要求读取的方法时单列意外读取，不把空分母计作命中。
交付场景两组还要提供相同独立成员的 `independent_by_member`，每人每个点只记一次。
`unique_by_member` 只列一人提出的点。`loss_rate` 的分母是独立发现并集，空集时返回 null。
`final_coverage_gap` 的分母是所有预设点，旧字段 `synthesis_omission` 保持这一历史口径。

回执 JSON 的 `project`、`case`、`repeat`、`arm`、`input_sha256` 必须与清单一致。
`artifacts` 为名称到本地文件描述符（相对路径 `ref` 与 `sha256`）的映射。
两类均提供 `input` 和 `trace`。后者的 `reads` 逐条记录 `skill`、`body`、正文 `sha256`、
`exit_code` 和 `output`。成功读取且输出包含完整正文才计入，不能用索引曝光代替。
交付另需各 `member/<角色>`、`synthesis`、`verification`、`checks`、`log`。
`trace.subject`、`checks.subject` 和 `verification.file_sha` 应绑定同一提交或文件摘要。
核对 `checks.digest` 与日志、退出码、实施和验收 `scope_ok`、验收 `changes` 为空及 `answer` 首词 PASS。
回执绑定能检测混用和改动。采集者仍须核实来源、冻结输入和首次尝试，保留失败及缺失场次，
单独报告原生 Run 裁决。指标表中的首次通过不授予发布权限。

Light 写入角色使用本次派发的已验证目录。当前命令回执通过角色、事件 ID 和提交复核，
仅在有 `task-handoff` 前序时查询交接历史。用 `zf cost --operation <id> --json`
检查总量、缓存读取和扣除读取后的余量消耗。按同一工作负载的两部分历史用量之和规划总额，
预留独立验收和裁决空间。总量上限仍包含缓存读取。计量不完整时分类显示 null，未定价不能推算为免费。

## 从 Writer 自检到独立验收

取证与验收的原始规格见 `bound-writer-delivery-and-channel-acceptance.md`。
普通 Light 写入者完成必读项、提交改动并确认工作树干净后，使用简报给出的
`zf result deliver --operation ID --command '字面命令' --accept ID --summary '实际结论'`。
按冻结顺序逐个重复 `--command`，只对已核实的本地条件逐个指定 `--accept`。
无 `--submit` 只取证。显式追加后重新运行检查并调用原提交服务，返回 admitted 后不得重交。
命令在当前 Worker 权限内运行，须像手动执行一样先检查脚本和副作用。命令输出留存上限 64 KiB，
回执绑定执行身份、提交、合同和脱敏日志。遇到超时、非零、特殊证据或重做，排查后按简报走原草稿流程。
Verify 可读取完整草稿模板，将验证命令的 `--scratch` 换成 `--stdin`，
用带引号的 heredoc 提交实际完整 JSON。禁止借此绕过权限拒绝或替代缺失的验收证据。

对照评估在交付案例启用 `acceptance_transfer`。用 `acceptance_packet` 序列化综合的
`acceptance_criteria`，完整传入一次并绑定 `implementation_prompt` 及实际 `implementation_call`。
用 `implementation` 记录综合稿摘要、验收包摘要、ID 列表、模型回复及被测文件摘要，
与调用及测试记录交叉核对。评审者按 `acceptance_ids_by_point` 将保留点映射至明确预期的验收 ID。统计独立并集中
有对应条件且已送达的比例。待定项、仅列探针、正文提及均不得作为已确定行为计分。
送达只证明实际输入。补丁行为、独立验收和内核终态分别核实。

## 用历史开发任务评估发现范围

在有完整 Git 历史的独立开发检出运行。题目和验收依据固定在
`tests/fixtures/skill-loading/developer-history.json`。快照从每个修复的首个父提交导出，
按同一个基线叠加开发规则和技能。三组分别自动展示现有目录、五项核心方法和零项。
显式调用及磁盘文件仍可用。执行前检查当前 CLI 目录，换客户端需重新测量。

准备和评分均不调用模型。历史校准与实现验收使用本地 Docker 只读挂载的 Python 环境，
默认镜像 `mcr.microsoft.com/playwright:v1.62.0-noble`，禁用网络和拉取。使用独立 Linux
虚拟环境，安装开发与 Web 依赖，避免把当前检出以可编辑包安装进评测环境。
真实运行需要已登录的 Codex CLI 和可用的文件系统隔离。该步骤把题目和模型选读的历史代码交给提供方。
输出为本地私有证据，包含代码、回答和命令。每次使用新目录。

```bash
export PYTHONPATH="$PWD/src"
study=reports/developer-skill-trial
base=$(git rev-parse HEAD)
.venv/bin/python scripts/eval-developer-history.py --base "$base" --output "$study/plan"
.venv/bin/python scripts/eval-developer-history.py --base "$base" --calibrate --output "$study/controls"
# 核对十个旧版本均触发原始断言、修复版本通过。下面一条执行 90 次真实调用。
.venv/bin/python scripts/eval-developer-history.py --base "$base" --run --max-calls 90 --output "$study/run"
.venv/bin/python scripts/report-developer-history.py export "$study/run" --review "$study/review"
# 只交付 review.json 给评审者，按题目和评分依据为每个随机编号记录判定与理由。
.venv/bin/python scripts/report-developer-history.py score "$study/run" --review "$study/review" \
  --grades "$study/grades.json" > "$study/results.json"
```

可用 `--group implementation` 与 `--group analysis` 分批运行，预算分别为 30 和 60。
导出和评分时按同一顺序列出两个目录。评分文件是以随机编号为键的对象，每项如
`{"passed":false,"evidence":"遗漏授权与代次绑定"}`。评审者只核对分析题，实现题独立运行原始测试。
无有效回答的运行返回非零并留存回执。核对回执齐全后仍可评分，不挑选重试。
缺少完整三组时，对应题留在总表中，单列 `complete_triplets` 比较可比耗时与用量。
输入含缓存的重复前缀，未缓存输入另计。命令同时包含方法路径和成功返回的名称行
才记一次可观测读取，该指标会漏记其他读法。单次对照不能证明单项技能的因果效果。

## 单独测量方法增量

以下保留原有文本消融题的历史角色和输入，不能用来证明 5.2 的实际投递。
在有两个版本源码的开发检出中运行 `scripts/eval-skill-ablation.py`。先选历史版本和改动前的当前版本，
输出到不同的本地新目录。主实验覆盖开发目录、开发正文包、八个 Workflow 角色场景、三种独立发言、
固定发言综合和独立的 AGENTS.md。附加实验用 `--transfer` 另行冻结，测精确短答及自由综合。
方法对照固定取指定版本的完整原文。用 `--blind-candidate yoke/zf-channel-quick-change/SKILL.md`
仅比较三种独立发言，D 取候选盲答片段。另加 `--challenge` 换用迁移题，每轮各 12 次。
用 `scripts/eval-skill-stages.py` 核对实际投递摘要与候选文本，避免把原文长度当作实际提示词长度。

```bash
study=reports/method-eval-main
python scripts/eval-skill-ablation.py prepare "$study" --old 5d8bff1c --current 40d5269e --repeats 3
# 人工核对输入、模型、费用上限，设置 SHA 为 prepare 打印的计划摘要
python scripts/eval-skill-ablation.py run "$study" --plan-sha "$SHA" --max-provider-calls 180
python scripts/eval-skill-ablation.py review "$study" --plan-sha "$SHA" > "$study/blind.json"
# 仅填写各回答命中的 points 编号数组，从 1 开始，避免向评审展示原计划和调用日志
python scripts/eval-skill-ablation.py score "$study" --plan-sha "$SHA" --labels "$study/blind.json" > "$study/scores.json"
```

只有 `run` 通过已登录的本机 Codex CLI 发起真实模型调用，默认预算为零。先确认允许传输方法和题目。
用单个进程续跑同一计划，仅补缺失调用，禁止挑选重试。无效回复、工具调用、失败和超时均计入分母。
主实验每轮 60 次，附加实验每轮 16 次。计划摘要和调用摘要用于发现改动，不能替代独立审计。
按 `paired` 分开查看公开题、新题、同题胜负及持平。目录基线保留名称，历史目录包含当时的可见集合。
自研正文包只能估计整包效应。角色只替换目标方法，未模拟真实路由。AGENTS.md 固定受管协议，只替换人工段。
按 `panels` 查看每轮观点并集、仅一人提及的点和重复比例。综合使用固定来源，独立测量。语言改写和同次调用内的题目有关联，
不可将题量当成独立样本量。用量取自 CLI，包含固定开销与缓存。真实工作流首次交付仍需另做端到端验证。

## 单项消融与独立验收

见单项方法与讨论人数验收（`independent-acceptance-and-panel-size.md`）。沿用前节工具、计划摘要和预算约束。用下列参数替换历史对照的 `--old`，同一轮次内固定 `--current`、`--seed`、`--repeats`、`--model`。为每套题单独建目录。候选目录使用 `$CANDIDATE/yoke/<名称>/SKILL.md`，旧候选的 `skills/` 路径仍可读取。版本二自动评分，直接执行 `score`，不需要 `review` 或标签文件。

| prepare 参数 | 每轮调用数 | 比较范围 |
| --- | ---: | --- |
| `--study individual --candidate-root "$CANDIDATE"` | 31 | 开发侧 12 个方法各自有无，五项另加短稿，普通会话单独测受管协议 |
| `--study transfer-individual --candidate-root "$CANDIDATE"` | 15 | 五项自研方法的复测 |
| `--study verification` | 10 | Verify 角色与清单各移除一项，Judge 单独测，开放造例四组 |
| `--study verify-recheck --candidate-root "$CANDIDATE"` | 4 | 固定 Verify 角色重测完整和候选清单 |
| `--study members` | 3 | 三个 quick-change 视角分别生成独立测试 |
| `--study synthesis --members "$MEMBERS" --members-sha "$MEMBERS_SHA"` | 7 | 读取完成的 members 目录和计划摘要，复用同轮原文，逐组合独立综合 |

用 `decisions` 核对具体错因，用 `paired` 区分本地规则、决策和裁决。单项无方法组只移除该方法，Verify 证据判断固定另一项。
开放题只解析限定域数据，检查预期是否符合正确实现及能否识别错误实现。错误预期、不在来源的综合条件和遗漏分别报告。模型不执行代码，结果不代表真实 Workflow 完成。
`probes` 中组合成本含所选成员和一次综合。成员输入按组合复用，不能把各组合成本相加当作账单。
`advice` 只用于相近低风险任务的人工选组。三轮内任一轮不能保留全员覆盖和综合结果、证据不足或任务风险高时保留全员。生产成员、权限与回放均不随此报告改变。
角色简报对同名 Skill 仅展示一次。优先保留角色顺序，随后列出传递依赖，必读和按需规则仍由锁定的绑定决定。

## 分开测量自研、主对话和工作流

逐项消融规格（`skill-margins.md`）规定了三层边界。先用 `python scripts/skill_margin_context.py` 查看本仓库的建议目录和主对话实际组装情况。用 `python scripts/probe-codex-skill-catalog.py --base HEAD --arm current --hide zf-cr` 在临时项目中核对单项隐藏。两步都不调用模型。

选择下表的一行，在有开发依赖的干净检出中执行。每组使用一个新目录。`prepare` 打印计划摘要与调用数。只有 `run` 会使用当前 Codex 凭据发起模型请求。示例中的上限适用于自研必选题。

```bash
export PYTHONPATH="$PWD/src"
folder="reports/skill-margins/$(date -u +%Y%m%dT%H%M%SZ)-developer-best"
plan=$(python scripts/eval-skill-margins.py prepare "$folder" --scope developer --best-choice --base HEAD)
printf '%s\n' "$plan"
read -r sha count unit <<< "$plan"
python scripts/eval-skill-margins.py run "$folder" --plan-sha "$sha" --max-calls 96 --workers 3
python scripts/eval-skill-margins.py score "$folder" --plan-sha "$sha" > "$folder/results.json"
```

| prepare 选项 | 默认调用数 | 固定条件和变化 |
| --- | ---: | --- |
| `--scope developer` | 96 | 保留仓库规则，16 个方法分别有无正文。无依据允许回答 unknown |
| `--scope developer --best-choice` | 96 | 只调整选项题作答要求。强制选择最合适的一项，旧短答仍可弃答 |
| `--scope discovery` | 72 | 12 个可发现方法逐项隐藏，16 个包仍在磁盘。每项独立跑中文适用、英文边界、中文无关三对单题 |
| `--scope main --best-choice` | 42 | 固定权限和其他段落，每次只移除实际提示中的一段。含一种文档方法、五类动作和一段登记规则 |
| `--scope main-contract` | 36 | 同一组上下文中六段有精确字段或格式的说明，去掉选项做短答 |
| `--scope workflow --best-choice` | 114 | 三个 5.2 模板按角色分组，保留角色指令和技能索引，逐项对照有无正文。相同绑定的并行通道取一个代表 |
| `--scope workflow-contract` | 42 | 完整 PRD 已覆盖全部方法，选其中七种有明确协议值的方法各测一个角色 |
| `--scope supporting --best-choice` | 72 | 逐项对照 12 个其他入口和历史兼容方法。对照组不提供方法，实验组给出该版本的完整 SKILL.md |
| `--scope supporting-description --best-choice` | 72 | 同一套题，对照组只给名称和描述，实验组给出相同的完整 SKILL.md |

各组默认三轮。目录组的三轮是不同问题。其他组用中英文配对并打乱顺序。同一规则的翻译和重复采样相关，不能按独立业务任务计数。正文作为只读参考提供，模型不能借此改变权限。主对话使用构造的场景，工作流使用真实绑定，未执行产品任务。

按每个 `topics` 条目分别查看适用决策、无关请求、协议短答和旧题。统计分母为 `total - unknown`，其中 `unknown` 表示缺失可判定配对。模型主动弃答另记在 `bare_abstained` 或 `full_abstained`，从弃答转为正确与纠正错误分别统计。缺少工具名的旧回执仅在独立敏感性分析中假设为 Shell 读取。有目录条目不保证发生读取，命令未返回文件头也不能排除查阅。核对 `matched_usage` 时区分总输入、缓存和延迟，未提供费用时保留空值。

保留计划、客户端版本、回执、计划摘要和结果以供离线复算。检查失败先定位输入、工具和版本差异，在新目录做配对复测，保留原始失败。用上一节的 `--study verification` 补测 Verify、Judge 裁决和开放造例。该试验中的通用清单单独对照，不能据此推断工作流默认加载了清单。

### 评估单个方法能否退出

先在可信的 Git 版本执行 `python scripts/eval-skill-exit.py --base HEAD`。它在临时目录导出该版本的代码和方法，读取当前检出的[题集](../../../tests/fixtures/skill-loading/margins-supporting.json)确定评估范围。逐个移走包及其发布项后比较七份配置、Channel、通用控制器、两份旧配置的相关角色及三类项目适配方案，再恢复原包。旧配置只检查入选方法。每项另建一个显式绑定的示例阶段，测试移除前、移除时和恢复后的回放。命令不请求模型，不扫描用户项目。回放被阻断只说明已有该绑定时的后果。

再按上表两种 `supporting` 选项分别准备，固定相同的提交、模型、轮数和随机种子。用 `--topic zf-harness-design-handoff` 可只准备该方法，重复指定可加入多项。每项每轮两次调用。题目包含中英文适用、边界、无关选择题和协议短答。短答不得出现在同组题目或选项中。发现提示泄漏时保留原始回执，修订题目，在新目录重测受影响的完整配对。

检查 `changed` 中的角色缺失、适配建议及告警，另查受控修复、人工命令等条件入口。结合版本一致的真实读取和任务结果再决定去留。协议短答只能反映在给定材料中查找约定的能力。普通模板未命中、短题打平和没有可用历史记录均不足以单独支持删除。

## 精简正文的交付对照

精简技能交付试验（`skill-delivery-trial.md`）比较原版、短稿和无目标方法。候选正文保存在 `tests/fixtures/skill-loading/lean/`，组装时沿用原名称、描述和绑定信息。不会安装或替换仓库中的包。对照组始终保留仓库规则。开发组通过任务直接提供目标正文，两种有方法的组均提供相同的参考文件，空白组不提供方法及其附件。三组都没有隐式目录。

以包含历史提交的检出、隔离的 Python 环境和本地已有 Docker 镜像为前提。在仓库根执行。准备步骤不请求模型。默认 12 个实施任务、7 个评审任务，三组共 57 次调用。可在 `prepare` 添加可重复的 `--case bug-6` 只复测指定任务，每项仍含三组。

```bash
export PYTHONPATH="$PWD/src"
folder="reports/delivery-$(date -u +%Y%m%dT%H%M%SZ)"
image=$(docker image inspect mcr.microsoft.com/playwright:v1.62.0-noble --format '{{.Id}}')
plan=$(python scripts/eval-skill-delivery.py prepare "$folder" --image "$image" --base HEAD)
read -r sig count unit <<< "$plan"
python scripts/eval-skill-delivery.py calibrate "$folder" --plan-sha "$sig"
python scripts/eval-skill-delivery.py run "$folder" --plan-sha "$sig" --max-calls 57
python scripts/skill_delivery_recheck.py "$folder" --plan-sha "$sig" --controls
python scripts/skill_delivery_recheck.py "$folder" --plan-sha "$sig"
python scripts/eval-skill-delivery.py review "$folder" --plan-sha "$sig" > "$folder/review.json"
python scripts/eval-skill-delivery.py score "$folder" --plan-sha "$sig" --grades "$folder/grades.json"
```

校准要看到修复前原断言失败、修复后通过，再执行 `run`。容器禁网，验收时仅从模型工作区移交源码，以冻结的历史测试覆盖测试输入。额外的 `skill_delivery_recheck.py` 在另一份快照上执行整份测试文件，保留测试子进程的依赖及 Git 钩子执行环境。检查两类回执和测试数。即使目标断言通过，整文件新增失败仍须单独定位。

评审时仅交付 `review.json`。用同一 `packet_sha` 和随机编号生成 `grades.json`，每个 `items` 值包含布尔 `passed` 和非空 `evidence`。只有编码任务时可省略评分文件。评分先校验调用、来源与测试，再分组报告通过、失败和未知。对耗时和用量使用三组都有结论的任务。超时、快照缺失或验收环境问题要保留原记录，在新目录对受影响的三组一起重测。第二版执行器将历史 `.gitignore` 一并恢复，避免把测试生成的运行时锁当作候选源码。

主对话与工作流用 `python scripts/eval-lean-contexts.py prepare "$folder"` 独立准备。另选新目录，使用同样的计划摘要传递方式执行该脚本的 `run` 与 `score`，无需人工标签。默认 54 次包括简化讨论上下文、Verify、Judge 与开放造例。使用 `--turn-context` 经实际计划讨论和对话构建函数只测主对话，共 27 次。再加 `--revised` 评估第二版短稿和新增迁移题，共 45 次。使用 `--turn-context --revised --typed` 对同一组题复测第三版，仅补交接字段类型。涉及 `verification` 时核对单条命令字符串，数组在转为任务契约时会变成带方括号的文本。生产解析器只检查方案或参数，未执行通道创建、任务发布或工作流交付。测试完整动作结构时还要核对用户授权和业务字段，字段短答不能替代整体验收。

第三版固定后，在新目录加上 `--holdout` 只测不同模板模式和两条验收条件，共 18 次。报告时单列这两题，避免把改稿用的样本算作独立验证。开发组如有 `module-results`，评分还会核对每份提交的来源、测试、镜像和执行器绑定。查看每项的 `module` 及其测试摘要，目标断言的 `passed` 单独保留。


## 审计当前工作区

审计规格（`harness-prompt-skill-audit.md`）将开发入口、主对话与角色正文分开。用改动前的提交设置 `BASE`。准备和评分仅本地执行。中间的 `run` 会请求真实模型，每组重复三次，可先核对冻结的计划和调用数。

```bash
export PYTHONPATH="$PWD/src"
folder="reports/audit-$(date -u +%Y%m%dT%H%M%SZ)"
plan=$(python scripts/eval-lean-contexts.py prepare "$folder" --base "${BASE:?}" --audit)
read -r sig calls unit <<< "$plan"
python scripts/eval-lean-contexts.py run "$folder" --plan-sha "$sig" --max-calls "$calls"
python scripts/eval-lean-contexts.py score "$folder" --plan-sha "$sig" > "$folder/score.json"
```

全套 102 次。用 `--audit roles` 复测两个角色，共 45 次。用 `--audit judge` 单测终审及其完整通过与拒绝对象，共 27 次。主对话在同一真实构建上下文切换完整与实际投递说明，角色使用同一索引分别加旧版、当前或空正文。控制器必须与基线一致。目录选择以名字、旧描述、新描述分别测试，与真实客户端目录探针分开解读。规则题拼接共享入口和 Claude 开发规则，不能从中推算客户端每轮的固定开销。

查看 `paired_changes`。同一轮的编号对应同一道题，开放造例按具体缺陷标识对比。传输缺失排除整组，格式无效按失败计。Judge 完整对象经过运行时结构、主证据与逐行引用检查，并另核对选定目标、已准入豁免和外部提供方状态。模拟题不提交产品事件。

开发正文另用上节 `eval-skill-delivery.py prepare` 命令，加 `--checkout-candidate --case feature-1` 并传入改动前的 `--base`。只选目标方法确有改动的任务，三组分别使用基线正文、当前正文和无目标正文。附件与规则固定在基线。评审第六、七题保留给未参与改稿的迁移验证。各题首次用于改稿后即转为回归题。
