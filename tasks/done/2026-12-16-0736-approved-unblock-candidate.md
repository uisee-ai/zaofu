# 解除整包验收阻塞并验证交付

> 状态: done
> 实现 commit: 8b366656 fix: preserve plan criteria and recover scoped verification for frozen candidates

- 复现计划到任务的字段丢失 -> verify: 验收编号、正文和命令完整传递，错误编号仍会被拒绝。
- 核实已批准的冻结候选 -> verify: 经内核重新构建验收合约与证据，保留原始事件，核实同一计划和目标提交。
- 重新发起整包验收 -> verify: 核对实际执行、判定和正式交付门禁，每项未完条件留档，交付后验证同项目分流。


## 验收结果

- 基线 `4b42a218`。复现了计划正文位于 `criteria` 时 11 条条件变为 4 个退出码检查的问题。任务准入和快照使用同一正文解析器。仅从同一已批准计划、同一代任务图及匹配命令恢复候选的验证条件，不回写已完成任务和历史回执。
- 真实工单项目沿用原计划审批和原提交 `c00ced320be6af8b823a1e289aacc35342802cc0`。经受控恢复 `evt-b52234a73c70` 重建两份合约，复算摘要与派发事件一致。两名 Codex 验收者实际执行 11 次命令，退出码均为 0，旧命令回执复用 0 次。11 条验收条件、5 条旅程的 10 个断言全部通过。第一组未获得单独的 PostToolUse 回执，复核依据为此轮工作记录及内核采纳的结构化结果。
- 整包验证 `evt-9918b8e5b1af`、验证后扫描 `evt-3c1239d4bff6`、最终判定 `evt-a489c8601618` 通过。目标关闭流程发起交付，`evt-14d3382b38ae` 合入工单项目本地 dev，`evt-93041c19df51` 确认交付，`evt-441483e18e27` 完成目标。交付提交 `c8a2305c43e2085456588aa407f84b7cbc89bf1e`，标签 `pdd/TASK-PRD-B1E879E7-final`，与候选文件树相同。候选及交付版各跑 23 项测试，均通过。未推送，未合入 ZaoFu 的 dev。
- 主机验证在独立临时工作树运行。相对基线的 `python scripts/dev-verify.py run --base 4b42a218 --workers 12 --keep-going` 中确定性测试 8,839 项通过、8 项跳过，合入前检查 54 项通过、1 项跳过，流程冒烟 10 项通过。另跑 63 项聚焦测试均通过。临时工作树已移除。

## 同项目分流复核

- Codex 只读主对话在推理前因主机 bwrap 失败。Antigravity 在同线程以只读权限完成接力 `evt-c95259e4664b`。仅放行一次项目内 find 和 grep。Main Agent 给出建议。小改动在独立副本验证下拉框文案、表格和 URL，23 项通过，未改交付版。
- 自动识别和显式 feat 均走 `delivery:prd:standard`，真实提案 `evt-0aaa84d41e60` 已生成。新需求 PRD-HELPDESK-AUDIT-1216 等待另行授权实施，未启动。新增样本 A05 的负责人名与未分配筛选值冲突，导致列表和导出错误返回 A04。自动识别、显式 issue 与提出 issue 均因缺少 `delivery:issue:standard` 被拒绝，未误建 PRD。问题和待处理事项单独记录，未验证同项目 issue 执行闭环。
- [实测前后对照、交付回执与分流记录](http://10.9.100.142:8015/real-validation-plan-20261215/live-af3764db/supervision/unblock/index.html)。73 个引用 HTTP 200，新增 58 张截图 SHA-256 一致。Docker 内 agent-browser 复核 390 和 1440 像素布局。
