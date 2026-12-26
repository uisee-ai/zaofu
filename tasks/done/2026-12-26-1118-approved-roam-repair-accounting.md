# 修复同一次候选返工的计划重试重复扣费

> 状态: done
> 实现 commit: ebc9e47c fix: count a rejected plan admission retry once against candidate repairs
> 授权: 用户要求修复构建阻塞并授权监工处理决策
> 起点: 418e60e3

## 范围与验证

- step -> verify 复现 evt-65ea4041ea84 拒绝。evt-fed683bab0d0 触发计划的 evt-5ef79c15e862，后者被 evt-492bbeacd52b 拒绝准入后，重试 evt-df4517aba617 指向这份计划而非新产品问题。同一修复已被计两次。
- step -> verify 使用相同 Run、需求、规划阶段、内核拒绝、精确原因、事件顺序和准入标识区分重试。保留两次真实产品返工上限和未知出处的预算占用，覆盖受控调用和重放。
- step -> verify 以原审核决定 evt-1d1aa0359930 预览恢复，核对目标、任务和次数，按授权受控执行、验证与归档。

## 恢复预检

- 计数修复后重放原审核决定，下一道门禁拒绝 bound Task row。核对原始计划及新决定，仅 id 与 task_id 的双标识同步不一致。统一审批与实际生成器的机械映射，只允许原记录中的同值别名跟随新编号，拒绝伪造别名和职责变更。

## 验证结果

- 原始计数把 evt-fed683bab0d0 与其拒绝准入的第一次计划 evt-5ef79c15e862 同时计费。补丁后只计前者，14 项预算回归与 5 项别名回归通过。测试包含未知来源、错误 Run、阶段、前后顺序、来源、审批标识、越权修改和两个真实产品失败。定向 289 通过，dev-verify 696 通过 8 跳过，门禁 55 通过 1 跳过，流程烟测 10 通过。
- 精确预览确认第二次产品返工、目标 60167027340edaca9a38f8f996abbf703375e334、唯一任务 TASK-ROAM-09-R1。控制器和 Web 使用 ebc9e47c。用户授权监工处理人工决策，恢复原始决定，evt-6f08903dd95a 与 evt-dc523ef65396 已核实，evt-a8cc93b35b91 计划包准入，evt-1a675222d54d 记录审核通知已处理。
- 操作依据 reports/cangjie-roam-phase2-20261225/operator-09-repair-decision.md。以上仅确认恢复及准入，实际产品结果仍须由工作流验收。
