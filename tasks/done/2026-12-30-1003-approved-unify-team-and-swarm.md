# Unified Team and Swarm interactions in Main Agent

> 状态: done
> 实现 commit: df5887607 feat: unify Team and Swarm in Main Agent

- Start a task in chat -> verify: one Team entry supports editable single dispatch and Swarm drafts, safe defaults, legacy commands, and explicit approval.
- Interact with members -> verify: one composer, per-recipient drafts, explicit quoting, activity, member history and graph navigation, including narrow layouts.
- Handle decisions and revisions -> verify: approvals, clarification, recovery and acceptance target the current version. Old evidence stays inspectable and read-only. Accepting work must not merge it.
- Exercise the implementation locally -> verify: use the in-app browser against real Codex for both journeys, capture intervention and version receipts, and provide a local HTML report distinguishing real and fixture results.

## 验证结果

- 本机内置浏览器使用真实 Codex，在同一项目、同一主对话完成「邀请成员弹窗」案例。25 个回合全部完成，其中 Main Agent 3 个、单人派工 3 个、Swarm 19 个。
- 单人派工通过自然语言起草，定向追问、返工后验收文案 v3，引用回主对话时可编辑。多人协作由 PM、Design、Validation、QA 完成，首轮两位执行成员的回合重叠 10.30 秒。测试中选择 A「无效邮箱阻止整批发送」，补充高亮和修正要求，确认后团队重新规划。
- 通过界面先后验收团队 v1 和 v2。查看 v2 时 v1 只读，刷新后保留三份回执。案例只读，未发送邀请，未修改或合并案例项目。主机写入授权、异常恢复及 390px 窄屏使用模拟接口回归，未在真实模型任务中触发。
- 以 `f94483b9` 为基线运行 `python scripts/dev-verify.py run --base f94483b9`，229 个 Python 用例及 Web 类型、单元检查通过。前端构建、包体预算、设计变量和翻译检查通过。Podman Chromium 中 Team 与 Swarm 21 例、聊天与输入框 12 例通过。
- 本机 HTML 报告位于 `http://127.0.0.1:18435/zaofu-team-validation/`，包含 44 张内置浏览器实拍和 3 张容器回归截图。已核对内嵌图片、阶段筛选、版本对比、放大与翻页。
