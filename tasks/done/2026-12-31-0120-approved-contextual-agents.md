# On-demand Subagents, Swarm and Channel handoff

> 状态: done
> 实现 commit: 91df1a5b3 feat: surface subagents and Swarm on demand in Main Agent

- P0 · Open a fresh chat -> verify: no permanent Team or Swarm control, discover /assign and /swarm through the composer, keep aliases, explicit authorization and safe defaults.
- P1 · Delegate and run a swarm -> verify: scoped activity and decisions are reachable while running. Closing a panel leaves work intact. Completed work, private replies, versions, approvals and receipts remain accessible after reload.
- P2 · Link agents to a Channel topic -> verify: private directed follow-up and the shared board remain separate from ordinary discussion, return to the original chat, preserve legacy operations and check narrow layouts.
- Use a single UI/UX case with local Codex -> verify: capture all three journeys using the in-app browser, distinguish live evidence from automated coverage and review an offline HTML report.

## 验证结果

- 本机以 6b7fade90 为基线执行 dev-verify plan 与 run。231 个 Python 用例通过。前端类型、单元、翻译、字号、构建和包体积检查通过。
- Podman 容器中 Chromium 通过生产构建 25 例和开发服务 12 例，覆盖窄屏、历史入口、决策与范围确认。固定数据用例和真实模型分开计数。
- 内置浏览器在同一 Papertrail 隔离项目、同一主会话使用真实 Codex 完成 17 轮。文案助手 3 轮，主会话 2 轮，两块看板分别 7 轮和 5 轮。只读评审的 Design 和 Keyboard 执行重叠 13.656 秒。分别验收文案 v2、频道追问 v3 及两个看板的 v1。
- 复现并修复从频道返回时独立助手误计和验收摘要消失的问题。刷新同一会话后显示 1 位独立助手。两块看板可切换，定向消息未出现在普通话题中。
- 真实案例覆盖部分锁定、全锁与零选择。当前权限未写入项目根目录。预览时将模型输出的两处 vh 外边距改为像素，保留安全校验。核实取消焦点、Tab 循环、回车、剩余复选框焦点及状态文本。未实测读屏器播报、多工作树写入或 CC。
- 本地报告 zaofu-subagents-validation/index.html 内嵌 52 张实测截图和 3 张自动化截图。已复测前后版本、重置、筛选、原图及键盘翻页，逐张检查全部 55 张内嵌图片。
