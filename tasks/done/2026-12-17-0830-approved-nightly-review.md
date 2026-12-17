# 审查验收修复并合入 1217 nightly

> 状态: done
> 实现 commit: 587068ea merge: land reviewed workflow recovery and Dashboard handoffs for December 17
> 实现 commit: 2353468e test: align plan review controls with the active session and locale
> 实现 commit: 24d0311d merge: bring verified acceptance fixes into the December 17 nightly
> 实现 commit: 5bc3f108 merge: integrate acceptance fixes with December 17 nightly workflows

## 审查范围与结论

- 从共同基线 af3764db 检查至 7727ff5f 的 17 个修复和 15 个记录提交。远端在审查中从 26f4f75b 更新到 d1590bac，按后者复核 Main Agent 分支操作与服务预览，最终合入本地 dev_nightly_1217，未推送。
- 两轮分别处理 18 个和 1 个冲突文件。使用最新目标分支作为第一父提交，核对合入内容与 2353468e 文件树完全相同。保留跟踪器、IssueFlow 来源绑定、缺口重试与在途写入冲突检测、模型切换及授权边界。
- 高风险，src/zf/runtime/event_window.py 第 85 行。合并后的缓存分支会在已有事件列表上访问未定义的日志对象，导致恢复中断。新增测试先复现 NameError，再验证相同快照复用、外部列表隔离以及追加事件后失效。
- 高风险，src/zf/runtime/run_manager.py 第 8170 行和 src/zf/runtime/goal_closure_rebuild_effect.py 第 58 行。旧重构任务等待中或超时后都可能误认普通目标完成事件。已按内核来源识别重构，要求匹配重建扫描链，两种错误判定均有回归用例。
- 测试与结构问题。调整 Planner 指令断言，保留对两个内核字段的约束。隔离 Spec 合并测试目录，避免事件落入检出目录。将线程优先级、路由懒加载、刷新规则移到相邻模块，未提高文件上限。按实际语言与权限测试计划审阅。

## 验证记录

- 基于 d1590bac 的自动计划选中 1,583 个 Python 模块，另补 499 个模块。合计 23,356 项通过，26 项跳过，其中串行用例共 10 项。未计入重复运行的门禁、流程冒烟和局部回归。
- Chromium 148.0.7778.56 共 170 项通过。界面模拟覆盖 52 项主要交互、44 项看板和布局、6 项 Skill 评估、18 项收件箱。计划审阅使用隔离 API 和合成项目，43 项以只读服务为基础，7 项单独允许读取审阅上下文。部分用例模拟已解锁会话、讨论和提交响应。没有实际批准业务计划或启动真实供应商。
- 合并后在目标工作树复查变更与关键调用方，1,961 项通过，7 项跳过。重新构建和前端单元测试通过。
- npm 类型检查、单元测试、生产构建及分包预算通过。合并前后门禁均为 55 项通过、1 项跳过，流程冒烟 10 项通过。
- 本轮未跑真实模型调用、专用主机与性能层。本次结论覆盖代码合并与回归，先前真实业务验收未闭环项继续独立跟踪。
- 本地证据位于 reports/worktree-archives/20261217T0852Z-codex-nightly-1217/。以 manifest.json、verify-final.json、extra-final、post-pytest、post-gate、post-flow 和 browser 下列入清单的六组截图及交互轨迹为准。初次失败记录保留用于复现。
