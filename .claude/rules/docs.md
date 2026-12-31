---
paths:
  - "docs/**"
---

# 文档分类与引用

架构、运行时、配置 Schema、Web/API、安全或外部控制面行为变更，须同步更新对应的
`docs/design/` 或 `docs/impl/` 文档。先用 `git check-ignore -v -- <path>` 确认发布范围。
本地设计资料可能未随检出分发，共用规则和已共享文档须能通过仓库内代码、测试或已跟踪文档独立核对。
不要强行暂存被忽略的文档，也不要把本地更新报告为团队可见。

| 位置 | 用途与边界 |
| --- | --- |
| `docs/spec/` | 需求草稿与评审材料默认仅本地。只有获准共享的稿件才放 `docs/spec/approved/*.md`，按精确路径 `git add -- docs/spec/approved/<slug>.md`。共享许可不代替执行授权 |
| `docs/ideas/` | 待验证的候选，用三位编号。未立项不实施。延期写明触发条件，升级时新建设计文档，在原文注明去向 |
| `docs/design/` | 架构、决策和原则，单篇不超过 1000 行。固化决策拆入 `adr/ADR-NNNN-<slug>.md` |
| `docs/impl/` | 具体实施与任务拆解，沿用本目录编号，一般关联同主题设计，单篇不超过 500 行 |
| `docs/runbooks/`、`docs/manual/` | 分别面向运维与最终用户，按主题命名，无编号 |
| `docs/refer/`、`zaofu-refer/` | 外部项目分析，只读参考。`docs/codex/` 作为上游集成参考 |
| `docs/records/` | 一次性审计或诊断，使用时间戳前缀 |

`docs/multica/`、`docs/ralph/`、`docs/new-design/` 为历史材料，不在 `docs/new-design/` 新增文档。

## 编号和索引

- 新建 `docs/design/<number>-<slug>.md` 前核对 `docs/design/00-index.md` 的保留号与实际最大编号。
  按目录递增，低于 100 补零到两位，其后自然递增。不得重号、跳号或复用历史保留号 117。
  本机缺少索引时先核实权威序列，禁止猜号。按现有代码、测试核对实现，可在 `docs/impl/` 记录实施细节。
- 新增设计同步按编号登记到索引，写一句摘要和状态（`canonical-current`、`implemented`、
  `partial`、`candidate`、`historical`、`superseded`）。引用外部分析时交叉链接源仓库。
- 提交设计或实施文档前，用 `rg --no-ignore -l -F '<number>-<slug>' src docs backlogs tasks`
  核实至少有索引、代码、其他文档、候选或任务引用它，排除文件自身。禁止提交孤立文档。
- `docs/` 正文禁钉 commit hash。用标题或 `git log --follow` 引用历史。`tasks/` 的完成记录按
  [任务规则](backlogs.md) 保留真实实现提交的短哈希和标题。
