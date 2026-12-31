# Swarm continuity, lightweight collaboration and bounded consent

> 状态: active

- Recover interrupted work -> verify: retain evidence, isolate retries, revalidate session and scope, avoid duplicate dispatch.
- Accept a version -> verify: make the accepted result available to the next Main Agent message in the same scope without forwarding private history or granting permissions.
- Authorize a bounded operation -> verify: batch only explicit, current work. Reject stale or changed permissions and keep the default confirmation path.
- Launch Lite and concurrent boards -> verify: reduce read-only coordination, preserve strict workflows, keep separate targets, decisions and results.
- Inspect the UI -> verify: consistent terminology and evidence-based run, cost and parallelism information in the in-app browser.
- 追加验证。用 Papertrail 在本地重启后检查恢复前后四个回合的身份、检查点与结果。保留两位 Worker 的输出，只重试 PM 汇总。
- 简化入口。只读协作沿用当前对话工作树，写入继续校验隔离范围。复查原始 HTML 直接预览，并汇总截图。
