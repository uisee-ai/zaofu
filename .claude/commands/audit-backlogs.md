---
description: Audit stale backlog and task statuses against committed changes and acceptance evidence. Report only unless --apply is requested.
argument-hint: "[--since DATE] [--dry-run | --apply]"
allowed-tools: Bash, Grep, Read, Edit
model: sonnet
---

# 审计候选与任务

按 [任务规则](../rules/backlogs.md) 处理 `$ARGUMENTS`。默认只读，`--since` 默认
`"2 weeks ago"`，仅限制第一轮 Git 搜索。`--dry-run` 或参数冲突时禁止写入。

1. 扫描 `backlogs/` 和 `tasks/`（含子目录和忽略文件）的 Markdown 首段，包含旧 `backlog`、
   `proposed` 和 `active` 状态。记录路径、原状态、任务 ID、验收条件。不能仅凭文件名推断授权。
2. 用 `git log --since="<date>" --format="%h %s"`、`git log -- <path>` 和相关代码寻找线索。
   必要时扩大时间窗。核实 `git merge-base --is-ancestor <sha> HEAD`、`git show <sha>`、
   实际调用路径和全部验收结果。仅匹配到提交标题、源代码注释或未提交修改均不足以认定完成。
3. 逐项列出文件、原状态、建议状态、实现提交、验证证据和缺失项。只有真实实现已合入当前历史且
   全部验收通过的才可建议 `done`。未解决的候选建议 `defer` 和触发条件。进行中的任务或证据不足的记录保留原状。
4. 默认在报告后结束。只有明确 `--apply` 且在获准范围内才更新通过核实的完成记录，
   写入 `> 状态: done` 和 `> 实现 commit: <short-sha> <subject>`。有意延期的项目需另行确认具体触发条件。
   新任务按任务规则归档，历史文件就地更新，不批量搬迁。此命令不授权提交、推送或修改运行状态。
5. 复查实际变动和剩余条目，按状态汇总，指出待补证据。
