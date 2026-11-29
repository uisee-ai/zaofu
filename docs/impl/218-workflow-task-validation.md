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
