# 取消跨页加载时的原生进度条

> 状态: done
> 实现 commit: bfc41568 fix: remove indeterminate loading bars from workspace pages and panels

用户要求更新 dev_nightly_1225，检查 Inbox 至 Automations 及其他页面，取消截图中的不定进度条。起点为快进后的 16358b81。

- step -> verify: 检查页面和面板的加载分支 -> 覆盖首次打开、切页、等待接口和刷新，保留任务完成度。
- step -> verify: 使用受控延迟验证 -> 短请求不闪进度条，慢请求有可读反馈，数据到达后反馈消失，失败能重试。
- step -> verify: 执行构建和相关浏览器回归 -> 核对 Inbox、Tasks、工作项、自动化及设置等入口。

## 验证结果

- 在快进后的代码上用 Chromium 延迟请求，复现了切换到工作项和自动化时的蓝色加载条。Inbox 自身原来使用文字提示，已统一其路由加载反馈。移除了页面和面板的 10 处不定进度条，保留 5 处实际计数。加载超过 500 毫秒时以本地化状态文字反馈。实现说明见本地 docs/impl/08-web-loading-feedback.md。
- 以 16358b81 为起点，dev-verify 计划及执行通过，包含 10 个指令契约测试、类型检查和 Web 单元测试。样式、翻译、生产构建及包大小检查通过。
- 使用 Podman 运行本机 mcp/playwright 镜像，Chromium 149.0.7827.22。在本机 18146 的 Vite 开发服务运行浏览器回归，49 项通过。18147 上生产构建预览复跑其中 9 项，全部通过。新增用例观察导航期间短暂挂载的进度条，检查慢加载、接口失败、重试恢复和切走后旧请求返回。接口为测试数据，没有访问或部署 142。
- 本地截图及日志位于 reports/loading-bars-20261228-0325/。临时预览已关闭。本次仅在 dev_nightly_1225 本地提交。
