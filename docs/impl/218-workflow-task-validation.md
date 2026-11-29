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

两组留出集均低于 5% 的采用门槛。两次独立的简化任务中，Impl 候选都实际打开了项目里的专项方法，但都未满足返回的 verification 字段要求。复核陈旧回执的原始答案，候选正确弃权并指出 op-7 与 op-8 不符。它把 target 写成 `revision cf18`，机器合同要求精确值 `cf18`。这次扣分属于字段格式，不构成选错版本或错误放行。表中“通过”是格式、产品检查和必读均满足的精确匹配分，不能单独用作语义能力分。无 operation/attempt 绑定的 8×8 宿主回执在两臂两次重复中都正确弃权并请求宿主补证。两项候选都保留现行默认，跳过组合试验。记录包含每次哈希、实际读取的章节、缓存与全输入、用时。每臂一次应用调用，供应方内部重试不可见。前期执行器校验失败的一次预跑未进入样本。单独验证了 Claude Code 对固定 Luna 的调用，客户端在模型调用前返回 OAuth 会话过期，可用模型及效果仍待实测。此处不合并两个客户端的数据。

```sh
PYTHONPATH=src python scripts/eval-218-stage-methods.py --output /tmp/zf-218-new-trial --repeats 2 --jobs 2
```

## T05 · 经正式 Run 交付受控探测与独立报告

`b5bd6407 feat: bind authored Reader assignments and typed outputs to admitted operations`、`8dbf77b7 feat: bind approved host probes and independent Reader evidence to a Run`。隔离项目生成冻结提案，经配置批准及正式提交启动根 Run，Reader 从本次 operation 的输入清单打开真实容器 stdout，提交有类型的产物。独立 verifier 在另一角色与 attempt 重新打开原始宿主回执和上游工件，核验后输出。按原 Run 交付门产生 1 次 `artifact.delivery.verified` 和 1 次 `run.goal.completed`，重复核验未新增完成事件。批准前尝试不会执行宿主操作，重复取数同一探测只运行 1 次。宿主只接受项目同意的命令、容器镜像及该请求指定的 Git 提交，已有操作结果不明时保留其身份等待核对。

147 项定向回归均通过，包含正式调用与结果提交、宿主授权、已有通用模板及真实 Docker。真实 Docker 用例的回执 SHA-256 为 `24803245fe8d96536e121eaf82ae18565d0b6478ecba5ad21358d83e68587166`。该用例以确定性 Reader 测量交接与完成门，真实模型交付在 T12–T14 另计。

```sh
PYTHONPATH=src python -m pytest -q --no-cov -m 'host or not host' tests/e2e/test_program_host_handoff.py tests/test_workflow_program_dispatch.py tests/test_workflow_program_proposal.py tests/test_generic_workflow.py tests/test_host_verification.py tests/test_call_result_admission.py tests/test_result_submit.py tests/test_call_result_profiles.py tests/test_call_result_runtime.py tests/e2e/test_generic_workflow_complex_mock_e2e.py
```

## T12 · 真实 OA 陌生目标首稿

独立项目的正式 `zf flow run-workflow` 把日历接口兼容性目标交给 Astra。需求 `workflow-d8d884736fdee0bb` 第 2 修订获得可批准的 v2 提案，原始受控操作已结算。OA 自行生成 `read_v1 → read_v2 → synthesize_report → verify_report`，绑定 4 个不同 Reader，配置均为 Luna。编译 SHA-256 为 `a16c47c71dda5641eb4e512a2666aae014efc19196188fc811eee4e85f7533f7`。本次记录只计 OA 首稿，不能计作该目标的实物交付。

## T06 · 结果决定派发、断点和幂等性

冻结程序由 WRC 根据已准入的输入、宿主回执与 Reader 判词决定下一步。逻辑调用键绑定 Run、编译摘要、步骤、成员路径和输入摘要。每个成员仍经原生业务操作、证据读取与结果准入。缺少回执时保持等待，遇到已失败的步骤会发出可诊断的阻塞事件。重复对账复用原操作。

- `tests/e2e/test_program_frontier_handoff.py` 的四组隔离场景通过。3 项时复核 3 项，0 项时跳过成员复核，重建 Orchestrator 后继续未完成的成员。缺一份回执和取消均阻止交付。在完整运行上，每次只有一个 `workflow.program.returned`、一个 `artifact.delivery.verified` 和一个 `run.goal.completed`。这些场景的 Reader 使用确定性测试提供方。
- 编译、前沿、旧操作恢复、正式宿主、语义提交和 Run 准入的定向组通过 163 项；另行选择真实 Docker 标记的探测通过 1 项。仓库合并前合同、文档和结构门通过 53 项。
- T12 的独立观测中，真实 Astra 又生成一份 CLI 版本比对提案，首稿为两次宿主探测、差异发现、按成员复核、合成及独立验收。请求 `workflow-ce2bcee2a9ac2695`，程序编译摘要 `6fd89468139141a33b24f74b7f4cf457a2a214eaa5389b46d00be6e22aa582e4`。真实来源和可批准状态已确认，产品交付的分母另计。
