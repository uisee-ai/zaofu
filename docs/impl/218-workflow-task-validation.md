# 218 实施验证记录

## OA 读取中间证据后调整 Task Verify 分工

同一份数独 PRD、Git 起点和预算下，第四轮 `workflow-f86fe56115bb6be1` 提供对照。OA 写出四个工作单元，但 `evt-7cbef7f14bd0` 记录 `applied=false`，WRC 没有调用额外 Reader。该轮最终成功交付，独立实玩 28/28。仅用终态或工作单元数量无法证明 OA 改变了调度。[第四轮原生回执](218-sudoku-judge-handoff-trial.json)

新试验在 Proposal 中注册可选的 `product-scan` 和 `tech-scan`，并给出选择原则。跨切片共享一种表示时，OA 应为单个主验证者无法独立确认的接口义务选择专员。OA 在 `pre_impl` 读取已准入 Task Map 的本地验收范围。具体任务、人数、问题和证据接收者等到这个检查点才确定。WRC 校验角色、任务代、合同版本和目标提交。额外意见必须进入独立主验证者的必读输入，审计再核对其已签封读取账本中的来源摘要和 provider 回执。[试验入口](../../scripts/qualify-218-unattended.py) · [因果链审计](../../scripts/audit-218-oa-verify-team.py)

第一次准备在 Proposal 校验终止，耗用 184,587 个 OA token。图检查器误将按名调用、只返回意见的 Reader 当作必须推进全局流程的阶段，给出四项阻塞。修复后以原候选重放得到零项阻塞。独立样本 `workflow-23e1b8cb2927a836` 于 09:41:38 UTC 使用干净起点正式准入，引擎 `bd00eecf`，OA 准备用量 165,312 token。本次补充验收沿用原有两名 Candidate Verify、独立 Judge 和最终实玩要求。

首个正式 Run 的独立 Plan Critic 回执为 `evt-2c1a9db154ef`。OA 读取五项任务本地验收条件，为 `TASK-MOVES` 选一名主验证者，为 `TASK-STATUS` 增加一名技术 Reader。WRC 接纳该分工后发布全局 `plan.approved`。实际派发时，运行时把子调用误作第二个根任务，取消技术 Reader，软件程序进入阻塞，主验证者没有收到意见。修复 `a267b27e` 保留 Run 的根身份，并让已取消的派发带着可追溯的原因进入 OA 修正。由同一个原始 Git 起点启动复验 `workflow-36b50152e2c519e7`，于 10:27:51 UTC 准入。[分工、派发与读取回执](218-oa-verify-team-trial.json)

第二个正式 Run 中，OA 的绑定决策 `evt-173e422a7b44` 为 `STATUS` 增派 `tech-scan`。WRC 实际派发 `evt-c75a3d67a709`，Reader 提交 `evt-5c109fd0db83`，指出对称初盘可能掩盖行列转置。报告没有提供证据引用，严格证据门记录 `evt-cec3109a0621`。汇总回执又缺少任务代所绑定 Plan 包的 ID、路径与摘要，内核拒收 `evt-8d07ea06d6f5`。主验证者收到的合格意见数为零。[该轮的 Reader 与汇总回执](218-oa-verify-team-trial.json)

修复 `09fce956` 在派发时给 Reader 和汇总操作绑定同一份已准入的 Plan 包。Reader 可以在原调用补交证据，主验证者只接收成功汇总明确返回的子回执。对旧现场只读重放，原始回执产生三项过期错误，使用原任务代的冻结身份后为零，替换摘要仍会被拒。第三个独立 Run `workflow-4d6805213957bde8` 于 11:22:00 UTC 准入，OA 准备消耗 217,595 token。

第三次实测的独立 Plan Critic 回执为 `evt-939e3d3cec66`。OA 读取 `MOVES` 的三项及 `STATUS` 的两项任务验收条件，保留 `MOVES` 单人验证，为 `STATUS` 选定棋盘契约兼容性复核。WRC 采用分工 `evt-0eff3af07ccd`，派发 `tech-scan` `evt-1f3112164519`。Reader 提交十条引用 `evt-5529c943caab`，汇总通过 `evt-9956b1986ac2`。独立验证者 `verify-lane-1` 在提交 `370c7114d37e` 上读取 9,370 字节的完整意见，随后通过七项合同测试和 36 次独立进程探测并签署 `evt-3dd2f1066a35`。三次正式实测中首次取得这条完整链路。[签封读取账本与回执摘要](218-oa-verify-team-trial.json)

同一 Run 的 `moves` 里程碑通过了原始报告校验，却额外产生通用汇总失败 `evt-470867424124`。Reader 在三项断言引用原始 smoke 回执，通用门控只读外层报告。修复 `c71cb633` 在验收范围、任务代、目标和角色一致时识别签封报告逐项引用的原始凭证。用现场 `evt-36f93defcca3` 只读重放后识别出同一份 smoke 回执，删除某项断言的引用或更改目标仍会报缺。此修复在独立 worktree 验证，此次真实 Run 使用的引擎为 `09fce956`。

第三次实测中，两名 Candidate Verify 和 Discovery 都通过了冻结候选 `3c9a50c72fed`，Judge 确认六项产品声明和 21 项产品测试。12:31:56 UTC，Judge 给出 `blocked`（`evt-4545c5dcfde3`），闭合门登记 `evt-9b0894acd584`。Judge 的实际输入中有零份组队原件。内核续派了同一个候选冻结，Judge 索引把续派事件与最初的冻结当作不同来源，两份任务签署结果随之漏交。此前的索引也未绑定 OA 的决定及专员意见。这次保留组队通过与交付阻塞两项结果。

修复 `702f5aa6` 接受内核确认属于同一次冻结的续派，向 Judge 提供与已冻结任务、实际分工和主验证者签收回执匹配的原件。用第三轮账本的独立副本重建真实 Judge 入口，六份原件均进入必读清单并能通过工件 API 读取，分别为 OA 的签署决定、执行计划、检查点范围、两份 Task Verify 和一份专员意见。第四次正式试验 `workflow-fd0fc16d799e6c23` 于 12:47:49 UTC 准入（`evt-7113f8ca23c7`），准备使用 134,297 token。这轮明确检查点以独立 Plan Critic 已签署的包为输入，另记全局 `plan.approved` 的实际时间。Git 起点、PRD、模型与预算沿用对照。验收从 Judge 自己的读取账本核对每份原件，最终要求同一候选的正式裁决、唯一交付和独立实玩。涵盖工作流组队、续派、签封读取和 Judge 的 554 项回归全部通过，仓库的 53 项合并前检查也通过。[四次正式试验和计量](218-oa-verify-team-trial.json)

