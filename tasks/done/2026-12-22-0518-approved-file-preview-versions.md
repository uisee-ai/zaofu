# Main Agent 文件预览的版本选择

> 状态: done

用户授权优化 Preview，覆盖 HTML、Markdown 等文件，保留安全校验并部署到 claw02 验证。

- step -> verify: 为发生版本变化的文件提供最新与历史入口 -> 用同一文件的两个版本验证内容、切换和刷新。
- step -> verify: 保持项目、检出、路径与快照绑定，保留 HTML 沙箱 -> 确认不自动执行过期脚本，校验失败不展示不可信内容。
- step -> verify: 部署到 claw02 -> 从青蛙过河的原对话入口试玩，核对历史版本，补充 Markdown 验证。

> 实现 commit: 0b3d8081 fix: offer current and historical versions for changed file previews

## 验证记录

- 本地基线 `c12c1c11`。以 6 个 worker 运行 `scripts/dev-verify.py plan` 和 `run`，退出码均为 0。315 项 Python 测试通过、12 个警告，Web 类型检查、单元测试及生产构建通过。预合并检查 55 项通过，1 项跳过（公开导出不含 docs/design）。
- 容器内 Chromium 运行 `main-agent-response.spec.ts`，20 项通过。模拟接口覆盖 HTML、Markdown、TypeScript 源码切换、刷新、历史内容不符、截断、路径或工作树错配。旧 HTML 在选择前不执行，历史不可用时不以当前版本替代。
- claw02 以在运行的 `366086a4` 为基线仅部署本次 Preview 改动。首次探测未声明 HTML 导致 401 和回滚，修正探测后重试成功，223 个部署文件摘要一致。服务保留登录保护和回滚副本。
- 真实内置浏览器从 lotus-hop 对话打开历史游戏 `4f875660`，核实暂停，再切换至最新游戏。第一关完成 2 跳、收集 1 星，暂停、重玩和刷新有效，两个版本的 iframe 均为 `allow-scripts`。未进行全关卡测试。
- 真实 Codex 生成试玩说明快照 `c6c10575`，补充游戏操作的提交为 `5990a29`。预览标题与正文、源码、刷新对应所选版本，未变更游戏 HTML。未单独运行 Claude Code。
- 本地证据 `reports/zaofu-preview-versions-20261222/index.html`，内嵌 10 张截图。1280 和 375 像素宽度均通过离线加载和横向溢出检查。
