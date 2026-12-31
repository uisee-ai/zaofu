# ZaoFu 5.2 跨版本验收基线

> 状态: done

范围为可复跑的固定回归、真实模型稳定性和探索性探针。以已执行的 Product Pulse 用例为准，保留原始需求及干预分界。只测 5.2，不改运行时，不推送。

- 固定场景、输入、授权边界、数据和断言 -> verify: 可从干净检出生成计划，原有需求与归档逐字对照，改动关键条件须显式识别。
- 分开判定首次结果、干预、跨版本回归和新发现 -> verify: 测试覆盖变更输入、重复样本、证据不足、三次真实运行的计数及跨版本比较。
- 实际回放 -> verify: 对两轮归档候选运行固定业务检查和微秒精度反例，真实 Main 复测另列。保留报告和未覆盖项。

> 实现 commit: c3d3100a test: freeze ZaoFu 5.2 acceptance inputs and separate live trials from artifact replay

## 验收记录

- 基线为 dev_nightly_1225 的 30a890fa。冻结 18 个场景，解压工具包后生成的计划与工作树逐字一致。历史 Main 首发和授权原文一致，Issue 与 PRD 澄清分别留样。
- scripts/dev-verify.py 按上述基线运行 4 个测试模块，60 项通过。Ruff 检查与格式校验通过。未运行产品全量测试。
- 两轮归档回放共 13 条，4 份 Main 交付物的新增断言均在原服务上失败、交付版通过且原用例通过。两轮 latest 均暴露微秒排序和空列表问题，标准 PRD 返工后通过精度检查。
- 10.0.177.38 通过独立 Main UI 项目发送 03 和 04 各三次。六次都在提供方输出前收到 401，同账号绕过 ZaoFu 访问模型网关两次同样被拒绝。计分器判定为阻塞，真实业务有效样本为零。本任务完成基线建设和回放，尚未验证新版本的模型稳定性和完整交付。
- 本地材料位于 reports/zaofu-rc52-baseline-20261228/，包含 proof/receipt.json、proof/replay.json、proof/all-scenes.json 与 live/blocked-401/。内网报告及附件通过 HTTP 摘要核对，Docker Chromium 在 390 和 1360 像素下核验场景、输入与跳转。
- [内网 HTML 报告](http://10.9.100.142:8024/round6/rc52-baseline-20261228.html)
