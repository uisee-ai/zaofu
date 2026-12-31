# Main Agent 剩余协作、验证与交付闭环

> 状态: done
> 实现 commit: d6ed1bc4 feat: bind Main Agent repairs to approved edits and independent browser replay

在 449204be 上按八批复盘补齐必要项，沿用原开发工作树。GitLab 离线，不发布。

- 父成员停止与独立评审 -> verify: 子任务按父回合与尝试隔离，报告逐项终态或未知，独立评审保持可用。
- Codex、Antigravity 接力及双端审批 -> verify: 同一聊天重开，目标、回答和模型选择保持，过期审批不可消费。
- 浏览器复现、派工、修复、独立回归 -> verify: 匹配最新版本的通过证据才能验收，失效、损坏、失败须拦截，生成可查阅的 HTML。
- 目标持续推进与依赖 -> verify: 显式授权、有界执行、停止和暂停可控、避免重复派发。
- 需求澄清、学习与排程 -> verify: 复用已有入口，按需补齐。说明未新增的功能与依据。

## 验收记录

本批在 codex/approval-scope-1213 开发，基准 449204be。仅本地提交。原 zao-test 与 GitLab 保持不变。

- Team -> verify: 用真实 Codex 两次派工。第一组助手 A 拒绝后完成，助手 B 随父成员停止，取消后重放旧审批返回 409。第二组两个助手同时待批时停止父成员，两个进程均终止，独立只读评审保留原尝试并完成。四个工作树无改动。原生子 Agent 仅采信可观察事件，未确认的终态不做推断。
- 接力与审批 -> verify: 同一父聊天本机 Codex → .142 Antigravity CLI → 本机 Codex。三次 Plan 只读，最后一轮复述两个不同回合的代号。桌面和 390 像素触屏视口竞争同一卡，拒绝 200，允许一次 409。使用同一操作者的浏览器上下文，未使用实体手机或公网。
- 浏览器修复目标 -> verify: 无远端克隆的 demo/repair 中预置筛选清除缺陷，实机复现 2 → 1 → 1。仅批准 board.mjs，重开后确认暂停，继续后 Codex 经 agent-browser 与独立 Playwright 均得 2 → 1 → 2 → 2。自动 HTML 核对 11 张截图、3 段录屏和摘要。工作树漂移返回 409，恢复对应版本后人工验收，接续只读复核。服务端最终补强后的路径检查用真实回执重查，并通过模拟后端路由回归。
- 有界推进 -> verify: 固定工单场景，一轮修复和一次回归，30 分钟内由可见父聊天推进。停止、超时、重放、过期验收、报告损坏、身份隔离均由确定性测试覆盖。没有增加无人值守执行器。
- 需求与学习 -> verify: 表单只追加文字，当前标签页刷新恢复。验收后明确确认一行项目记忆，审计关联验收编号，撤销和防重复由测试覆盖。无明确排程需求，复用既有自动化。未另建通用 Boost、远程桌面和移动客户端。并行候选沿用上一批实现，本批回归浏览器夹具。
- 验证 -> verify: python scripts/dev-verify.py plan 和 run --base 449204be --workers 8，确定性 2400 通过，27 条警告，Web 类型和单元测试通过。前端生产构建和包体预算通过，存在分块循环警告。容器 Chromium 夹具 29 通过。专项 58 通过、1 跳过，bash scripts/dev-premerge-gate.sh 54 通过、1 跳过，均跳过公开导出场景。覆盖有重叠，未执行全仓所有层级。
- 证据 -> verify: 本地 reports/approval-scope-1213/approval.html 及 delivery-run/ 下的 index.html、delivery.html、evidence.json、final-verification.json。自动化没有发布或合并。
