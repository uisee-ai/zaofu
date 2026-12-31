# 统一监控页面的连接状态展示

> 状态: done · 2026-12-21 · dev_nightly_1220 · 01689514
> 实现 commit: 101fd0df fix: show workspace connection status only in the navigation rail

跟进已批准的工作区工具栏优化。用户反馈 Monitoring 下 Loop、Delivery 等页面的搜索旁仍有 synced。

- 打开 Loop、Traces 及 Delivery -> verify: 搜索和终端之间无连接文字或工作区刷新按钮。
- 打开 Delivery 下的 Runs 和 Events -> verify: 子页面使用相同顶栏，不重复展示状态。
- 点击侧栏连接指示点 -> verify: 能查看状态并刷新，异常重试和事件流不受影响。
- 更新本机预览 -> verify: 将用户当前 Loop 页刷新到最新构建并留在内置浏览器。

## 验收记录

- 在原预览中复现 Loop、Traces、Delivery 下 Runs 和 Events 搜索旁的 synced。删除按监控页面额外显示工作区状态的逻辑，所有页面共享侧栏连接状态点和操作面板。
- 基于 `01689514` 完成开发验证，覆盖全部 10 个变更路径。10 项 Python 检查、前端类型检查和单元测试通过，`npm test` 和 `npm run build` 通过。
- Codex 内置浏览器使用本机独立只读项目与实际读取接口，在 `http://127.0.0.1:18470/?project=zaofu-e0b2ff00&page=behavior-loop` 更新并保留用户 Loop 页。手工走查 Loop、Delivery、Traces、Open Runs、Open Events 及多个监控子视图。各页搜索与终端之间都不再显示同步状态或工作区刷新按钮。点击状态点可查看连接信息，刷新完成后按 Esc 返回原页。未改动订阅和恢复逻辑，未重复注入断线或调用模型。
- 本机证据在 `reports/zaofu-monitor-toolbar-20261221/`，包括前后截图、`navigation.json`、测试日志和回执。无 Docker，未运行 Playwright 自动化。具备 Docker 环境时在容器 web 目录执行 `npm run e2e -- tests/workspace-rail.spec.ts tests/board-first-paint.spec.ts tests/web-terminal.spec.ts`。
