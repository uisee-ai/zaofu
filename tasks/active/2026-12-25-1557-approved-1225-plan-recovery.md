# 集成 1225、修复 Plan 恢复并复验
> 状态: active

用户批准将上轮系统修复集成到最新的 dev_nightly_1225，修复 Plan 恢复并再做一次验收。基线 c4242693，修复分支 ee9cee86。仅本地集成，不推送。安装不在本轮范围。

- 集成 -> verify: check 保留 1225 的澄清与执行预览行为，以及上一轮文件范围、协作和交付修复。
- 恢复 -> verify: check 原版本复现预登记分类和两种断点恢复失败，修复后覆盖中断重启、重复恢复、实际已派发和证据缺失的边界，不伪造通过证据。
- 自动回归 -> verify: check 对比批次起点运行影响范围和全量确定性、串行、构建、浏览器、主机与模拟流程测试。
- 真实验收 -> verify: check 在隔离的 zao-test 项目上使用 agent-browser 和 GPT-6.2-Sol high，核对 Feat、Issue Light 5.2、Channel、Swarm 的真实行为和独立测试，保存报告并标明未通过项。

本地实现说明见 docs/impl/01-plan-reader-recovery.md（仓库忽略）。
