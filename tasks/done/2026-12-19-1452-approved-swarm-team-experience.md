# Swarm 与 Teams 交互体验优化和 Antigravity 演示对照

> 状态: done
> 实现 commit: 89c3ca39 feat: open a focused Swarm board with member navigation and handoff replay

基线 `ef7cbca2`。本轮关注现有团队协作能力在 Main Agent 和频道中的展示与使用。

- 使用 agent-browser 打开官方 Swarm 文档，检查演示视频 -> verify: 区分视频实际操作、文档说明和 ZaoFu 现有能力。
- 优化团队、发起、看板与审阅路径 -> verify: 角色、状态、待处理项、产出及上下文切换清楚，保留既有审批边界。
- 用同组数据复测并提供对照 -> verify: 检查桌面、窄屏、点击、键盘操作和 Web 回归，提供可直接查看的报告与图片。

## 对照结论

使用 agent-browser 0.45.1 查看 [官方文档](https://antigravity.google/docs/swarm/) 和 [App 演示](https://antigravity.google/assets/video/antigravity-app-swarm-walkthrough-v5.mp4)，并对照时间点 00:25、00:39、00:53。主聊天出现对应看板的直接入口。团队面板可启动新 Swarm，状态、审批和交付入口与看板、成员、关系图并列可达。频道区分共享看板和指定成员私聊。保留逐次审批、隔离写入和人工验收。

当前新动态按打开的看板计算。发送和接收筛选对应单次交接。按成员持久化的已读位置、群组广播、动态增减成员、独立静默监测等仍需后续工作。未登录 Antigravity 客户端，未修改服务端调度协议。

## 验收证据

- 在独立副本中以 `ef7cbca2` 为基线，验证后按路径逐一比对并提交。运行 `python scripts/dev-verify.py plan --base ef7cbca2` 与 `run`，选中的 10 个 Python 测试、Web 类型检查与单元测试通过。`npm run build` 和体积预算通过。
- Docker `mcp/playwright:latest` Chromium 149.0.7827.22 通过 7 个文件共 25 个用例。覆盖 Team、Swarm、频道、移动端、键盘、回放隔离、未读与跟随、成员私聊、审批和交付。包含接口模拟。静态服务缺少项目 API 的首轮失败已在隔离 Web 服务上复跑通过。
- 以往真实验收第 15 组的 Team 与看板数据在两次构建中回放，固定展示名。另用两个隔离的 ZaoFu 项目在主聊天实际确认 `/swarm`，每轮记录 7 次派工。两次均有两名作者并行工作，QA 分别复核，再经候选稿和终稿复核进入待人工验收。使用测试模型回复，未重测真实模型生成质量。已完成模拟清理。
- [HTML 报告](http://10.9.100.141:8008/swarm-ux/) 与 [离线包](http://10.9.100.141:8008/swarm-ux/report.zip) 含 17 张 PNG。默认 Docker 网桥请求超时，宿主和独立网桥下禁用 JavaScript，390 与 1440 像素均验证 17 张图可见、原图可达，无页面横向溢出。19 个文件与本地内容一致。
- 本机归档位于 `reports/swarm-ux-20261220/`，其中 `evidence/` 保留验证日志、浏览器版本、派工阶段、图片清单和报告自测。工作分支为 `dev_nightly_1217`，未合并或推送。
