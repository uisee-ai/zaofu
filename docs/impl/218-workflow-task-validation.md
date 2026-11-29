# 218 实施验证记录

任务、依赖与状态见[实施账本](../../tasks/2026-11-29-1210-218-run-workflows.md)。各项证据区分现行基线、隔离回归和真实产品交付。

## T01 · v5 与旧合同基线

2026-11-29 在源码 `e8092c96 test: qualify task-scoped Impl tutorial loading against real handoff outcomes` 上执行以下独立临时状态的回归，退出码 0，62 项通过。覆盖 v5 任务并发、旧任务清单、候选接力和重启，以及通用模板和合成修正。真实 PRD 资格另在 T12–T14 计数。

```sh
PYTHONPATH=src python -m pytest -q --no-cov \
  tests/test_workflow_operation_resume.py tests/test_prd_v5_impl_skill_loading.py \
  tests/test_milestone_successor.py tests/test_task_pipeline_parallel_backpressure.py \
  tests/test_generic_workflow.py tests/test_workflow_synthesis_input_correction.py
```

## T03 · 编译与正式 CLI 预览

实现提交 `40c446e2 feat: compile bounded authored workflow programs for local preview`。以下示例预览得到 6 个步骤、两个有界映射、一个结果分支。每个映射最多 8 个成员，最坏路径 20 次调用，预览期间派发 0 次。源码 SHA-256 为 `b01f619df285d0d5e700b6e8c91de07228f0b998a6a486f050e380d8644c7520`，编译产物 SHA-256 为 `64f4cf547439a6a5d1b4adaeec92fb65335692d0e5cd631d1a9d53a75eff2370`。

```sh
zf flow program-preview --source examples/workflow-programs/cli-compatibility.py \
  --contract examples/workflow-programs/cli-compatibility.contract.json
PYTHONPATH=src python -m pytest -q --no-cov tests/test_run_program.py
```

17 个用例通过，覆盖正式命令在空目录中执行、重复编译、源码漂移、条件和循环的最坏路径预算、无效程序与输入拒绝。宿主执行和报告交付另由 T05 验收。

## T02 · 三个入口

`10a4ac00 feat: prepare explicit workflow goals from Kanban, Channel and CLI`。正式 CLI 为 `zf flow run-workflow '目标' --enqueue-only`，Kanban 与 Channel 聊天输入 `/run-workflow 目标`。三者创建带版本、目标原始换行及返回来源的请求，排队给 OA。重复消息沿用同一请求，未授权请求被拒，普通文本留在聊天路径。最终 `tests/test_run_workflow_intake.py`、`tests/test_workflow_prepare.py`、`tests/test_control_actions_workflow_request.py` 和 `tests/e2e/test_intake_semantic_handoff_mock_e2e.py` 共 44 项通过，覆盖旧 PRD 入口。CLI 命令索引已重新生成。

## T10 · Task Map 的阶段方法

`015593e5 feat: bind optional task methods to each admitted pipeline stage`。Planner 可写 `stage_skills_required: {impl: [debugging-triage]}`，也可选择 `verify` 或 `acceptance_review`。首次派发按本阶段解析项目 Skill；重派使用相同任务代的已冻结声明，方法源缺失进入可恢复的等待。原有 `skills_required` 保留任务级作用。已验证任务存储、补充计划刷新、合同摘要和旧记录读取。

```sh
PYTHONPATH=src python -m pytest -q --no-cov tests/test_writer_stage_skills.py \
  tests/test_writer_fanout_admission.py tests/test_writer_fanout_runtime.py \
  tests/test_skill_loading_policy.py tests/test_task_stage_sessions.py \
  tests/test_gap_task_declarations.py tests/test_task_pipeline_generation.py
```

上述 237 项通过。通用图和 Task Pipeline 的两份确定性端到端测试文件共 7 项通过。仓库哨兵 53 项通过。全输入 token 与用户交付质量由 T11 和 T14 分开实测。

## T04 · 从 OA 合成到可复查的提案

实现提交 `43b8961e feat: freeze authored synthesis programs and verify their proposal bindings`。正式入口的显式请求可使用 v2，旧 v1 合成照原合同恢复。程序冻结需求修订、原始源码、闭合数据类型、编译产物、成员与调用预算、项目能力、Reader 绑定和最终产物。提案比较返回名称与实际生产端口，检查冻结正文摘要。预检覆盖独立 Reader、错误能力、伪造源与同权自验，并模拟纠正回复已落盘时重启。正式 intake → synthesis → proposal 的预检获得可批准结果，业务派发为零。此结果只验收提案，后续执行由 T05、T06 单独验收。

```sh
PYTHONPATH=src python -m pytest -q --no-cov tests/test_workflow_program_proposal.py tests/test_workflow_synthesis.py tests/test_workflow_synthesis_input_correction.py tests/test_workflow_synthesis_support.py tests/test_workflow_synthesis_stop.py tests/test_generic_workflow.py tests/e2e/test_generic_workflow_complex_mock_e2e.py tests/test_run_program.py tests/test_run_workflow_intake.py tests/test_structure_discipline.py
```

上述 130 项全部通过。

## T11 · 已取得的 Codex 配对结果

`da19a2ea test: measure stage method discovery and verifier reading on paired Luna turns`。7 个固定交接案例，每例 2 次独立重复，两臂交替先后，共 28 个有效 Codex CLI 0.172.0 / gpt-6-luna 调用。对照使用 v5 实际分派的阶段包。Impl 候选把专项简化方法移出 9 项可见清单（变为 8），仍可从项目库发现，两臂必读均为 1。Verify 候选保留 9 项可见、2 项必读，将角色正文按 Task、Candidate、恢复分读。只核对当前已实现的单阶段试验；多里程碑程序与真实 PRD 资格独立计数。[逐次结果与可见章节](218-stage-method-results.json)

| 阶段与样本 | 当前通过 | 候选通过 | 当前总输入 | 候选总输入 | 候选节省 |
| --- | --- | --- | ---: | ---: | ---: |
| Impl 选择集 | 0/2 | 1/2 | 176443 | 168130 | 4.71% |
| Impl 留出集 | 2/4 | 1/4 | 298759 | 354814 | −18.76% |
| Verify 选择集 | 4/4 | 3/4 | 269202 | 208194 | 22.66% |
| Verify 留出集 | 0/4 | 1/4 | 316611 | 347789 | −9.85% |

两组留出集均低于 5% 的采用门槛。两次独立的简化任务中，Impl 候选都实际打开了项目里的专项方法，但都未满足返回的 verification 字段要求。陈旧回执案例中 Verify 候选一次返回的 target 与当前修订不符，不能据此推断它错误放行。无 operation/attempt 绑定的 8×8 宿主回执在两臂两次重复中都正确弃权并请求宿主补证。两项候选都保留现行默认，跳过组合试验。记录包含每次哈希、实际读取的章节、缓存与全输入、用时。每臂一次应用调用，供应方内部重试不可见。前期执行器校验失败的一次预跑未进入样本。单独验证了 Claude Code 对固定 Luna 的调用，客户端在模型调用前返回 OAuth 会话过期，可用模型及效果仍待实测。此处不合并两个客户端的数据。

```sh
PYTHONPATH=src python scripts/eval-218-stage-methods.py --output /tmp/zf-218-new-trial --repeats 2 --jobs 2
```
