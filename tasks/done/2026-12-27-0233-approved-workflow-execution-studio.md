# 工作流执行画布 V3
> 状态: done
> 实现 commit: fcd0f630 feat: link workflow execution views and compare admitted plan revisions

用户已批准在 cangjie-review 独立工作树把 V3 接入工作流详情，并打开本机页面供审核。保留已有启动、审阅和操作权限边界。

- 在已运行工作流选择任务并切换视图 -> verify: 依赖、阶段、时间线与可调宽检查器共享选择，支持聚焦和返回。
- 对比两次计划接纳 -> verify: 识别独立重规划、任务新增、替代、依赖和契约变化，未归属数据不补零。
- 通过本机前端读取 cangjie -> verify: 构建、类型、行为与浏览器聚焦验证，打开可审核页面，不发起运行。

## 验证记录

- 基于 633a381f 的本地改动执行 dev-verify plan 和 run，10 项确定性测试、Web 类型检查和单元测试通过。翻译和字号检查、生产构建与分包预算通过。
- 在 mcp/playwright:latest 的 Chromium 中运行工作流列表、执行图、刷新、画布、Loop 和 Trace 六个测试文件，39 项通过。覆盖任务联动、版本选择、证据、窄屏检查器和跨运行隔离。
- 从 142 只读获取仓颉已完成运行，用本机页面缓存真实响应复核。共 14 个任务（含根任务），子图 24 条依赖与 2 条修订，50 次子任务尝试，4 次接纳，首末计划涉及 6 个任务变化。检查了原任务 5 次失败、修订任务 3 次尝试及第 4 次失败关联的事件。
- 范围限于 Web 展示与导航，未启动新的 Provider 任务，未执行内核、主机或合并门全量验证。截图及日志留在本机的 reports/workflow-studio-v3。

## 补验画布直接点击

> 修复 commit: f1fbaffd fix: restore pointer selection on fixed workflow task cards

原验收覆盖了视图之间的选中状态同步，漏掉了鼠标直接点击固定节点。复现时点击 ROAM-05 和 ROAM-10 后仍选中 ROAM-10-R1。已恢复卡片按钮对鼠标事件的响应。

- 在本机审核页逐一点击仓颉子图的 13 张卡片 -> verify: 选中状态、检查器与地址栏均随任务切换，检查后回到 ROAM-10-R1。
- 以 8e6ed82c 为基线执行 dev-verify plan 和 run，Web 类型检查、单元测试和生产构建通过。Docker Chromium 的工作流画布 4 项用例通过，另用只读缓存逐一点击 13 个任务通过，未执行项目写入。证据保存在本机 reports/workflow-studio-v3/node-click。
