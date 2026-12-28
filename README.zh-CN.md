<h1 align="center"><img src="web/public/assets/zaofu-steed-180.png" width="32" height="32" alt=""> ZaoFu · 造父</h1>

<p align="center"><strong>在浏览器里与编程智能体一起交付代码</strong></p>

<p align="center">
  <a href="README.md">English</a> · <b>简体中文</b>
</p>
<p align="center">
  <a href="#两种工作方式">工作方式</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#从需求到交付">从需求到交付</a> ·
  <a href="#工作台导览">工作台导览</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="docs/manual/00-index.md">使用手册</a>
</p>

ZaoFu 是自托管的多智能体开发工作台。接入 Git 仓库后，和 Main Agent 讨论需求，让 Codex、Antigravity 等编程助手分工协作。启动前可以确认谁来实现、谁来验证、允许修改哪些文件。交付后可以核对最终提交和检查结果。

[![在对话中确认单词计数需求后，工作台提供直接实现、先调研和暂缓三种选择](docs/manual/assets/tour/match-matched.png)](docs/manual/assets/tour/match.mp4)

<p align="center">
  <a href="docs/manual/assets/tour/match.mp4">▶ 选路线 19s</a> ·
  <a href="docs/manual/assets/tour/outcome.mp4">▶ 看交付 20s</a> ·
  <a href="docs/manual/showcases/README.md">全部 23 段</a>
</p>

## 两种工作方式

| | Main Agent 对话 | 工作流 |
| --- | --- | --- |
| 适合 | 读代码、排查问题、讨论想法 | 开发功能、修复缺陷、重构代码 |
| 开始 | 在**对话**里选模型和权限，用 `@` 引用文件 | 从需求或任务选择路线，预览并审批方案 |
| 检查 | 查看文件读取记录，请 **Team** 成员复核 | 在**工作项**看产物，在 **Loop** 回看执行过程 |

两种方式可以连起来用。以单词计数器为例，先和 Main Agent 讨论如何处理连续空格，再把结论写进产品需求文档（PRD），让开发和评审都按同一条标准验收。

## 快速开始

在 Linux 或 macOS 上以普通用户安装。准备好 Bash、Git、Python 3、curl、tar 和 tmux，并确保能联网下载依赖。安装器会按需准备 Python 3.11+、uv、Node.js 和 Herdr，构建并启动工作台。请保留安装目录，另选一个仓库交给智能体处理。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

