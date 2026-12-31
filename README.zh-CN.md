<h1 align="center">ZaoFu · 造父</h1>
<p align="center"><strong>一个主助手，一支 AI 研发团队。</strong></p>
<p align="center">
  <a href="README.md">English</a> · <b>中文</b> ·
  <a href="#本地快速开始">快速开始</a> ·
  <a href="docs/manual/architecture.md">架构</a>
</p>

<div align="center">

[![在造父中向 Main Agent 提出需求，随后在 AERIS 中回放雨天制动场景。点击观看完整演示。](assets/readme/aeris-preview.gif)](https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html)

<a href="https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html"><strong>▶ 从对话到制动仿真 · 1:24</strong></a><br>
<sub>普通话讲解 · 中文字幕 · <a href="assets/readme/zaofu-threejs.mp4?raw=1">下载 MP4 · 1080p</a></sub>

</div>

**ZaoFu 是运行在本机的多智能体研发工作台。** 在浏览器里打开本地 Git 仓库，把需求告诉 **Main Agent**。它可以调用你已安装的编程助手读代码、提出修改，也可以邀请其他智能体一起开发和验证。

**晚 200 毫秒感知到前车急刹，还能及时停住吗？** 视频里，Main Agent 把已有的 Three.js 场景和车辆动力学模型做成了可交互的网页。感知延迟设为 630 毫秒，两车停稳后相距 2.88 米。把延迟调到 830 毫秒，其他参数不变，两车就发生了接触。

## 两种工作方式

| Main Agent | Swarm |
| --- | --- |
| **做一个原型。** 像视频里那样，给制动仿真加上可调的感知延迟。 | **扩展这个原型。** 如果要批量比较不同车距，可以让两名成员分别开发参数面板和批量测试。 |
| 输入 `@` 引用项目文件，在对话里说明预期效果，审阅代码改动。 | 用 `/assign` 邀请成员评审，或用 `/swarm` 发起协作。Swarm 默认只读。开启写入时，给每位开发成员分配独立的 Git 工作树、文件范围和测试。 |
| 调整参数，回放场景，检查结果是否符合预期。 | 由另一位成员独立验证组合后的改动，检查面板显示与测试结果是否一致。 |

需要分阶段交付时，先在**工作流**里核对计划、可修改的文件和合并策略。换个会话也能从同一工作项继续跟进，在 **Loop** 和 **Traces** 里查看失败的检查和重试记录。

## 本地快速开始

在 Linux 或 macOS 上使用普通账号，准备好 Bash、Git、Python 3.11 或以上版本、curl、tar、tmux 和网络连接。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

1. **登录工作台。** 保留默认的本机监听地址。看到 `Dashboard ready` 后打开 [127.0.0.1:8001](http://127.0.0.1:8001/)。新工作区的用户名和密码均为 `zaofu`，请立即在 **设置 → 安全 → 密码** 修改密码。
2. **接入编程助手。** 用运行工作台的账号安装并登录助手的命令行客户端，在 **设置 → 提供方** 确认已识别。Main Agent 对话支持 Codex、Claude Code、Antigravity、Qoder 和 DeepSeek Harness（DSH）。Subagents、Swarm 和浏览器工具需要 Codex 或 Antigravity。
3. **试一次只读对话。** 通过 **添加项目** 打开一个有 README 的可信本地仓库。在对话中选择 **Plan**，输入 `@READ`，选中 `README.md`，然后提问。

> 这个项目怎么启动，怎么运行测试？请标出 README 中对应的行。文档没写的地方请注明，先不要改文件。

对照 README 核实回答。允许写入前，请确认文件范围。智能体可以按本机账号的权限执行命令、修改文件，也会消耗模型额度。

## 文档

- [快速开始](docs/manual/quickstart.md) — 给笔记应用加上撤销功能，验证连点两次也只恢复一份笔记。
- [架构](docs/manual/architecture.md) — 了解造父如何调度任务、记录验证结果并追踪交付。

[问题反馈](https://github.com/uisee-ai/zaofu/issues) · [更新记录](CHANGELOG.md) · [Apache 2.0](LICENSE) · [免责声明](DISCLAIMER.md)
