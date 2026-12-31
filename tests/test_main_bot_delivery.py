"""Delivery evidence follows the real fanout run, task snapshot and checkout."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from tests.e2e.test_agent_owned_verification_mock_e2e import (
    DELIVERABLES,
    test_light_profile_mock_e2e_exact_verify as _run_lanes,
)
from tests.test_main_bot_service import _API, _git, order_project  # noqa: F401
from zf.core.config.loader import load_config
from zf.core.events import EventLog
from zf.runtime.control_actions import ControlledActionService
from zf.web import main_bot_ci, main_bot_run_status


def test_fanout_delivery_projects_bound_contracts_and_verdicts(monkeypatch, workflow_runtime_launcher):
    execute = ControlledActionService.execute

    def submit(self, *, action, payload, **kwargs):
        if action == "workflow-request":
            payload = dict(payload, project_id="default", conversation_id="kanban-agent:default", thread_key="orders")
        return execute(self, action=action, payload=payload, **kwargs)

    monkeypatch.setattr(ControlledActionService, "execute", submit)
    # Keep paths inside the dispatch briefing budget, even under long pytest roots.
    with TemporaryDirectory(prefix="zf-d-", dir="/tmp") as folder:
        root = Path(folder).resolve()
        _run_lanes(root, monkeypatch, False)
        config = load_config(root / "zf.yaml")
        ctx = SimpleNamespace(state_dir=root / config.project.state_dir, project_root=root, config=config)
        log = EventLog(ctx.state_dir / "events.jsonl")
        events = log.read_all()

        def read(thread="orders"):
            return main_bot_run_status.run_status(ctx, log, events, "default", thread)

        view = read()
        assert len(view["runs"]) == 1
        run = view["runs"][0]["run_id"]
        tasks = view["requirements"]
        assert len(tasks) == 2 and {row["task_id"] for row in tasks} == {d[0] for d in DELIVERABLES}
        assert all(row["run_id"] == run and row["contract_ref"] and row["contract_revision"] for row in tasks)
        assert all(row["title"] and row["status"] == "in_progress" for row in tasks)
        assert read("other")["requirements"] == read("other")["workers"] == []
        workers = view["workers"]
        assert len(workers) == 5 and all(w["run_id"] == run and w["evidence_ref"] for w in workers)
        writers = [w for w in workers if w["result_schema"] == "implementation-result.v1"]
        assert {path for w in writers for path in w["files"]} == {d[1] for d in DELIVERABLES}
        assert len({w["commit"] for w in writers}) == 2
        checks = [w for w in workers if w["result_schema"] == "verification-result.v1"]
        judges = [w for w in workers if w["result_schema"] == "goal-closure-result.v1"]
        assert len(checks) == 2 and len(judges) == 1
        assert all(w["commit"] == judges[0]["commit"] and w["verdict"] == "passed" for w in checks + judges)

        # A reused task id must not lend a different run's TaskStore status to this snapshot.
        monkeypatch.setattr(main_bot_run_status, "current_task_contract_identity", lambda _: {"workflow_run_id": "other"})
        assert all(row["status"] == "unknown" for row in read()["requirements"])
        hydrate = main_bot_run_status.hydrate_sidecar_ref

        def missing_one(state_dir, ref):
            if ref["ref"] == judges[0]["evidence_ref"]:
                raise ValueError("Missing admitted evidence")
            return hydrate(state_dir, ref)

        monkeypatch.setattr(main_bot_run_status, "hydrate_sidecar_ref", missing_one)
        judge = next(w for w in read()["workers"] if w["operation_id"] == judges[0]["operation_id"])
        assert not (judge["verdict"] or judge["commit"] or judge["result_schema"] or judge["evidence_ref"])

        def invalid_contract(*args, **kwargs):
            raise ValueError("Task snapshot identity mismatch")

        monkeypatch.setattr(main_bot_run_status, "hydrate_task_contract_snapshot", invalid_contract)
        assert read()["requirements"] == []


def test_delivery_ci_includes_checks_beyond_operation_panel_limit(order_project):
    ctx, client = order_project
    checkout = client.get(_API).json()["default_id"]
    identity = dict(checkout_id=checkout, repository="shop/orders", step="verify", check="node",
                    head=_git(ctx.project_root, "rev-parse", "HEAD"))
    for run in range(51):
        main_bot_ci.create_wait(ctx, "default", "orders", {**identity, "run_id": str(run)})
    assert len(main_bot_ci.ci_summary(ctx.state_dir, "default", "orders")) == 50
    view = main_bot_run_status.run_status(ctx, None, [], "default", "orders", checkout)
    assert len(view["ci"]) == 51
    assert view["ci"][-1]["run_id"] == "0" and not view["ci"][-1]["stale"]