1. **登录并修改密码。** 看到 `Dashboard ready` 后，在本机浏览器打开 [http://127.0.0.1:8001/](http://127.0.0.1:8001/)。全新独立安装的用户名和密码均为 `zaofu`。完成或跳过向导，立即到**设置 → 安全 → 密码**修改密码并重新登录。远程访问请参阅[连接指南](docs/manual/getting-started/install.md)。
2. **选择助手。** 在工作台所在机器上安装并登录编程助手，到**设置 → 提供方**核对。模型调用会消耗账号额度。想先熟悉操作，可以直接[看演示](docs/manual/showcases/README.md)。
3. **添加项目。** 点击**添加项目**，填入服务端的 Git 仓库路径并点击**检查**。已有配置时按提示添加或打开。首次试用建议选择已有提交的测试仓库，确认名称和助手后点**初始化并打开**。初始化可能新增项目配置、智能体说明和 Git 钩子。
4. **发出第一条消息。** 打开**对话**，选择模型和**只读规划**，用 `@` 选中项目里的 README，试着问下面的问题。

> 只读这份 README。这个项目解决什么问题？请列出两个可以验证的行为，并注明依据。先不要修改文件或启动工作流。

[首次设置](docs/manual/assets/tour/setup.mp4) · [添加项目](docs/manual/assets/tour/project.mp4) · [看 Codex 如何回答](docs/manual/assets/tour/codex.mp4) · [查看 Antigravity 的文件读取记录](docs/manual/assets/tour/antigravity.mp4)

**请使用可信的主机和仓库。** 保留默认的本机监听地址。授权后智能体可能执行命令、修改文件，部分会话默认拥有较宽的权限。Git 工作树可以分开存放改动，进程仍具有宿主机上的访问权限。

## 从需求到交付

这个 Python 单词计数器有两条验收标准。输入为空时，应输出 `0`。两个单词之间有多个空格时，应输出 `2`。只允许修改 `src/counter.py` 和 `tests/test_counter.py`。

1. **发布需求。** 在对话右上角打开**更多对话操作 → 查看需求文档 → 发布**。粘贴[示例 PRD](docs/manual/getting-started/first-verified-delivery.md#1-发布一个版本)，点击**发布版本**。
2. **确认需求。** 在**本对话的审阅记录**里查看原文。点击**确认需求并匹配**后，核对任务编号和推荐路线。此时工作流尚未启动。
3. **审阅方案。** 点击**预览工作流**，核对范围、执行者、复核者和验收标准。若出现**生成执行方案**，点击查看配置差异和启动影响。部分方案会在本地提交 `zf.yaml` 的变更。确认无误后再批准启动。
4. **跟踪执行。** 在**工作项 → 工作流**中打开对应记录。用**执行图**看进度，用**运行记录**查具体步骤，遇到需要你决策的事项时查看**收件箱**。

**什么时候该退回方案？** 在[这次预览](docs/manual/assets/tour/workflow-preview.png)中，需求写明要修改源码和测试，方案范围却只有 `docs/prd/`。这次演示停在审批前。遇到类似情况，可以点**请 Agent 调整**，重新核对文件和验收标准。

**如何核对交付结果？** 我们在另一个仓库里运行轻量 PRD 工作流，由 Codex 实现了计数器。交付版本只改动了约定的两个文件，三个单元测试和四项输入输出检查全部通过。在**工作项 → 工作流 → 已完成**中打开对应记录。进入**产物**查看[合入提交和完成凭据](docs/manual/assets/tour/outcome-artifacts.png)，点击**查看循环时间线**即可核对验证和最终评审。

[![Loop 时间线展示计数器的开发、验证和最终评审，右侧可查看评审事件](docs/manual/assets/tour/outcome-final.png)](docs/manual/assets/tour/outcome.mp4)

[发布 PRD](docs/manual/assets/tour/prd.mp4) · [审阅执行方案](docs/manual/assets/tour/workflow.mp4) · [查看工作项](docs/manual/assets/tour/work-items.mp4) · [核对交付版本](docs/manual/getting-started/first-verified-delivery.md#7-核对交付版本)

## 工作台导览

| 操作视频 | 在工作台里试一试 |
| --- | --- |
| [指派评审](docs/manual/assets/tour/assign.mp4) | 在 **Team → 派工** 选择**评审 · 只读**，核对回复和文件变更数量 |
| [并行评审](docs/manual/assets/tour/team.mp4) | 用 **Team → 新建 Swarm** 配置成员、分工和工作树 |
| [关联频道](docs/manual/assets/tour/link.mp4) | 在 Team 里把成员关联到频道，再[单独追问](docs/manual/assets/tour/follow.mp4)一个边界问题 |
| [查看任务](docs/manual/assets/tour/task.mp4) | 打开**任务**卡片，检查验收标准和交接记录 |
| [排查停滞](docs/manual/assets/tour/loop.mp4) | 在**循环**里看等待条件，再到**追踪**核对来源事件 |
| [定期报告](docs/manual/assets/tour/automations.mp4) | 在**自动化**里预览模板、时间和时区 |

## 常见问题

**必须先登录模型账号吗？**

浏览录像、手工填写 PRD 和审阅已有方案都可以先做。让智能体回复或执行任务时，需要对应助手的可用账号。工作台检测到助手后，建议先发一条[只读问题](docs/manual/01-quickstart.md#核对真实回复)，确认模型能实际回复。

**对话里能选助手，为什么 Team 里没有？**

两处支持的助手范围不同。Team 当前支持 Codex 和 Antigravity。请核对工作台主机上可用的助手，见[团队协作](docs/manual/workflows/team.md)。

**任务通过了，代码就合入了吗？**

还要看整个工作流的状态和交付策略。有的路线只输出报告，有的需要另行批准本地合并。要确认代码已合入，请在**产物**中核对目标分支、合入提交和完成凭据。参阅[交付与合并审批](docs/manual/workflows/controlled-workflow-start.md)。

## 架构

React 工作台通过 FastAPI 提交请求。项目的 `zf.yaml` 定义角色、流程和交付策略。内核校验审批对应的方案版本，调度智能体在 Git 工作树中执行，并根据检查结果决定下一步是交付、返工还是等待人工决策。

工作区默认在 `~/.zaofu` 保存项目登记和登录设置。各项目的 `project.state_dir` 指定运行数据目录，存放事件、任务状态、对话和产物。备份时请一并保留这些记录。详见[架构与数据流](docs/manual/architecture.md)。

## 文档与社区

[使用手册](docs/manual/00-index.md) · [安装与远程访问](docs/manual/getting-started/install.md) · [频道与需求](docs/manual/workflows/channel-to-prd.md) · [工作流监控](docs/manual/06-web-observability-e2e.md) · [恢复运行](docs/manual/operations/recover-long-running-run.md)

<details>
<summary>社区交流</summary>

| 飞书群 | 联系作者 |
| --- | --- |
| <img src="assets/readme/zaofu-feishu-group.png" alt="ZaoFu 飞书群" width="200"> | <img src="assets/readme/zaofu-author-wechat.png" alt="作者微信" width="200"> |

</details>

[Apache 2.0 许可证](LICENSE) · [免责声明](DISCLAIMER.md) · [更新记录](CHANGELOG.md)
