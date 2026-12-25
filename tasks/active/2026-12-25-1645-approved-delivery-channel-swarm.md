# 同项目交付、Channel 确认与 Swarm 定向接手
> 状态: active

用户批准处理上轮验收的两个 P1 与一个 P2。起点为本地 dev_nightly_1225 的 090daccc。沿用真实项目隔离样例及 GPT-6.2-Sol high，不涉及安装或远端交付。

- 同项目切换流程 -> verify: check Feat 后关联 Issue 能在受控审批中明确选择交付，保留原有文件、命令与执行范围，不静默增加写入授权。
- Channel 签收 -> verify: check 未启动后台调度时，已集齐有效签名的分组讨论也能完成，重试不重复关闭、不自动实施。
- Swarm 接手 -> verify: check 超出协调额度后仅定向重派需修改的作者，保留其他成果，修改后重新独立验证与团队验证。目标变更仍有全队重新派工入口。
- 回归及真机 -> verify: check 真实界面路径、构建、自动回归和独立产出质量，保留覆盖边界。

本地实施说明见 docs/impl/02-delivery-channel-swarm.md（仓库忽略）。
