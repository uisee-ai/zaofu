# 仓颉三期 ZaoFu 修复整合到 1225

> 状态: done
> 实现 commit: 3eca3a21 fix: integrate verified workflow recovery, evidence inheritance and independent product acceptance

已授权将仓颉构建专项提交整合到本地 dev_nightly_1225，起点 633a381f，专项末端 26b9a4f3。保留两个源头的历史，不推送，不干预运行中的项目。

- step -> verify: 核实 43 笔修复、1 笔机制升级及对应归档的祖先关系，检查与目标分支的差异。
- step -> verify: 解决运行、Reader 恢复、预览配置、请求路由和界面冲突，同时保留两侧的约束与用例。
- step -> verify: 针对整批运行分层检查、预合并门禁、模拟工作流和 Web 验证，区分环境差异与新增失败。
- step -> verify: 合并后核对提交关系、工作树及关键行为，记录尚未验证的范围。

## 整合与验证

- 本地合并保留 43 笔修复、1 笔机制升级和 44 份任务归档。逐一核对归档标题与提交号，均可从目标分支追溯。
- 整合提交 1011c3ab 解决 8 处文件冲突，保留目标分支的启动及超时语义，合入多轮返工、证据继承、恢复与独立验收。目标合并与整合提交的 Git 文件树相同。
- 合并前后门禁均为 55 项通过、1 项跳过。合并后专项 439 项全部通过，覆盖 Reader 重启、工作流、返工范围、验收、请求与归档检查。
- 合并前在同一文件树通过 Web 生产构建与包体检查。使用 agent-browser 对隔离样例核对 Waiting、Blocked、Recovering、Running 四种状态及启动请求回执。
- 以 633a381f 为起点的分层验证覆盖 196 个变更路径。Web 类型检查、单元测试、串行用例和 10 项工作流冒烟测试通过。并行 Python 阶段与下述已知失败完全一致，分层验证整体返回非零。
- 合并后的 Python 确定性回归共 25,155 项，25,088 项通过、40 项跳过、27 项失败。针对合并前暴露的 29 个失败用例，在未改动的 633a381f 上使用相同目标环境复测，27 个失败逐项一致。其余两项涉及 CLI 路径长度和合并前的 Git 祖先关系，已在目标分支通过。
- 已知失败涉及 Web 和看板链路 25 项、旧合约交接 1 项、唤醒事件快照 1 项。本机 Bubblewrap 隔离预检失败，本轮未改动隔离策略，未运行真实模型、宿主机专项或性能测试。
- 本机证据位于 `reports/worktree-archives/20261227T105628Z-codex-20261227-cangjie-integration/reports/merge-1225/`，含 `regression-delta.json`、`archive-check.json`、测试日志和浏览器截图。未推送远端。
