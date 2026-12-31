# 核对 Run 成本上限触发后的有界恢复

> 状态: done
> 实现 commit: 766eada6 fix: resume cancelled task stages after an approved run budget change

批准范围为取消仓颉四期原 Run 的费用上限，修复 Run 预算中止后的任务恢复，继续原工作流。保留单操作配置、其他项目、审批和总用量记录。

- 核实原因、备份未提交改动，隔离重放负责人修改 -> verify: 确认原操作不出现在可恢复检查点中，三个未提交文件均可还原。
- 修复受控恢复，验证跨 Run、错误额度、过期代次、重复消费和单操作原逻辑 -> verify: 只恢复已批准且仍有效的同一任务操作一次。
- 核实原 Run、原候选和现有任务，受控解除上限并恢复 -> verify: 检查点已消费，任务重新派出或有可核实的独立阻塞，未重置历史、未自动合并。

## 修复前的现场

仓颉四期 workflow-75bb25b90d2ff362 在第六个后继任务 TASK-P4-10-R2 实施阶段触发 Run 成本上限。evt-40391d51d9a1 记录上限 40 美元、已计价金额 40.001804 美元及 1661 条未定价记录。evt-81624f3a2ce2 取消运行中的操作，随后 evt-a74216fd8b93 阻塞 Run，evt-5baecbb12ce1 替代本次尝试。TaskStore 仍显示 in_progress。修复跨代活动投影后，界面正确显示 blocked。

已通过 build_workflow_operation_resume_checkpoints 对实际账本只读核实，没有属于该操作的恢复检查点。workflow_budget_guard 中的 Run 总额处理会取消在途操作。workflow_operation_task_pipeline.find_task_pipeline_budget_amendment 仅支持符合条件的 blocked 操作。

## 验证结果

- 在隔离副本回放仓颉原始账本，复现了更新目标后 Run 恢复为 running 但原操作没有恢复检查点的问题。另一个回归用例证实，新准入的重派在等待调度时会被当成过期请求。修复后，原操作仅消费一次检查点，再次执行同一检查点应用了零项。未批准、额度不足、其他 Run、过期代次或任务已被替代时均拒绝恢复。
- 基于 19144459 的 dev-verify 选择 375 个测试文件，5437 项通过。预算和恢复相关测试 130 项通过，模拟工作流和端到端测试 104 项通过，提交后新增的 15 项测试及账本回放再次通过。这些测试有交集。预合并检查 55 项通过、1 项跳过。配置校验、Web 构建和包体积检查通过。
- 维护前保存原账本、工作目录差异和文件校验值。原工作目录基于 e5128817，重启后重新派工前的三个已修改文件与备份一致。运行控制面使用本次修复，启动对账事件 evt-87cdef67ab5a 将任务重新入队。
- 经用户授权，通过 zf goal set 将该 Run 的总成本上限设为 0，事件 evt-61d8fdbbb78c 生效。单操作仍为 8 美元，后续新 Run 默认配置仍为 40 美元。通过 zf recover workflow 预览并应用唯一检查点 op-resume-fe51fed9b06214e9a22b3627。evt-aee82185b4c6 记录消费，evt-4ffb23b97d24 记录原操作的新尝试 ta-aa84791ae5a16063f1b2。请求摘要、用量基线、另五个后继任务的完成记录均保留。
- 实际供应商返回 gemini-4-neon-xhigh 用量事件 evt-a16fcf96386a 和同一尝试的多次心跳。任务继续修改 Journey 2、3、4 浏览器验收。内核、API 和 Agent Browser 访问 8003 均确认 running，1 项活跃操作，0 项阻塞操作，0 项待人工决策。界面另列的 7 条诊断记录均早于这次恢复，最新事件均为 run.manager.action.effect.passed，生命周期状态仍需单独核查。

本次验收覆盖恢复及继续派工。未执行全部主机、性能及真实供应商测试套件。归档时四期仍在执行，产品验收和源码合并未完成。自动交付保持关闭。
