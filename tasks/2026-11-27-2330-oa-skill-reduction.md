# 214 减少默认 OA Skill

> 状态: done

实现提交 `fee1f039 feat: reduce default OA skills and freeze checkpoint guidance on admission`。结果见[首项默认精简](../docs/impl/214-skill-simplification-rollout.md#首项默认精简)。

将 v5 OA 的状态同步职责放入已绑定的角色说明，从默认方法清单移出独立状态同步入口。复杂检查点仍可调取完整 OA 手册。

- 编译 v5 与先前版本 -> verify: 比较 29 个角色的必读及按需索引、物化内容、显式加载和独立关卡。
- 重放同一操作 -> verify: 检查点沿用冻结角色的说明和输入摘要。
- 在隔离项目做对照 -> verify: OA 使用 Astra，核对双语任务输出、异常手册阅读和实报输入。
