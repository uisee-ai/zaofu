# 按阶段交付方法与开发入口对照

> 状态: done
> 实现 commit: 7e3a84ef feat: deliver required workflow skills and phase-aware channel guidance
> 实现 commit: d1fc226e feat: pilot twelve discoverable developer skills and align project rules

获准基于上一轮工作树执行 [P0–P2 Spec](../../docs/spec/approved/skill-stage-alignment.md)，批次起点 0b37c059。

- [x] P0 依赖闭包与任务必读 -> verify: 上限、角色及阶段、重试与原始绑定。
- [x] P1 阶段化投递与评估 -> verify: 多轮隔离、完整性、作用域、角色包和流程回归。
- [x] P2 开发入口与规则 -> verify: 双语对照、镜像、受管协议及操作说明。
- [x] 评估与归档 -> verify: 基线对照、聚焦回归、批次验证与实现提交。

## 验收与证据

- P0 使用 6 个直接方法展开至 9 项的实例，原先丢失的需求核对方法现已送达。直接声明上限 8，闭包上限 64，裁剪前校验整包摘要与 96 KiB 预算。新任务所需方法进入必读，回放重试保留旧绑定，缺少方法时停止派发。
- P1 两份配置各跑共享与分阶段的实施、验证 4 组，以及 6 个模板共 25 个成员位 × 6 阶段。相同 150 个对照均无违规。等权方法正文字节减少 8.77%，完整提示约减 3%。独立发言新增专业方法，综合保持完整，隔离边界不变。
- P2 实际 Codex 开发目录由 8+8 调整到 12+4，描述增加 610 字节。双语选择 50 题、行为 28 题，选择题中预期方法不可见由 8 项降到 0。元数据、同步镜像和 Worker 协议核对通过。未对真实模型激活、质量、时延或费用作出结论。
- 最终聚焦回归 295 通过、2 项因外部方法源和私有设计未分发跳过。Linux 离线容器 69 通过，模拟端到端 11 通过。串行 10 通过，流程冒烟 10 通过，哨兵 54 通过、1 跳过。各组有交集。变更 Python 的 Ruff 和 Git 差异检查通过。
- 批次验证以 0b37c059 为起点，自动选测 14,259 通过、140 失败、9 导入错误、23 跳过。补充分片 7,917 通过、117 失败、3 导入错误、14 跳过。大范围回归未通过。
- 在基线和最终实现上分组复跑全部 269 个异常项。默认配置行数修复后通过，诊断进程读空 PID 的偶发问题复测通过。最终仍失败或导入出错的 267 个 ID 与基线逐项一致，涉及 Linux procfs、缺少 httpx2 及既有用例等。另在聚焦集中补齐教程评估入口的配置传递并复测。最终修改后未重跑整个大集合。可选 skillevaluator 未安装，未运行真实 Provider。
- [操作与复测](../../docs/manual/operations/skill-scope-evaluation.md)。本地证据目录 `reports/skill-stage-alignment/`，见 README.md、recheck-*.json、scoped-final.log、release-linux.log、batch-receipt.json 及两份 *-retested.json。范围止于本地提交，不合并或推送。
