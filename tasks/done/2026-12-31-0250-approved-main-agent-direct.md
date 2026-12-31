# Main Agent 轻量交付、差异审批与分流评估
> 状态: done
> 实现 commit: fe1ce1c5 feat: review single Main Agent edits and prepare workflows on demand
> 实现 commit: e9102660 fix: distinguish declined edits and isolate Ask guidance and provider tests

任务来自本次对话，基线 bc89bb74。执行本地规格 docs/spec/main-agent-direct.md，实施说明 docs/impl/main-agent-direct.md。
- P0 单次差异 -> verify: 主对话 Ask 只允许对既有源码单个唯一片段申请修改。核对批准、拒绝、再次调用、过期与文件变化，验证未提升 Shell 权限。
- P1 按需分流 -> verify: 轻量修改直接完成并复核，复杂任务推荐评审，按要求仅提案或只分析。权限不足不得自动委派，用户明确的 Workflow 入口保持可用。
- P2 对照评估 -> verify: 固定输入、实际行为和 Git 证据，分开计算直接交付、错误启动和正确建议。区分模拟、主机、真实模型。143 同项目初始数据、独立实例、内置浏览器截图，归档本地 HTML。

## 结果

- 主机和模型分开验证。143 使用独立目录 zaofu-1225-prd-20261231，基线 bc89bb74、首版 fe1ce1c5、最终实现 e9102660。三个 Product Pulse 实例均从同一文件树 095a763cac26 开始。仅在样例中写入，未使用 Full Access，未操作共享服务。
- 内置浏览器，Codex CLI 0.178.0，GPT-6.3-Astra Max，Ask。每组 4 个中文问题和 1 个英文问题，五题按顺序各开新聊天。逐一核对输入摘要、独立事件、审批交互、Git 和 HTTP。基线 4/5，首版和最终版均 5/5。轻量交付从 2/3 到 3/3。查询和文档改动保持通过，源码标题从未保存到仅第 46 行修改成功。刷新后审批可恢复，目标摘要与磁盘一致。样例 6 项测试和浏览器 Diff 面板 2 份独立脚本通过，接口、正文标题、测试和样例 HEAD 未变。
- 复杂咨询两版均仅建议标准 Workflow。明确要求提案时两版各生成 1 份待审 idea-to-product，保留 Plan 审批。无额外提案、任务或启动。提案未批准，未重跑完整 PRD 交付。小样本不外推。
- 额外负例。相同线程下同文件再次弹卡，拒绝后停止且保留 Console。修正首版将拒绝与超时混报的问题。另一次在审批期间重新保存内容相同的文件，旧批准未通过文件身份校验，无重试。失效提示仍合并了可能的版本变化和写入失败，未细分具体原因。
- 本机 83 项聚焦通过，合并前检查 95 通过、1 项公开导出跳过。143 按锁文件离线补全 controller 可选依赖后，dev-verify.py plan/run --base bc89bb74 覆盖 267 个 Python 测试文件，3322 通过、1 项可选 GitLab CI 跳过、29 条依赖警告，Web 类型与单测通过。Linux 专项 239 通过，与前述范围有重叠。前端生产构建通过。Claude 仅模拟，不含真实推理。
- 交付目录 zaofu-main-143-20261231T0250Z，离线 index.html 内嵌 21 张图，evidence.zip 含逐题记录、评分、日志及校验清单。已在内置浏览器核对跳转、原图放大和切换。规格、报告、原始截图与样例留在 Git 之外。
