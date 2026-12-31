# 人工决策驱动工作流恢复

> 状态: done
> 实现 commit: 7d89ced8 feat: resume failed candidate plans from scoped owner decisions

用户批准在最新 1225 实施人工恢复闭环，起点 b744b17a。通过原仓颉四期现场复核，监督模式，不扩大源码交付授权。

- 复现并关联阻塞 -> verify: check 对账真实失败、冻结候选、规划代次、遗留待决及各自权限，核对不相关记录不被误关闭。
- 生成可审阅、可调整的恢复方案 -> verify: check 仅凭证据绑定范围，禁止只读建议直接执行，验证过期、失效、越权和重复请求。
- 审批与内核恢复 -> verify: check 通过受控入口授权、同一运行内建立后继规划、继承合规证据、失败不冒充成功。
- 重启与回放 -> verify: check 断点补齐回执、禁止重复派工，未满足条件继续等待或演示具体失败。
- Web、Main Agent 和实测 -> verify: check 使用 agent-browser 验证实际交互，区分真实工作流和隔离样例。运行回归、自动验证与门禁。

## 验收与证据

- 基线为本地 dev_nightly_1225 的 b744b17a，包含当时上游 c1911e56。独立分支 wip/codex-20261228-decision-resume，项目配置来自仓颉四期已有的监督模式，未改动仓颉源码和合并授权。
- 修复前从原账本重建主决策、只读验收升级和孤儿超时。新方案用冻结提交 ed15e60401df 与原任务图 f2637ad8cf31 复核 16 项义务，新增范围只允许有证据的归属。4 项执行证据仍需独立核验，无唯一归属的路径未获写入权限。
- 使用切换前的私有备份模拟重复审批和进程中断，分别在后继标记、触发事件、首条回执写入后重建 Run Manager。只出现一次新规划，三条回执齐全，未决为零，长程视图的原门禁也已解除。模拟未调用真实 Provider。
- 仓颉项目 zf validate、zf validate --instructions、zf update agents-md --check 均通过。预检提示 research-adaptive 的成功事件没有消费者。8003 的 Web 和内核切换到独立工作树。8001 未改动。
- 通过 agent-browser 实测真实 8003 的审批前提示、必选范围、勾选调整、重新核对、说明必填、批准及刷新后的进度。浏览器首次核对暴露了项目请求信封附带 actor/project_id 的兼容问题，已修复并加入回归。测试期间未授权飞书外发。
- 真实工作流 workflow-75bb25b90d2ff362 中，批准 evt-71cb14a98e1b 产生后继标记 evt-931a8e517e0d 和唯一新请求 evt-152ef7e3f7e2，引用失败的规划 evt-8623079fce4d。约 3 秒写入请求，约 18 秒实际派工 evt-7151800a51e5，使用 antigravity 的 gemini-4-neon-xhigh。实际 Planner 输入包含 TASK-P4-02/03/04/05/06/10-R1、原分支版本、全部验收义务。三条源事项逐条关联回执。Dashboard、Run Manager、长程投影分别按执行事实和回执验证。
- 14 个新测试，聚焦套件共 220 通过、1 跳过。Ruff、git diff --check、前端 npm test 和 npm run build 通过。按 b744b17a 执行 dev-verify plan/run 最终覆盖 972 个测试文件，Python 非串行 13814 通过、19 跳过、26 失败，串行 4 通过。Web、合并前门禁 55 通过 1 跳过、模拟工作流 10 通过。自动验证整体有失败。
- 另跑全量默认确定性测试，非串行 25228 通过、40 跳过、27 失败，串行 10 通过。26 个失败在与起点仅差任务归档的 3e36703b 上逐项复现，涉及主机隔离依赖、Provider 预检及提示词 6032 字节超过 6000 字节。另一个八路并行启动耗时用例全量中 2.61 秒超过 2.5 秒，单跑也出现一次超时。与基线交替复测三轮均通过，新版分别为 2.34、2.03、2.05 秒。未修改门槛。未执行 perf、host、real_provider 标记的整套测试。
- 运维说明已更新到 docs/manual/operations/workflow-durability.md。docs/impl/candidate-recovery.md 为仓库忽略的工作树本地说明。私有日志、回放和浏览器截图在执行机 ~/.local/state/zaofu/cj-human-resume-20261228/，未将项目状态或凭据提交到仓库。

## 真实后继验证

- Gemini 提交后继规划 evt-38fe1fe604a8。任务图 evt-1650950c4aea、规划包 evt-430e15cc4c11、任务图准入 evt-a979c67d3429 与流水线准入 evt-ea611ffa3418 逐一对账。新代次 7ae8e5d9146a，原恢复单 rcase-145d475eefd3fcf1 的投影为 resolved / recovered。
- 新任务图包含 TASK-P4-02 和五个替代任务 03-R1、04-R1、05-R1、06-R1、10-R2。归档前实测至少三个实现派工 evt-c54190b76f8b、evt-93034ef677fd、evt-48d8fb75d58e，分别对应 02、03-R1、05-R1，全部为 gemini-4-neon-xhigh。浏览器显示新任务图已准入、运行中，无重复批准按钮。原三项门禁已解除。
- 本批验收覆盖到恢复后自动派工。仓颉四期的产品验收和合并仍独立，当前 main 为 4e35b12。8003 使用独立工作树，Web 已刷新。未强制重启已接单内核，后补的状态投影与回放保护在该常驻进程下次正常启动时完整载入。
