# 统一监控页面的连接状态展示

> 状态: active · 2026-12-21 · dev_nightly_1220 · 01689514

跟进已批准的工作区工具栏优化。用户反馈 Monitoring 下 Loop、Delivery 等页面的搜索旁仍有 synced。

- 打开 Loop、Traces 及 Delivery -> verify: 搜索和终端之间无连接文字或工作区刷新按钮。
- 打开 Delivery 下的 Runs 和 Events -> verify: 子页面使用相同顶栏，不重复展示状态。
- 点击侧栏连接指示点 -> verify: 能查看状态并刷新，异常重试和事件流不受影响。
- 更新本机预览 -> verify: 将用户当前 Loop 页刷新到最新构建并留在内置浏览器。
