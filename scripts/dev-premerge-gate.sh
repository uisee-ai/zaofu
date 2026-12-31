#!/usr/bin/env bash
# dev pre-merge 哨兵门(2026-07-04 立,基线红回潮防线)。
# 背景:07-03 基线红归零,07-04 一次 dev 合并即躺 13 红——多驱合并速度
# 下"谁发现谁修"追不上。合 dev 前必跑本门(<60s),红则不合。
# 哨兵集只挑"合并最易打红且秒级可跑"的合同类测试,不替代全量回归。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${ZF_PYTHON:-}"
if [ -z "$PY" ] && [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
fi
COMMON_GIT="$(git rev-parse --git-common-dir)"
case "$COMMON_GIT" in
  /*) ;;
  *) COMMON_GIT="$ROOT/$COMMON_GIT" ;;
esac
COMMON_ROOT="$(cd "$(dirname "$COMMON_GIT")" && pwd)"
if [ -z "$PY" ] && [ -x "$COMMON_ROOT/.venv/bin/python" ]; then
  PY="$COMMON_ROOT/.venv/bin/python"
fi
PY="${PY:-$(command -v python3)}"
env PYTHONPATH=src "$PY" scripts/manual-docs.py check
"$PY" -m ruff check src/ tests/
exec env PYTHONPATH=src "$PY" -m pytest \
  tests/test_event_contracts.py \
  tests/test_manual_docs.py \
  tests/test_registry_forcing_closure.py \
  tests/test_structure_discipline.py \
  tests/test_workflow_acceptance_preflight.py \
  tests/test_plan_candidate_diagnosis_review.py::test_only_the_kernel_materializes_inline_review_inputs_for_a_signed_reader \
  tests/test_workflow_owner_wait.py \
  tests/test_host_verification.py::test_snapshot_pins_absent_provisioned_paths \
  tests/test_host_verification.py::test_zero_tests_cannot_complete_a_probe \
  tests/test_stage_acceptance.py::test_task_verify_briefing_aligns_impl_self_check_adjudication_with_validator \
  tests/test_workflow_spine_projection.py \
  --no-cov -q "$@"
