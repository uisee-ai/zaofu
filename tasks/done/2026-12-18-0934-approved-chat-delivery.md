# Main Agent 对话交付与人工介入

> 状态: done · 2026-12-18 · dev_nightly_1217 · d22190fb
> 实现 commit: ccf23a94 feat: bring verified delivery, recovery and reviewer handoffs into Main Agent chat

用户授权将 P0–P2 与 Orca 人工介入体验落实为 HTML 规格并实施、用最小任务验证。规格在本机 `docs/spec/2026-12-18-chat-delivery.html`，报告目录 `reports/zaofu-chat-delivery-20261218`。不合并或推送。

- P0 简化已准备的轻量交付入口 -> verify: 原会话简报可启动，版本漂移、跨线程、配置变更与阻塞保持原审查路径。
- P0 统一交付与可操作预览 -> verify: 显示目标、前序与后续、绑定版本的反馈，隔离静态页面支持本地表单交互并拒绝危险引用。
- P1 运行团队与对话内人工介入 -> verify: 运行、排队、历史尝试、恢复影响和下一步可区分，重试需理由和确认，沿用版本与授权检查。
- P1 独立委托与回执 -> verify: 原交付中向只读团队成员提出问题或委托复核，结果绑定原运行，不能跨项目或使用变更后的工作区。
- P2 成员经验与浏览器验收 -> verify: 在当前会话复用成员及其历史与经验，已配置浏览器操作可从交付发起，过期或不可用须明确显示。
- 最小任务 -> verify: 交互控件、版本反馈、介入路径与原始证据关联，区分脚本模型、真实 API、浏览器及未覆盖项。

## 验证与边界

- 规格中的 P0–P2 共 8 项已实施。实现说明在本机 `docs/impl/chat-delivery.md`，已更新的规格为 `docs/spec/2026-12-18-chat-delivery.html`。独立报告为 `reports/zaofu-chat-delivery-20261218/index.html`，含 26 张截图。上述材料按仓库规则仅保存在本机。
- 以 d22190fb 为基线执行 `scripts/dev-verify.py plan` 和 `run`，显式补充交付、团队、浏览器与工作流提案测试。1,813 项 Python 测试通过，29 条警告。Web 类型与单元测试通过，`npm run build`、`npm test`、`git diff --check` 通过。独立的 116 项专项回归和 34 项工作流与恢复测试均通过，与上述测试存在重叠。初次隔离回归缺 Git 模板，用本机已有 Git 及配套模板重跑。回执存放于同一报告目录的 `checks/`。
- Codex 内置浏览器在独立回环项目验证。端口 18345 的轻量 Issue 使用模拟执行器，REQ-COUPON 提交一次，HTTP 202，收到真实派发和 fix-lane-0 的启动事件。300 秒无输出后触发恢复，旧尝试仍在占用，重派被暂缓。未产生完成凭据。对照材料见 `submission-evidence.json`。
- 端口 18341 的已完成交付来自独立 Git 测试样例。SUNSET 点击和回车显示 ¥298，错误码恢复 ¥336，草稿附版本、视口及运行。端口 18342 实际请求仅重试验证，受理后显示事件编号。端口 18344 的只读成员通过真实团队 API 接收两轮委托，检查显式引用、原版本与回执关联，模型固定回复 Recorded。并行输出、同一目标验证与恢复后继续执行由脚本模型回归覆盖。
- Podman 隔离容器内用 agent-browser 0.45.0 和 Chrome 149.0.7827.22 运行两次四步旅程。内联脚本被策略拦截，将样例脚本作为独立 Git 文件列入 assets 后两条断言和截图哈希均通过。缺少 Docker CLI 与守护进程套接字，未运行 Docker Playwright 套件或真实模型驱动的独立复放。未验证跨项目记忆与物理移动设备。
- 两个临时工作流均已通过项目内 `zf stop --include-run-manager` 正常停止，测试 Web 服务已关闭。没有改动开发项目的运行状态。当前分支本地提交，未合并或推送。
