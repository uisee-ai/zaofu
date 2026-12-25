# 系统验收后第二轮 P0–P1 修复
> 状态: done

用户批准解决上轮系统验收列出的七组问题。以 c1d4b7e3 为起点，保留原验证副本，另建隔离项目验证。无外部推送、发布和人工签认授权。

- 验证生成的鉴权逻辑 -> verify: check 非布尔值和拒绝路径，授权前不得读取数据，并保留正常行为。
- 恢复退出的扇出角色 -> verify: check 有界重启，已完成或仍在运行时不重发。
- 无重规划路径 -> verify: check 显式阻塞并提供下一步，可恢复路径不受影响。
- 本地功能与工单 -> verify: check 类型、来源和父任务正确显示，重复确认不重复建单。
- 人工核验 -> verify: check 待决定能进入正确表单，签认前目标仍开放。
- 目标证据 -> verify: check 已验证与待验证逐项显示，不能用目标关闭代替验证。
- 协作 -> verify: check Multi Lens 的定向答复可追踪，Swarm 首轮失败、返工和最终复核均有证据，未满足条件不能自动通过。

## 验收结果

- 用 agent-browser 驱动 Main Agent，在隔离的 zao-test 副本跑 Issue Light 5.2。TASK-76F458 显式要求鉴权反例。原版 36 项单测通过但独立测试可复现未授权读取。候选 65ec6363 和本地 dev af35b265 的树一致，两份各通过 37 项单元测试、183 项独立断言和 2 项额外拒绝测试。后续扩展到并行复核的指引由自动化测试覆盖，无法保证所有生成结果。
- 回放两个未响应的角色。刚派工不触发，出现超时并满足空闲约束后可以恢复，已有重启记录不触发。未中断真实模型进程。缺少重规划路径的工作流在诊断前后均明确提示人工处理。
- 第二个隔离副本创建本地 Feat TASK-76BF02 和子 Issue TASK-AA51A8，点击子项可跳转父项。两组并发重放共四次均返回原编号，仅两个创建事件，未触发执行。主对话初次读取看板未成功，本次提供明确的已确认父编号，由受控入口校验。
- 回放三个历史交付项目，区分任务验证、候选验收及人工条件。收件箱正确指向 9c2167cb8ad1，AC-03 保留待业务签认。
- Multi Lens 在结构化独立贡献就绪后继续归并，定向答复跨页保留。原频道可在 Discussion 看到答复编号和待独立核验提示。Swarm 通过两个独立工作目录验证组合失败、单人返工、新树通过与 QA。历史项目的只读团队接口返回 403，当前看板凭据和回放边界通过 Docker 浏览器用例验证。未重跑多模型团队，也未把旧的外部检查写成系统凭据。
- 两次真实模型场景分别基于 766a2da0、e4835aaf。最终实现回归覆盖 24,281 项非串行通过、27 跳过和 10 项串行通过。排除 host、perf、real_provider 标记的套件。Docker Chromium 172 项全通过，实时刷新追加四次均通过。构建和开发验证通过，最终变更复核得到相同的 1,211 个自动化测试文件。合并前检查 55 项通过、1 跳过。各套件包含重叠项目。
- 运行证据位于本机 /tmp/zf-stabilize-20261225T0937Z。报告 http://10.9.100.141:8008/zaofu-stabilize-1225/ 包含截图、摘要和文件校验清单。配套实现说明 docs/impl/release-blockers.md 按仓库规则仅保留本地。未验证安装，未向外部项目写入，未合并或推送本批代码。

## 实现记录

> 实现 commit: 766a2da0 fix: recover unacknowledged reader startups and prompt for boolean authorization tests
> 实现 commit: c2f96907 fix: surface unavailable replan routes when no resident can diagnose them
> 实现 commit: 529d28bc fix: project admitted verification evidence and link unsigned deliveries to their review
> 实现 commit: f14a9427 fix: bind Swarm retests to failed checks and expose review and revision history
> 实现 commit: e4835aaf fix: retain local Feat and Issue types and navigate their parent links in Work items
> 实现 commit: c0e3e6a6 fix: scope unavailable plan escalation to workflows and cover verification lanes
> 实现 commit: 9a778e96 fix: continue Multi Lens question consolidation after Web replies and expose directed evidence
> 实现 commit: 3ec049e4 fix: prevent duplicate terminal and Work item requests during remounts
> 实现 commit: b0269922 test: wait for the Overview task scope before sending live events
> 实现 commit: 0ab9c675 fix: keep directed fact reply references in paginated Channel conversations
> 实现 commit: c6b5cd0a test: verify Swarm revision receipts and historical replay boundaries
