# Swarm interaction from the main conversation

> 状态: done

Approved scope: implement P0–P2 of the reviewed Swarm interaction proposal on dev_nightly_1225. Verify a minimal local, real Codex collaboration in the in-app browser and provide a screenshot report.

- Start from chat -> verify: a single draft presents the goal, read-only default, assignments and explicit file and test boundaries.
- Inspect a board -> verify: activity, members and evidence-based graph/history share one board and preserve chat context. Surface pending decisions, review and recovery, retaining version-specific approval.
- Exercise a minimal collaboration -> verify: record real Codex handoffs and terminal evidence with in-app browser captures, distinguish untested paths.

> 实现 commit: 578480e4f feat: streamline Swarm launch, decisions and handoffs in chat

## 验收记录

- 基线为 `87ddd241`。本机通过 dev-verify 计划与执行、10 条指令契约、Web 类型检查和单元测试、生产构建与包体积检查、字号和翻译检查。另有 46 条 Swarm 后端测试通过。
- 本机无 Docker 命令，使用 Podman 运行已有的 Playwright Chromium 镜像。模拟接口测试通过 Swarm 17 条、Team 3 条，覆盖澄清单卡、定向返工、版本变化须重新确认、390 像素宽度下成员往返与保留草稿。
- 内置浏览器使用独立样例项目和真实 Codex 执行 CSV 行号校验。两位作者在独立工作树同时运行约 51.16 秒，每人仅改一个文件。两次单次补丁授权与三次测试授权分别确认。两份独立检查和一份组合检查退出码均为 0，复制到独立目录复跑 3/3。
- 看板 `board-0699c779fb129efa215e90f165e38c0d` 第 6 条 QA 交接因服务中断而暂停，服务停止的初始原因未确认。重启后重新授权并只重试该回合，既有复核保留。共 8 个完成回合、1 次中断，均为 `codex-headless`。最终状态 `reviewed`，样例待人工验收，未合并。
- 实测中调整摘要、版本展示和重试提示，最终构建重载同一看板核对协作图、成员、交付证据与私聊草稿。未再次启动完整模型任务。未实测限额耗尽、成员替换或跨模型协作。
- 本地交付 `zaofu-swarm-1225/index.html` 含内置浏览器截图 26 张、模拟回归图 3 张。已核验图像完整性、筛选与大图导航。报告 SHA-256 为 `efa846c24b92fa53f6e67fc016d7a490fb65461785f046f0b98f5e79d2fa9deb`。被忽略的实施说明与报告仅留本地。
