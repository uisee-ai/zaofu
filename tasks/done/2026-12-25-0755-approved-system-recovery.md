# ZaoFu 系统验收后 P0–P1 修复与回归
> 状态: done

按用户批准的下一阶段执行。基于 dev_nightly_1225 的 70551859（上一轮为 5207e0c9）。安装排除，使用独立的 zao-test 本地副本和真实提供方。没有业务签认、远端写入或合并授权。

- 回放验收条件、延期及恢复 -> verify: check 编号和正文等价时无重复目标，候选与计划不匹配仍拒绝，未签认不得关闭。
- 复现并处理 Plan 与 WebChat 失败 -> verify: check 预注册分类和断点恢复正确，同轮中断不重复派发，重复检查稳定性。
- 复核 Channel 修订、命令预览及 Provider 恢复 -> verify: check 可达的受控入口、旧稿拒绝、有效命令可运行、恢复有界。
- 复核 Issue 版本与 Feat 关联 -> verify: check 同版本别名一致，跨版本仍拒绝，已确认关联可追溯。
- 按受影响范围跑门禁、首批 12 项回归和其余适用场景 -> verify: check 分列真实、模拟、未测与阻塞，保存截图和结果。

首轮复现与实施记录

- 对照版本 5207e0c9 重跑 5 失败，29 通过。基线快进至 70551859，4 个 Plan 失败全部复现。原始 WebChat 进程跟踪确认旧 launcher 退出后仍等独立子进程的管道，第二次尝试在等待会话锁。
- 从上轮本地验收的 task_map 和 requirement 原文回放，目标数从 6、24、3 校准至 3、12、3。Channel 退回稿的真实事件回放，完成修改回复后允许重新综合，发起后禁用入口。拒绝将旧回执当作本轮交付证据。
- 相关测试分批通过 42、144、33、66 项（存在重叠），取消后不等待管道版本的 WebChat 20 个独立进程未超时。Web build 169 代码块通过，typecheck 通过。核对任务与回执后另行记录真实回归与全量检查。
- 本地说明见 docs/impl/system-acceptance-recovery.md，该目录按项目忽略配置不纳入提交。

- 4416f8f0 真实回归中两条 Issue 5.2 均在准入阶段暴露 Git diff 的 :(exclude) 被当作文件名。原始两份 task_map 均已只读回放通过，新增越界、父路径、后续命令和非 Git 负例。收紧主对话提示至既有字节预算内。独立复核 15 项通过。原失败记录保留，使用新副本复跑。
- 110d56af 期间复核两份真实 PRD，Plan 保留编号改写任务验证语句，导致 3 项变 6 项、4 项变 8 项。仅当已确认需求、原验收正文、Task 身份和冻结输入摘要均吻合时保留原编号和原文。显式目标、已固定 ID、修改后验收不使用推导。64 项针对性测试通过，前后两轮共五份原件回放保持 3、4、3、12、3。
- 另一条真实 Issue 在准入后按预览时 HEAD 对全树做 git diff，包含获批后自动提交的 zf.yaml，导致 17 个单测通过后仍失败。实际 d3ac9eec..a6da21ca 仅 zf.yaml。对注册控制器的简单全树检查在编译阶段给出明确错误，引导按产品目录或项目测试验证，不重写用户命令或放宽范围。相关 77 项通过。原案例仍有 tick 空转，另用新副本复跑。
- 4b3b6f5e 的人工签认复跑中，建卡阶段同时提供完整的编号摘要和三条结构化明细时，Web 正规化直接合成 6 条再传给 Task。仅在编号完整且一一对应时分别保存摘要与结构化明细。缺号、重复、新增、无编号均保留。78 项针对性测试通过，另用新项目重新验证。
- Channel 确认 v2 的 17 条验收被推荐给最多 8 条的 Light，正确拦截但需要手动改选。改为用注册模板本身的阻塞阈值预筛选，保留最终准入和显式版本检查。首次测试只覆盖 kind=prd，真实数据为 auto。增加 auto 后重放三份真实需求，17 条仅保留标准 5.2，4 条可选 Light 与标准。94 项通过并补跑两种入口。

## 实施提交

> 实现 commit: 4416f8f0 fix: preserve acceptance identity and recover interrupted workflow handoffs
> 实现 commit: 110d56af fix: scope Git diff exclusions in Light verification commands
> 实现 commit: 4b3b6f5e fix: preserve bound task criteria through Plan restatements
> 实现 commit: 41c10efc fix: flag pre-apply Git checks that include the approved workflow config
> 实现 commit: 9009aa2e fix: keep numbered acceptance summaries out of structured task criteria
> 实现 commit: 35b07436 fix: screen single-task PRD limits before workflow synthesis

