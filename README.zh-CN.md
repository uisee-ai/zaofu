<h1 align="center"><img src="assets/readme/zaofu.svg" width="100%" alt="ZaoFu · 造父"></h1>

<p align="center">
  <strong>从一个想法，到一次经过验证的交付。</strong><br>
  你的 AI 研发团队，在本机运行。
</p>

<p align="center">
  <img src="assets/readme/badges.svg" width="564" alt="Apache 2.0 · Python 3.11+ · Linux · macOS · Local Standalone">
</p>

<p align="center">
  <a href="README.md">English</a> · <b>中文</b> ·
  <a href="#本地快速开始">快速开始</a> ·
  <a href="docs/manual/architecture.md">架构</a>
</p>

<div align="center">

[![Main Agent 接收需求并生成交互网页，随后在 AERIS 中回放雨天制动场景。点击观看完整演示。](assets/readme/aeris-preview.gif)](https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html)

<a href="https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/blob/dev_nightly_1225/assets/readme/watch.html"><strong>▶ 从对话到制动仿真 · 1:24</strong></a><br>
<sub>普通话讲解 · 中文字幕 · <a href="assets/readme/zaofu-threejs.mp4?raw=1">下载 MP4 · 1080p</a></sub>

</div>

**晚 200 毫秒感知到前车急刹，还能停住吗？** 在 Main Agent 搭建的 Three.js 仿真中，感知延迟为 630 毫秒时，两车停稳后相距 2.88 米。只把延迟调到 830 毫秒，两车就发生了接触。

## 团队如何协作

在 ZaoFu 里，小改动可以直接交给 Main Agent。要批量比较不同车距下的制动结果，可以让两位智能体分别开发参数面板和测试脚本，再请第三位独立核对两边的结果。

<img src="assets/readme/workflow.svg" width="100%" alt="Main Agent 和你确认计划，Swarm 将工作分给多位智能体，汇总改动后独立复核，再按计划交付。">

- **Main Agent**　用 `@` 引用文件，说明预期行为，在对话里审阅改动。
- **Swarm**　用 `/assign` 邀请评审，用 `/swarm` 组织协作。默认只读，并行写入时每人使用独立的 Git 工作树。
- **Workflow**　启动前核对文件范围、测试命令和交付方式，决定是否合入目标分支。
- **Loop**　换个会话也能回到同一工作项，查看哪次检查失败、返工后是否通过。
- **Traces**　串起同一次运行的事件，定位任务在哪一步中断。
- **Local Standalone**　在本机运行工作台，接入已有的 Git 仓库和编程助手。

## 本地快速开始

使用 Linux 或 macOS 普通账号，准备好 Bash、Git、Python 3.11 或以上版本、curl、tar、tmux 和网络连接。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

看到 `Dashboard ready` 后，打开[本机工作台](http://127.0.0.1:8001/)。新工作区的用户名和密码均为 `zaofu`。**首次登录请立即在「设置 → 安全 → 密码」修改密码，并保留默认的本机监听地址。**

<details>
<summary><strong>接入编程助手，试一次只读对话</strong></summary>

1. 用运行工作台的账号安装并登录助手的命令行客户端，在 **设置 → 提供方** 确认已识别。对话支持 Codex、Claude Code、Antigravity、Qoder 和 DeepSeek Harness（DSH）。Subagents、Swarm 和浏览器工具需要 Codex 或 Antigravity。
2. 通过 **添加项目** 打开一个有 README 的可信本地仓库。允许写入前先确认文件范围。智能体可以按本机账号的权限执行命令、修改文件，也会消耗模型额度。
3. 在对话里选择 **Plan**，输入 `@READ`，选中 `README.md`。试着这样问，再对照原文核实回答。

> 这个项目怎么启动，怎么运行测试？请标出 README 中对应的行。文档没写的地方请注明，先不要改文件。

</details>

## 文档

- [快速开始](docs/manual/quickstart.md) — 给笔记应用加上撤销功能，验证连点两次也只恢复一份笔记。
- [架构](docs/manual/architecture.md) — 了解造父如何调度任务、记录验证结果并追踪交付。

[问题反馈](https://github.com/uisee-ai/zaofu/issues) · [更新记录](CHANGELOG.md) · [Apache 2.0](LICENSE) · [免责声明](DISCLAIMER.md)
