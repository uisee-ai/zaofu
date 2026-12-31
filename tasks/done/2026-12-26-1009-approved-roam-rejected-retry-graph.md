# 修复重试未准入时任务图误报全部 Draft

> 状态: done
> 实现 commit: fdcbaebc fix: keep admitted task evidence visible after a rejected same-map retry
> 授权: 用户要求记录和修复 8001 构建过程出现的工作流证据问题
> 起点: bc174a32

## 范围和验证

- step -> verify 在 evt-492bbeacd52b 截断只读事件，复现重用同一个已准入任务图的重试被拒后，执行视图全部显示为草稿。
- step -> verify 仅在同一 Run、已准入的同一份任务图、Kernel 明确拒绝该次准入时保留原执行证据。真实草稿、其他 Run、缺证、不同代和历史游标语义保持不变。
- step -> verify 回归读模型、缓存、Web/API 和控制台，实际页面使用 agent-browser。

## 验证结果

- 原先唯一合法的重试回退用例误显示 Draft，补齐夹具的真实 Generation 及 Task ID 后，12 项正反例、共 162 项图和缓存回归通过，dev-verify 344 通过，Web 类型和单元通过。premerge 55 通过 1 跳过，流程烟测 10 通过。
- 同一份任务图重放至 evt-492bbeacd52b 时保留已准入版本、拒绝记录与失败诊断。8001 Web 独立重载，控制器和工作面板不变，agent-browser 复查当前真实 Run 为 10 Done、2 In Progress、1 Cancelled、0 Evidence Missing。截图 reports/cangjie-roam-phase2-20261225/phase2-retained-after-rejection.png。
- 未修改交付状态、旧 Run 历史或提供方。