第四次正式数独试验 `workflow-fd0fc16d799e6c23` 从准入到成功终态用时 **82 分 43 秒**。独立 Plan Critic 签署 `evt-6c6f1095968e`，OA 在阻塞检查点读取 `T-MOVES` 的五项与 `T-STATUS` 的两项任务验收条件。OA 签署决定，WRC 采用 `evt-046ce48deff3`，随后发布全局 Plan 批准 `evt-d2ca925ee317` 并开始实现。第三次只给消费者增加意见，本次为棋盘协议的生产方与消费方各选一次 `tech-scan`。同一席位繁忙时第二次调用进入队列 `evt-78617e9c4ad0`，席位释放后自动派发 `evt-9443add1d673`。

| 任务与冻结的实现提交 | 独立专员结果 | 正式签收 |
| --- | --- | --- |
| `T-MOVES` · `95b083dd90cf` | 生产方协议，14 条证据引用，`evt-1c119c0cc2e5` | `verify-lane-0` 完整读取原件后通过，`evt-a522760eab43` |
| `T-STATUS` · `c157265c2117` | 消费方协议，12 条证据引用，`evt-ad67ecd3d0e6` | `verify-lane-1` 完整读取原件后通过，`evt-4f65e157b5bb` |

两个里程碑共七项阶段断言通过，此次通用门控遗漏的原始证据为零。两名 Candidate Verify 和 Discovery 在同一冻结提交 `25aeabb6c6e3` 通过。最终 Judge 的签封账本完整覆盖 **7/7** 份组队原件。Judge `evt-4ba63a2f3466` 确认三个必需用户旅程和九项断言，包含实际跨进程完整对局。14:10:31 UTC 唯一交付 `evt-e075bc8f695e`，14:10:32 UTC 唯一成功终态 `evt-d3281b0521d7`。候选与落地合并提交 `f9d7cfc0ae99` 的 Git 文件树相同。两个提交分别在全新断网容器中实玩 **28/28**，随附测试 **24/24**，另用两个新容器检查同一份真实输出，均返回 `playing`。

本次 OA 实际使用 `gpt-6-astra/high`，其余角色使用 `gpt-6.1-sol/high`。准入后的人工控制请求为零。准备与 Run 合计 **22,303,861** token，其中原生执行 22,169,564，含 20,097,152 缓存读取 token。四个正式试验连同一次被拒准备合计 63,656,162 token，历史影子对照单列。账本缺少费率。专项共四次正式准入，两次取得匹配的全部任务签收，一次同时完成交付与独立实玩。Parcel 和跨项目矩阵沿用原计数。[逐次验收、完整读取页与计量](218-oa-verify-team-trial.json)

## 无人值守修复与验收

已批准的软件程序可以从 `workflow.product_milestone_policy` 冻结最少里程碑数、必需名称、指定切片的依赖独立性，以及一次技术复核授权。Plan 预检与正式准入使用同一套规则。每个阶段的必验条件由本任务已注册的滚动命令双向引用。最终候选和人工验收保留自己的归属。一般 PRD 可以沿用原合同。

一次技术复核需要原生 Reader 执行失败回执。当前支持的故障是同一尝试的读取能力尚未绑定。Reader 应在唯一类别 `artifact_read_binding_unavailable` 的 finding 中引用内核拒读事件。WRC 在原生结算后重新核对原卷宗、主机绑定、预算、当前 Plan 和目标提交，再决定是否签发一次复核。业务反例、缺少业务证据、无可核实修复证据的格式失败继续留在原有决策入口。技术复核产生新的独立判词。

在独立 Git 仓库中，旧版本于分支更新后、回执写入前退出，恢复得到 `candidate_head_cas_mismatch`，集成回执为零。修复后在更新前、更新后、原操作结算后、集成事件发布后分别终止进程。每次重启都经正常 Task Pipeline 入口恢复到同一操作，分支更新、集成回执、`candidate.updated` 各一次。另一个用例在工作停止时从外部改变分支，恢复拒绝覆盖该提交。这些试验使用真实 Git 和进程退出，独立于数独的 provider 运行。[进程中断证据](218-integration-ack-proof.json)

历史回放中，Parcel 的正式 Plan 有零个产品里程碑。首轮数独准确返回四项未绑定的阶段条件，还发现两个切片之间存在任务依赖。第二轮数独通过，`AC-FINAL` 仍归 Candidate Verify。三个样本的正式派发次数均为零。[逐项回放记录](218-milestone-plan-replay.json)

在最终交付边界，另用真实 Git 和原生 ShipService 在子进程中写目标分支与最终标签。若 `ship.completed` 已落账、`run.delivery.settled` 尚未写入，恢复两次得到原操作的唯一结算和成功终态。若进程在 Git 生效后、`ship.completed` 落账前退出，恢复记录一次 `effect_state=unknown`，成功终态为 0。两种情况下目标分支均只有 1 个新提交、1 个最终标签。这两项实验使用隔离的已验收输入夹具，真实 PRD 的自然调度另行计量。[最终交付与集成中断回执](218-integration-ack-proof.json)

真实无人值守试验使用 `scripts/qualify-218-unattended.py` 和同一数独 Git 起点。启动前固定总计 3,000 万 token 和 2 小时，其中 OA 预留 50 万 token、5 分钟，原生 Run 使用 2,950 万 token、115 分钟。OA 的实际用量从对应的原生 provider 会话读取。检查已批准的摘要、全部角色及辅助模型后，启动器通过受控入口提交一次。最终验收用交付提交在独立环境实玩。[当轮原生回执与计量](218-sudoku-unattended-trial.json)

### 首轮无人值守交付

引擎 `6beda9cc` 的 `workflow-cb57fb6d84f4bca9` 于 03:22:12 UTC 准入，04:23:16 UTC 成功终止。准入前有两次准备失败。第一次缺少版本化 Skill 的查找路径，模型用量为 0。第二次修改了受版本控制的配置，被干净基线检查拒绝，OA 使用 176,866 token。两次均未派发产品 Run。修复后从原始提交 `153bedeffe35` 准入，人工提示、手动重派、现场热修及临时提额均为 0。

| 现场验收 | 原生结果 |
| --- | --- |
| 正式 Plan 与阶段证据 | 两个独立任务，`moves` 的 5 项与 `status` 的 2 项阶段断言全部通过。最终候选专属的 `AC-S-GUIDE`、`AC-S-PLAYTHROUGH` 也通过，两名 Candidate Verify 合计覆盖当轮 Task Map 全部 9 项。 |
| 自然并发 | `status` Verify 03:51:47 启动（`evt-ad5a7cc8e3c4`），`moves` Reader 03:56:26 通过（`evt-7d0a1960f3d6`），`status` 03:57:12 才集成（`evt-c67862d9a51d`）。原生操作、尝试及任务代可溯源。 |
| 交付与独立实玩 | 两名 Candidate Verify、Discovery 和 Judge 在 `94f78ec2d8b1` 全部通过。唯一交付 `evt-e06eaabd0f69`、唯一成功终态 `evt-3323bb53379b`。候选与实际落地的合并提交 `870488c58790` 的 Git 文件树相同。两次分别独立检出并断网实玩，各通过 28/28，随附测试 27/27，另外用两个新容器对相同棋盘重复校验，均返回 `playing`。 |
| 计量与恢复 | 准入到终态 61 分 04 秒。准入前 OA 145,421 token，原生运行 18,908,347 token，合计 19,053,768 token，费率缺失。Reader 技术复核 0 次。内核对同一候选冻结发出 1 次续派通知，只有一组最终验收和一次交付。 |

