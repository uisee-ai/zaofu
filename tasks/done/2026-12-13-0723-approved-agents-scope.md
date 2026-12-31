# 按工作场景精简 AGENTS.md

> 状态: done
> 实现 commit: 8d85f144 docs: scope ZaoFu agent guidance by session and runtime responsibility

本次只优化 ZaoFu 的 AGENTS.md。基线 3bcb2ceb。保留受管协议、现有授权与验证规则，不改 Skill、镜像、客户端配置或运行时代码。

- [x] 区分普通会话、外部交付与调度 Worker -> verify: 日常会话不发事件，调度场景沿用原协议，目标项目保留自身开发约定。
- [x] 根文件保留全局权责、分项规则和 Git 边界，按需读取运行时细节 -> verify: 新旧根文件对比，子目录与跨目录入口均可解析。
- [x] 核对指令加载与生成一致性 -> verify: 检查常规目录与运行时目录的实际提示输入，校验受管段，执行影响面选测和相关回归。

## 验收记录

- [根规则](../../AGENTS.md)保留会话判定、跨目录入口、全局约束、验证与 Git 边界。[运行时规则](../../src/zf/runtime/AGENTS.md)按内容列明写入归属。两份指令共 19 个本地链接均指向已跟踪文件。Skill 源码、镜像、生成器和运行代码均无改动。
- 用 Codex CLI 0.154.0 的 `codex debug prompt-input` 在隔离用户目录中对照基线与候选，各检查 5 个启动目录。根目录、`web`、`src/zf/core` 只加载根规则，`src/zf/runtime` 和 `src/zf/runtime/artifact_query` 同时加载两份。各次均只有一份完整的 Worker 协议。从根目录处理运行时任务，按根规则的操作导航主动读取分项。
- UTF-8 文件字节数，手写根规则 5,287 → 4,117，完整根文件 7,530 → 6,360。运行时分项 1,234，两份合计 7,594，比原来多 64。数字只表示文件大小和指令分布，不代表实际费用或执行成功率。
- `zf update agents-md --check` 通过，受管段与基线逐字节一致。原检出有运行账本，验证脚本保护性退出。另用基线 3bcb2ceb 的独立检出逐字节复制核对 3 个候选路径，执行 `scripts/dev-verify.py plan` 和 `run --base 3bcb2ceb`，指令契约 10 项通过。另跑生成、CLI 更新与初始化、简报、递归保护和心跳绑定等 7 个文件，125 项通过。未调用模型，未验证 Claude 原生加载或实际模型遵循率，未做全量回归或合并。
