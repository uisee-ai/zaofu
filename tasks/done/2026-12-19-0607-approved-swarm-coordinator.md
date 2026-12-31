# Swarm Coordinator P0–P2 与 Main Agent 对比测试

> 状态: done
> 实现 commit: f1b389dd feat: coordinate Swarm interventions and replay reviewed work from Main Agent

用户批准实施上一轮 P0–P2，并通过 agent-browser 从 Main Agent 唤起 Swarm，与 Channel 同题对照，交付 HTML 报告。基线 f2c9dbe9。

- P0 成员向协调者求助 -> verify: 协调者能中途澄清、处理阻塞、重新分配，慢成员不阻止无关成员前进。
- P1 认领、协商和转交 -> verify: 只有当前成员能接单，保留文件和版本授权、独立复核、防重复和预算上限，协调者获得进度与异常。
- P1 转入 Workflow -> verify: 经用户确认后使用已有 Workflow 受控入口，保留来源，不自动验收或交付。
- P2 过程可视化和回放 -> verify: 可从 Main Agent 查看协作、进度、预算，按历史顺序回看，重载或回放不会重派。
- 同题对照 -> verify: 先验证模拟调用与前端，再在隔离项目通过 agent-browser 从 Main Agent 启动 Swarm 和 Channel 对照，HTML 留存原文、过程、质量判断、耗时、限制及证据。

## 验收

- P0。成员可在工作、整合、修订阶段向协调者求助。隔离接口测试让一名成员持续占用，验证其余成员仍能推进。订单 04D 第 4 轮复核早于 Arch 交付，第 5 轮协调与复核重叠。连续两次驳回且有预算时，协调者会指导最后一次返工，不能覆盖 QA 结论。
- P1。04D 第 7 轮 Dev 认领，第 9 轮提交协助，第 12 轮 Arch 整合。协助保持只读，版本复核仍归原作者。还价、拒绝、阻塞、失效版本、越权及重复派工由确定性测试覆盖。模拟成员配合实际 Web 接口，确认 Workflow 仅传入文本和来源，经预览后发出一次计划请求，收到 HTTP 202，停在待审批页。
- P2。Main Agent 中审阅目标后启动，显示进度和预算。浏览器核对共享看板、逐轮回放、无额外 Team 派工与重载。修正汇总过程截取过短的问题，协调者优先读取最新通过的交付。工单 08P 只给评审摘要，08N 已按要求生成九节正文。
- 主机。以 f2c9dbe9 为基线，在隔离检出逐文件核对 19 个路径。dev-verify 选取 52 个 Python 测试文件，765 项通过，前端类型和单元检查均通过。Swarm 专项复跑 17 项通过，包含已选中的测试。前端构建与体积检查通过。Docker Playwright 两个测试文件共 6 项通过。dev-premerge-gate 通过 55 项，公开导出缺少 docs/design 跳过 1 项。原基线可复现的测试替身污染已通过修正调度夹具导入时机解决。
- 真实模型。agent-browser 在 Docker Chromium 操作独立项目。三题五组共 15 次主测，另有 12 次阶段对照与 2 次复测。最终两组 Swarm 六次均由 Main Agent 提议并经确认启动一次。自然组首轮完成 2/3，订单因混淆预占与实售耗尽返工，复测成功。指定协作完成 3/3。Channel 普通对话、澄清模式各 3/3。Multi Lens 为 2/3，会议室首轮等候合成超时，复测已取得综合稿但未收到后续 PM 短稿。复测不替换首轮结果。
- 边界。真实模型只读生成设计文本，评分为人工复读，样本不足以推断稳定优劣。未运行设计中的业务系统、真实写入式团队交付、组合候选版本联测或 Workflow 执行。模拟调用及隔离 Git 验证与真实模型分列。
- 报告。工作区 reports/swarm-coordinator-20261219/index.html 为单文件离线报告。swarm-channel-evidence.zip 附截图、请求摘录、回执、按题终稿和 SHA256SUMS。报告在桌面与 390 像素视口检查通过，归档完整性已核对。这些产物位于 Git 忽略目录，仅保留本地。
