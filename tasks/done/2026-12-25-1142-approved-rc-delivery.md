# 真实场景发布阻塞修复
> 状态: done

用户已批准报告中的两项 P0 与四项 P1。沿用 380a9428 的独立工作树，保留原始现场，使用隔离副本复验。

- 交付前验收 -> verify: check 混合技术与交付条件时验证候选，交付和人工条件仍以实际凭证为准，缺少后置证据不导致空重规划。
- 轻量流程预览 -> verify: check 未声明的验证读取路径在批准前可见，合法命令可启动，保留执行准入和配置锁。
- 工作项 -> verify: check 执行中、待人工核验和归档后均保留业务条目、关联与跳转，内部子任务不重复显示。
- Channel -> verify: check Web 独立运行时和有运行时均能处理 PRD 修复，进度与状态可核实，重复唤醒不重复执行。
- Swarm -> verify: check 独立验证与组合失败历史可区分，定向返工可回溯，终审状态与最终摘要一致，绝不伪造组合凭证。
- 人工处置 -> verify: check 已处置升级不留同源待办，保留审计和无关决定。
- 回归 -> verify: check 开发验证、受影响界面、模拟端到端和可运行的真实场景，单列限制。

## 实现与验证

> 实现 commit: ce4dea2a fix: validate light check paths at preview and separate candidate evidence from shipment
> 实现 commit: 76f0a755 fix: preserve bound chat sources through Plan and keep candidate checks within budget
> 实现 commit: b8d0a9c4 fix: retain active work items and resolve only alerts from dismissed escalations
> 实现 commit: 97be2b13 fix: continue bounded Channel repairs and reviews after Web replies
> 实现 commit: 6627a850 fix: bind Swarm final review and revision history to the reviewed drafts
> 实现 commit: a71922c1 fix: distinguish historical Channel checks from active recovery
> 实现 commit: bc501b9f fix: require separate Git evidence for push counts in delivery plans

- 在隔离的 zao-test 副本使用 agent-browser、GPT-6.2-Sol high 与 PRD Workflow 5.2 运行原始 CSV 需求。TASK-1D6644 经澄清、30 天改为 15 天、确认提案、批准 Plan、实施、独立复验、场景发现和终审。评审子任务先给出通过结论，内核记录 ship.completed、judge.passed、run.goal.completed。耗时 24 分 22 秒，未重规划。
- 候选 37330454 与本地 dev 交付提交 1a917b46 的文件树一致，产品提交仅新增 desk/export.py 和 tests/test_export.py。原始 15 项通过且未实现导出，两份产物各通过 19 项及 329 项独立业务检查。测试项目未配置远端，无推送事件。交付回执不含推送次数，规划提示已要求单独核对 Git 证据。
- 以原始输入重放七份提案，两个越界读取在批准前准确拦截，另五份未误拦。两组 Feat/Issue 现场重放保留工作项和父子回链。已执行决定的同源提醒从待处理变为已解决。
- Channel 的真实事件重放在模型派发处隔离。独立 Web 派发一次修复和五次评审，并发唤醒未增加次数。另跑真实五角色接力，五份回复保留来源标记、数量、时限及未决异议，刷新后仍可核验。Swarm 两组历史重放区分独立复核与组合失败，#10 到 #12 到 #16 的返工链保留，#18 终审绑定 #17 草稿。
- Python 常规 24,292 通过、27 跳过，串行 10 通过。不含 perf、host 和 real_provider。相对 380a9428 的 dev-verify 补充指定 tests/test_web_channel_delivery.py 覆盖无法自动映射的种子脚本。12,505 通过、9 跳过，前端类型及单元检查通过，合并前检查 55 通过、1 跳过，模拟流程 10 通过。末次提示修订后定向 213、关联 348、模拟流程 10 均通过，各组不重复累计。
- npm run build 通过，最大分块 498,457 字节，有循环分块提示。Docker Chromium 按环境分组，通用 240、产品合约 1、Owner 与来源 3、真实接力 1 均通过。一次普通环境错跑产品合约缺少数据，改用专用隔离环境复跑通过。历史核验与当前恢复按钮层级冲突已修正并回归。缺指定的旧会话存档，跳过 1 项。
- 首轮 TASK-EE85BC 将对话事件误解为路径。修复后原输入在调用、分派和并行启动三处重放通过。下一轮在线任务未生成同型事件引用。真实 PRD 使用 P0 隔离快照，最后的提示压缩和 Git 凭证措辞改动由自动化覆盖。未在线重跑全部轻量与 Swarm 组合，按约定跳过安装。模型启动遇到工作区路由超时，受控重启后恢复，另有旧窗口回收失败记录，仍需验证无干预冷启动。
- 证据位于 /tmp/zf-rc-fix-20261225T1142Z，含 final-proof.json、live/lab61/qa.json、session-models.json、relay-models.json、realreplay-final.log、plan-replay-final.log、realchannel2.log、snapshots.log、swreplay.log 和回归日志。实现笔记 docs/impl/rc-delivery.md 依仓库忽略规则仅在本地保留。
- [内网验收报告](http://10.9.100.141:8008/zaofu-rc-fix-1225/) 已核对 HTTP 200 和文件一致性，桌面与手机宽度均加载六张内嵌截图。已停止本轮隔离工作进程和浏览器，保留证据目录。
