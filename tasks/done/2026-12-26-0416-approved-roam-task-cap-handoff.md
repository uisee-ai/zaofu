# 补齐任务级发现重规划用尽后的人工交接

> 状态: done
> 实现 commit: 5985c3a5 fix: recover missed task discovery cap handoffs without retrying

Cangjie 端到端任务替换已保持两个原验收编号，首次得到候选准入 evt-99864160069a。写入门禁按上限 12 正确拒绝 20 个路径 (evt-aacefb69088f)。旧执行进程不识别 Web 恢复后的来源，只留下提示 evt-058850718302。现有版本回放得到 cap_exhausted，没有人工交接记录和可继续的恢复点。用户已授权监工处理人工输入与执行修复。

- step -> verify: 覆盖有效的准入失败链、过期的后继图、重复交接与不可信来源，先证明丢失人工入口。
- step -> verify: 使用现有工作流受控恢复与内核人工交接，绑定当前已达上限的单任务和原操作，不能写出重试或重置次数。启用新一轮仍需独立的原审批操作。
- step -> verify: 保持原验收和路径上限，核对实际决策入口、候选及后续事件。

## 验证结果

- 首次测试 1 失败、5 通过，修复后 6 通过。人工交接、重规划和恢复专项 133 通过。自动回归 3606 通过、8 跳过、2 失败，独立导出修改前的 74059465 在 tests/test_reader_restart_checkpoint.py 上原样复现同两项 True-False、True-True 的 reader chain has no terminal aggregate evidence，13 通过。门禁 55 通过、1 跳过，冒烟 10 通过。
- 仅重载 Web，原进程与窗格未中断。wfres-747feed00acb3398 触发 evt-227e079600a3，人工交接仅指向原任务，交接回执 evt-545101e8896f。依据授权单独批准缩小到 12 个写路径，内核发布 evt-20a10ac1e0c3，受控审批回执 evt-9a16d7d3b4e8 反查唯一来源 evt-aacefb69088f，保留原候选和验收。
