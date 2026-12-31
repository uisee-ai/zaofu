# Dashboard provider turn verification

> 状态: active

- 使用与回合一致的原生 Codex 权限探针 -> verify: 受限启动只依据所选 Codex 配置的结果，失败保留原生错误。
- 从真实 Dashboard 输入唯一消息 -> verify: 记录面板鉴权、回合最终响应及实际用量，单列本机与云端环境。
- 核查聊天诊断展示 -> verify: 区分本回合用量、未上报和零值。
- 回放同一原生回合的多次用量更新 -> verify: 诊断使用本回合增量，保留末次请求，重复通知不重复计数，历史数据标明统计范围。

本机 8001 的匿名发送返回 403。独立已鉴权 Dashboard 的浏览器点击发送，
HTTP 202 后回合因 Codex 原生 bwrap 启动失败而终止，用量显示为缺失。
本机原生 Codex 对真实 CPA 的无工具调用通过，输入 11935、输出 11 token。
云端 jump-fish 的受管 Claude 调用通过，输入 4377、输出 11 token。
云端 Codex 只读命令探针也因命名空间被拒绝而退出。两个部署的 Codex 网页正向验收待办。
交互验收回执保存在该 worktree 的
`reports/cpa-provider-auth-20261215/live-followup/`。

8001 的真实旧项目保留了 `kanban:<project>` 默认会话。默认线程使用新版会话 ID
打开时返回 500。兼容读取原线程归属后，概览恢复，并保留新旧会话各自的消息边界。
回归同时定位到 Codex 模型预检引用未定义变量，以及两个仍使用旧预检契约的测试。

> 实现 commit: bfe28bba fix: open legacy dashboard threads in their original conversation

同批提交 `831c474e`、`6e1b4c30`。8001 正在运行 `bfe28bba`，健康检查和前端字节匹配。
浏览器显示 8 条历史助手回复，历史记录的末次请求输入 170099、输出 4294，无法据此还原整轮。
新发送在当前面板会话返回 403。云端临时集成时显式要求只读命令探针，失败仅适用于该路径。
当时聚焦测试 148 项、补充测试 317 项通过。

## 真实回合复盘

本机默认 Ask 和 Plan 在已鉴权临时面板返回 202，随后因只读命令预检失败而中止。
原生探针执行时内核记录 AppArmor 对 bwrap 的 setpcap 和 net_admin 拒绝。
本地包含审批策略变更 9c1afb00，云端 19f4dd2d 尚未包含。云端四条已完成的
Codex 归档记录均使用 danger-full-access，不能用只读探针推断线上会话必然失败。

仅在独立对照进程停用启动前的命令探针，保留原生只读权限。真实浏览器返回
ZF_DIALOG_59D3，同一回合界面、接口及首次会话累计一致，输入 32761、输出 48。
其中末次请求为 16433、10。云端受管后端对照返回 ZF_CLOUD_E90FF210，输入
11665、输出 11。上述对照不代表部署默认网页路径验收通过。截图和脱敏回执见
`reports/cpa-provider-auth-20261215/diagnosis/`。

> 实现 commit: 1b4cbd08 fix: count Codex requests across each Dashboard turn and label partial usage

8001 已运行该实现，健康检查和静态首页匹配。Chromium 回读 8 条旧回复，末次请求标注生效。
重新输入消息并点击发送后仍收到面板鉴权 403。当前保持 active，待已授权的 8001 和云端浏览器
在部署默认策略下收取新回复。未修改宿主及集群安全策略。

本次以 adf86b11 为基线，自动回归 3317 通过、2 跳过，前端类型检查、单测、生产构建及
4 个浏览器夹具用例通过。自动回归启动后补充了恢复时的计数保护和错误文案，最终实现聚焦
复测 165 通过、1 跳过。额外翻译检查中 3 条 Fork 提示缺少翻译，在更新前版本同样复现。
