# Issue、Light 与浏览器 5.2

> 状态: done
>
> 实现 commit: 22ee6ed6 feat: enable sandboxed browser checks and add plan-free Issue and PRD Light 5.2 workflows

用户已批准开启浏览器并将 Issue 和轻量工作流对齐至 5.2。来源为 webchat:01a25882-5d13-71e0-a634-fe7281b1f161。基线 102cb008。执行前生成了[本地规格](../../docs/spec/issue-light-browser-v52.html)。

- [x] AC-1 启用浏览器 -> verify: 主对话未确认时返回 409，确认后通过四次 MCP 调用，agent-browser 和独立 Playwright 均通过。错误预期触发失败并留录像。保留显式关闭策略。
- [x] AC-2 注册与安装 -> verify: CLI、Web 和受控提案均能使用 5.2.0。两类新项目各安装 4 个角色方法。拒绝类型不符、无效宽度和需要 Plan 的轻量方案。
- [x] AC-3 跳过计划 -> verify: 已批准的两个新请求分别首派 fix-lane-0、dev-lane-0。每次只产生一份任务图，Verify 和 Judge 保留。混合项目的 Issue 预览排除其他流程的 Plan。
- [x] AC-4 回归 -> verify: 影响范围测试 5,274 通过、7 跳过。Web 构建、类型和单元检查通过。哨兵 55 通过、1 跳过，流程冒烟 10 通过，模拟启动 4 通过，Docker Chromium 界面 3 通过。各组单列，计数不相加。

[安装说明](../../docs/manual/operations/skill-scope-evaluation.md) · [实现记录](../../docs/impl/214-issue-light-browser-v52.md) · [浏览器回执](../../reports/issue-light-browser-v52-20261218/browser/thread-report.html) · [验证记录](../../reports/issue-light-browser-v52-20261218/verify2.json)

新 Issue 默认安装 5.2，PRD Light 显式选用。已有项目、5.1 完整版默认与在途运行不迁移。
工程验收 4/4。启动测试使用脚本提供方和真实调度，覆盖两个新样例至首次实施派发。未测真实模型下的修复、终审和发布。浏览器测试使用静态样例和模拟的模型指令，未授权外部访问。规格、实现记录和原始证据按仓库约定留在本地。
