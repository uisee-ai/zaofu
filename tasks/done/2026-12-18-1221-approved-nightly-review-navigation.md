# 1217 合并前修复 Main Agent 审阅导航

> 状态: done
> 实现 commit: d882b24e refactor: keep workspace and turn diff navigation together in the review module

用户要求提交本轮更新并合入 dev_nightly_1217。合并上游交互更新后，MainBotPage 增至 1,006 行，结构测试失败。仅整理审阅导航，不改变业务行为或放宽检查。

- 在集成候选上复现结构限制 -> verify: 确认失败指向 MainBotPage，并在调整后复跑原测试。
- 保留当前工作区重读和单轮定位 -> verify: 浏览器确认切换检查点、打开工作区及新建任务的回执跳转。
- 核对候选 -> verify: 类型检查、单元测试、生产构建、体积检查和合入前哨兵门通过。

## 验证结果

- 在 e43667ea 上复现结构测试失败。将工作区和单轮差异的打开逻辑移到 useReviewDiff.ts，MainBotPage 回到 999 行。原失败用例单跑通过，未调整限制。
- 本次未提交差异按 HEAD 运行 dev-verify 计划与验证。10 项 Python 检查、Web 类型与单元测试通过，生产构建与体积检查通过。合并前哨兵门 55 通过、1 跳过。
- Docker Chromium 在调整前后分别通过 48 项浏览器用例，覆盖外部改动刷新、单轮切换、返回当前工作区和创建回执定位。使用模拟接口，无新增真实模型验收结论。
