# 分阶段验收、版本一致性与受控恢复
> 状态: done
> 实现 commit: a465502f fix: separate candidate review from delivery sign-off and resume held reviews

- P0 交付边界 -> verify: 用受控计划区分候选验收与交付后核验。未交付不得提前完成，人工项不自动通过，普通缺陷仍阻塞。
- P0 提交一致性 -> verify: 在临时仓库验证候选与落地版本、目标分叉和过期证据。保留未要求同提交的既有行为。
- P1 检查点恢复 -> verify: 依据已确认的操作、补充证据与当前版本，仅重审所需阶段，拒绝越权、重复或过期请求。
- P1 Web -> verify: 页面显示缺口、责任人、版本和下一步，验证鉴权及操作反馈。隔离环境保存旧实例快照后，仅通过认证操作对测试项目申请重审，不修改生产项目或代替人工签认。

## 实施和验证

- 本批从 `86969847` 开始，分支 `dev_nightly_1220`。在独立检出中逐文件校验一致性。ZaoFu 源仓库未合并或推送。
- 计划、验收矩阵与来源索引绑定交付后人工项。普通缺陷、候选范围、越权延后和过期证据都不能放行。要求同一提交的交付只可快进，分叉、旧回执与移动的候选均阻塞。
- 通过 `workflow_request_routes` 注册受认证的 `workflow-delivery-review`。用 `tests/test_delivery_review_routes.py` 验证只读、认证、签认、重复通知及实际 completion gate。用 `tests/test_goal_evidence_recovery.py` 验证旧检查点、新证据、既有授权和重审边界。用 `tests/test_phased_delivery.py` 验证普通与隔离工作树及逐项验收。
- 隔离检出执行 `python scripts/dev-verify.py plan --base 86969847 --workers 24` 和同参数 `run` 均退出 0。确定性测试 12,924 通过、20 跳过。串行测试 4 通过。Web 类型与单测通过。合并前检查 55 通过、1 跳过，模拟流程 10 通过。
- 单独执行全量 pytest，24,161 通过、27 跳过、32 警告，退出 0。初轮补装 Controller 依赖并更新唤醒面快照。并行验证时一次浏览器容器清理未及时确认，单独连续两次与最终整轮均通过。Web 的 `npm run build` 及包体检查退出 0。
- 角色技能仅按需分发，无开发镜像。描述未变。Codex 与 Claude Code 两种角色的中英文正反例共 8 项，验证物化和内核行为。真实 Judge 已在动态指引下识别待验项。随后同步的技能正文和旧 hold 备注审计由自动化验证，未再调用真实模型。

## 真实运行与边界

- 使用 agent-browser、Docker Chromium 和真实 Codex，恢复隔离测试项目 `TASK-9D9CDA`，保留旧快照。仅对原 PRD 5.2 的阻塞点 `evt-35c9f97ebe75` 发起受控重审。只派发 1 次 Judge，未重跑规划、开发或 QA。旧清单 `323cf9fd` 和当前清单 `476cd1ff` 均保留，已核对新 QA 报告的实际读取授权。
- 真实评审 `evt-16e4114c6c63` 通过，14 项适用检查、3 条用户旅程通过。测试项目本地 dev 从 `f6e25c49` 快进到 `2143d4adcf853952f59752d5d6cc5afc6f7ddd32`，与交付回执 `evt-8ec334b48a29` 完全一致。仅新增 `desk/notice.py` 与 `tests/test_notice.py`，落地后 Python 3.11.14 导入和 25 项测试独立复验通过。无远端，2,371 条事件中无推送事件。该检查不涵盖系统外的操作。
- 真实 Web 未授权请求 403、旧请求 409，拒绝时未新增事件。重新构建后桌面与手机均显示待人工签认，签认框未勾选。真实项目在 `evt-8e3fdefd8074` 等待验收人核验 AC-12 及其关联目标，未代签，未生成完成事件。签认后完成仅在隔离夹具验证。未重新发起完整 PRD 或真实 Issue。
- [验收报告](http://10.9.100.141:8008/zaofu-delivery-1225/) 与回执 HTTP 200，4 张内嵌截图均可加载。证据存于本机 `reports/zaofu-phased-delivery-20261225/`。实施说明已更新本地 `docs/impl/task-pipeline-dependency-audits.md`，该文档与报告由仓库忽略。