此前有监工一轮的九项行为可在本次交付的走子、拒绝、状态、续玩和两份使用说明中找到对应证据。两个状态共用本轮的 `AC-S-STATE`，文档归最终 Candidate Verify。保留评审稿中固定“阶段 9/9”的口径，本轮实际为阶段 7/7、最终专属 2/2。[逐项映射、模型与原生回执](218-sudoku-unattended-trial.json)

### Git 恢复修复版揭示的阶段归属缺陷

引擎 `dd8c3a18` 的无人值守 Run `workflow-b94425a40eb2fb09` 从相同 PRD 和起点运行。04:48:53 UTC 自动批准的 Plan 把 `J-PLAYTHROUGH` 放在 `status` 里程碑，同时把关联的两个任务条件分给最终验收。05:03:38 集成 `status` 后，Reader 固定在仅含 `check.py` 的 `666b03a8563b`。5 秒后 `moves` 集成，产生包含两个入口的 `6701cd4e35ae`。05:07:10，`status` 的三项本地断言通过、两个完整通关断言阻塞，回执为 `evt-3f0fcd6cc0ea`。另一里程碑四项均已通过。WRC 将具体阻塞交给 Run Manager。阶段证据不足不能触发“读取能力已恢复”的技术复核。06:19:48 UTC，预设时限触发原生阻塞终态 `evt-f150684b0ed0`，交付回执为 0。总用量含 OA 为 14,227,265 token，人工介入为 0。[本轮独立判词与原生事件](218-sudoku-final-runtime-trial.json)

补充的 Plan 准入把每个必验里程碑断言关联到实际 Task Map 条件。ID 不同时，Planner 用 `acceptance_refs` 声明任务和条件。需要组装产品的必验旅程可使用 `verification_owner=candidate_verify`，保留最终 Reader 并离开阶段列表。正式提交与预检共用校验。回放中，两个先前可运行的正式 Plan 继续通过，本轮错误 Plan 会在 Impl 前被拒。给原 Plan 补齐显式映射后，诊断准确定位两项越过阶段的断言。在内存副本中将该旅程归到最终候选，全部九项产品断言得以保留。111 项定向回归和 53 项仓库哨兵通过。[三个封存 Plan 的逐项重放](218-milestone-plan-replay.json)

### 阶段修复复验与最终 Judge 缺证

第三轮 `workflow-f291c331f1930c25` 使用 `d60fd02e`。Plan Critic 在第一稿指出四项决策未登记，Planner 自行修正，05:58:40 UTC 自动批准。06:11:05，`status` 集成到仅有 `check.py` 的 `5919b3c3`。24.4 秒后才集成 `moves`。与上一轮相同的提交顺序再次自然出现，本轮 `status` 的 3/3 和 `moves` 的 4/4 分别在自己的目标通过。后续两名 Candidate Verify 和 Discovery 在 `f8b87b95` 通过，覆盖两个最终专属条件和全部九项产品条件，随附测试 23 项通过。

06:42:16 UTC，Judge 在 `evt-2d8721f29010` 明确认可九项产品条件，但指出正式 Plan 还要求读取独立里程碑判词和原始集成 smoke。其卷宗缺少这六份原件，因而阻塞。预设时限于 07:10:37 UTC 触发原生终态 `evt-1caae5346869`。本轮交付 0，人工介入 0，含 OA 共 22,851,779 token，406 条用量无费率。[第三轮正式判词与时间线](218-sudoku-stage-scope-trial.json)

修复 `86624b72` 从最终冻结候选反查同一 Run 的已就绪里程碑交接，逐一绑定其实际提交、集成回执、原始 smoke 和独立 Reader 准入结果。Judge 的必读清单得到原件，产品条件沿用最终候选的合格证据。用第三轮账本副本重建卷宗，旧清单能读 0/6，新清单必读且实际取到 6/6。替换任务代、替换提交、缺失冻结回执、迟到交接、游离 Reader 请求和摘要损坏六种情况均被拦截。31 项阶段与卷宗回归、74 项最终准入、读取账本及仓库哨兵通过。[原件、阶段提交与六个反例](218-judge-milestone-handoff.json)

后续一次 OA 准备在准入前被拒绝。引擎 `86624b72` 的软件程序提示写了“source ref”，嵌入的数据又使用 v1 的输出版本。OA 返回额外的顶层 `source_ref`，原有严格准入拒绝了它。本次使用 141,686 个 OA token，业务派发 0 次。`fc87a62e` 从准入表生成允许字段，明确 `requirement_ref` 和 PRD 来源的作用，并发送 v2 版本。18 项准备与纠错回归通过。

### 第四轮无人值守实测

修复版 `fc87a62e` 的 Run `workflow-f86fe56115bb6be1` 于 07:12:51 UTC 准入。第一稿因决策登记不完整被独立 Critic 拒绝，自动重规划后在 07:53:04 取得准入 `evt-2abd74b6027b`。两个任务独立进入 Impl。本轮正式 Plan 包含走子 4 项阶段断言、状态 2 项阶段断言、1 项最终专属通关条件。两个阶段分别在 `6da05a98` 和 `6daecbc1` 取得 4/4、2/2 的独立通过判词。第一位阶段 Reader 已启动时另一任务仍待集成，正式通过时间在另一任务集成之后。首轮单独记录了更严格的自然顺序。

两名 Candidate Verify 和 Discovery 在冻结候选 `6daecbc1` 全部通过。08:28:20 UTC 建立的最终卷宗 `evt-a0fe8d208e81` 把两份阶段判词、两份集成回执和两份原始 smoke 列为必读。Judge 封存的读取账本有 7 次匹配读取，覆盖 6 份原件的全部字节，全部有 provider 会话观察。Judge 在 `evt-76c1e9642a89` 明确确认正式里程碑要求已满足，七项必验产品条件全部关闭，无豁免。08:33:48 UTC，ShipService 将候选落地为 `fa0dfc30384d`。交付结算 `evt-8d226782f3b2` 和成功终态 `evt-816582864e91` 各一次。[阶段、读取账本和最终判词](218-sudoku-judge-handoff-trial.json)

候选与实际落地提交的 Git 树相同。两个提交各自在干净断网容器中通过相同的 28/28 项实玩检查。落地提交的 23 项单元测试全部通过，两个独立进程读取同一棋盘均得到 `playing`。单独统计测试数时，额外探针初次漏挂可写临时目录，测试报告无法创建临时文件。依照固定实玩环境挂载 64 MiB `/tmp` 后复验通过。准入到终态耗时 1 小时 20 分 57 秒，主动提示、人工重派、热修、临时提额及阶段 Reader 重试均为 0。原生用量 22,452,403 token，加准备阶段 OA 的 232,978，共 22,685,381。381 条原生计量均无费率。[落地标签、两次实玩与测试统计](218-sudoku-judge-handoff-trial.json)

