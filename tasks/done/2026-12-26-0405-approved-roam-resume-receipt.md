# 用精确恢复回执识别再次被拒的发现计划

> 状态: done
> 实现 commit: 474e7e6b fix: verify a completed workflow resume when tracing discovery retries

第二轮发现任务已采纳单任务替换，整合了 5 项产品阻断和独立补测的冷启动失败。新增两个检查编号未绑定独立候选验证人，系统正确拒绝 evt-b5e414e71f47。上次恢复入口使用 Web 写入器，evt-07a394600605 的 origin 为空，现有恢复要求源请求为 kernel，导致再次卡住。

- step -> verify: 仅以原内核准入失败、同一事件与任务、唯一 workflow.resume.applied 回执和后继内核 fanout.started 识别该 Web 路径。原事件不变。
- step -> verify: 负例覆盖来源、伪造回执、时序、任务、运行和代际混用。保持重试计数上限。
- step -> verify: 使用受控 Web 入口交还修正，无权自行放宽任何验收。

## 验证结果

- 首次测试 1 失败、9 通过，修复后 10 通过。含操作者回退的专项 192 通过。自动回归 544 通过、8 跳过，预合并 55 通过、1 跳过，冒烟 10 通过。
- 在旧请求 evt-07a394600605 上核对精确回执 evt-620e815d4ac0 和后继内核分发。仅重载 Web，原进程和工作窗格未中断。新的恢复点 wfres-d6f3e4b630590f90，Web 回执 evt-f1cb3a0ceeb1，阶段事件 evt-2ef3c274dab6 绑定原拒绝 evt-b5e414e71f47 并计为第 2 次尝试。04:09:01 UTC 分发 evt-a6e25ca80179，审批与原配额均未重置。
