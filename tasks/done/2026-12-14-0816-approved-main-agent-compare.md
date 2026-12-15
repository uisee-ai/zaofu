# Main Agent 同源并行候选与入口能力校验

> 状态: done
> 实现 commit: f8a0dff4 feat: compare parallel Main Agent forks and validate provider availability

从 b65eb54f 继续已批准的第一批。GitLab 离线，使用本机 zao-test 的隔离副本。

- 选择历史回复，之后修改主目录，再并行派工 -> verify: 两个独立聊天和工作树取同一冻结版本，主目录不动，缺失快照或 Fork 失败须明确提示。
- 令 B 在启动前失败再重试 -> verify: A 不重发，旧回执不能覆盖，启动结果不确定时禁止盲重试。
- 刷新比较并选择 -> verify: 可核对 Diff、同一测试、时间与可用费用，继续选中成员，保留另一工作树，不合并不发布。
- 切换主聊天、Team、Browser -> verify: 复用 Provider 可用性，缺能力时服务端拒绝派工，保留历史查阅。

## 验收结果

- 父聊天选中一条真实 Codex 回复。检查点文件树 8c4fabe7cde6，两条开发回合起点一致。建立快照后修改的父目录标记未带入候选，父目录 index.html 保持原样。
- 在临时服务拦截 B 首次创建工作树。A 只启动一次，B 第二次获得独立线程和工作树。两端同时待批 30.71 秒，逐项批准一次。两份真实交付均修改同一文件，补丁摘要 237e267344be，交付树 478a6fa6a2ae。费用未返回。
- 两边分别执行相同的 model.test.mjs，各通过 4 项，回执 f7a4cd1c3466 和 8239f4975538。断网 Chromium 分别核对父目录、A、B 的文案位置与 2 → 1 → 2 → 2 列表变化。重启服务后选择 B，刷新后沿用同一原生会话正确复述文案。A 留在原轮次。
- 自动化覆盖同请求重放、旧尝试迟到、未知派发、错误版本、测试文件变化、工作树变动及 Provider 失效。真实运行仅本机 Codex，Antigravity CLI 本机缺失，未复测跨节点接力。实测后补充派工键隔离，最终版本由自动化覆盖。
- 基线 b65eb54f，23 个变更路径。dev-verify plan/run 的 174 个 Python 文件共 1918 通过，28 条依赖警告，Web 类型检查和单元测试通过。聚焦 48 通过、1 跳过。预合并检查 54 通过、1 跳过。前端构建和包大小检查通过。容器 Chromium 149 的 15 个交互场景全部通过。未宣称全仓或发布验证。
- 本机未跟踪的 reports/approval-scope-1213/compare-run/index.html 包含 14 张截图、两份补丁和回执，approval.html 已链接。docs/impl/main-agent-compare.md 为本地实现说明。临时副本无远端。未合并、推送或访问 GitLab。