这组试验用同一 PRD 和 Git 起点，共 4 次 Run 准入，其中 2 次交付并通过独立实玩，2 次以阻塞终止。四轮使用不同修复版本，合计 78,818,193 token。另有 3 次仅准备、未准入的尝试，合计 318,552 token。全组合计 79,136,745，美元金额未知。原评审表中的“阶段 9/9”仅在历史有监工运行观察到。本轮阶段 6/6、最终专属 1/1，逐行为映射保存在记录中。正式 Parcel 为启动 1/6、合格 0/6；T14 跨项目 12 次对照待验。[各轮与推广矩阵](218-prd-qualification-matrix.json)

任务、依赖与状态见[实施账本](../../tasks/2026-11-29-1210-218-run-workflows.md)。各项证据区分现行基线、隔离回归和真实产品交付。

## T01 · v5 与旧合同基线

2026-11-29 在源码 `e8092c96 test: qualify task-scoped Impl tutorial loading against real handoff outcomes` 上执行以下独立临时状态的回归，退出码 0，62 项通过。覆盖 v5 任务并发、旧任务清单、候选接力和重启，以及通用模板和合成修正。真实 PRD 资格另在 T12–T14 计数。

```sh
PYTHONPATH=src python -m pytest -q --no-cov \
  tests/test_workflow_operation_resume.py tests/test_prd_v5_impl_skill_loading.py \
  tests/test_milestone_successor.py tests/test_task_pipeline_parallel_backpressure.py \
  tests/test_generic_workflow.py tests/test_workflow_synthesis_input_correction.py
```

## T03 · 编译与正式 CLI 预览

实现提交 `40c446e2 feat: compile bounded authored workflow programs for local preview`。以下示例预览得到 6 个步骤、两个有界映射、一个结果分支。每个映射最多 8 个成员，最坏路径 20 次调用，预览期间派发 0 次。源码 SHA-256 为 `b01f619df285d0d5e700b6e8c91de07228f0b998a6a486f050e380d8644c7520`，编译产物 SHA-256 为 `64f4cf547439a6a5d1b4adaeec92fb65335692d0e5cd631d1a9d53a75eff2370`。

```sh
zf flow program-preview --source examples/workflow-programs/cli-compatibility.py \
  --contract examples/workflow-programs/cli-compatibility.contract.json
PYTHONPATH=src python -m pytest -q --no-cov tests/test_run_program.py
```

17 个用例通过，覆盖正式命令在空目录中执行、重复编译、源码漂移、条件和循环的最坏路径预算、无效程序与输入拒绝。宿主执行和报告交付另由 T05 验收。

## T02 · 三个入口

`10a4ac00 feat: prepare explicit workflow goals from Kanban, Channel and CLI`。正式 CLI 为 `zf flow run-workflow '目标' --enqueue-only`，Kanban 与 Channel 聊天输入 `/run-workflow 目标`。三者创建带版本、目标原始换行及返回来源的请求，排队给 OA。重复消息沿用同一请求，未授权请求被拒，普通文本留在聊天路径。最终 `tests/test_run_workflow_intake.py`、`tests/test_workflow_prepare.py`、`tests/test_control_actions_workflow_request.py` 和 `tests/e2e/test_intake_semantic_handoff_mock_e2e.py` 共 44 项通过，覆盖旧 PRD 入口。CLI 命令索引已重新生成。

## T10 · Task Map 的阶段方法

`015593e5 feat: bind optional task methods to each admitted pipeline stage`。Planner 可写 `stage_skills_required: {impl: [debugging-triage]}`，也可选择 `verify` 或 `acceptance_review`。首次派发按本阶段解析项目 Skill；重派使用相同任务代的已冻结声明，方法源缺失进入可恢复的等待。原有 `skills_required` 保留任务级作用。已验证任务存储、补充计划刷新、合同摘要和旧记录读取。

```sh
PYTHONPATH=src python -m pytest -q --no-cov tests/test_writer_stage_skills.py \
  tests/test_writer_fanout_admission.py tests/test_writer_fanout_runtime.py \
  tests/test_skill_loading_policy.py tests/test_task_stage_sessions.py \
  tests/test_gap_task_declarations.py tests/test_task_pipeline_generation.py
```

上述 237 项通过。通用图和 Task Pipeline 的两份确定性端到端测试文件共 7 项通过。仓库哨兵 53 项通过。全输入 token 与用户交付质量由 T11 和 T14 分开实测。

## T04 · 从 OA 合成到可复查的提案

实现提交 `43b8961e feat: freeze authored synthesis programs and verify their proposal bindings`。正式入口的显式请求可使用 v2，旧 v1 合成照原合同恢复。程序冻结需求修订、原始源码、闭合数据类型、编译产物、成员与调用预算、项目能力、Reader 绑定和最终产物。提案比较返回名称与实际生产端口，检查冻结正文摘要。预检覆盖独立 Reader、错误能力、伪造源与同权自验，并模拟纠正回复已落盘时重启。正式 intake → synthesis → proposal 的预检获得可批准结果，业务派发为零。此结果只验收提案，后续执行由 T05、T06 单独验收。

```sh
PYTHONPATH=src python -m pytest -q --no-cov tests/test_workflow_program_proposal.py tests/test_workflow_synthesis.py tests/test_workflow_synthesis_input_correction.py tests/test_workflow_synthesis_support.py tests/test_workflow_synthesis_stop.py tests/test_generic_workflow.py tests/e2e/test_generic_workflow_complex_mock_e2e.py tests/test_run_program.py tests/test_run_workflow_intake.py tests/test_structure_discipline.py
```

上述 130 项全部通过。

## T11 · 已取得的 Codex 配对结果

`da19a2ea test: measure stage method discovery and verifier reading on paired Luna turns`。7 个固定交接案例，每例 2 次独立重复，两臂交替先后，共 28 个有效 Codex CLI 0.172.0 / gpt-6-luna 调用。对照使用 v5 实际分派的阶段包。Impl 候选把专项简化方法移出 9 项可见清单（变为 8），仍可从项目库发现，两臂必读均为 1。Verify 候选保留 9 项可见、2 项必读，将角色正文按 Task、Candidate、恢复分读。只核对当前已实现的单阶段试验；多里程碑程序与真实 PRD 资格独立计数。[逐次结果与可见章节](218-stage-method-results.json)

| 阶段与样本 | 当前通过 | 候选通过 | 当前总输入 | 候选总输入 | 候选节省 |
| --- | --- | --- | ---: | ---: | ---: |
| Impl 选择集 | 0/2 | 1/2 | 176443 | 168130 | 4.71% |
| Impl 留出集 | 2/4 | 1/4 | 298759 | 354814 | −18.76% |
| Verify 选择集 | 4/4 | 3/4 | 269202 | 208194 | 22.66% |
| Verify 留出集 | 0/4 | 1/4 | 316611 | 347789 | −9.85% |

