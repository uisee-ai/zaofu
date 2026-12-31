# Swarm 自主协调、团队候选验证与 Multi Lens 恢复

> 状态: done
> 实现 commit: 5e667cc1 feat: verify combined Swarm candidates and recover Channel replies safely
> 补充修复 commit: d48bd599 fix: surface the current synthesis recovery action in Channel conversations

用户批准执行上一轮建议的下一阶段。基线 aa842574，沿用 agent-browser 回归与本地 HTML 报告。

- 主动协调 -> verify: 无需用户指定交接，在复核暴露风险时由协调者及时介入，保留原有复核、预算、隔离与幂等。
- 团队候选 -> verify: 从已复核的作者版本构建隔离组合，明确确认后运行集成测试，失败可定位返工并重新验证，成功才能汇总，不能修改用户工作树或直接合并。
- Multi Lens 恢复 -> verify: 分别覆盖合成和综合后回复的超时，旧请求和重复操作不能造成重复采纳或重复派发。
- 实际入口 -> verify: 运行后端、前端、隔离模拟及 agent-browser 回归，报告区分真实模型和模拟验证，保留不足与样本。

## 验收结果

- 批次起点和合并基点均为 aa842574c0e30c547e855975b945e5d6ac3a220c。使用隔离副本，对 21 个变更路径逐文件比对，未在用户项目运行时中测试。Python 3.11.14，Node 24.11.1，npm 11.6.2。
- 运行 `python scripts/dev-verify.py plan --base aa842574 --workers 5` 及相同参数的 `run`，覆盖 426 个 Python 测试文件。5,530 项通过，10 项跳过，28 条 Authlib 和 joserfc 弃用警告。Web 类型检查和单元测试通过。初次运行缺少 controller 可选依赖，补齐后重跑。新增用例复现了排队误重试、竞争恢复、过期输入重派、历史核验按钮和精简会话丢失请求标识。
- Swarm 和 Channel 专项 88 通过，追加会话投影、版本及核验专项 27 通过。`bash scripts/dev-premerge-gate.sh -rs` 55 通过，1 项因公开版缺少 docs/design 跳过。各组有重叠。
- `npm run build` 通过，160 个分块，最大 479226 字节，限制 500000 字节，仍有分块循环引用警告。Docker Chromium 149.0.7827.22 下运行 Playwright 的 tests/swarm-channel.spec.ts 和 tests/main-agent-team.spec.ts，8 通过。

## 真实模型

- 通过 agent-browser 0.45.1 驱动 Docker Chromium，真实模型 gpt-6.3-astra / low。每题四名只读成员就绪后，沿用旧版自然发起提示。Main Agent 生成建议，确认后各启动一次，核对了真实轮次、最新作者版本、重载和回放。三题共 35 轮，协调 5 次，返工 6 次，QA 复核 12 次。
- 首次交付由上轮 2/3 到本轮 3/3，订单经四次返工完成。按原清单人工复读为 20/20、19/20、19/20。两轮都完成的题目均分均为 97.5。小样本不足以推断普遍质量提升。普通对话与澄清模式沿用上轮数据。
- Multi Lens 首轮在修复权限审计契约时超过 480 秒。未知投递未自动重发。通过历史入口核验原生中止回执后，同一请求启动一次第 2 代。测试脚本读取精简事件缺失字段后关停服务，该次未验证终稿。独立项目复测用时 391.7 秒，原生综合、QA 追问、PM 终稿与刷新通过，评为 19/20。该次未遇超时，浏览器观察窗口比上轮长。
- 部分页面记录辅助 GET deliveries 的 403，受测动作回执正常。首次失败事件的只读投影验证了修复消息和原请求的对应关系。

## 隔离模拟

- 真实接口补测发现精简会话缺少恢复标识，修复消息为系统来源。修正后分别模拟初次综合、权限契约修复时的未知投递，通过当前活动核验模拟中止回执，完成唯一的第 2 代、综合、QA、PM 与重载，历史记录不再提供旧综合的核验按钮。另在综合和 PM 短稿两处注入可重试超时，两次均自动恢复。
- 双作者使用模拟成员、真实 Git 和 pytest。两个个人回归通过，组合测试发现 25000 与预期 250 不符，否决模拟 QA 的通过。仅 Dev 返工，定价作者保留原版本。3 次个人、2 次组合测试分别确认。新组合通过测试与 QA 后才汇总，未写入主工作树、合并或启动正式 Workflow。宿主测试要求共同基线、互斥范围和已选回归文件，组合暂不支持符号链接或子模块。

## 交付

- 离线报告在 `reports/swarm-integration-20261219/index.html`。桌面 1440×960 和移动 390×844 验证切换、并排比较、回放与截图放大。
- 同目录 `swarm-integration-evidence.zip` 含评分、终稿、看板、筛选回执、截图、候选样例及验证日志。核对压缩包、SHA-256、版本与回执。报告及 `docs/impl/channel-swarm.md` 按忽略规则留在本地，英文操作说明随实现提交。
- 分支 `dev_nightly_1217`。未合并、未 push，保留已有未跟踪目录 `newloshu/`。
