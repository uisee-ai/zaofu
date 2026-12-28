<h1 align="center">ZaoFu · 造父</h1>

<p align="center"><strong>让一支 AI 工程团队在你的代码库里协作。</strong></p>
<p align="center">
  <a href="README.md">English</a> · <b>中文</b> ·
  <a href="#快速开始">开始</a> · <a href="#团队如何协作">协作</a> ·
  <a href="#如何验收一次交付">验收</a> · <a href="docs/manual/00-index.md">文档</a>
</p>

[![Main Agent 查阅项目文件，两位智能体并行评审撤销功能，私下追问后审阅工作流方案。](assets/readme/tour-zh.gif)](assets/readme/tour-zh.mp4)

<p align="center">
  <a href="assets/readme/tour-zh.mp4">▶ 播放有声短片 · 20 秒</a> ·
  <a href="assets/readme/chat.png">空白对话</a> ·
  <a href="docs/manual/showcases/README.md">更多实录</a>
</p>

**ZaoFu 是一个自托管的多智能体软件交付平台。** 你提出目标和验收标准，ZaoFu 组织 Codex、Claude Code、Antigravity 等编程助手完成规划、开发和验证。你在浏览器里决定哪些改动可以开始，遇到分歧时查看不同方案，交付时核对实际合入的代码。

一次小改动，可以直接在对话里完成。需要多人协作时，把需求交给工作流，让不同角色在独立的 Git 工作树里并行开发，再由其他智能体验证候选版本。

## 团队如何协作

短片里的笔记应用允许用户在归档后 10 秒内撤销。如果连续点两次**撤销**，会多出一份笔记吗？

| 你想解决的问题 | 在 ZaoFu 里怎么做 |
| --- | --- |
| 先弄清楚现有逻辑 | 在**对话**里用 `@` 引用 `README.md`，问 **Main Agent** 归档后多久还能撤销，再对照原文核实。[看真实对话](docs/manual/01-quickstart.md#核对真实回复) |
| 从不同角度找遗漏 | 在 **Team** 同时指派两位只读评审，一位设计边界测试，另一位推敲按钮文案。在对话里比较他们的回复。[配置协作](docs/manual/workflows/team.md) |
| 让讨论有个结论 | 把两位评审关联到同一**频道**，私下追问连续点击会怎样。把「重复点击不会生成副本」写进需求的验收条件。[关联与追问](docs/manual/workflows/channel-to-prd.md) |
| 审阅执行方案 | 在**工作流**里对照验收条件检查执行阶段，确认团队能改哪些文件，再决定是否启动。[用示例 PRD 练习](docs/manual/workflows/quick-search.md) |
| 看懂一次返工 | 从**工作项**进入 **Loop**，找到失败的尝试、验证结果和下一次重试。需要你做决定时，打开**收件箱**。[跟踪运行](docs/manual/06-web-observability-e2e.md) |

## 快速开始

在 Linux 或 macOS 上准备好 Bash、Git、Python 3、curl、tar 和 tmux。用普通用户联网安装。安装器会按需准备运行环境，构建并启动工作台。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

1. 看到 `Dashboard ready` 后，打开 [本机工作台](http://127.0.0.1:8001/)。全新独立工作区的用户名和密码均为 `zaofu`。完成或跳过向导，立即在**设置 → 安全 → 密码**修改密码。
2. 在工作台主机上安装并登录选定的编程助手，到**设置 → 提供方**核对。先用一个有提交记录的测试仓库，和 ZaoFu 安装目录分开。
3. 点击**添加项目**，填写服务端的仓库路径，点击**检查**。按提示打开项目，或确认助手和项目名称后**初始化并打开**。
4. 打开**对话**，选择模型和**只读规划**，用 `@` 选中项目的 README，试试下面的问题。

> 这个项目里最适合新成员动手的功能是什么？请指出入口文件、现有测试和一个容易漏掉的边界条件。先不要修改文件。

请只接入可信仓库，保留默认的本机监听地址。初始化可能添加配置和 Git 钩子。智能体可以执行命令、修改文件并消耗模型额度。Git 工作树分开存放文件，进程仍保留主机权限。

[安装与远程连接](docs/manual/getting-started/install.md) · [第一次项目对话](docs/manual/01-quickstart.md) · [手写 PRD 体验路线预览](docs/manual/workflows/quick-search.md)

## 如何验收一次交付

短片里的撤销方案停在**待审批**。这次提议的修改范围只有 `docs/prd/`，还需要把实现和测试文件纳入范围，才能批准开发。

[另一次真实交付](docs/manual/getting-started/first-verified-delivery.md)中，Codex 在独立示例仓库完成了一个 Python 单词计数器。最终只有实现和测试两个文件发生变化。候选版本和交付分支都通过了三个单元测试与四项输入输出检查。

[![Loop 时间线上同一需求的开发、独立验证和最终评审记录](docs/manual/assets/tour/outcome-final.png)](docs/manual/assets/tour/outcome.mp4)

先在 **Loop** 看父级需求的验证和最终评审，再到**工作项 → 工作流 → 产物**核对目标分支、合入提交和完成凭据。部分路线只交报告，另一些路线需要你单独批准合并。

[▶ 查看交付记录](docs/manual/assets/tour/outcome.mp4) · [核对合入提交](docs/manual/assets/tour/outcome-artifacts.png) · [审批与合并策略](docs/manual/workflows/controlled-workflow-start.md)

## 架构

工作台通过 FastAPI 把请求交给运行时内核。项目的 `zf.yaml` 定义角色、流程和交付策略。内核校验你审阅的方案版本，调度任务，检查验证结果，并决定交付、返工或等待人工决策。**Loop** 和**追踪**让你可以从一次运行查到具体尝试及来源事件。

工作区默认在 `~/.zaofu` 保存项目登记和登录设置。事件、任务、对话与产物保存在各项目配置的 `project.state_dir` 下。详见[架构与数据流](docs/manual/architecture.md)。

[使用手册](docs/manual/00-index.md) · [操作视频](docs/manual/showcases/README.md) · [问题反馈](https://github.com/uisee-ai/zaofu/issues) · [更新记录](CHANGELOG.md) · [Apache 2.0](LICENSE) · [免责声明](DISCLAIMER.md)
