<h1 align="center">造父 · ZaoFu</h1>
<p align="center"><strong>一个人，也能带一支 AI 研发团队。</strong></p>
<p align="center"><a href="README.md">English</a> · <b>中文</b></p>

**造父是可自托管的多智能体软件交付平台。**
你可以在 Main Agent 里提出需求、定下验收标准，让编程智能体分组评审、并行开发、独立验证。即使换了会话，你也能从同一个工作项查到代码改动、测试结果和最终交付物。

<p align="center">
  <a href="https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html">▶ 在线播放完整演示（1:24）</a> ·
  <a href="#快速开始">在本地试一次</a> ·
  <a href="docs/manual/architecture.md">了解交付流程</a>
</p>

## 从一段需求到可交互的 Three.js 仿真

雨后，前车突然急刹。时速 60 公里，车距 18 米，**如果主车晚 200 毫秒感知到危险，还能及时停住吗？**

[![造父演示预览，从输入需求到雨天制动仿真。点击打开完整视频。](assets/readme/aeris-preview.gif)](https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html)

<p align="center"><sub>普通话讲解 · 中文字幕 · 1080p · <a href="assets/readme/zaofu-threejs.mp4?raw=1">下载完整视频 (MP4, 19.46 MB)</a></sub></p>

在 **Main Agent** 里描述场景，要求生成一个能调参数、换视角、拖动时间轴的网页。主助手复用项目已有的三维场景和动力学库，写出交互代码。你可以先审阅改动，确认写入后再打开网页，亲手验证结果。

| 进度 | 演示内容 |
| --- | --- |
| 00:00 | 从对话进入工作台，在概览看进度，在收件箱处理待办，用任务看板和工作项跟进分工。 |
| 00:20 | 在频道（Channel）中按议题建立智能体小组，查看 Team 的成员分工和 Swarm 的并行开发、独立复核配置。 |
| 00:37 | 输入需求，查看技能调用、代码预览和写入确认。实际用时 10 分 37 秒，片中加速展示。 |
| 00:54 | 打开 AERIS，先跟拍制动过程，再切到俯视，只改变感知延迟，重新模拟。 |

感知延迟为 **630 毫秒** 时，两车停稳后还相距 **2.88 米**。增加到 **830 毫秒** 后，两车在第 **6.27 秒** 发生接触。结果由虚构场景中的动力学模型计算，仅用于演示，不代表实车表现。

### 跨会话推进长任务

- **拆解目标。** 用功能（Feature）描述目标，用工单（Issue）跟进问题。并行开发时，为每位成员指定独立的 Git 工作树、可修改的文件和测试要求。
- **接续进度。** 用自动化安排定期检查，在循环（Loop）中对比每次尝试，遇到阻塞时通过追踪（Traces）定位原因。
- **核对交付。** 在工作项的工作流中查看改动、测试结果和产物。仅报告模式保留目标分支原状。若代码已合入，可对照目标分支的历史核实合入提交。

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