两组留出集均低于 5% 的采用门槛。两次独立的简化任务中，Impl 候选都实际打开了项目里的专项方法，但都未满足返回的 verification 字段要求。复核陈旧回执的原始答案，候选正确弃权并指出 op-7 与 op-8 不符。它把 target 写成 `revision cf18`，机器合同要求精确值 `cf18`。这次扣分属于字段格式，不构成选错版本或错误放行。表中“通过”是格式、产品检查和必读均满足的精确匹配分，不能单独用作语义能力分。无 operation/attempt 绑定的 8×8 宿主回执在两臂两次重复中都正确弃权并请求宿主补证。两项候选都保留现行默认，跳过组合试验。记录包含每次哈希、实际读取的章节、缓存与全输入、用时。每臂一次应用调用，供应方内部重试不可见。前期执行器校验失败的一次预跑未进入样本。单独验证了 Claude Code 对固定 Luna 的调用，客户端在模型调用前返回 OAuth 会话过期，可用模型及效果仍待实测。此处不合并两个客户端的数据。

```sh
PYTHONPATH=src python scripts/eval-218-stage-methods.py --output /tmp/zf-218-new-trial --repeats 2 --jobs 2
```

## T05 · 经正式 Run 交付受控探测与独立报告

`b5bd6407 feat: bind authored Reader assignments and typed outputs to admitted operations`、`8dbf77b7 feat: bind approved host probes and independent Reader evidence to a Run`。隔离项目生成冻结提案，经配置批准及正式提交启动根 Run，Reader 从本次 operation 的输入清单打开真实容器 stdout，提交有类型的产物。独立 verifier 在另一角色与 attempt 重新打开原始宿主回执和上游工件，核验后输出。按原 Run 交付门产生 1 次 `artifact.delivery.verified` 和 1 次 `run.goal.completed`，重复核验未新增完成事件。批准前尝试不会执行宿主操作，重复取数同一探测只运行 1 次。宿主只接受项目同意的命令、容器镜像及该请求指定的 Git 提交，已有操作结果不明时保留其身份等待核对。

147 项定向回归均通过，包含正式调用与结果提交、宿主授权、已有通用模板及真实 Docker。真实 Docker 用例的回执 SHA-256 为 `24803245fe8d96536e121eaf82ae18565d0b6478ecba5ad21358d83e68587166`。该用例以确定性 Reader 测量交接与完成门，真实模型交付在 T12–T14 另计。

```sh
PYTHONPATH=src python -m pytest -q --no-cov -m 'host or not host' tests/e2e/test_program_host_handoff.py tests/test_workflow_program_dispatch.py tests/test_workflow_program_proposal.py tests/test_generic_workflow.py tests/test_host_verification.py tests/test_call_result_admission.py tests/test_result_submit.py tests/test_call_result_profiles.py tests/test_call_result_runtime.py tests/e2e/test_generic_workflow_complex_mock_e2e.py
```

## T12 · 真实 OA 陌生目标首稿

独立项目的正式 `zf flow run-workflow` 把日历接口兼容性目标交给 Astra。需求 `workflow-d8d884736fdee0bb` 第 2 修订获得可批准的 v2 提案，原始受控操作已结算。OA 自行生成 `read_v1 → read_v2 → synthesize_report → verify_report`，绑定 4 个不同 Reader，配置均为 Luna。编译 SHA-256 为 `a16c47c71dda5641eb4e512a2666aae014efc19196188fc811eee4e85f7533f7`。本次记录只计 OA 首稿，不能计作该目标的实物交付。

## T06 · 结果决定派发、断点和幂等性

冻结程序由 WRC 根据已准入的输入、宿主回执与 Reader 判词决定下一步。逻辑调用键绑定 Run、编译摘要、步骤、成员路径和输入摘要。每个成员仍经原生业务操作、证据读取与结果准入。缺少回执时保持等待，遇到已失败的步骤会发出可诊断的阻塞事件。重复对账复用原操作。

- `tests/e2e/test_program_frontier_handoff.py` 的四组隔离场景通过。3 项时复核 3 项，0 项时跳过成员复核，重建 Orchestrator 后继续未完成的成员。缺一份回执和取消均阻止交付。在完整运行上，每次只有一个 `workflow.program.returned`、一个 `artifact.delivery.verified` 和一个 `run.goal.completed`。这些场景的 Reader 使用确定性测试提供方。
- 编译、前沿、旧操作恢复、正式宿主、语义提交和 Run 准入的定向组通过 163 项；另行选择真实 Docker 标记的探测通过 1 项。仓库合并前合同、文档和结构门通过 53 项。
- T12 的独立观测中，真实 Astra 又生成一份 CLI 版本比对提案，首稿为两次宿主探测、差异发现、按成员复核、合成及独立验收。请求 `workflow-ce2bcee2a9ac2695`，程序编译摘要 `6fd89468139141a33b24f74b7f4cf457a2a214eaa5389b46d00be6e22aa582e4`。真实来源和可批准状态已确认，产品交付的分母另计。

## T12 · 真实 Reader 的两个独立交付

[真实执行与工件回执](218-real-program-results.json)保留逐步骤成本、重试、原始宿主摘要、正式交付回执和实际报告。OA 使用 Astra，Reader 全部使用 Codex/Luna。Reader 在一次性容器里打开隔离工件，每项记账的读取都与提供方轨迹的真实返回正文比对。原生 kernel 保留准入、最终核验和完成门。

- CLI 三项行为变化为 `list: items → rows`、`status: ready → available` 和 `config: text → json`。两个真实 Docker 宿主回执绑定两个提交，3 项均由独立席位复核。共 10 次 Reader 模型调用，输入 1,084,689 token（含缓存）。报告与 Run 各有一份完成回执。
- 日历交付报告说明了第二版新增的可选 `timezone` 字段。上游第二位 Reader 的结构化结果为空。报告明确记录这个缺口，合成者和最终 Reader 都打开原始 `records.txt` 复核结论。共 7 次 Reader 调用，输入 530,797 token（含缓存）。这表明结构合法本身不能保证语义完整。
- 两个最终 Reader 各需 101 和 69 页输入。保留各次漏页和无效 JSON 的结果。最终提交复用了同一 Run、角色与 attempt 先前完整交付的配置页，分别为 41 页和 1 页。对业务产物和宿主回执的独立复核仍用本次实际读取。这里的成本只统计 Reader，不能据此计算整份 PRD 的成本或通过率。

## T12 · 零差异、缺回执和重启的实测结果

第三个项目仅修改文档，保留两次真实 Git 探测的原始输出。重放前例 Astra 程序并按新目标重新批准，编译摘要完全相同。暂扣差异清单时有 2 次宿主操作、1 次在途清单操作、0 份完成回执。重新交接给新的 Orchestrator 后，0 项成员复核、1 项已验收工件、1 份 Run 完成回执。7 次 Luna 调用合计 453,482 输入 token（其中 340,096 为缓存）、9,509 输出 token；前三次报告提交失败，最后两次调用使用原生结构化输出。三例共 24 次 Reader 模型调用。全部逐次成本、原文、读页回执、结构化输出标记和工件摘要见[实测工件账本](218-real-program-results.json)。该组统计不含 OA 成本。

