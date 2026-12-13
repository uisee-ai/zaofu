# Main Agent 稳定性与交付验收

> 状态: active · [批准范围与验收条件](../../docs/spec/approved/main-agent-delivery-validation.md)

本批起点 68f47551，验收结果按实现、自动化、实机和业务场景记录。

## 本地实现提交

- eaff5ef1 feat: align Main Agent analysis with chat and restore narrow screen controls
- 52f6d8a6 fix: surface fanout delivery evidence and separate previous CI revisions
- 19456852 fix: isolate managed handoffs by authenticated user and verify retry recovery
- 83d169df feat: report trusted GitHub Actions results to a bound Main Agent check

## 逐项验证

2026-12-13 · 9 项通过，1 项完成本地联调、待线上验收。通过仅表示下表约定的场景与边界。原批次的 [07–22 执行记录](../done/2026-12-12-1436-approved-main-agent-operations.md) 保持可追溯。

| 进度 | 操作与验收条件 | 已验证范围 |
|---|---|---|
| [x] P0 模型 | 选模型及推理等级请求只读建议 -> verify: 选择值贯穿调用和建议版本，不支持的组合被拦截 | [模型与错误测试](../../tests/test_main_bot_operations.py)及[交互测试](../../web/tests/main-agent-operations.spec.ts)。无需进程覆盖，真实 Codex 完成 6 次分析。Claude SDK/CLI 使用测试替身 |
| [x] P0 窄屏 | 603 与 390 像素打开操作面板并返回 -> verify: 可访问 Diff、历史与会话列表，草稿仍在 | [窗口切换测试](../../web/tests/main-agent-narrow.spec.ts)含 1440 像素桌面。内置浏览器 603 像素实测追加建议和关闭列表，原文保留，未发送 |
| [x] P0 摘要 | 查看双开发角色交付 -> verify: 两份合同、两份实现、两份验证和单独裁决可追溯 | [投影](../../tests/test_main_bot_delivery.py)和[呈现](../../web/tests/mainBotDelivery.test.ts)。实机样例工作流完成，两个任务仍为 in_progress，保留待完成提示 |
| [x] P1 CI 风险 | 同一检查旧提交失败、新提交通过 -> verify: 旧版移入历史，当前版的失败和缺项仍提示 | 真实本机 HTTP 上报两次，重复投递去重。内置浏览器检查当前风险无旧版 CI 告警。另测同一提交不同运行、过期和缺证据 |
| [x] P1 重试 | 验证程序缺失后确认并重启 -> verify: 只重派验证，运行完成且不重复 | [重启测试](../../tests/e2e/test_main_bot_retry_restart_mock_e2e.py)。Linux 独立进程从已存事实派发，实际执行命令退出 0。原实现 1 次、验证 2 次、任务完成 1 次。传输为替身 |
| [x] P1 并行 | 独立工作树同时运行两名开发者 -> verify: 产物共同进入候选，验证和裁决使用相同提交 | 实机两个 Codex CLI 进程重叠 10.657 秒。集成包含两份文件，四条检查命令真实执行。受控脚本负责传输、提交、Verify 和 Judge 的角色判定 |
| [x] P1 身份 | 在同一浏览器切换已认证用户并竞争接手 -> verify: 旧写入权失效，竞争操作仅一项生效 | [网关身份与并发测试](../../tests/test_main_bot_handoff_identity.py)。使用两个独立签名主体及真实本机服务路由，未使用线上真人账号。托管环境升级前须释放旧锁 |
| [x] P2 记忆 | 同项目换版本与新线程，再进入另一个同名线程 -> verify: 只读到各自当前代号 | [记忆测试](../../tests/test_main_bot_evidence.py)含脱敏及软链接隔离。真实 Codex 分别回答三个不同发布代号，无旧值混入 |
| [x] P2 经验复用 | 从历史失败和通过记录请求对比 -> verify: 当前版本变化时提示复测，原证据损坏时拒绝分析 | [浏览器场景](../../web/tests/main-agent-evidence.spec.ts)。真实 Agent 区分同提交不同工作树和不同提交相同文件树。草稿加入前重新核对证据 |
| [ ] P2 外部 CI | 真实受信 CI 运行器回传失败及修复 -> verify: 原会话检查匹配远端运行链接，重放不重复入账 | [上报脚本](../../scripts/report-github-actions.py)、[直接测试](../../tests/test_github_actions_report.py)、[接入手册](../../docs/manual/06-web-observability-e2e.md#用-github-actions-上报一次检查)已完成。本地模拟运行元数据，执行真实 Node 测试并投递到真实本机 API。尚无远端运行记录 |

## 开放条件

仓库未提供已部署的 GitHub Actions 上报作业。本轮没有向外部仓库推送、添加凭据或启用外部访问。项目维护者配置受信运行器、受保护环境和可访问的回传地址后，在目标仓库按手册完成失败与修复两轮，核对运行链接、版本与重复回传后再关闭本项。

## 回归结果


- 以本批起点 `68f47551` 为对照，最终计划覆盖 36 个路径、215 个 Python 测试文件。最后一处变更仅补原 Spec 的关联与状态，自动回归的 215 个文件未变。
- `python scripts/dev-verify.py run --base 68f47551 --keep-going` 第二轮在 macOS 退出 1。Python 通过 2341 项、跳过 2 项、失败 5 项。5 项均为依赖 Linux 进程占用检测的既有主机用例，分布于 `test_task_host_actions.py` 和 `test_candidate_host_binding.py`。在具备原生 procfs 的隔离 Linux 环境重跑完全相同的 5 项及新增重启用例，6 项全部通过。首轮出现的频道复用失败在聚焦和第二轮测试均未复现。
- 后端聚焦测试通过 86 项、跳过 1 项。合并前检查通过 54 项、跳过 1 项。Ruff、Web 构建、类型检查、样式令牌检查和单元测试均通过。本轮未运行全仓 pytest。
- Docker 内的 Playwright 1.59.1 与 Chromium 149 对最终构建运行 26 项浏览器用例，全部通过。内置浏览器另做窄屏操作、历史修复对比、当前 CI 风险和并行交付实测。追踪、视频、截图与原始退出码保存在本机报告目录 `reports/main-agent-followup-20261213T021239Z/`。
