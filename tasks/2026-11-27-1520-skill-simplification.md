# 214 角色卡与 Channel 加载策略

> 状态: done

实现见 `8f990ecb fix: preserve guidance for project companions and customized synthesizer roles`，评估工具见 `d511fc3e test: qualify compact role packages with paired Astra and Luna handoffs`。按角色结果及发布判断见[试点评估](../docs/impl/214-skill-simplification-rollout.md)。

实施 [精简规范](../docs/spec/214-skill-simplification-proposal.md) 的隔离试点。

- Channel 新邀请选择 phase-v1 -> verify: 旧绑定、覆盖、阶段识别、摘要和重放通过定向测试。
- 将五份英文职责卡交给实际角色包解析器 -> verify: 核对独立 Reader/Judge 合同、显式依赖及六个旧 ID 的恢复。
- 对照实际模型输出 -> verify: OA 使用 Astra，其余使用 Luna，记录工作包、读取见证、业务验收、分组 token 及发布判断。