## 验收记录

2026-12-25，基线为 github/dev_nightly_1225 的 70551859，分支为 wip/codex-20261225-system-recovery。真实运行分批采用上述提交，自动化最终核对至 35b07436。未合并或推送。本记录结束本次修复与回归工作，业务签认和产品上线仍待处理。

- 自动化通过。以 70551859 为比较起点，dev-verify 的 plan 和 run 均完成，13,119 项 Python 检查通过，11 跳过，Web 类型检查和单测通过。预合并哨兵 55 通过、1 跳过，流程冒烟 10 通过。另跑常规 24,249 通过、27 跳过，串行 10 通过，排除 perf、host、real_provider 标记。各套件有重叠。原有的 4 项 Plan 和 1 项 WebChat 失败全部通过。独立进程反复中断 20 次均通过。Web 构建 169 个代码块，最大 498,457 字节，仍有两条循环引用警告。
- Docker Chromium 修正环境后对比。首次 Vite 的部分读取使用默认代理，135 通过、37 失败的结果不作为归因依据。使用 tests.plan_preview_app 的独立项目后，两版均 158/172。传入各自的 ZF_WEB_PROJECT_ID 再跑，修改版和未改动基线均 159/172，逐项同名同位置。13 个失败包括终端访问 6、目标覆盖 4、Swarm/Channel 2、项目集成 1。Plan 专项按只读与引用编辑场景分开，43 加 7 全过，与 172 项重叠 16 项。另有终端夹具 15 项、模拟提供方旅程 2 项通过。
- 在 zao-test 空仓库的独立副本加入可复核的 Python 工单样例。真实提供方配合 agent-browser 验证，部分控制操作通过浏览器中的受控接口执行。标准和 Light PRD 5.2 分别交付 1c504d26、6a30e7b7，各 329 个独立断言通过。Issue 5.2 仅报告的候选 99c3cb44 为 49/49、目标分支保留原有 42/49。交付策略的 7bc4ad21 为 49/49。两种策略符合预期。重复提交建卡确认均复用原任务，父子关联存在，但工作项页仍未显示正式 Feat 和 Issue。
- Channel v2 回链到原话题。交付 783f414a 的目标为 17/17，自带 36 项单测通过。示例代码独立断言 181/183，布尔授权和 CSV 组 179/179，额外非布尔输入中 1 和字符串 yes 可导出。约束未明确非布尔值，记录为发布风险。未认定为 ZaoFu 账号系统缺陷。Multi Lens 补发定向回复后仍有一项未收敛。Swarm 的独立组合树 852cad3e 首轮枚举失败 4,368 组，定向返工后通过 5,461/5,461，系统首轮失败及最终签核回执仍不完整。
- 人工场景仅交付一次 9c2167cb，17 项单测和 49 个独立断言通过。两次路由发现超时后由操作员分别定向恢复 verify-lane-0 和 flow-discovery，候选未变。工作流详情中 AC-03 仍待授权人签认，匿名提交返回 403，未代签。待决定收件箱为空，任务看板和部分逐项证据显示与状态不一致。另有受阻的旧副本在缺少重规划路径和常驻研究进程时没有自动恢复。
- 按 58 项原始清单逐项核对，首批 12 项有 5 通过、5 部分、1 阻塞、1 待签认。全量为 9 通过、25 部分、1 阻塞、1 待签认、16 仅回归、5 未验、1 按要求排除。未完成同题多轮盲评、长时容量和真实外部通信等。General、Refactor、Research 本批仅有自动化覆盖。暂缓全量上线。
- 交付报告 http://10.9.100.141:8008/zaofu-system-recovery-1225/ 。浏览器复核 1440×1024 与 390×844，59 张独立截图共 71 个引用均可读，筛选、搜索、弹窗、锚点及下载校验通过。HTML 的 SHA-256 为 db3a90e0b1cb5de607a74f7fe81de4889a5a1c9d8e3c1540de70b9a1d934da7f。另附 outcomes.csv、browser-failures.csv、evidence.json 和 evidence.sha256。主机证据保存在 /tmp/zf-release-20261225T0755Z，本次启动的 25 组服务和测试浏览器已关闭，原有报告服务保留。zao-test 远端 master 最终核对仍为 1b36a709。
