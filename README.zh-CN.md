<h1 align="center">造父 · ZaoFu</h1>
<p align="center"><strong>一个人，也能带一支 AI 研发团队。</strong></p>
<p align="center"><a href="README.md">English</a> · <b>中文</b></p>

**造父是可自托管的多智能体软件交付平台。**
你可以在 Main Agent 里提出需求、定下验收标准，让编程智能体分组评审、并行开发、独立验证。即使换了会话，你也能从同一个工作项查到代码改动、测试结果和最终交付物。

<p align="center">
  <a href="assets/readme/overview-zh.mp4">看 42 秒演示</a> ·
  <a href="#快速开始">在本地试一次</a> ·
  <a href="docs/manual/architecture.md">了解交付流程</a>
</p>

> 用户归档了一条笔记，又连点两次「撤销」。笔记会恢复一份，还是两份？

[![造父 Main Agent 对话界面。点击观看撤销功能的交付演示。](assets/readme/main-agent.png)](assets/readme/overview-zh.mp4)

<p align="center"><sub>同一次 Codex 运行的界面回放，已压缩等待时间。</sub></p>

## 让 AI 从「会写代码」走向「能交付软件」

| 关键问题 | 在造父里怎么做 | 怎么确认结果 |
| --- | --- | --- |
| 什么时候允许撤销？ | 在 **Main Agent** 里引用 `@README.md`，请它查找时限。 | 归档后不足 10 秒可以撤销，满 10 秒时撤销应当失效。 |
| 哪些情况容易出错？ | 在 **Team** 里请两位成员分别评审重复点击和超时行为。 | 每位评审给出测试方法。连续点两次，也只能恢复一份笔记。 |
| 允许改哪些文件？ | 在**工作项 → 工作流**里核对执行阶段、文件范围和交付策略，再批准启动。 | 本例只允许修改 `src/notes.py` 和 `tests/test_notes.py`。 |
| 修改通过验证了吗？ | 让另一位智能体独立验证，在 **Loop** 里对比每次尝试的证据。 | 笔记应恢复原位，重复点击不会产生副本，超时后仍保持归档。 |
| 最后交付了什么？ | 打开工作流中的**产物**，查看完成凭据。 | 仅报告模式不会改动目标分支。若候选代码已合入，在目标分支的历史记录里核对**合入提交**。 |

### 跨会话推进长任务

- **按问题分工。** 用功能（Feature）描述目标，用工单（Issue）跟进相关问题。复杂需求可在团队里选择「新建 Swarm」，按问题分组讨论。并行开发时，为每位开发成员指定独立的 Git 工作树、可修改的文件和测试要求。
- **接续已有进度。** 从概览查看项目状态，在任务列表核对分工。造父可在项目允许的范围内重试符合条件的任务。需要你决定的事项会进入收件箱，遇到阻塞时可在追踪（Traces）里排查。
- **复用工作方法。** 在 Main Agent 消息开头用 `$` 搜索可用技能。需要定期执行的工作可交给自动化，仍受项目权限约束。

## 选择编程助手和运行方式

Main Agent 对话支持 **Codex、Claude Code、Antigravity、Qoder 和 DeepSeek Harness**（DSH）。可用模型取决于主机安装的客户端和账号权限。Team 和浏览器工具目前支持 Codex 与 Antigravity。

| 运行方式 | 如何开始 |
| --- | --- |
| 本地独立运行 | 按下方命令安装，无需控制端账号。 |
| 受管本地节点 | 通过 `observed` 模式接入组织控制端（Controller），上报已授权项目的运行数据。 |
| 云端工作区 | 在控制端门户申请，审批后由控制端配置工作区。 |

## 快速开始

在 Linux 或 macOS 上使用普通账号，准备好 Bash、Git、Python 3、curl、tar、tmux 和网络连接。项目运行环境需要 Python 3.11 或以上版本。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

保留默认的本机监听地址。看到 `Dashboard ready` 后，打开[本机工作台](http://127.0.0.1:8001/)。
全新独立工作区的用户名和密码均为 `zaofu`，请立即在**设置 → 安全 → 密码**修改密码。

1. 用运行工作台的账号安装并登录所选编程助手的命令行客户端。在**设置 → 提供方**确认造父已检测到该命令。
2. 选择**添加项目**，输入工作台主机上可信测试仓库的绝对路径，依次点击**检查 → 打开**。若选择**初始化并打开**，造父可能会写入配置、角色说明和 Git 钩子。
3. 选择有 README 的项目，在对话中选择模型和**只读规划**（Plan）模式。输入 `@READ` 选中 `README.md`，向 Main Agent 提问。

> 这个项目怎么启动？怎么运行测试？请标出 README 中对应的行。文档没写的地方请注明，先不要改文件。

对照原文核实回答，确认这次对话没有改动文件。接下来可以跟做[撤销归档教程](docs/manual/quickstart.md)，在示例仓库里体验完整的交付流程。

智能体可以执行命令、修改文件并消耗模型额度。Git 工作树分开存放代码改动，智能体进程仍保留主机权限。

[问题反馈](https://github.com/uisee-ai/zaofu/issues) · [更新记录](CHANGELOG.md) · [Apache 2.0](LICENSE) · [免责声明](DISCLAIMER.md)
