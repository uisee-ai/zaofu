# Main Agent 文件预览的版本选择

> 状态: active

用户授权优化 Preview，覆盖 HTML、Markdown 等文件，保留安全校验并部署到 claw02 验证。

- step -> verify: 为发生版本变化的文件提供最新与历史入口 -> 用同一文件的两个版本验证内容、切换和刷新。
- step -> verify: 保持项目、检出、路径与快照绑定，保留 HTML 沙箱 -> 确认不自动执行过期脚本，校验失败不展示不可信内容。
- step -> verify: 部署到 claw02 -> 从青蛙过河的原对话入口试玩，核对历史版本，补充 Markdown 验证。
