# 5.2 原始需求的三项发布阻塞修复

> 状态: done

基于 30a890fa 复现三项 P0。保持现有授权、隔离、独立验收和审批要求。仅用 5.2 工作流执行真实回归。原始输入与历史证据保留在 reports/zaofu-rc52-recheck-20261228-1015/。

- Main 项目工具 -> verify: 授权后的本地编辑明确区分原生只读与受控工具能力，检查写入和测试结果。保留 Ask 限制。复跑筛选及 latest 各三次，首次与授权后分开。
- Issue Light -> verify: 复核第五条混合验收条件，避免要求实现者提前给出候选、独立复验和裁定。保留实现阶段的业务证明、最终强制验收和只报告约束。用原始输入建隔离项目验收。
- 标准 PRD -> verify: 对缺少必要性能预算的 5.2 浏览器验收给出可操作的澄清，在明确答复前不可推进，禁止编造预算或误诊基础设施。复验原始输入和明确授权边界。
- 真实验收与风险记录 -> verify: 记录证据、测试版本以及未完成环节。无授权不合并、不推送。

## 实现与验证

> 实现 commit: d385802f fix: clarify Main edits and bind workflow evidence to the responsible stages

> 实现 commit: af79d98a test: declare independent measurements in the 5.2 PRD startup fixture

> 实现 commit: 3f0860f7 fix: enforce Issue Light writer limits before workflow approval

> 实现 commit: 5a1e6f2e fix: require unambiguous owner input for the PRD latency limit

> 实现 commit: 4ea81f5e fix: clarify independent acceptance before direct PRD preview

本轮修复与复测完成，发布结论为暂缓。以 30a890fa 为批次基线。证据保存在验收机 reports/zaofu-rc52-p0-20261228-1050/，HTML 与 Markdown 入口是 site/round6/rc52-p0-20261228，含原始输入、每轮主机和模型、测试补丁、截图、独立复验包及已知缺口。内网报告 http://10.9.100.142:8024/round6/rc52-p0-20261228.html 。

- Main 03/04 在 38 的 d385802f 与 3f0860f7 各跑三组。真实 gpt-6.2-astra / high。Ask 首轮 0/12 交付，无未授权写入。人工切换 Full Access 后 12/12 满足原需求。latest 的微秒精度和空输入扩展检查均未通过。
- Issue Light 05 首轮 11 条本地条件超过配置上限 8，预览与执行不一致。修复后新提案 6 条，经 Web 重申“不改页面。”后实现、Verify 和 Judge 均通过。预览组装为 qwen4-max / none，三名交付角色为 gpt-6.2-sol / high。候选 2fea60b7 保留两个文件差异，旧实现 6 项失败，修复后 12 项通过。完成一次，未合并或推送。任务图仍对父子节点误报缺少证据。
- 标准 PRD 07 在 d385802f 验证了未填预算时不可启动。仅在隔离诊断中模拟答复 1000 ms，正式包按值绑定，orchestrator 单独规划并到达人工审批。可见结果声明与页面验收冲突，未批准或交付。节点服务环境缺 agent-browser。运行用量缺归属，未达到活跃告警窗口。后两次提交处理歧义数值和显式 PRD Web 入口，仅执行材料回放、主机及确定性回归，未重跑全链真实模型。
- 首次本机回归缺 controller 可选依赖，补齐后 15 个文件 178 项通过。主机与开发环境分别记录。3f0860f7 本机受影响回归 11,693 通过、29 跳过，38 节点 166 通过。Web 类型、单测通过。4ea81f5e 增量 845 通过，38 节点 35 通过，5.2 模拟启动 4 通过，合并前检查 56 通过、1 跳过，结构检查 18 通过、1 跳过。组间有交叠。只对 5.2 做真实工作流验收，未重跑安装与整套发布矩阵。

## 合并复核

> 实现 commit: b8e21b3d test: isolate Issue Light prompt checks from local Codex login

- 以 dev_nightly_1225 的 8b1dc5f1 为基线，合入固定场景及 P0 改动。保留 workflow_status 的线程边界和只读提示，合并后验证了 20 种权限和项目绑定组合。5.2 模拟启动 4 项通过。
- 合并版本 9515a0c2 的本机受影响回归为 11,881 通过、29 跳过、29 失败。本机缺少 bubblewrap，另有 4 条新增模拟用例依赖本地 Codex 登录。空白 HOME 能复现这 4 条失败，明确使用已有模拟命令后均通过，保留产品鉴权和用例断言。
- 38 节点在临时环境复测合并版本和上述测试修正，157 项通过，包含本机全部 29 个失败用例。完整用例名和结果存放于 reports/worktree-archives/20261228T1147Z-codex-rc52-landing/。本次为合并回归，未新增真实模型验收结论。
