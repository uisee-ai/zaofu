# 恢复重规划写入被拒时的运行归属

> 状态: done
> 实现 commit: ae6ee48b fix: preserve the admitted run when discovery amendments fail writer admission

用户要求代为监工、记录并修复构建阻塞。本次浏览器任务的真实产品缺口要求改动多个产品模块。发现角色提出两项，第一项未声明唯一输入继承来源，拒绝仍保留。拒绝回执错误采用重规划 trace 作为运行，恢复卡住。

- step -> verify: 回放 evt-695ff2dd6587 到 evt-09fd69c8e6c7。基线返回 reader_origin_missing，补齐经证明的运行后应仅允许基于原候选重新规划。
- step -> verify: 新回执使用显式原运行。历史回执只能通过同一份内核 task_map.ready 及对应拒绝的严格因果链恢复。跨运行、伪造、无来源不得借用其他运行。
- step -> verify: 不改写事件、任务或输入权限，合法恢复经既有内核入口。验证回归及现场后续准入与派发。

- 03:48 UTC 人工决策 evt-8c7c7279dafc 承接修订建议 evt-19c956bdcd6f。按用户委托选择单任务替换。原阶段重规划按 checkpoint 恢复不会携带操作人反馈，为该受控入口复用原有反馈格式。step -> verify: 只允许指定 Web 操作人的单个受阻重规划检查点绑定反馈，保留原始 findings 和来源审计，拒绝无授权和无关检查点，不能由反馈调整代码权限。

## 验证结果

- 首先复现工作流归属缺失及已记录反馈被丢弃。最终 182 项专项通过。相对 5de94988 的 dev-verify 445 个文件，6,218 通过、11 跳过。预合并检查 55 通过、1 跳过，冒烟 10 通过。
- 仅重载 Web，内核所有者与工作窗格未重启。已授权决策 evt-edb95698ebdc，原目标激活 evt-050333e8bcac。唯一检查点 wfres-ca6467076e04c90e，Web 请求 evt-bd12ded04c5d、执行回执 evt-565cb81f2519。evt-07a394600605 对应原 TASK-ROAM-10 和 89f3faa，保留原拒绝证据并附上三条人工反馈，重放返回 already_replanned。
- 03:56:52 UTC 真实派发 evt-e84e68ca5ebb。agent-browser 页面 9 Done、2 In Progress（含父节点）、1 Backlog、0 Evidence Missing。截图 reports/cangjie-roam-phase2-20261225/phase2-replanning.png。只证明重规划恢复，不预先批准产品与新任务范围。
