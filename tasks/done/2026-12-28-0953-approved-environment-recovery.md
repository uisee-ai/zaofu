# P0 环境自愈和原验收节点恢复

> 状态: done
> 实现 commit: a064cb11 fix: recover browser verification failures with isolated sessions and scoped reader retries

以仓颉原 Run 的浏览器运行器故障为回归样本，保留系统级变更、源码合并审批及产品验收门槛。

- 复现已准入的环境弃判和人工升级 -> verify: 识别验收执行失败，区分产品拒绝、已通过、缺少证据及其他任务。
- 接入环境能力探测和隔离处理 -> verify: 通过固定可信工具和局部依赖运行并行 Agent Browser，不改共享容器和全局安装。并发访问不能抢占同一组端口和运行器。
- 将环境恢复接回内核 -> verify: 受控复验只针对当前失败节点，保留原候选、审批和操作身份；重复调度、证据过期、越权、探测失败均不冒进。
- 验证原始现场和回归 -> verify: 按实际记录报告已有人工待办的处理、后继进展、独立产品问题与未覆盖项。

## 验证和交付

- 基线 6ed71b3c。a064cb11 将受限环境恢复接入 Run Manager、受控动作和真实派发链。项目预授权默认关闭，存量事件可以单独核准。探测、来源、冻结输入、候选及作用域验证保留，不能自行批准产品结果或源码合并。
- 初次失败测试和补充回归覆盖重复处理、过期证据、并行待办、环境变化和跨角色隔离。主修复提交后 230 项通过、1 项跳过、2 项未选。主修复开发中以 6ed71b3c 为基线执行 dev-verify，共 18061 项通过、22 项跳过、26 项失败。26 个失败用例在独立基线与改动分支上均可复现，未把此层记为通过。队列修正另跑聚焦测试。
- 现场增补 cf2073d6 修复阻塞 Reader 重试简报覆盖初次派发、导致 Antigravity 拒绝归属的问题。先复现真实调用方失败，再按派发编号分开写入。以 a064cb11 为基线执行 dev-verify，468 项通过、8 项跳过，合入前检查 55 项通过、1 项跳过，流程冒烟 10 项通过。增加新旧简报并存的归属用例后，最终聚焦 70 项通过。
- 主机上两个并行 Agent Browser 会话各自完成点击、读取和截图并关闭。隔离回放原 13596 条事件，人工待办解除前无派发，解除后两轮协调只生成一个修复意图。离线回放未调用真实模型。
- 仓颉原工作流 workflow-75bb25b90d2ff362 在无活跃操作时暂停，载入 a064cb11 后恢复。监工核准当前候选的五个环境弃判节点并确认原 Web 待办，事件 evt-3aa0596a5de2 和 evt-877521c0896a。内核探测 evt-d26c3790c2cf 后自动派出 verify-lane-1，事件 evt-848caacd8043 和 evt-f5d56481364b。真实 Gemini 4 Neon xhigh 进程使用隔离 Agent Browser，正式验收已生成 1440×960 的 phase4-journey1-first-answer.png。
- 10:27 UTC 实测 Dashboard 为 Running，1 active，6 pending，2 in recovery，待人工决策 0。其余四个环境节点仍待后续调度，先前两项通过和一项产品拒绝均保留。未对仓颉源码、共享浏览器或验收门槛做更改。cf2073d6 需下次内核加载后生效，未为补计量打断在途验收，当前未绑定会话的用量保持未知。未合并或推送。
- 本机证据位于 ~/.local/state/zaofu/workflow-followup-20261228/environment/，包括 dual.log、incident.log、verify.log、base.ids、head.ids、postcommit.log、retry-red.log、retry-verify.log、retry-final.log、verified-live.log。Dashboard 截图为上级目录的 p0-latest.png。
