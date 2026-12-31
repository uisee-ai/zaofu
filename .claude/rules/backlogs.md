---
paths:
  - "backlogs/**"
  - "tasks/**"
---

# 候选、立项与归档

`backlogs/` 是本地候选，未经批准不提交。只有用户明确批准执行的**新任务**才使用
`tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md`，完成后同名归档至 `tasks/done/`。
`approved-` 是 slug 前缀，不能由文件名推断授权。历史文件保留原位置和名称，不迁移，不批量纳入版本库。

## 状态与验收

新建候选使用 `YYYY-MM-DD-HHMM-<slug>.md`（UTC，`date -u +%Y-%m-%d-%H%M`）。
第一段必须含 `> 状态:`，使用下列值之一。

| 状态 | 需要记录 |
| --- | --- |
| `proposed` | 本地候选和待验证问题 |
| `active` | 已批准范围、可测试的验收步骤和预期结果，每项用 `step -> verify: check` |
| `done` | 验证结果与单独一行 `> 实现 commit: <short-sha> <subject>`，用真实提交至少 7 位短哈希和原始标题 |
| `defer` | 可观察的具体重启条件 |
| `superseded` | 替代任务路径和原因 |
| `obsoleted` | 不再成立的前提 |

## 仅对批准范围执行

1. 确认授权和目标文件不存在。先建所需目录。对通常未跟踪的本地候选，保留原 UTC 时间并加一次前缀，
   例如 `mv backlogs/2026-12-12-0015-fix.md tasks/active/2026-12-12-0015-approved-fix.md`。
   只有 `git ls-files --error-unmatch -- <source>` 成功且在授权范围内才用 `git mv -- <source> <target>`。
2. 更新为 `active`，按验收步骤实现并聚焦验证。按精确路径暂存，例如
   `git add -- tasks/active/2026-12-12-0015-approved-fix.md`。遵守根目录 Git 规则，逐一指定实现、测试和任务路径。
   不得强制暂存被忽略的文件。仅分析或未批准候选不自动提交。
3. 提交已验证的实现和 active 任务。核实实现提交已进入当前历史，记录 `git show -s --format='%h %s' <sha>`。
   满足全部验收后再写 `done`，将该任务移入 `tasks/done/`，精确指定移出和移入路径，单独提交归档。
   用户已批准执行的批次须在最终回复前完成实现与状态提交。仅在用户明确要求时 push。

## 复现与审计

- 旧缺陷在当前 HEAD 先复现，核实原事件、日志或异常。发布阻塞以最新 `ship.blocked.blockers` 为准。
  仍复现则测试回放当下的实际载荷。确认已解决则记录 `verified-resolved`、验证和对应提交，避免重复修补。
  证据不足不得宣称完成。cangjie 驱动的批次先在获准范围内运行真实 cangjie 任务，再据当前事件决定内核修复。
- 每周、每累计至少 10 个候选以及主线批次结束时审计陈旧候选。先按
  [审计流程](../commands/audit-backlogs.md) 比对近期 Git 历史和现有实现。已验证完成的更新为 `done`，
  未解决的标为 `defer` 并给出具体触发条件。不得凭关键词、注释或未提交代码断言完成。
