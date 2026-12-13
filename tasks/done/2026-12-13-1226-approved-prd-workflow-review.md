# 在原对话里审阅 PRD 与工作流

> 状态: done · [已批准 Spec](../../docs/spec/approved/prd-workflow-review.md)

> 实现 commit: 5ad617f1 feat: review versioned requirements and workflow plans in context

同一需求从讨论、版本审阅、工作流匹配、启动到交付逐项核对。产品负责人已选择 Q1–Q3 的推荐方案。权限、事件、证据与版本以服务端结果为准，保留普通工作流入口。

## 验收矩阵
实现已接入 Dashboard、PRD 接口和受控工作流动作。以下各项使用本次浏览器及接口验收材料归档。

| 对应项 | 步骤 → 核对结果 | 完成情况及证据 |
| --- | --- | --- |
| P0-1 | 在 A 先讨论并写文件，再登记 v1、发消息、切 B、回 A 重载 -> verify: 文件只作候选，只有 A 的来源回复出现一张待审卡。重复登记无新版本，手动发布无来源时不误挂 | 已完成 · 原回复定位、继续对话、切线程和刷新通过。见 `main-agent-review-chain.spec.ts`、`test_main_bot_spec009.py` |
| P0-2 | 在 1440、1024、390px 阅读 8 节长文，比较第 3 和 7 节，切视角后返回 -> verify: 目录、变更和上下文一致，Esc 保留草稿与定位，字号调整后按钮和最后一行可达 | 已完成 · 三档视口、目录、视角切换、文尾、Esc 与焦点恢复通过。见 `main-agent-prd-card.spec.ts` |
| P0-3 | 对同版重复确认，遍历零、一、多路线，暂缓、刷新、换路线、预览并退出 -> verify: 每例一个任务，零次运行提交，只有显式恢复能继续，重开同一请求，无匹配能补充后重试 | 已完成 · 零条、单条、多条和重放通过。隔离接口暂缓、重载、重配后任务相同，关闭预览时请求数为零 |
| P0-4 | 从聊天、创建任务、从想法创建产品分别准备方案，保持 Raw 关闭 -> verify: 都能查看步骤、调整和启动。同一请求的版本、角色、验收与配置影响一致。静态路线无误启动 | 已完成 · 三条入口已验证。见隔离后端 `prd9` 和 `workflow-preparation.spec.ts`。另测静态路线和跨线程拒绝 |
| P0-4 | 分别运行参数型与配置变更型提案，在配置应用前后注入失败并重试 -> verify: 参数型零次配置变更。配置变更型审批前可见本地 Git 影响，应用失败时零次运行提交，恢复后最多一次配置提交和一次有效启动 | 已完成 · 配置应用失败、提交被拒及重试已验证。见 `workflow-graph-redesign.spec.ts`、`workflowStartModel.test.ts` 与 `test_web_workflow_proposals.py` |
| P0-5 | 两人同时打开旧版，另一端发布新版或撤销权限，再尝试批准。双页提交同一有效版 -> verify: 旧版与无权操作被拒，合法重放不重复启动，历史快照不变 | 已完成 · 并发请求只写入一次调用，未授权重放返回 403，旧版与篡改来源拒绝。见 `test_main_bot_spec009.py`、`test_web_workflow_proposals.py` |
| P0-5 | 就绪后重放排队提示，延迟运行记录，断线再恢复，分别进入失败和完成 -> verify: 无须刷新，准备提示消失，已受理不报运行中，失败不报成功，聊天与列表对应同一运行 | 已完成 · 轮询到就绪后停止，延迟、断线、失败和交付通过。见 `main-agent-workflow.spec.ts`、`workflow-review-plan.spec.ts`、`main-agent-delivery.spec.ts` |
| P0-5 | A 的新稿、B 的无关变更、撤回 A 新稿分别到达 -> verify: 仅 A 未启动的旧方案暂停，撤回后须复核。已提交快照不受影响 | 已完成 · 新稿仅阻断关联的待启动方案，撤回后旧页面被拒，复核后恢复，已提交快照不变。见 `test_main_bot_spec009.py` |
| P1-1 | 引用第 3 节要求改成 10 秒，另引用一个验证节点 -> verify: 两处定位准确，未覆盖输入或自动发送。切版后对失效选区提示重选 | 已完成 · 同节选文、章节、执行阶段与失效复选通过。见 `main-agent-prd-card.spec.ts`、`workflow-preparation.spec.ts` |
| P1-2 | 对比删除验证阶段、改变权限的方案，再移除上一版读取权限 -> verify: 两项变化均可定位，失权时不显示旧内容或错误的零变更结论 | 已完成 · 阶段、权限和配置差异及上版缺失通过。见 `workflow-review-plan.spec.ts`、`test_web_workflow_proposals.py` |
| P1-3 | 打开含并行、返工和缺证据的流程 -> verify: 未声明关系不连线，能定位受阻分支和验证缺口，原回复打开同一运行 | 已完成 · 并行、依赖、返工、证据缺口及运行关联通过。见 `executionPlanModel.test.ts`、`workflow-execution-graph.spec.ts`、`main-agent-delivery.spec.ts` |

## 验证范围

- 本机证据位于 `reports/prd-workflow-implementation-20261213/index.html`。生产构建、前端单测、文档检查、合并前哨与模拟流程冒烟通过。
- Docker Chromium 共 104 项通过，其中聊天与审阅 25 项，执行图及收件箱 67 项，隔离后端工作流 11 项，Main Agent 端到端 1 项。真实请求 `prepare-TASK-PRD-802ACA40-989a63add9969d47` 在刷新后仍绑定原回复，待确认计数为零。使用模拟模型及运行启动器，验收到受理为止。交付、失败与重连使用受控数据。审批身份沿用服务端 `web`。
- 扩大回归首轮 5,261 通过、11 跳过、42 失败。四项经修正与新进程复验通过。其余 38 项在原分支基线及本次工作树逐项复现，失败用例集合相同。覆盖 Linux 进程检查、宿主操作、恢复与候选验证等。未将扩大回归记为全绿。
