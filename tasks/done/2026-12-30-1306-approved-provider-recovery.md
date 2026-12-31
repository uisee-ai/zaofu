> 状态: done

# ZaoFu 执行器异常检测和验证恢复

起点为 dev_nightly_1225 的 45014b37。依据 Kite R3-04 验收时出现的账号验证错误和 T3 Code 的处理经验，保留当前项目与源码审批边界。

- P0 原生错误识别 -> verify: 以真实故障脱敏样本回放 403、额度、网络、权限和损坏会话，隔离会话与历史错误。
- P0 验证入口及恢复 -> verify: 仅展示可信验证入口，人工确认后复查执行证据，阻止未核实和过期操作。
- P1 结果核对与限额 -> verify: 失败证据优先于进程存活、表面完成，按可信重置时间受控重试。
- P1 聚合与 Dashboard -> verify: 同账号同故障合并，隔离不同账号，实际工作和等待可并存，API 与 Agent Browser 核对。

> 实现 commit: 9217e180 fix: bind provider verification and bounded recovery to live task attempts

## 实现与验收

- P0 统一账号验证、登录、权限、额度、网络和损坏会话的失败语义。按原生会话、任务简报、派发和租约绑定 Antigravity 末步。仅授权项目操作可以读取受信任的 Google 验证链接。人工确认只发起复查，继续使用原执行器的续执行校验和发送前登记。
- P1 结果准入核对原生终态。额度恢复默认关闭，启用后只在可信重置时间到达时自动尝试一次。同账号异常按运行和故障聚合，每个执行器独立复查。收件箱、工作流和主助手共用等待投影。其他操作仍运行时保留运行中状态。
- 起点为 dev_nightly_1225 的 45014b37。初始屏幕样本复现漏报。只读回放 Kite R3-04 的原生第 30 步得到 403 VALIDATION_REQUIRED，第 98 步证明后续回复且历史任务已结束。未触发真实账号验证或真实模型调用。
- 通过 174 项聚焦测试，跳过 1 项。预合并检查 94 项通过，1 项跳过。流程冒烟 10 项全部通过。Web 类型检查、单测、生产构建和包体积检查均通过。
- 全量首次完整运行通过 25,691 项，跳过 40 项，失败 31 项。两项文件行数问题已拆分修复，四项跨线程 SQLite 测试在隔离复测和后续回归通过。最终选择回归通过 18,840 项，跳过 22 项，25 项失败逐一在起始提交复现，主机缺少 /usr/bin/bwrap，保留原安全隔离要求。
- 通过 scripts/dev-verify.py plan 和 run 的序列、Web、契约及流程层。确定性层在相同隔离环境单跑，排除使用 Playwright 的真实浏览器探测用例。Agent Browser 在隔离的真实 Dashboard 和模拟执行器上验证了账号聚合、按人复查、刷新恢复、仅凭新回复解除单个等待及手机布局。验证入口截获到受信任域名，没有访问外部站点。
- 与 8001 的 a93494bf 源码在隔离副本合成，最新复测 87 项通过。未更新运行服务、项目配置和 Kite 状态。实现说明 docs/impl/provider-recovery.md 按 Git 忽略策略仅保存在本地。
- 本地验证证据在 ~/.local/state/zaofu/kite-managed-20261228/provider-recovery-20261230-1306，包含 receipt.json、det.log、base-25.log、suite8.log、gates-final.log、compat-final.log、kite-replay.txt 和 screens/。
