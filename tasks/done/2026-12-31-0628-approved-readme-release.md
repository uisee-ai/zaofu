# 将已审核的 ZaoFu 首页合入 GitHub 的 main 和 dev

> 状态: done
> 实现 commit: c1f87a69 docs: bring the local ZaoFu overview and demo to the release branches

范围为 ac253e24 的中英文 README、预览和配套 SVG，及快速开始中与演示和安装示例相关的说明。两个目标原始提交为 2c489b57 和 fcbae3e3，文件树相同，公共基线为 be06abde。

- 按已发布内容移植双语首页 -> verify: check 首页和演示资源与 ac253e24 逐字节一致，保留目标分支各自的提交历史，不引入其他运行时改动。
- 核对安装示例和已有检出 -> verify: check 两个版本中单人评审的入口与源码一致，保留本机独立安装、原有播放路径和两类手册。
- 验证后分别合入 -> verify: check 运行预合并检查、文档与导出测试，合并前后复查范围与目标。

## 验收结果

- 两份 README 和七个首页资源与 ac253e24 逐字节一致。只改动首页、动图、三份 SVG 和两份快速开始。快速开始标明示例安装的分支，并保留已有工作台的 Team 派工入口说明。
- 两个目标分支基线及整合工作树的预合并检查均为 95 项通过，1 项跳过。公开仓库不包含 docs/design。相对公共基线运行 dev-verify 通过 10 项，手册与公开导出测试通过 20 项，提交后复跑 20 项通过。
- 本地公开导出包含两份 README、七个首页资源和四份手册，均与提交一致。Docker Chrome 检查双语、明暗和三种屏宽共 12 种组合，确认预览居中、详情可展开，原片在本机可以播放和跳转。
- 验证在独立检出中完成，未调用真实模型、运行全新安装或对外发布。测试环境未安装离线缓存中缺失的 Claude Agent SDK。合并回执和验证证据在本机忽略目录 `reports/worktree-archives/20261231T0625Z-codex-20261231-publish-readme/`。
