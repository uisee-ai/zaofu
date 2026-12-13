@AGENTS.md

# Claude Code 入口

以上导入的 `AGENTS.md` 是 Codex 和 Claude Code 共用的规则。Claude 会根据
`paths` 自动加载部分规则。跨目录工作、纯命令或未自动加载时，按操作主动读取。

- 开发、Skill 与验证见 [.claude/rules/code.md](.claude/rules/code.md)。
- 批次、归档与 `/audit-backlogs` 见 [.claude/rules/backlogs.md](.claude/rules/backlogs.md)。
- 文档与 Spec 见 [.claude/rules/docs.md](.claude/rules/docs.md)。

开发方法与交付范围见 [Skill 索引](skills/INDEX.md)。Claude 专用命令沿用共用规则。
