# Terminal 复用 Dashboard 登录与授权恢复

> 状态: done
> 实现 commit: a653bc7e fix: reuse Dashboard authorization and recover terminal sessions safely

统一全局 Terminal 和 Main Agent 的终端入口，沿用 Dashboard 会话与既有服务端授权。保留旧令牌、工作区口令、只读限制与一次性票据。

- 账号登录后打开已有终端、关闭重开、创建终端 -> verify: 使用登录 Cookie，无需输入操作令牌，连接逐次使用独立票据。
- 在未授权的旧模式或只读模式打开两个入口 -> verify: 授权前不创建、不申请票据，旧凭据可通过共享回调恢复，只读不提供写入口。
- 模拟账号服务与终端授权不一致、会话失效 -> verify: 中文提示可手动重连，重新读取登录状态，失效时返回登录；不自动重放创建或接管，也不误清普通业务错误。

## 验证结果

- 以 `812e9aba` 为基线。新增的 9 条终端授权用例修复前 8 条失败，修复后全部通过。旧版 WebSocket 关闭行为另用导航前注册的拦截器复核。
- `python scripts/dev-verify.py run --base HEAD --keep-going` 在提交前通过。前端构建、类型、单元、翻译、样式、包预算和手册检查通过。另跑 Web 访问、WebSocket 和终端路由聚焦测试共 52 条通过。
- Docker `mcp/playwright:latest`（镜像 ID 前缀 `8771dc4666e7`），Chromium 149.0.7827.0 和 Playwright 1.59.1。Main Agent、登录和终端回归共 74 条通过，包含上述 9 条。一次任务引用草稿焦点断言失败，后续两轮通过。另有两条子 Agent 活动用例依赖旧入口「Open zaofu」，基线与本次都超时，未计入通过数。
- 通过 8197 和 8198 上的临时工作区验证账号会话、旧令牌、模拟服务分流 3 组流程。真实登录和 HTTP、WebSocket 通信，模拟 Herdr 及终端输出，未连接真实 Provider。账号模式只带登录 Cookie，撤销后回登录页。分流复现 403，恢复同一服务后手动重连得到 200，未重复创建。只读、一次性票据、跨会话限制保持有效。
- 原 8001 未监听，未确认现场分流。验证记录、截图和回放保存在本地 `reports/terminal-p0-20261213T212846Z/`，入口为 `index.html`。
