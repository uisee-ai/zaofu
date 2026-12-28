# Cangjie 四期混合失败恢复

> 状态: done
> 实现 commit: d864df3e fix: bind mixed candidate recovery to reviewed scope, owner waits and browser evidence

基线 dev_nightly_1225 最新同步 b82f8476。经用户授权在独立工作树改进复盘确认的 P0/P1。前置实跑为 Cangjie 第四期 workflow-75bb25b90d2ff362，使用只读事件回放，不改变原项目、审批策略和运行中的 8003。

- 返工范围重新裁决 -> verify: check 绑定候选版本、证据、任务与显式授权，覆盖排除越权、重复派发和遗失证据。
- 等待人工期间孤儿检测 -> verify: check 混合失败的待决父任务受保护，解除后恢复超时，同项目其他任务及无效请求不受影响。
- 恢复状态 -> verify: check 详情和图一致表达等待人工，真正的执行优先，决策解除后重新计算。
- 缺失原始执行回执 -> verify: check 在授权路径受控重验，重评只读，拒绝陈旧、重复或无权执行的请求。
- 复核 -> verify: check 最新基线回放、针对性调用方测试、自动验证计划、门禁、模拟流程、Web 构建和 agent-browser 页面检查。

## 验证记录

- 工作树为 zaofu-worktrees/codex-20261228-cangjie-recovery，分支为 wip/codex-20261228-cangjie-recovery。使用 git pull --ff-only 同步主检出，单独保留 8003 运行中的工作树。
- 修复前在 b82f8476 复现 mixed 父任务孤儿误判和待决时误报恢复。修复后从原始候选聚合重新计算 Cangjie 7,365 条事件中的 16 项发现。复核告警和孤儿事件发生前的两个切片，均命中保护。无关任务和跨运行不受保护。
- 原决策选中 04 和 10-R1。离线模拟显式复核处理 6 条带文件归属的发现，候选范围为 02、03、04、05、06、10-R1。针对 09 的 6 次越权请求全被拒绝。未分配的 src/cangjie/proxy/upstream.py 仍由规划方处理。
- 4 个缺证 Reader 均能定位到原验收命令。仅模拟容器执行，检验权限、原始证据、新回执、撤权、预算及去重。Cangjie 未开启运行时宿主验证授权，未执行原项目的浏览器命令。
- 专项回归 432 项通过，覆盖真实调用方、独立控制动作、恢复和模拟工作流。npm test、npm run build 通过。agent-browser 0.45.0 在隔离的临时项目和本地 18849 API 验证中英文页头及流程图。等待人工到恢复无需手动刷新。未启动真实模型。
- 使用仓库共享手册记录行为。工作树本地说明 docs/impl/workflow-durability.md 和可视化证据 reports/verification/20261228-workflow/index.html 受忽略规则保护，未加入 Git。
- 在独立工作树执行 python scripts/dev-verify.py plan 与 run，参数为 --base b82f8476 --workers 16，run 另用 --keep-going 和独立回执。首轮缺少 controller 依赖，按锁文件补装 dev、web、controller 后复跑。758 个测试文件，Python 层 10,321 通过、9 跳过、26 失败，退出码 1。与独立 b82f8476 原版检出复测的 26 个基线失败用例 ID 完全一致，包含 Linux 系统路径缺少 Bubblewrap 以及既有 6,031 字节提示词超过 6,000 字节限制。未更改机器安全设置或降低测试标准。
- 自动层 Web 类型及单元测试通过。bash scripts/dev-premerge-gate.sh 通过 55 项、跳过 1 项。bash scripts/run-flow-smoke.sh 通过 10 项。首轮和最终轮均通过这四层。未合并、未推送、未重启 8003。