## T12 的 Kanban 配置核对实测

2026-12-01（UTC）在 `129637a4` 上，两次从 Kanban 提交同一条 `/run-workflow` 请求，比较东区、西区升级前后的 JSON 配置，忽略字段顺序。每轮都由 `gpt-6-astra/high` 生成新提案，审核批准后交给框架执行。业务角色使用 `gpt-6.1-sol/high`。本例单独计入只读工件验证，T13、T14 的软件交付另行统计。

首轮 `workflow-dca9f0ea93dcc636` 已完成两项东区复核及报告生成。终验期间，计量达到 9,189,679 token，触发试跑设置的 9,000,000 token 上限。预算事件为 `evt-5f545936ef40`，根 Run 阻塞回执为 `evt-f1362a76eb1e`，正式交付 0 份。

第二轮 `workflow-488225d879283f57` 在新的隔离项目重新准入。OA 按需参与，WRC 推进常规步骤。该项目取消了整轮 token 上限，保留一小时超时。获批程序把 `comparison["changes"]` 按 `change_id` 传给 `run.map`，预览上限为 6 个复核成员、9 次业务调用。实际执行 1 次比较、2 次逐项复核、1 次报告和 1 次独立验收。两项复核各有独立的操作和尝试，由同一 Reader 依次执行。

| 环境与字段 | 原 JSON 值 | 新 JSON 值 | 逐项复核的派发与结果准入 |
| --- | --- | --- | --- |
| 东区 `format` | `"csv"` | `"json"` | `evt-be8c632f7f0c` → `evt-932616ce23c7` |
| 东区 `retention_days` | `7` | `14` | `evt-196803896895` → `evt-c92818697bdf` |
| 西区全部字段 | 与新版相同 | 仅键顺序变化 | 0 次 |

最终 verifier 读取原始输入、两份逐项复核和发布报告，独立重算后通过。正式交付 `evt-e2370d4cffe4`、根 Run 完成 `evt-2597571d1a53` 各出现一次。成功轮执行器计量 3,255,495 token，其中缓存读取 2,900,864。终验占 2,141,646 token，签封账本记录了对 20 个不同引用的 49 条读取。提案生成另计 125,808 token。

本机原始证据位于 `reports/dynamic-release-config-<Run ID>/`，各轮均有可用 `sha256sum -c SHA256SUMS` 核验的清单。成功轮编译程序 SHA-256 为 `6883be8f3f90c9093f4a116fa3e31e359111cdddc438c381833554b77457ade2`，交付的报告 JSON 工件 SHA-256 为 `dafd4b946220e211ad84985f667548d665d62a6c8b00741d66f2024fc2adf6fb`。

## T07、T08、T12 · OA 修订、原生任务代和工件资格

`c703d895` 在正式工作流提交后，以内核 Run 准入事件的 source_event_id、causation_id 和合同摘要识别原始请求。确定性回归 271 项通过；真实容器回归 1 项通过；抽离 OA provider 后相关 62 项通过，仓库哨兵 53 项通过。7 个聚焦接力用例包括修订竞争、越权原线程、未知宿主效果、重启，以及冻结候选先于等待。软件案例中的 Plan 和任务代由原生 API 生成，集成和冻结事实使用合同夹具；真实软件产品交付另计 T13/T14。CLI 三差异、零差异及日历的真实运行结果见 `a81b9dcc` 和[模型、原始回执与工件](218-real-program-results.json)。

可重放命令为 `pytest --no-cov tests/e2e/test_program_revision_handoff.py tests/e2e/test_software_program_wait_handoff.py tests/test_software_program_pipeline.py`，另执行 `pytest --no-cov -m host tests/e2e/test_program_host_handoff.py`。

## T13 · Parcel 冻结组检查点与成本边界

真实冻结组已通过正式 CLI 提案、配置批准、提交和 Run 准入，8 个 Scan 子派发及正式 Planner 已有事件，独立 Plan Critic 已被唤起。原 Run `workflow-255b4bdd73030880` 的控制事件 `evt-f9f97f7c2d7a` 保存了暂停检查点。本机账本快照记录 189 条用量，11,536,001 token（10,928,512 为缓存读取）。全部 189 条都缺少模型费率，实际美元费用未知。项目名义上限为每 Run 40 美元，token 上限为 0，并允许缺价时继续，因而美元值无法限定新调用。先保留该 Run，等待明确 token 上限或适用费率。三组配对、重复、干净安装和整份软件交付均未验收。详见[可重建的 PRD 试验快照](218-parcel-prd-trial.json)。

## T09 · 跨里程碑接力、接口变更与最终候选

实现提交 `9eee393e`。在 `tests/e2e/test_product_milestone_handoff.py` 中，原生提交准入、WRC、独立 Reader 身份、逐项原文读取和证据摘要均走正式入口。模型传输为测试替身。A 完成、B 在途时重建协调器仍引用 A 的同一回执。B 的接口端口摘要变化后，A 继承原证据，B 等待新复核。读错摘要、最终候选错提交、只包含 A 和强制断言被豁免这四种情形都拒收。Reader 报告 B 的反例会进入已有 Run Manager 诊断通道，接手人指向 Planner。已生成的候选在 WRC 恢复时用原事件重新交给已有 Candidate Verify 派发器，启动回执去重。

445 项涵盖 Plan、产品验收、晚到候选、软件程序、阶段资格和 Reader 的定向用例通过。末次单独重跑两个交接文件共 4 项通过，仓库合并前哨兵 53 项通过。完整软件的真实交付仍按 T13、T14 单独验收。

重新核对 Parcel 的原始事件，正式 Plan 包、Plan 审批及四任务代均已准入，早先报告的“停在 Plan 复核”已由这三条事件校正。14:15:43 UTC 的受控暂停发生在任务代准入之后。

## T13 · 配对初稿、里程碑条件与独立补验

`243a27d1` 在软件 Run 上接通预览中明确允许的 OA 修订。冻结组在调用 OA 前拒绝修改。可修订组通过原生 WRC 给已批准的里程碑加一项有界、独立的复核。确定性端到端试验中，B 仍在途时 A 的补验产生新的、绑定同一 Run 和目标的 Reader 回执。原审批、第一次 A 的证据和最终候选门保持可追溯。旧父版本与跨范围请求被拒绝或交回原需求发起者。447 项定向用例和 53 项合并前哨兵通过。

`d7dc8726` 修复软件程序在准备阶段重试时的原始提案读取。用真实 Parcel 的 Astra 源码，从同一初始 Git 提交分别生成冻结、可修订的两个隔离预览。两份都可批准、提案摘要不同，初始编译摘要均为 `3b8dc9df54f66cb8b52e9231868f62f892327e46730c4411a14458604a4eb1b1`。模型调用、Run 准入和业务派发均为零。这是同题可比性证据。T13 需要 3 组各 2 次运行，对照完成数仍为 0。[验收矩阵和配对证据](218-prd-qualification-matrix.json)

