# 长流程交付卡请求因轮询反复取消

> 状态: done
> 实现 commit: 3dcf7aea fix: let slow delivery reads finish between dashboard polls

- 8001 的原流程已完成，模块图显示 15 Done，但进入聊天页时交付卡接口刚好每 15 秒被取消。已授权修复运行和展示问题。
- 区分轮询与显式刷新。避免后台刷新抢占在途读取，保留切换项目、更新授权与卸载时取消请求的行为，确保卡住时可以超时恢复。
- 通过 Web 单元、构建和 agent-browser 较慢请求检查，确认真实终态显示。

## 验证结果

- 修改前以 15 秒为周期取消请求，轮询重叠单测失败。修改后运行定时轮询、显式替换、授权切换、卸载、超时和晚到清理回归通过。10 个 Python 自动化用例、Web 类型检查、全量 Web 单元及打包预算检查通过。Vite 构建 169 个 JS 块，最大块 498457 字节。
- 8001 已加载 index-CN51KRrC.js。agent-browser 观测过 60 秒截止时安全释放一次，自动重试约 57.7 秒返回 HTTP 200，已跨过三个轮询周期，交付卡片显示 Verified version、状态 completed。服务端生成成本单列跟踪。
