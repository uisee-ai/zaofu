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