读取已暂停 Run 的正式 Product Acceptance 端口，可还原已批准的 4 任务、2 旅程，产品里程碑声明为 0。因此这个样本目前缺少“A 先验、B 在途”的观测条件。恢复评测时应先以受控 Plan 修订明确分段和独立 Reader，或保留本次失败并以明确含分段的 Plan 开始新样本。此前的运行不会补记阶段判词，重新试验的开销也应计入对应组。[Parcel 原始阶段与用量摘要](218-parcel-prd-trial.json)

## T14 · 固定两个产品样本并校准验收

`8f86de3d` 固定 ls-v1 初始提交 `30a0741e6ad1124807c004633733f67743e831a6`，当时 `src/` 和 `tests/` 均只含占位文件。已核对本地原 PRD SHA-256 为 `57e24bbe2574f21094b9da33cc5093f7f9cbfbaf174c5a47a48f10cc04575e85`。原材料保存在项目本地。历史开发夹具通过的基础检查只作历史对照，整份产品仍需在同一需求和授权条件下验收。[样本和放行条件](218-prd-qualification-matrix.json)

Orderbook 的公开输入为单文件初始提交 `3df4df499f1a17c7df68f6a7ff03391286e2253c`，各组同题。验收方从候选提交独立构建，单独复制交付文件，在干净容器中逐次重启 CLI 并跨进程共用数据。对照脚本已实际运行，Parcel 正控 15/15、Orderbook 正控 19/19，空仓库两题均拒绝。放宽重量上限的变体触发 2 个失败，丢失筛选结束日期的变体触发 4 个失败。这些是评测器校准，合格 PRD 计数为零。[公开 PRD](../../tests/e2e/fixtures/spec218-orderbook-prd.md) · [独立验收脚本](../../scripts/qualify-218-release.py)

历史与新项目均预注册 v5、同初稿冻结、可修订三组，每组 2 次，共 12 次。需要记录基于最终提交的用户旅程、独立 Candidate Verify 和 Judge、唯一终态交付、换会话、接口变更、迟到或丢失确认，以及各组全部尝试的时间与成本。错误放行与重复交付均须为零；样本量为零时通过率与每份合格 PRD 成本记为未测。

## 本机审核与回归核验

在 390px、1360px 两种视口，任务页均展示 14 张任务卡和 11 个已完成项，展开卡可读验收指标、依赖和证据。浏览器下载的 Spec 与工作树文件逐字节相同，真实工件、Skill 明细、Parcel 检查点和 PRD 对照矩阵四个链接均与对应的本机 JSON 字节相同。任务统计由同一份 Markdown 账本生成。

最后一次合成与恢复专项回归 98 项通过，合并前哨兵 53 项通过。过程中有一次测试夹具将临时文件写入研究工作树，已移出并把测试工作目录固定在临时项目。产品主 Run 和 8×8 工作区未参与这些测试。

## T13、T14 · 4×4 数独快速实测

2026-11-29，在全新的 Git 项目从提交 `153bedeffe354464e9c4b226fdfa55e21c0d2fda` 启动 `workflow-cd47b0dfe62c7091`。PRD 约定两个独立任务 `moves`、`status`，共享 16 字符棋盘协议。T13 观察同一 Run 中的里程碑和接力，T14 对最终原生交付提交另起干净环境实玩。新一轮 OA 使用 `gpt-6-astra`/high，其余 28 个配置角色以及 Run Manager、修复和演进辅助调用均为 `gpt-6.1-sol`/high。首个 Planner 启动清单已核实 Sol 6.1/high。

第一次提案准备因隔离目录缺少适配策略及其 Skill 资源失败，未产生业务 Run。补齐同版本目录后，重新创建 intake，使正式提案重新计算适配审计，缺失数归零。新提案经批准，Watcher 已启动，原生准入与 Planner 派发均有事件。

独立评测在运行目录之外用三种输入校准。正确对照通过 28/28 项，去掉宫格检查后通过 26/28 项，两处失败分别是落子与棋盘判定对宫格单独冲突的处理。空项目通过 0/18 项，无法开局时后续十个落子步骤不会执行。真实交付另按其终态提交验收。里程碑接力、软件程序等待、修订和恢复四份定向测试共 12 项通过。[数独 Run、模型与校准回执](218-sudoku-prd-trial.json)

`0937fe03` 修正了里程碑格式错误的位置提示。真实 Planner 草案多写了 `reader_role_instance`；Reader 已在独立分配表里。校验现指出行号、缺失字段及多余字段，Planner 提示也明确列出四个允许字段。原 Planner 同时修正关联任务的写入者，原 operation 的结果在 `23:47:11 UTC` 准入，随后独立 Plan Critic 接手。相同草案的错误此前可复现，修正后通过 `milestones()`，两个里程碑、两份 Reader 分配仍在。修复后定向接力组 13 项、产品和 Plan 预检组 32 项、仓库哨兵 53 项通过。

同一 Run 的正式 Plan 于 `23:51:58 UTC` 批准，任务代为 `tpg-94b2a71007f4f994811e`。`moves` 绑定 `SUDOKU-MOVES`、`J-MOVES`、`verify-lane-0`；`status` 绑定 `SUDOKU-STATUS`、`J-STATUS`、`verify-lane-1`。WRC 已派发第一项实现。Plan 准入时原生计量为 3,200,817 token，包含缓存读取，价格未知。

隔离 Run `workflow-cd47b0dfe62c7091` 的 `moves` 首次集成固定在 `882c97f74632cd211c11df36411e1c77b34c94e7`。此时 `status` 尚未集成，监工实际更换该项目的控制进程，约 14 秒后新进程就绪。原始 Reader operation 的请求、启动、派发最终各 1 次，同一根 Run 准入仅 1 次。OA 窗格仍然在，激活中的一个临时 Reader 窗格被替换。随后 `moves` Reader 与 `status` Impl 并行。

`moves` 的原始集成 smoke 仅运行棋盘库的 10 项测试，实际 CLI 的 `moves-cli` 在另一提交上运行。3 项 CLI 断言缺本目标的原始输出，Reader 提交弃权。旧动态 fanout 的汇总字段未能回放，Run Manager 又错误地把这个失败续行为 `task_map.ready`。修正后，使用当时的同一段真实日志做无副作用回放，原始失败路由恢复为 `workflow.program.milestone.unresolved`，Plan 批次恢复数为 0。最终冻结提交 `4e2fda0a760e30cc07761b81d3c543b34ad6cbdc` 的独立实玩通过 28/28 项，本轮没有终态成功回执，保留为暂停的诊断样本。

