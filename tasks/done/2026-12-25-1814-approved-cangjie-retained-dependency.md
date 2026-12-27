# 保留任务的依赖重绑定与候选复验

> 状态: done
> 实现 commit: 5f338256 fix: retain task evidence across verified one-to-one dependency substitutions

- 按监工及构建故障修复授权处理 `evt-d88762d1394f`。复现第三个候选在派发读者前拒绝 `TASK-10-R1`。
- 核对原始合同、候选包及内核证明。仅接纳已证明且唯一的依赖替换，不放松原始校验或候选级复验。
- 通过对照用例、真实冻结回放和受控恢复确认再派发。

## 验证结果

- 真实冻结与最小回归在修改前均报 refresh required。修改后 9 个保留任务完成原始证据校验。隔离副本经候选登记及 currentness 检查，8 路全部通过，涉及 16 条验收标准、3 个集成检查及 10 个复查项。拆分、合并、重复、改动读取范围等反例仍然拦截。
- 聚焦 173 通过。相对 b3e4f8b8 的自动化 489 通过、8 跳过，门禁 55 通过、1 跳过，冒烟 10 通过。agent-browser 0.45.0 在 8001 模块图核对 14 Done、1 In Progress、0 Evidence Missing。
- 真实环境 `evt-1dbd4efd59f6` 确认加载新代码。处理 `evt-aa5304ad4948`，由 `evt-c88f6be8262a` 授权恢复。受控重派 `evt-383e0decfe9e`，重试预览拒绝重复执行。原八路均已派发，最后一条 `evt-cde1d3fa6b0b`。目标一致为 287d9de8，独立模型均为 gemini-4-neon-xhigh，派发与产品验收分别记录。
