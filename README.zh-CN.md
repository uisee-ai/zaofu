<h1 align="center">ZaoFu · 造父</h1>
<p align="center"><strong>一个智能体入口，一支完整的 AI 工程团队。</strong></p>
<p align="center">
  <a href="README.md">English</a> · <b>中文</b> ·
  <a href="docs/manual/quickstart.md">快速开始</a> ·
  <a href="docs/manual/architecture.md">架构</a>
</p>

[![ZaoFu 主助手对话界面。点击观看上海街头车辆停车礼让行人的仿真演示。](assets/readme/main-agent.png)](assets/readme/overview.mp4)

<p align="center"><a href="assets/readme/overview.mp4">▶ 上海道路仿真，从 Main Agent 编码到 Swarm 评审 · 60 秒</a><br>
<sub>中英文双语字幕 · 使用 Codex 实录 · 已压缩等待时间</sub></p>

**ZaoFu 是一个自托管的多智能体软件工程框架。**
你可以从一次项目对话开始，邀请智能体一起评审，决定团队可以改哪些文件。
从开发到独立验证，每一步都有记录，交付时还能核对目标分支上的具体提交。

## 团队如何协作

在快速开始的示例中，笔记归档后可以撤销。如果用户连续点两次**撤销**，会多出一份笔记吗？

| 在 ZaoFu 里 | 你可以做什么 |
| --- | --- |
| **Main Agent** | 引用 `@README.md`，让主助手查清归档后多久还能撤销。 |
| **Team** | 请两位评审分别检查重复点击和超时行为。需要并行写代码时，为开发成员分配独立的 Git 工作树。 |
| **工作流** | 核对计划中的执行阶段、文件范围和交付策略，再批准启动。 |
| **Loop** | 查看谁实现了功能、谁独立验证、每次返工发生了什么。到**产物**中核对交付提交。 |
| **自托管** | 在自己的主机上运行工作台，接入本地仓库和 Codex、Claude Code 或 Antigravity 等编程助手。 |

## 快速开始

在 Linux 或 macOS 上使用普通账号，准备好 Bash、Git、Python 3、curl、tar、tmux 和网络连接。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

看到 `Dashboard ready` 后，打开[本机工作台](http://127.0.0.1:8001/)。
全新独立工作区的用户名和密码均为 `zaofu`，请立即在**设置 → 安全 → 密码**修改密码。

保留默认的本机监听地址，先接入可信的测试仓库。智能体可以运行命令、修改文件并消耗模型额度。
Git 工作树分开存放代码改动，进程仍保留主机权限。

## 文档

- [快速开始](docs/manual/quickstart.md) — 接入仓库，跟做撤销归档示例。
- [架构](docs/manual/architecture.md) — 了解一条需求如何经过规划、调度、验证和异常恢复。

[问题反馈](https://github.com/uisee-ai/zaofu/issues) · [更新记录](CHANGELOG.md) · [Apache 2.0](LICENSE) · [免责声明](DISCLAIMER.md)
