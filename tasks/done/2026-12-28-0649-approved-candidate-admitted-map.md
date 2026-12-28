# 仓颉第四期冻结与已准入的中间代任务图

> 状态: done
> 实现 commit: f8f5b3c0 fix: verify intermediate plan maps and parallel integrations before candidate freeze

仓颉 workflow-75bb25b90d2ff362 在验证和合入候选版本后，evt-bbceab4b453d 拒绝冻结 0a06a47。原始任务 TASK-P4-03 到 R1 在 evt-ea611ffa3418 已获准，原始图来自 fanout，归档图在 plan-ports。各自按原摘要读回后两者 JSON 一致，但中间代直接比较 ref 和 sha，未使用源任务已有的一致性检查。现场链 evt-8c569ec20f8d → evt-8cb4e8dbcf6b → evt-ea611ffa3418 → evt-a6e2f01ae0a5。Run Manager 独立诊断后在 evt-e0de1f9b2065 等待处理。

- 仅在同一 Run、同一代、同一 Plan、同一内核准入且双摘要都验证通过时比较规范化内容，核对换行、路径、格式与真实篡改的正负例。
- 继续检查上一代冻结、替换任务的证据和跨任务差异，保留所有原始验收要求。不能改动历史、手动跳过冻结、伪造验证或将候选合到产品主线。

用户单独批准修复冻结问题并验证原工作流能继续。沿用监督模式和已有审批。

- 重放多代工作流和实际原始任务图 -> verify: 内核识别相同规范化内容，拒绝不可信事件、损坏摘要及非等价内容。
- 检查前代冻结、同轮依赖集成、保留任务差异 -> verify: 仅在存在可信证据时继承，缺失、跨代或内容改变阻塞。
- 重跑目标、调用方、预合并、模拟验证和隔离重放 -> verify: 分开记录主机问题和真实运行结果。
- 使用受控操作恢复仓颉 -> verify: 同一 Run、同一候选版本已进入后继验收，保留源码合并审批及历史账本。

## 验证和交付

- 基线 3001432b。变更前 7 个最小回归失败，四代实际任务图在 TASK-P4-03 被拦。修复后 262 项专项通过，dev-verify 43 个文件中 971 项通过、8 跳过，预合并 55 通过、1 跳过，模拟工作流 10 项通过。提交后 93 项通过。此批按编排范围验证，没有独立重跑全库。
- 在隔离的状态副本用真实的原始文件及只读 Git 引用重放，冻结 0a06a47，10 个完成任务，5 条替代路径，重复冻结被抑制。8 个角色 34 条独立验收要求全部通过契约和当前性检查，保留 TASK-P4-06 的 AC-03-LOAD 检查，未将其增加为完成任务。
- zf validate --strict-skills 通过，运行契约漂移为 0。已暂停新派工 evt-3ace8b311929，通过 Web 处理只读诊断 evt-5ef2a0028523，内核应用 evt-53e14a741198。无活动操作和待处理决策时切换 8003 及内核。同一 Run 在 evt-210db071599d 恢复。
- evt-4b05c3e74606 形成原候选 0a06a47 的冻结，evt-e1f95aeeabfb 启动 prd-lanes-verify，8 个 gemini-4-neon-xhigh 角色全部 started。Agent Browser 页面显示 Running · 8 active。此处证明工作流能继续，最终产品验收仍在进行。未合并源码或改写历史。
- 本机证据在 workflow-followup-20261228/freeze 的 red.log、final-target.log、verification.json、all.log、postcommit.log、paused.json 和 resumed.json。新派工的 0、1 槽残留轮转占位 ID，2 槽残留未续接的旧会话，相关计量按原第三项继续核对。
