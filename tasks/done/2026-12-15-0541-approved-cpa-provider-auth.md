# 统一 Codex CPA 认证判断与凭据轮换
> 状态: done
> 实现 commit: 008f1d51 fix: honor native provider credentials across admission and worker launches

基线为 dev_nightly_1213。覆盖 Main Bot、Channel、Workflow 使用原生客户端和云端托管 Wrapper 的本地就绪判断，以及 tmux 新会话的凭据轮换。

- 已选 Provider 使用环境凭据或凭据命令 -> verify: 可用时通过，缺少所选变量时拒绝，Web 列举不执行凭据命令。
- 切换凭据并重建 worker 会话 -> verify: 新会话使用新值，凭据不进入命令日志。
- 在 8001 和 k3s 目标分别运行候选 -> verify: 核对版本、原生或托管凭据路径及实际结果。

## 验证结果

- 174 项定向回归通过，覆盖 Main Bot、Channel、Workflow、托管 Wrapper、启动、共享进程与真实 tmux。哨兵测试 54 项通过、1 项跳过。前端类型、单测和生产构建通过。
- 8001 运行实现提交，真实 API 回报 Codex 已配置，浏览器模型选项可用。使用同一 CPA 的两个隔离 `env_key` 配置均通过三入口认证检查和原生真实推理。
- 在 `ctr-0` 对应的 k3s Pod 核对候选认证路径。保留部署版本模型策略的临时集成中，Codex、Claude 认证通过，Claude 真实返回精确标记。
- 验收边界：8001 的已配置 workspace 操作令牌返回 403。已鉴权的隔离 Dashboard 和云 Pod 上，只读 Codex 发送均被独立的网络命名空间沙箱预检拦截。nightly 原版与部署版的 `cpa_model_policy` 配置不兼容。本次仅验收认证修复，不将所有业务入口标记为端到端通过。
