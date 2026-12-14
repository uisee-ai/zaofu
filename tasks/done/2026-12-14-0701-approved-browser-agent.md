# Browser Agent 首批 · 无桌面环境与首条业务验证

> 状态: done
> 实现 commit: 22ae92db feat: verify issue boards from Main Agent with scoped MCP and Playwright replay

基线 31cc14b9。原评审稿 2026-12-14-0701-browser-agent。首批包含阶段 0–1，GitLab 离线，阶段 2–3 留给下一次评审。

- 主机与节点预检 -> verify: 记录版本、真实启动、隔离和浏览器回收，分开记录受阻组合。
- 父聊天启动 zao-test 场景 -> verify: 本机 Codex 与 .142 Antigravity CLI 分列真实调用及截图，检查 2 → 1 → 2 和刷新后数据。
- 独立重放与故障恢复 -> verify: Playwright 使用新数据环境，仅在可安全接替时切换一次，拒绝、断言失败或不确定写入不可自动重试。
- 本地报告 -> verify: A1、A4、A7 的检查、证据绑定、测试和未覆盖项可复查。

## 验收记录

- A1 在 zao-test 的本地隔离副本 11039ad 上，通过聊天输入框的 ＋ 和 /browser 进入 Team，核对范围后执行。首组本机 Codex 0.172.0 与 .142 Antigravity CLI 1.5.30 各调用四次 zfboard/board_step。每端使用 agent-browser 操作后，再用全新的 Playwright 会话独立验证。列表 2 → 1 → 2 → 2，所有会话内工单标识与内容保持不变。Dashboard 重启后两端再次通过。
- .142 的 Docker 28.0.2 启动 Chromium 时沙箱不可用。未关闭沙箱。节点上的 Antigravity 使用测试专用 SSH 转发连接本机工具，浏览器在本机运行。没有验证 .142 原生浏览器和产品级跨节点调度。
- A4 注入主工具缺失，实际 Playwright 接替一次，随后在另一会话重放。拒绝、停止、断言失败和不确定写入用受控测试检查，均没有接替。另在网页停止一轮 Codex，确认重复停止无新增调用。重启前后五条历史的状态和摘要一致。
- A7 本机 agent-browser 0.45.0 原生、rootless Podman 3.4.4 容器以及容器 Playwright 各跑一轮初启、十轮连续和两轮并发，共 39 轮全部通过。原生内存仅记录驱动进程。早期大帧传输丢失造成独立重放阻塞，改为分块确认，保留早期回执。无本轮残留浏览器和容器。
- 针对性 Python 测试 55 通过、1 跳过。浏览器交互测试 4 通过。Web 构建、类型、单元、体积预算与 Python wheel 内容检查均通过。合并前检查 54 通过、1 跳过，流程冒烟 10 通过。
- 相对 31cc14b9，dev-verify 关联 Python 回归 15,154 通过、21 跳过、47 失败。对 13 个失败测试文件分别在当前改动和基线副本复测，失败用例集合一致。未修改无关基线问题。完整回归仍为失败。
- 本地报告 reports/approval-scope-1213/browser-run/index.html 包含界面、实际模型调用、视频、重放、负例和基线对照。断网容器复查四份导出 HTML 中的 32 张截图和 8 段视频。细节见本地 docs/impl/main-agent-browser.md。忽略目录中的报告和说明未纳入提交。
- 仅用于可信的静态工单台。模型按步骤调用，控件定位与断言固定。未启用任意网页探索、实时接管和补丁交付。阶段 2–3 留待评审。GitLab 离线，没有推送。
