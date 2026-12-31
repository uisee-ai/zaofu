# 工作流详情布局和澄清交互

> 状态: done
> 实现 commit: 09a02ca5 feat: surface workflow questions before the execution graph

基线 dev_nightly_1225 / 5207e0c9。用户要求在内置浏览器查看 143 的真实工作流，重新设计 UI/UX、布局并精简冗余信息。最初使用本地代码和隔离预览，不在 143 提交答案或运行工作流。

- step -> verify: 复核《龟兔赛跑》工作流首屏，收起长需求、技术标识及无关空状态 -> 无执行数据且等待澄清时无需打开抽屉即可阅读问题、作答。
- step -> verify: 保留需求编辑、历史、详情和已有提交规则 -> 切换步骤和视图时回答草稿正确，不能跳过校验。
- step -> verify: 保留有执行数据的图、计划与运行操作 -> 检查实际组件的桌面与紧凑布局、构建和交互，提供对比预览。

用户后续明确授权推送 dev_nightly_1225 到 GitHub，在 143 的 ~/workspace/public/zaofu 快进拉取并重启 8001，使用原链接验证。保留 143 工作区原有修改和真实请求。实现说明见本地 docs/impl/07-workflow-clarification.md，操作指南同步至中英文 Web 手册。

## 验证结果

- 基线 5207e0c9。dev-verify plan/run 覆盖指令契约 10 项、Web 类型检查和单元测试。前端构建、资源体积、翻译及样式令牌检查均通过。
- 容器 Chromium 验证工作流、执行图、Inbox、Main Agent 等 60 项通过，另有共享问答组件 8 项、Channel 问答 2 项通过。隔离 HTTP 服务上的创建任务和产品想法两条链路均通过，覆盖澄清、生成方案、确认提交和运行入口。使用模拟的 Provider 和运行启动，未发起真实运行。
- 附加检查中，kanban-question-recovery.spec.ts 三项在旧入口 Open zaofu 处超时，改版前复现同一入口缺失。channel-question-provenance.spec.ts 三项缺少独立数据环境而跳过。未修改这些历史用例。
- 经 GitHub 同步实现，143 的 dev_nightly_1225 快进、构建和 8001 重启成功。内置浏览器实测原请求首屏直接展示首题，需求可展开，详情无重复表单，活动记录可返回，下一题、上一步和空值禁用正常。临时草稿已清除，刷新仍为第 2 版、问题 1/2，未提交。保留原有 AGENTS.md 改动。
- 第二题仍单独询问第一题提到的 target_root，未省略或替用户填写任何流程输入。新旧页面同尺寸对照见本机 reports/workflow-layout-20261225/index.html，使用隔离场景复现需求与首题。
