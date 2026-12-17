# Dashboard 能力诊断与显式纯文本对话

> 状态: done

用户批准实施第一、第二阶段。基线 `de049783`，分支 `wip/codex-20261215-cpa-auth`。

1. 拆分 Web 授权、Provider 凭据、推理、工具执行的诊断 -> 验证凭据提示不等同于已推理，沙箱失败不误报为登录失败。
2. 仅为原生可强制禁用工具的客户端增加显式纯文本入口 -> 验证无工具、无动作、无降级及异常、恢复和权限边界。
3. 回归默认路径与真实对话 -> 分列模拟、主机、真实 Provider 和 Dashboard 结果，记录未覆盖项。保持订阅与 CPA 原有认证、控制器、审批和工作流。

本批次不发布或改动集群。

> 实现 commit: 53f4b698 feat: separate Dashboard provider diagnostics and add native text-only chat

## 结果

Web 操作授权失败、Provider 凭据不可用、模型调用及工具阻断分开报告。仅文本是每线程显式选择，单条消息独立运行，使用空工具目录及独立临时目录。原生初始化需确认工具和 MCP 都为空。授权范围之外的输入、自动恢复、工具或动作提案均不能进入普通执行路径。默认 Ask、Plan、Team、Channel 和 Workflow 沿用原配置。

仅兼容的 Claude Code CLI 提供仅文本。Codex 0.171.0 在空动态工具和空环境下仍能向模型提供 additional_tools，配置的 MCP 仍会启动。Antigravity、DSH 和 Qoder 暂无已验证的等价禁用机制。

## 验证

- 以 `de049783` 为基线执行 dev-verify plan 和 run。最终确定性测试 2526 项通过，Web 类型检查和单测通过。独立生产构建通过，Playwright 18 项通过。补充运行审批、WebChat、Team 等测试 164 项通过，凭据、协议和结构测试 75 项通过、1 项跳过。各批范围有交集。额外翻译检查的三条 Fork 文案缺失在基线上同样复现。
- 已鉴权临时 Dashboard，英文桌面及中文窄屏刷新后发送。原生 Claude CLI 对接模拟上游，工具数为零，界面显示输入 150、输出 8。无效网页令牌返回 403。Codex 的 Ask 和 Plan 均在主机只读命令探针失败，界面显示未推理，无用量。
- 本机原生 Codex CPA 对照返回 ZF_NATIVE_E555FC34，输入 11923、输出 10。Antigravity ACP 常规只读回合返回 ZF_AGY_FAFB8DCE，输入 10016、输出 139。未单独验证订阅账户类型或 DSH、Qoder 真实推理。
- k3s 测试工作区 jump-fish 以临时适配器和已部署控制器经受管 Claude CPA 调用 gpt-6-astra。流式与最终回复均为 ZF_TEXT_C1EDEA8B，输入 567、输出 12，控制器已计量。整份分支不兼容现网 WorkspaceConfig 的 cpa_model_policy 字段，未替换部署或 8001，未验证新版本的云端网页。
- 本地脱敏回执及截图在本 worktree 的 `reports/cpa-provider-auth-20261215/text-chat/`。
