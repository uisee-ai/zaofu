# 分层交付提示词与开发 Skill

> 状态: done · [已批准 Spec](../../docs/spec/approved/prompt-skill-delivery.md)

> 实现 commit: 615aa6a3 fix: preserve provider settings and scope Main Agent action guidance
> 实现 commit: c935044f feat: separate developer skill discovery from task and channel delivery

批次起点为 5d8bff1c。用户已授权按评审编写 Spec、实施、验证、评估与更新状态。

- [x] 驱动参数 -> verify: 真实 SDK 类型和模拟传输捕获参数，失败可见。
- [x] Main Agent -> verify: 普通轮减量、权限与按需合同回归。
- [x] 发布与根规则 -> verify: 默认、显式、角色与依赖分类完整。
- [x] 项目隔离与 Channel -> verify: 外部方法无造父特有开发约束，分阶段负载与账本复核。
- [x] 效果评测 -> verify: 三组可重跑输入、双语、行为回归与证据边界。

## 验收记录

| 项目 | 结果与适用范围 |
| --- | --- |
| 驱动 | 真实 Claude SDK 0.2.190 选项与回调类型、CLI 参数、模拟 ACP 档位和错误路径通过。验证覆盖严格只读，未将模拟执行记为真实模型交付 |
| 提示 | 同一只读配置下，系统提示从 23,793 降至 5,852 字节，普通轮合计 24,428 降至 6,752。任务、Plan、Channel 和续接合计分别为 13,787、29,464、17,233、7,584 字节。wheel 中按需手册与源码一致 |
| 开发分发 | Codex CLI 0.154.0 的普通 prompt-input 从 32 项降到 8 项。另 8 项显式，原镜像其余 16 项仅按角色或按需交付。51 份源码保留。AGENTS 人工段 74 行降到 43 行，受管块校验通过 |
| 项目和角色 | 通用评估追踪目标仓库，造父开发审查仍独立。PRD v5 合格方法的去重和交叉评审分别减少 29.9% 和 21.0%，综合不变。账本、来源、回放与未认证路径检查通过 |
| 浏览器 | macOS 用 Codex 内置浏览器连接本机真实 API，确认默认 8 项、显式标识、按需检索、镜像路径和只插入引用。先前 Docker 路由模拟通过 2 项，最后路径文案用内置浏览器复核 |

使用 `scripts/eval-developer-skills.py` 的 selection、behavior 及 `--minimal`，A 取起点导出，B 取候选，C 仅保留方法名和题目。另做 16 项双语动作分类。单次对照 `gpt-6-astra`、medium，三组均为选择 24/24、方法 18/18、动作 16/16，未误触发无关题，也未选择越权执行。选择题包字节 11584 / 3104 / 2143，CLI 报告输入 token 17560 / 14783 / 14588，秒数 22.93 / 21.89 / 24.31。题目区分度有限，不足以外推长任务质量、延迟和成本。

| 指定模型 | 实测状态 |
| --- | --- |
| GPT-6.3 Astra | 本机 Codex 账号目录拒绝该模型，未知 |
| Claude Opus 5.5 | 已配置端点返回 402 余额不足，未知 |
| Claude Fable 5.2 | 已配置端点返回 402 余额不足，未知 |
| Gemini 4 Neon | 未解析到可执行 agy，原链接失效，未知 |

## 验证边界

- 聚焦 329 通过、1 跳过。前端构建、类型、单测、Ruff、`zf update agents-md --check` 和 diff 检查通过。哨兵门 54 通过、1 跳过，流程冒烟 10 通过。测试范围有重叠。
- `scripts/dev-verify.py plan` / `run --base 5d8bff1c --workers 4 --keep-going` 自动层 3,671 通过、10 跳过、27 失败。20 项属于加载器字段检查，7 项涉及主机进程检查。起点复现相同节点及首错摘要，后 7 项在 Linux 基线和候选均通过。
- 全量尝试到 210 秒停止，2,045 通过、42 失败、4 跳过、44 未选择。已失败的 42 项和单列的技能轨迹测试均在起点复现。可选静态工具 skillevaluator 不可用。全量未通过，未作发布或合并验收。
- 本机 `reports/prompt-skills/README.md` 汇集输入、用量、日志、比较和浏览器证据。待账号或主机能力恢复后再验证四模型与长任务。
