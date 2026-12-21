# 统一工作区刷新入口

> 状态: done · 2026-12-21 · dev_nightly_1220 · adfb6a36
> 实现 commit: 65dbc689 fix: keep workspace refresh in the connection panel on every page

跟进已批准的 P0–P2 导航优化。用户在概览等页面仍看到工作区刷新图标，要求与 Chat 一致。

- 打开 Overview、Tasks 和其他主导航页 -> verify: 顶栏保留搜索和终端，不再提供工作区刷新按钮。
- 切换至 Loop、Traces -> verify: 监控页保留实时状态，顶栏不再显示刷新图标。
- 从连接状态点打开面板 -> verify: 可手动刷新当前工作区，关闭后仍停留在原页面，页面内部的局部刷新动作不受影响。
- 重新构建本地预览 -> verify: 在内置浏览器核对用户截图对应的 Overview 页和窄屏布局。

## 验收结果

- 在用户打开的本机概览页复现了搜索右侧的工作区刷新按钮。移除共享顶栏里的刷新入口和样式，工作区刷新和异常重试统一放在连接面板。
- 基于 `adfb6a36` 对全部 11 个改动路径运行开发验证，10 项 Python 检查、Web 类型检查和单元测试通过。`web/` 下的 `npm test` 与 `npm run build` 通过。
- 在 Codex 内置浏览器手工核对本机只读样例项目 `http://127.0.0.1:18470/?project=zaofu-e0b2ff00&page=project`，使用实际 Web 构建和项目读取接口。Chat、Overview、Inbox、Tasks、Work items、Workflows、Automations、Delivery、Loop、Traces、Open Channels、Settings 共 12 页顶栏均保留搜索和终端，均没有工作区刷新按钮，Loop 和 Traces 仍显示实时状态。
- 在 Overview 的连接面板点击刷新，出现刷新中提示，收起面板仍为 Overview。390 像素窄屏检查了工具栏和页面宽度，无横向溢出。用户原概览页已重新载入。证据保存在本地 `reports/zaofu-toolbar-refresh-20261221/`，包含修改前后截图、`navigation.json`、验证日志和回执。
- 本机无 Docker，未运行自动化 Playwright 套件。具备规定环境时在 Docker 的 web 目录运行 `npm run e2e -- tests/board-first-paint.spec.ts tests/workspace-rail.spec.ts tests/workbench.spec.ts tests/web-terminal.spec.ts`。本次未触发模型调用或写入真实项目数据。
