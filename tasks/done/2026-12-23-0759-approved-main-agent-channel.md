# Main Agent 在项目隔离下创建频道

> 状态: done
> 实现 commit: 23c52bc6 fix: create and start Channels from isolated Main Agent chat

用户批准 P0–P2，基线 dev_nightly_1220 / 6032e7d6。只在本机临时项目验证，保留现有授权与确认机制。

- step -> verify: P0 在 Main Agent 当前回合提供频道创建所需规则 -> 自然语言首轮出现确认卡，不出现跨项目授权，不提前创建，确认后仅创建一个频道并发起讨论。
- step -> verify: P1 兼容 Git 2.34.1 -> 本机系统 Git 与新版 Git 都能读取工作区，不放宽项目和分支校验。
- step -> verify: P2 分离来源、议题与协议元数据 -> 频道只收到讨论议题，回复可读，来源与审计信息保留，刷新后仍可见。
- step -> verify: 真实 Codex 与模拟模型分开验证，更新本机 HTML 截图报告，报告覆盖范围与限制。

## 验证结果

- 真实 Codex。使用系统 Git 2.34.1、Codex CLI 0.172.0、Podman 中的 Playwright 与 Chromium 149.0.7827.22。在本机 5 个独立临时项目中从 Main Agent 发送中文自然语言，2 次指定模板用途和模式，3 次直接要求建频道聊注册。逐轮验证首张确认卡出现前后、刷新持久性及独立权限快照。最新中文界面一轮使用「创建并开始讨论」，刷新后为「已回复」。
- 每轮确认前 0 个频道，确认一次后创建 1 个频道并邀请 6 人，启动 1 次普通讨论，由默认综合分析师回复 1 次。没有跨项目目录请求、额外任务或工作流。首帖仅含议题，原始来源事件 ID 和摘要仍在。另用 1 个真实项目验证只咨询不创建。
- 模拟模型。另用 1 个独立 Web 环境完成建频道与讨论回归，模拟模板加入 5 名成员。所有项目操作仅通过 Web 界面，读取 API 与事件用于验证。
- 测试边界。Main Agent 快照为 project_writer、当前项目目录与只读沙箱。综合分析师的逻辑角色为 read_only，独立 Codex 沙箱仍为 danger-full-access。未改变权限策略，未验证该进程的系统级越界阻断，未覆盖远端、Claude Code、自定义模板或多视角讨论。
- 确定性与本机。与 6032e7d6 比较，dev-verify 的整体运行被 SIGTERM 中断。按最终 plan 分批执行相同的 346 个 Python 测试文件，使用 Git 2.56.0。4,375 项通过，2 项需远端 OpenClaw 的用例跳过，16 项按测试标记排除。1 项目录检查在本机失败，原因是旧的 examples/ 运行目录仍在。保留该目录并导出干净源码后，基线检查和应用改动后的同文件 7 项均通过。 系统 Git 另跑 100 个兼容性测试通过，聚焦的 227 个用例通过，各组有重叠，不重复汇总。
- Web 构建、体积预算、翻译与设计令牌检查、类型检查和全套 Web 单元测试通过。dev-premerge-gate 通过 55 项，公开检出不含 docs/design，跳过 1 项。
- 证据。本地 reports/zaofu-main-agent-channel-20261223/index.html 与 verification.json。保留 before.html 与旧截图。Chromium 已检查 10 张新截图、8 张旧截图、放大与关闭、390px 窄屏。报告和本地实现说明由 Git 忽略。临时服务、凭据与项目已清理。
