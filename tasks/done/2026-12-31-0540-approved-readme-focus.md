# 让双语 README 回到以 Main Agent 和演示为主的首页

> 状态: done
> 实现 commit: f48aa2c2 docs: focus the ZaoFu READMEs on local standalone use and the existing demo

范围为两份 README 和快速开始中与演示冲突的表述。沿用当前 84 秒的 Three.js 制动仿真原片和已有播放路径，原始基线为 e2f8ae56，发布基线为 9b39f418。

- 恢复首屏布局 -> verify: check 两种语言的首页各有一处居中预览，直接提供播放、下载、快速开始和架构入口。
- 精简内容 -> verify: check 区分视频实际展示的能力和团队协作能力，保留本地启动和首次操作，笔记教程与视频各自独立。
- 验证呈现与范围 -> verify: check 核对桌面和窄屏、视频源和手册链接，运行文档相关检查，确认未更改媒体或运行时代码。
- 补充要求 -> verify: check 双语 README 只介绍本地独立运行。对照工作区 LoopForge 的首页编排，用同一个需求说明两种工作方式，并给出本地安装和首次只读提问步骤。

## 验收结果

- 在 9b39f418 上重做双语首页，沿用 84 秒的 AERIS 仿真。对照工作区的 LoopForge README，用制动仿真说明 Main Agent 原型和 Swarm 扩展示例。两份首页均只给出本机独立运行命令，并说明用 Plan 首次提问。
- 已核对新版对话中的 `/assign` 和 `/swarm` 入口，保留上游快速开始新增的协作和 HTML 预览教程。笔记示例与视频各自独立。
- 本机手册检查通过。以 9b39f418 为基线运行 dev-verify 通过 10 项，手册和公开导出测试通过 20 项。实现提交后复跑 20 项也通过。公开导出的两版 README、两份快速开始和四个媒体相关文件与提交逐字节一致。
- 两份 README 各有一处居中动图和一条独立运行安装命令。Docker Chrome 在 1240、390 和 320 像素宽度核对本地渲染、页内跳转目标与文档路径，检查 1080p 原片播放及四个位置跳转。媒体目录相对发布基线无差异。
- 本地证据在 `reports/readme-20261231T0539Z/push/standalone/`。未测试全新主机安装或外部播放器服务。文档测试环境未安装下载超时的 Claude Agent SDK，未调用真实模型。