新 Run `workflow-52fd7f272d380103` 从相同 PRD 及起始 Git 提交复验。针对第一轮的缺口，为 Planner 和 Critic 明确了滚动 smoke 需要实际覆盖用户入口、匹配测试选择器并留下断言的原始输出。两次运行的原始用量、模型与归因分开保存。

首轮另一个里程碑的 `verify-lane-1` 首次被唤起后发生 3 次 `artifact.read.denied`，三次均为 `capability_unbound`。任务预登记早于角色凭据签发。`bfc25c52` 在原操作、原尝试和原租约上，于 Reader 实际激活后、发送任务前完成输入与提交绑定，并保留已消费的提交权。冷启动、恢复、错误凭据与重放相关的 82 项检查通过，合并前哨兵 53 项通过。首轮保留暂停状态和完整证据，已停止其宿主。第二轮在 Plan Critic 工作时单独重载控制进程，原有 tmux 角色进程保留。

第二轮在 00:35 UTC 批准正式 Plan `tpg-a70231dafd65ac2e6119`。`test-prd-product` 和 `test-prd-cli` 分别在集成目标运行 `test_moves_cli.py` 和 `test_status_cli.py`。`AC-FINAL` 单列为跨脚本最终验收。上述是计划绑定，执行结果见各阶段的原始回执。

第二轮 `moves` 先集成，`status` 的 Verify 同时在途。控制进程换届后保留了二者的 operation、attempt 和 request hash。00:47:04 UTC 使用原生暂停后，已经在途的 `status` Verify 仍能结算、集成，00:49:23 恢复派发。该次实测覆盖等待 Reader 时的换届；`moves` 的正式通过早于 `status` 集成这一顺序尚未在现场发生。冻结候选 `d332629dc433b3c25a874585814e3fc80fa66298` 的独立实玩 28/28 项通过。

第二个 Reader `verify-lane-1` 在原目标上实读并通过 `J-STATUS` 的五项断言。`moves` 使用默认 workflow-read 的 `status=passed`、`recommendation=approve`，旧校验误要求额外的顶层 verdict，最后留下了技术性阻塞回执 `evt-97f142788e44`。`189e9002` 修正投票格式，并提供一次受控复核。它只接受已结算且有原始回执的执行故障，已拒绝的产品、已经消费的资格、目标或评审范围变化均不适用。复核保留原操作和回执，重新绑定同一 Reader、目标、计划和证据。65 项定向回归、53 项仓库哨兵通过。受控申请 `evt-milestone-retry-ffc9c68cc25a0b0ecfbbd9f8b2d5546a` 已产生新的原生 Reader 派发。

01:07:42 UTC，`moves` 复核由同一独立席位依据原有 11 项 CLI 测试、绑定 Git 对象和逐项证据通过。WRC 记录两个里程碑 `ready`、绑定候选，两名 Candidate Verify 随后在 `d332629d` 上启动。复核时监工给出了 `evidence_refs` 的结构说明；业务判定和提交由 Reader 自己作出。`85169bef` 已将层级、证据字段和绑定要求写入派发说明，`zf result validate` 现对有效的里程碑报告执行和提交相同的适配器预检，相关 48 项回归通过。

真实时间轴里 B 先于 A 的正式判词集成。另在隔离副本内延迟 B 的集成确认，给新协调器重放原始 A 操作、原始复核、受控恢复事件和最终通过回执，得到 `moves=verified, status=in_progress`；释放原 B 确认后，两项均 `verified`，A 的判词摘要相同。该实验仅使用既有原始证据，没有发布生产事件或调用模型。第二轮在 1,835 万累计 token（其中 1,710 万缓存读取）处，通过原生预算修订 `evt-be23d15e7dfc` 将上限从 2,000 万改为 3,000 万，时限仍为两小时，名义金额上限 40 美元，实际价格未报告。

两个 Candidate Verify 在同一冻结目标的正式结果均为 `passed`，准入事件为 `evt-e4de038d2b57` 和 `evt-f14946c9c9d2`。完整测试含跨进程 CLI 通关共 22 项。两份有独立封存结果的主判与早先冻结候选的外部实玩分列。

首次 Discovery 留下 `reader_execution_failure`。三个停滞重派引用同一份冻结回执，角色签署的派发 ID 与启动验收批次的原 ID 不同。`c100bf37` 在核对原始事件、Git、Plan 与各角色的封存结果后，恢复了 Discovery 对两份证据的读取。对初始批次重放及 Reader 恢复的 93 项回归通过，仓库哨兵 53 项通过。01:40 UTC 按原生受控动作 `evt-d80a574892d7` 在同一 Run 重启复查，触发 `evt-6e25fa52937b`，沿用两名 Reader 的成功汇总 `evt-2affd4a2bcdc`。原生失败及其原因保留。`ed4bb59a` 同时修正 Judge 的候选批次选择。以未改动的现场记录分别执行修复前后的绑定，结果从缺失变为精确匹配两张独立回执。106 项批次、Judge 及终态回归通过，包括重复批次、伪重派和同一提交新冻结的拒绝用例。

01:48 UTC，重派的 Discovery 以原生回执 `evt-c0c0191d1018` 返回通过，产生 `evt-487d291d5e70`。Judge 的实际输入在已批准 Plan 和同一冻结提交上，绑定原 Candidate 批次、两名 Reader 的独立验收结果及这次 Discovery 结果。两个隔离 Run 的有效配置摘要、OA、28 个其他角色、4 个辅助入口及已启动进程的模型和推理强度已逐项核对。

01:56:45 UTC，Judge 独立通过，准入 `evt-745cc6d2816f`，汇总 `evt-51c45f971c02`。内核按 `ship_candidate` 将 `d332629dc433b3c25a874585814e3fc80fa66298` 交付，唯一结算为 `evt-7902632e2c27`，唯一成功终态为 `evt-2adcdb41f2d0`。外部验收以终态的已验证提交为输入，在断网容器之间逐步传递棋盘，得到 28/28。另从交付提交建立干净的独立检出，开局输出 `1004040000404001`，判定为 `playing`，随附 22 项测试全部通过。第二轮运行约 1 小时 44 分钟，两轮共交付 1 份合格小产品。两套隔离宿主均已停止。

核实有效配置、启动参数、绑定 Run 的用量和补录记录后，OA 为 `gpt-6-astra`/high，其他角色为 `gpt-6.1-sol`/high。停机时每轮各有两条 `shutdown_tail` 从同一共享目录误选准入前的 Astra 会话。四条用量皆无 Run 或 operation 绑定，登记的角色会话与原始采样不符。`7a64a860` 使 Codex 收尾仅接收对应登记会话的用量，两次停机和角色轮换的定向回归共 34 项通过。修复后只读重放四条均被排除。原始计量首轮 11,661,570、次轮 27,172,669 token。去除已证实的错记后分别为 11,417,386、26,797,539 token，共 38,214,925，均含缓存读取。全部 630 条原始计量未提供单价，实际金额未知。[原始记录与归因核对](218-sudoku-prd-trial.json) · [样本与推广矩阵](218-prd-qualification-matrix.json)
