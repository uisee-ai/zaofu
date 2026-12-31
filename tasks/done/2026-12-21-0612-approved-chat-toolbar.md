# 工作区连接状态与 Chat 工具栏优化

> 状态: done · 2026-12-21 · dev_nightly_1220 · 269084ab
> 实现 commit: 4e5dc8d4 feat: streamline Chat navigation and workspace controls

用户批准 P0–P2 优化并在本地查看。仅调整 Web 导航和状态展示，保留现有数据源及权限。

- P0 打开 Chat 和 Channels -> verify: 正常连接时无常驻同步文字和刷新图标，侧栏可查看状态和手动刷新，异常时有恢复入口。
- P1 打开 Chat -> verify: 合并两层标题栏，保留会话、团队、工作区差异、终端及上下文入口，Git 分支只显示一次。
- P1 使用快捷键和搜索入口 -> verify: 均能进入工作区搜索，支持键盘退出并返回原焦点。
- P2 切换页面 -> verify: 概览和任务可刷新，监控页保留实时状态，设置页不占用状态工具栏。窄屏能访问导航和关键操作。
- 本机预览 -> verify: 完成构建和回归核查，打开当前代码的 Chat 页供用户查看。

## 验收记录

- 基于 `269084ab` 检查全部 18 个变更路径。开发验证计划与执行通过，含 10 个 Python 检查、Web 类型检查和单元测试。`web/` 下的 `npm test` 与 `npm run build` 通过，最大分块 479226 字节，低于 500000 字节上限。
- 在 Codex 内置浏览器手工走查本地构建和独立只读样例项目 `http://127.0.0.1:18470/?project=zaofu-e0b2ff00&page=chat`。工作区接口来自本机服务，跳过示例初始化向导。未修改 8001 服务，未发送消息或调用真实模型。
- P0 通过。点击状态点可查看连接和快照信息、手动刷新。临时实例模拟事件流首连中断，提示重连，点击重试后事件流从 HTTP 204 恢复至 200，状态重新变绿。
- P1 通过。桌面单行标题显示变更统计，分支仅展示于输入框下方。打开差异可查看样例 README.md。Ctrl+K 或点击搜索打开面板，Esc 返回原焦点。真实空结果停留于 Chat，模拟命中时面板同时显示一条任务、事件和追踪记录。
- P2 通过。Chat、Channels、Settings 无常驻刷新，Overview、Tasks 保留刷新，Loop、Traces 保留实时状态与刷新。桌面、752 像素内置窄窗、390 像素手机布局均核查。用户预览已打开，临时故障与搜索模拟服务已停止。
- 本地验证证据保存在 `reports/zaofu-chat-toolbar-20261221/`，包括 `receipt.json`、构建和测试日志、`chat.jpg`、`toolbar.jpg`、`mobile.jpg`、`connection.jpg`、`retry-fixture.jpg`、`search-fixture.jpg` 等。
- 本机没有 Docker，未运行 Playwright 自动化，浏览器手工操作单列。具备项目规定的 Docker 测试环境时，在容器的 web 目录运行 `npm run e2e -- tests/workspace-rail.spec.ts tests/workbench.spec.ts tests/board-first-paint.spec.ts tests/web-terminal.spec.ts`。
