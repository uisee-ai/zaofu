"""Wire the Judge command through the CLI and exercise admission with real capabilities."""
import json
import shlex

import pytest

from tests.test_result_submit import _running_operation, _semantic
from zf.cli.main import build_parser
from zf.runtime.result_scratch_attempt import dispatch_binding
from zf.runtime.result_submit import ResultSubmitError
from zf.runtime.stage_execution_card import prepare_profiled_stage_result, render_fanout_submit_commands


def test_rendered_judge_command_uses_attempt_binding(tmp_path):
    operation = "wop-prd-lanes-final-judge-prd-trig-evt-76c9c6e7-fd57723fbe00"
    command, _ = prepare_profiled_stage_result(
        state_dir=tmp_path, cli_command="zf", run_id="run-1", success_payload={},
        child_payload={"operation_id": operation, "attempt_id": "A", "output_profile_revision": "1",
                       "output_profile_id": "thin-judge-goal-closure"},
    )
    from zf.runtime.restricted_worker_cli import _validated

    argv = shlex.split(command)[1:]
    parsed = build_parser().parse_args(_validated(argv, tmp_path))
    assert "--stdin" in _validated([*argv[:-1], "--stdin"], tmp_path)
    for bad in [argv + ["--operation", operation], [*argv[:-1], "--result-file", "other.json"],
                [s if s != parsed.binding else "broken" for s in argv]]:
        with pytest.raises(ValueError):
            _validated(bad, tmp_path)
    assert parsed.binding == dispatch_binding(operation, "A")
    assert parsed.scratch and not parsed.operation and operation not in command
    from zf.runtime.call_result_correction import _result_submit_command

    repaired, _ = _result_submit_command(
        state_dir=tmp_path, operation_id=operation,
        source_payload={"attempt_id": "A", "output_profile_id": "thin-judge-goal-closure",
                        "result_scratch_ref": f"tmp/result-submit/{operation}/A/result.json"},
    )
    assert "--binding " + parsed.binding in repaired and "--operation " not in repaired
    assert command in render_fanout_submit_commands(
        success_command=command, failure_command=command, semantic_submit=True, child_payload={},
    )


@pytest.mark.parametrize("mode", ["--scratch", "--stdin"])
def test_bound_command_rejects_wrong_id_then_submits_exactly_once(tmp_path, monkeypatch, capsys, mode):
    import io
    import sys

    runtime, prepared, service, token = _running_operation(tmp_path)
    scratch = runtime.state_dir / prepared.result_scratch_ref
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_text(json.dumps(_semantic()))
    selector = dispatch_binding(prepared.operation_id, prepared.attempt_id)
    typo = prepared.operation_id[:-1] + ("e" if prepared.operation_id[-1] != "e" else "c")
    with pytest.raises(ResultSubmitError, match="unknown operation"):
        service.submit(operation_id=typo, use_operation_scratch=True,
                       role_instance="dev-1", credential=token)
    for wrong, role, credential in [
        (dispatch_binding(prepared.operation_id, "stale"), "dev-1", token),
        (selector, "other", token), (selector, "dev-1", "expired"),
    ]:
        with pytest.raises(ResultSubmitError):
            service.submit(operation_id="", dispatch_binding_id=wrong, use_operation_scratch=True,
                           role_instance=role, credential=credential)
    monkeypatch.setenv("ZF_ROLE_INSTANCE", "dev-1")
    monkeypatch.setenv("ZF_RESULT_SUBMIT_TOKEN", token)
    with pytest.raises(ResultSubmitError, match="requires its own scratch or stdin"):
        service.submit(operation_id="", dispatch_binding_id=selector, result_file=scratch,
                       role_instance="dev-1", credential=token)
    if mode == "--stdin":
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(scratch.read_bytes())))
    args = build_parser().parse_args(["result", "submit", "--binding", selector,
                                      "--state-dir", str(runtime.state_dir), mode])
    assert args.func(args) == 0
    assert json.loads(capsys.readouterr().out)["operation_id"] == prepared.operation_id
    if mode == "--stdin":
        sys.stdin.seek(0)
    assert args.func(args) == 1
    assert len([e for e in runtime.event_log.read_all() if e.type == "dev.build.done"]) == 1


def test_missing_or_conflicting_submit_identity_is_rejected():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["result", "submit", "--operation", "old", "--binding", "new", "--scratch"])
