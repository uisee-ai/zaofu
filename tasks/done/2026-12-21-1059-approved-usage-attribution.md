> 状态: done
> 实现 commit: 637c4fbb feat: carry scoped gateway actors and direct review request IDs in usage receipts

为 Controller 消费分析传递可信发起人和直连审查的上游请求标识。

- 使用带 Gateway 身份的执行路径 -> verify: 仅通过验证的同部署请求能绑定发起人，异步上下文清理后不沿用。
- 运行 Team Agent 审查 -> verify: 直连模式仅关联明确的上游请求，守卫模式保持既有结算协议。
- 对照接入测试 -> verify: 重放和未关联的历史记录保持原有语义。

## 验证记录

- 两个调用链模块 tests/test_controller_managed_paths.py 和 tests/test_team_agent_releases.py 共 21 项通过，含签名上下文隔离、退出后异步清理、重放、直连上游标识与受控访问。改动的 6 个 Python 文件 Ruff 通过。
- 在提交前执行 scripts/dev-verify.py plan 和 run --base HEAD --workers 6。扩展验证 4,430 项通过、10 项失败。对改动版和未改动的 aabfd4d9 归档各复跑相同 10 项，CLI 预览用例均通过，另外 9 项两版均失败。涉及 reader_idle_pending_request 4 项、candidate_reader_seven_plus_one 3 项、main_bot_recovery 1 项及 tmux_submit_key 1 项。扩展验证未全绿。
- 仅用隔离测试对端，未访问真实模型账户或线上 Controller。配套 Controller 消费分析 b6ec080 在独立分支验证。
