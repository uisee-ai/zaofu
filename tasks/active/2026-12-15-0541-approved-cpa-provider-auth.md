# 统一 Codex CPA 认证判断与凭据轮换
> 状态: active

基线为 dev_nightly_1213。覆盖 Main Bot、Channel、Workflow 使用原生客户端和云端托管 Wrapper 的本地就绪判断，以及 tmux 新会话的凭据轮换。

- 已选 Provider 使用环境凭据或凭据命令 -> verify: 可用时通过，缺少所选变量时拒绝，Web 列举不执行凭据命令。
- 切换凭据并重建 worker 会话 -> verify: 新会话使用新值，凭据不进入命令日志。
- 在 8001 和 k3s 目标分别运行候选 -> verify: 核对版本、原生或托管凭据路径及实际结果。
