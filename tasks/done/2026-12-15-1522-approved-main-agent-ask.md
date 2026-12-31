# Managed Main Agent Ask and environment checks
> 状态: done

Approved P0/P1 from gm04 and gm05 container acceptance.

- Project-bound Ask -> verify: explicit managed profile, reviewed source edits for Codex and Claude, denial and stale target tests, no shell escalation.
- Cloud checks -> verify: isolated pytest smoke and sandbox diagnostics in onboarding.
- Integration -> verify: record the actual validation scope and any limitations.

> 实现 commit: 3b605a47 fix: support reviewed cloud Ask edits and qualify the Diff runner
> 实现 commit: 10e93459 test: verify the Main Agent source boundary for managed Ask

- `pytest --no-cov -q tests/test_managed_project_tools.py` 33 项通过。Web typecheck、test:unit、premerge 哨兵（54 通过、1 跳过）、三流 smoke（10 通过）、生成指令检查均通过。
- `scripts/dev-verify.py run --base af3764db --workers 4` 的 Python 层 3479 通过、8 跳过、20 失败。在 af3764db 的独立归档复跑 test_loader_field_coverage.py，GitIsolationConfig 20 个失败测试标识完全一致。其他层已另跑。新增来源测试 6 项包含在 33 项中。
- 基于运行中 17024cbe 保留 CPA 与渠道逻辑，本机 k3s 两个 4 核 8 GiB 实例通过浏览器真实验证。gm04 Codex、gm05 Claude 客户端各拒绝 1 次（文件 404），各批准 2 次，刷新后 4 个文件 SHA-256 匹配，6 个 Diff 测试文件通过。两者模型均为 gpt-6-astra。
- 向导显示原生沙箱受限和 pytest 正常。要求新版工作台明确携带对话来源。未验证原生 shell 或后台任务自动交付。对应本地实施说明为 docs/impl/managed-project-tools.md（忽略目录），共享说明见英文手册。
