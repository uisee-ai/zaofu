# Dashboard provider turn verification

> 状态: active

- 使用与回合一致的原生 Codex 权限探针 -> verify: 受限启动只依据所选 Codex 配置的结果，失败保留原生错误。
- 从真实 Dashboard 输入唯一消息 -> verify: 记录面板鉴权、回合最终响应及实际用量，单列本机与云端环境。
- 核查聊天诊断展示 -> verify: 区分本回合用量、未上报和零值。

本机 8001 的匿名发送返回 403。独立已鉴权 Dashboard 的浏览器点击发送，
HTTP 202 后回合因 Codex 原生 bwrap 启动失败而终止，用量显示为缺失。
本机原生 Codex 对真实 CPA 的无工具调用通过，输入 11935、输出 11 token。
云端 jump-fish 的受管 Claude 调用通过，输入 4377、输出 11 token。
云端 Codex 只读探针也因命名空间被拒绝而退出。两个部署的 Codex 网页正向验收待办，
依赖面板登录和支持受限 Codex 启动的宿主配置。交互验收回执保存在该 worktree 的
`reports/cpa-provider-auth-20261215/live-followup/`。

8001 的真实旧项目保留了 `kanban:<project>` 默认会话。默认线程使用新版会话 ID
打开时返回 500。兼容读取原线程归属后，概览恢复，并保留新旧会话各自的消息边界。
回归同时定位到 Codex 模型预检引用未定义变量，以及两个仍使用旧预检契约的测试。

> 实现 commit: bfe28bba fix: open legacy dashboard threads in their original conversation

同批提交 `831c474e`、`6e1b4c30`。8001 正在运行 `bfe28bba`，健康检查和前端字节匹配。
浏览器显示 8 条历史助手回复，已核对历史回合输入 170099、输出 4294。
新发送在当前面板会话返回 403。云端临时集成的受管 Codex 回合仍被命名空间策略阻断。
最终聚焦测试 148 项、补充测试 317 项通过。等待部署端允许受限沙箱启动并提供已登录的面板会话。
