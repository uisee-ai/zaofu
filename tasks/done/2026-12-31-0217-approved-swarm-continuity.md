# Swarm continuity, lightweight collaboration and bounded consent

> 状态: done
> 实现 commit: d55a302cc feat: preserve Swarm deliveries across retries and simplify scoped collaboration

- Recover interrupted work -> verify: retain evidence, isolate retries, revalidate session and scope, avoid duplicate dispatch.
- Accept a version -> verify: make the accepted result available to the next Main Agent message in the same scope without forwarding private history or granting permissions.
- Authorize a bounded operation -> verify: batch only explicit, current work. Reject stale or changed permissions and keep the default confirmation path.
- Launch Lite and concurrent boards -> verify: reduce read-only coordination, preserve strict workflows, keep separate targets, decisions and results.
- Inspect the UI -> verify: consistent terminology and evidence-based run, cost and parallelism information in the in-app browser.
- 追加验证。用 Papertrail 在本地重启后检查恢复前后四个回合的身份、检查点与结果。保留两位 Worker 的输出，只重试 PM 汇总。
- 简化入口。只读协作沿用当前对话工作树，写入继续校验隔离范围。复查原始 HTML 直接预览，并汇总截图。

## 结果与验证

- 本机隔离环境，Codex 内置浏览器与真实 Codex。Papertrail 的两块 Lite 看板 PT-76Q、LOCK-53 并行，首块已验收。重启后主对话引用 d852c6c6，返回 PT-76Q 和「归档 2 份（跳过 1 份已锁定）」，未带入待验收的版本。
- REC-91 在两名 Worker 完成后中断 PM 汇总并重启隔离服务。重新授权、原执行租约过期后人工确认重试。重启前日志与重试前后只读快照确认两位成员的回合、交付、检查点及汇总输入保持一致。只新增 3cec1404，前序为 7e80a923，约 7.1 秒完成。汇总待验收，没有执行合并或发布。
- 只读协作沿用主对话分支，写入仍需独立工作树。追问后 3 个结束的看板缩为 1 行，展开可检查 2 个待验收交付。复测原始 332 行 HTML，保留 vh 与沙箱，打开弹窗后按 Esc 焦点返回，3 个勾选均保留。测试项目工作树干净。
- 相对批次起点 845ac37b 执行 dev-verify.py plan 和 run，Python 299 项通过，前端类型与单元检查通过。生产构建及包大小检查通过。预合并检查 94 项通过，1 项因公开导出不含 docs/design 按条件跳过。
- Podman Chromium 模拟接口交互回归 31 + 27 项通过。自动重试一次及首版主机测试限时授权、变更失效与撤销由自动化测试覆盖。本机真实恢复未启用自动重试。未使用 Claude Code 或远端主机。
- 本机 HTML 报告 http://127.0.0.1:18435/zaofu-swarm-continuity/ 包含 20 张内嵌截图。已核对离线文件与网页一致，使用内置浏览器验证了章节跳转、放大、方向键和 Esc。
