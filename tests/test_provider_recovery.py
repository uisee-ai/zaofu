"""External provider failures must never turn into successful product reviews."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from tests.test_call_result_admission import _persisted_verification_payload, _runtime
from tests.test_workflow_activity import _admit, _stage
from zf.core.config.loader import ConfigError, _build_runtime
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.state.task_attempts import TaskAttemptStore
from zf.core.task.store import TaskStore
from zf.core.task.schema import Task
from zf.runtime import antigravity_session_observer as observer
from zf.runtime.antigravity_outcome import latest_outcome
from zf.runtime.operator_inbox import build_operator_inbox
from zf.runtime.provider_failure import parse_failure, validation_url
from zf.runtime.provider_gate_projection import ProviderGates, waiting_workers
from zf.runtime.provider_interactive_prompt import idle_prompt, recheck_blocker, provider_interactive_prompt_marker
from zf.runtime.provider_recovery import provider_blocks_success
from zf.runtime.task_attempt_runtime import reconcile_task_attempts
from zf.runtime.task_pipeline_attempt_recovery import task_attempt_identity
from zf.runtime.workflow_activity import project_workflow_activity
from zf.runtime.workflow_owner_wait import owner_waits
from zf.web.server import create_app
from zf.web.projections import read_model


SCREEN = """⚠ Verification Required
Error ID: 00000000-0000-4000-8000-000000000001-30
>
? for shortcuts Gemini Neon · xhigh"""


def test_antigravity_verification_prompt_is_not_silent_or_a_generic_login():
    assert provider_interactive_prompt_marker(SCREEN, backend="antigravity") == "validation_required"
    assert provider_interactive_prompt_marker(SCREEN) == "validation_required"
    assert not provider_interactive_prompt_marker(SCREEN, backend="codex")
    assert not provider_interactive_prompt_marker("The error was Verification Required")
    assert not provider_interactive_prompt_marker(SCREEN + "\nWorking esc to cancel")


URL = "https://accounts.google.com/v3/signin/continue?opaque=private-test-value"


def rpc(code=403, status="PERMISSION_DENIED", reason="VALIDATION_REQUIRED", **data):
    return b"\x08\xff" + json.dumps({"error": {
        "code": code, "status": status, "details": [{
            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
            "domain": "cloudcode-pa.googleapis.com", "reason": reason, "metadata": data,
        }],
    }}).encode() + b"\x00"


@pytest.mark.parametrize("value", [
    URL + "#anchor", URL + "\\a", URL + " ", URL + "\n", URL + "\x7f", URL + "q"*4096,
    URL.replace(".com/", ".com.evil.org/"), URL.replace("https:", "http:"),
    URL.replace("signin", "other"), URL.replace(".com/", ".com@other/"), None, "javascript:alert(1)",
])
def test_validation_url_constraints(value):
    assert not validation_url(value)


def test_parse_native_structured_error_and_quotas():
    now = datetime.now(timezone.utc)
    failure = parse_failure(rpc(validation_url=URL), now)
    assert failure.kind == "verification" and failure.verification_url == URL and URL not in repr(failure)
    assert not failure.retryable and failure.reusable
    assert not parse_failure(rpc(validation_url=URL).replace(b"cloudcode-pa", b"other"), now).verification_url
    assert not parse_failure(rpc(status="UNAUTHENTICATED", validation_url=URL), now).verification_url
    assert parse_failure(rpc(reason="DENIED"), now).kind == "permission"
    assert parse_failure(b"UNAUTHENTICATED (code 401)", now).kind == "authentication"
    assert parse_failure(b"unexpected EOF", now).retryable
    assert parse_failure(b"HTTP 503", now).kind == "network"
    assert not parse_failure(b"INVALID_THINKING_SIGNATURE", now).reusable
    assert parse_failure(b"invalid", now).kind == "unknown"
    assert not parse_failure(b"00"*9000 + rpc(validation_url=URL), now).verification_url
    q = parse_failure(rpc(429, "RESOURCE_EXHAUSTED", "QUOTA_EXHAUSTED", quotaResetDelay="4m42s"), now)
    assert q.kind == "quota" and q.reset_at == (now + timedelta(seconds=282)).isoformat()
    bad = rpc(429, "RESOURCE_EXHAUSTED", quotaResetTimeStamp="not-a-timestamp")
    assert not parse_failure(bad, now).reset_at
    assert not parse_failure(b"Error 429", now).reset_at


def test_recheck_never_answers_a_modal_or_changes_panes():
    from zf.runtime.provider_interactive_prompt import authorized_recheck

    assert idle_prompt(SCREEN, "validation_required")
    for text in ["\nApprove action", "\nPlease sign in", "\nAllow?", "\nEsc to cancel"]:
        assert not idle_prompt(SCREEN + text, "validation_required")
    assert not idle_prompt("> rm\n? for shortcuts", "validation_required")
    with authorized_recheck("w", SCREEN):
        assert not recheck_blocker("w", SCREEN, "validation_required")
        assert recheck_blocker("other", SCREEN, "validation_required")
        assert recheck_blocker("w", SCREEN + "!", "")
        assert recheck_blocker("w", "", "")
    assert recheck_blocker("w", SCREEN, "validation_required")


@pytest.mark.parametrize("data", [None, {"auto_resume_quota": "false"}, {"extra": True},
                                  {"account_aliases": []}, {"account_aliases": {"w": ""}}])
def test_recovery_configuration_rejects_ambiguous_input(data):
    with pytest.raises(ConfigError):
        _build_runtime({"provider_recovery": data})


def _metadata(ts):
    seconds = int(ts.timestamp())
    data = bytearray()
    while seconds > 127:
        data.append(128 | (seconds & 127))
        seconds >>= 7
    return b"\x0a\x0c\x08" + bytes(data) + bytes([seconds]) + b"\x10\x00"


class Resident:
    def __init__(self, state, *, auto=False, aliases=None):
        self.state_dir = state
        self.store = TaskAttemptStore(state / "task_attempts.json")
        self.event_log = EventLog(state / "events.jsonl")
        self.event_writer = EventWriter(self.event_log, default_origin="kernel")
        self.event_writer.emit("run.admission.admitted", actor="orchestrator",
                               payload={"workflow_run_id": "run-1", "request_id": "request"})
        self.config = SimpleNamespace(runtime=_build_runtime({"provider_recovery": {
            "auto_resume_quota": auto, "account_aliases": aliases or {},
        }}))
        self.screens = {}
        self.transport = SimpleNamespace(is_alive=lambda role: role in self.screens,
                                         capture_log=lambda role, lines: self.screens[role])
        self.task_store = TaskStore(state / "kanban.json")
        self.clock = datetime.now(timezone.utc) - timedelta(seconds=90)
        self.sent = []
        self.receipts = True

    def add(self, task="T1", raw=None, stage=True):
        instance = "verify-" + task
        op = "op-" + task[1:]
        path = self.state_dir / "briefings" / task / "verify.md"
        if stage:
            _admit(self.event_writer, "generation-1", task, run="run-1")
        self.task_store.add(Task(id=task, title=task, assigned_to=instance, status="in_progress",
                                           active_dispatch_id="dispatch-" + task))
        self.screens[instance] = SCREEN
        created = self.clock.isoformat()
        item = self.store.ensure_for_dispatch(
            task_id=task, run_id="run-1", role=instance, instance_id=instance,
            identity_version="operation-v2", placement_epoch=1,
            operation_id=op, dispatch_id="dispatch-" + task, backend="antigravity", briefing_ref=str(path),
            created_at=created, lease_expires_at=(self.clock + timedelta(seconds=180)).isoformat(), max_attempts=3,
        ).attempt
        self.store.claim_delivery(item["attempt_id"], updated_at=created)
        row = self.store.mark_sent(item["attempt_id"], updated_at=created)
        ident = task_attempt_identity(row)
        if stage:
            for phase in ("requested", "started"):
                self.event_writer.emit("workflow.operation." + phase, actor="orchestrator", task_id=task, payload={
                    **ident, "active_attempt_id": row["attempt_id"], "request_hash": "hash-" + op, "required_reads": [],
                    "operation_type": "task-stage", "task_pipeline_stage": "verify",
                    "task_map_generation": "generation-1", "role_instance": instance,
                })
        self.event_writer.emit("task.attempt.sent", actor="orchestrator", task_id=task,
                               payload={**ident, "role_instance": instance})
        sid = str(uuid4())
        db = self.state_dir / "conversations" / (sid + ".db")
        db.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type INT, step_payload BLOB, metadata BLOB)")
            con.execute("INSERT INTO steps VALUES(0,14,?,?)", ((str(path) + "; follow the task").encode(), _metadata(self.clock)))
            con.execute("INSERT INTO steps VALUES(30,17,?,?)",
                        (raw or rpc(validation_url=URL), _metadata(self.clock + timedelta(seconds=1))))
        self.event_writer.emit("agent.usage", task_id=task, actor=instance, payload={
            **ident, "backend": "antigravity", "provider_session_id": sid, "source": "disk_reader", "model": "test",
        })
        return row, db

    def _find_role_by_instance(self, worker):
        return SimpleNamespace(instance_id=worker, name=worker)

    def _request_terminal_completion_nudge(self, **kwargs):
        self.sent.append(kwargs["dispatch_id"])
        if self.receipts:
            self.event_writer.emit("worker.stuck.recovered", causation_id=kwargs["causation_id"],
                                   payload={"prompt_injected": True})

    def waits(self):
        return owner_waits(self.event_log.read_all())


@pytest.fixture
def resident(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, "ANTIGRAVITY_CLI_HOME", tmp_path)
    return Resident(tmp_path)


def test_resident_delivery_replay_and_real_web_boundary(resident, monkeypatch):
    r = resident
    row, db = r.add()
    assert provider_blocks_success(r.state_dir, r.event_log.read_all(), "run-1", "op-1")
    assert not provider_blocks_success(r.state_dir, r.event_log.read_all(), "run-1", "other")
    reconcile_task_attempts(r)
    reconcile_task_attempts(r)
    wait, = r.waits()
    assert wait["provider"]["kind"] == "verification"
    assert wait["provider"]["members"][0]["can_verify"]
    assert r.store.get(row["attempt_id"])["lease_expires_at"] > row["lease_expires_at"]
    events = r.event_log.read_all()
    assert not r.sent and "private-test-value" not in str(events)
    assert waiting_workers(events) == {"verify-T1": "dispatch-T1"}
    activity, ops = project_workflow_activity(events, "run-1")
    assert activity["phase"] == "waiting_human" and activity["blocked_operation_ids"] == ["op-1"]
    assert ops[0]["provider_wait"]

    assert build_operator_inbox(r.state_dir, events)["workflow_waits"] == [wait]
    read_model.rebuild(r.state_dir)
    assert read_model.operator_inbox(r.state_dir)["workflow_waits"] == [wait]
    assert not any(e.type in {"worker.heartbeat", "task.attempt.heartbeat"} for e in events)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "fixture-token")
    with TestClient(create_app(r.state_dir)) as client:
        _exercise_delivery(client, r, db, wait)


def _exercise_delivery(client, r, db, wait):
    inbox = "/api/projects/default/operator/inbox"
    assert client.get(inbox).json()["workflow_waits"] == [wait]
    assert client.get(inbox, headers={"x-zf-view": "count"}).json()["summary"]["workflow_waits"] == 1

    def post(name, token="fixture-token", run="run-1"):
        return client.post("/api/projects/default/actions/provider-" + name,
                           headers={"x-zf-web-token": token}, json={
                               "project_id": "default", "actor": "web", "idempotency_key": "repeat",
                               "payload": {"event_id": wait["event_id"], "run_id": run},
                           })

    assert post("verification-link", token="invalid").status_code == 403
    assert post("recheck", run="other").status_code == 409
    link = post("verification-link")
    assert link.headers["cache-control"] == "no-store"
    assert link.json()["verification_url"] == URL
    for _ in range(2):
        assert post("recheck").json()["status"] == "requested"
    assert len([e for e in r.event_log.read_all() if e.type == "provider.failure.recheck_requested"]) == 1
    assert not r.sent and r.waits()
    r.screens["verify-T1"] += "\nApprove action"
    reconcile_task_attempts(r)
    assert not r.sent
    r.screens["verify-T1"] = SCREEN
    for _ in range(3):
        reconcile_task_attempts(r)
    assert r.sent == ["dispatch-T1"]
    assert r.waits()[0]["provider"]["members"][0]["state"] == "checking"
    assert provider_blocks_success(r.state_dir, r.event_log.read_all(), "run-1", "op-1")
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("INSERT INTO steps VALUES(31,14,?,?)",
                    (b"/briefings/verify-T1-T1-completion-nudge.md", _metadata(r.clock + timedelta(seconds=2))))
    reconcile_task_attempts(r)
    assert r.waits()
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("INSERT INTO steps VALUES(32,15,?,?)", (b"reply", _metadata(r.clock + timedelta(seconds=3))))
    assert not provider_blocks_success(r.state_dir, r.event_log.read_all(), "run-1", "op-1")
    reconcile_task_attempts(r)
    assert not r.waits() and not provider_blocks_success(r.state_dir, r.event_log.read_all(), "run-1", "op-1")
    assert post("recheck").status_code == post("verification-link").status_code == 409
    read_model.rebuild(r.state_dir)
    assert client.get(inbox).json()["summary"]["workflow_waits"] == 0
    assert all(b"private-test-value" not in p.read_bytes() for p in r.state_dir.rglob("*")
               if p.is_file() and p.parent != db.parent)


def test_reference_native_identity_not_visibility_or_liveness(resident):
    r = resident
    row, db = r.add()
    assert latest_outcome(row, db.stem).failure.kind == "verification"
    assert latest_outcome(row, "../" + db.stem) is None
    assert latest_outcome({**row, "briefing_ref": "/different/briefing"}, db.stem) is None
    assert latest_outcome({**row, "sent_at": datetime.now(timezone.utc).isoformat()}, db.stem) is None
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("INSERT INTO steps VALUES(31,15,?,?)", (rpc(validation_url=URL), _metadata(r.clock + timedelta(seconds=2))))
    assert latest_outcome(row, db.stem).failure is None
    reconcile_task_attempts(r)
    assert not r.waits()
    db.write_bytes(b"damaged")
    assert latest_outcome(row, db.stem) is None


def test_status_parallel_scoped_grouping_and_retirement(resident):
    r = resident
    r.config.runtime.provider_recovery.account_aliases.update({
        "verify-T1": "same", "verify-T2": "same", "verify-T3": "other",
    })
    for i in range(1, 6):
        r.add("T" + str(i))
    _stage(r.event_writer, "T6", "generation-1", "other", "requested", "started", stage="", run="run-1")
    reconcile_task_attempts(r)
    events = r.event_log.read_all()
    groups = r.waits()
    assert len(groups) == 4
    assert [m["instance_id"] for m in groups[0]["provider"]["members"]] == ["verify-T1", "verify-T2"]
    assert "account_scope" not in str(groups)
    activity, ops = project_workflow_activity(events, "run-1")
    assert activity["phase"] == "running" and activity["active_operation_ids"] == ["other"]
    assert len(activity["blocked_operation_ids"]) == 5
    assert not owner_waits(events, run_id="elsewhere")
    hold = next(e for e in events if e.type == "provider.failure.detected")
    forged = replace(hold, type="provider.failure.resolved", causation_id=hold.id, origin="worker")
    assert owner_waits(events + [forged]) == groups
    stale = replace(forged, origin="kernel", payload={**hold.payload, "lease_id": "stale"})
    assert owner_waits(events + [stale]) == groups
    r.event_writer.emit("workflow.operation.superseded", task_id="T1",
                        payload={"workflow_run_id": "run-1", "operation_id": "op-1"})
    assert "verify-T1" not in waiting_workers(r.event_log.read_all())
    r.event_writer.emit("run.cancelled", payload={"workflow_run_id": "run-1"})
    assert not r.waits() and not waiting_workers(r.event_log.read_all())


@pytest.mark.parametrize("auto,delay,pause", [
    (False, 10, False), (True, 180, False), (True, None, False), (True, 10, True), (True, 10, False),
])
def test_retries_only_once_with_clock_opt_in_and_admission(resident, auto, delay, pause):
    r = resident
    r.config.runtime.provider_recovery.auto_resume_quota = auto
    raw = rpc(429, "RESOURCE_EXHAUSTED", "QUOTA_EXHAUSTED", quotaResetDelay=f"{delay}s" if delay else "")
    row, db = r.add(raw=raw)
    r.screens["verify-T1"] = ">\n? for shortcuts"
    if pause:
        r.event_writer.emit("run.paused", payload={"workflow_run_id": "run-1"})
    for _ in range(4):
        reconcile_task_attempts(r)
    eligible = auto and delay == 10 and not pause
    assert r.sent == (["dispatch-T1"] if eligible else [])
    assert r.waits()[0]["provider"]["auto_retry"] == (auto and bool(delay))
    if eligible:
        with closing(sqlite3.connect(db)) as con, con:
            con.execute("INSERT INTO steps VALUES(31,14,?,?)",
                        (b"/briefings/verify-T1-T1-completion-nudge.md", _metadata(r.clock + timedelta(seconds=2))))
            con.execute("INSERT INTO steps VALUES(32,17,?,?)", (raw, _metadata(r.clock + timedelta(seconds=3))))
        for _ in range(3):
            reconcile_task_attempts(r)
        assert not r.waits()[0]["provider"]["auto_retry"]
        assert r.sent == ["dispatch-T1"]


def test_unknown_delivery_requires_manual_inspection(resident):
    r = resident
    r.receipts = False
    r.config.runtime.provider_recovery.auto_resume_quota = True
    r.add(raw=rpc(429, "RESOURCE_EXHAUSTED", "QUOTA_EXHAUSTED", quotaResetDelay="2s"))
    r.screens["verify-T1"] = ">\n? for shortcuts"
    for _ in range(4):
        reconcile_task_attempts(r)
    assert r.sent == ["dispatch-T1"] and r.waits()[0]["provider"]["members"][0]["state"] == "manual"


def test_terminal_error_preempts_success_even_before_poll(resident):
    r = resident
    admission, operations = _runtime(r.state_dir)
    ensured = operations.ensure_operation(workflow_run_id="run-1", operation_id="op-1",
                                          operation_type="agent", request={"prompt": "verify"}, task_id="T1")
    row, _ = r.add(stage=False)
    event = ZfEvent(type="verify.child.completed", actor="verify-T1", task_id="T1",
                    payload=_persisted_verification_payload(r.state_dir, verdict="passed"))
    op = {"workflow_run_id": "run-1", "operation_id": "op-1", "request_hash": ensured.request_hash}
    for _ in range(2):
        result = admission.report_legacy_result(event, mode="blocking", operation=op)
        assert not result.admitted and not result.repair_requested and result.status == "provider_wait"
        assert not any(e.type in {"workflow.call.result.admitted", "workflow.call.result.repair.requested"}
                       for e in r.event_log.read_all())
        reconcile_task_attempts(r)
    assert row["attempt_id"] in ProviderGates(r.event_log.read_all()).active


def test_kernel_watchdog_and_authorized_recovery_share_one_continuation(resident):
    from zf.runtime.orchestrator import Orchestrator

    r = resident
    r.config.runtime.provider_recovery.auto_resume_quota = True
    row, _ = r.add(raw=rpc(429, "RESOURCE_EXHAUSTED", "QUOTA_EXHAUSTED", quotaResetDelay="2s"))
    r._request_terminal_completion_nudge = Orchestrator._request_terminal_completion_nudge.__get__(r)
    r._expected_terminal_event_for_role = lambda role: "verify.passed"
    r._stuck_detectors = {}
    r._stuck_already_reported = set()
    r._set_worker_state = lambda *args, **kwargs: None
    r._inject_terminal_completion_nudge_prompt = lambda **kw: r.sent.append(kw["dispatch_id"])
    reconcile_task_attempts(r)
    assert r.waits() and not r.sent
    r.screens["verify-T1"] = ">\n? for shortcuts"
    ordinary = r._request_terminal_completion_nudge(
        task=r.task_store.get("T1"), role=r._find_role_by_instance("verify-T1"),
        dispatch_id=row["dispatch_id"], reason="stuck",
    )
    assert ordinary is None and not r.sent
    for _ in range(3):
        reconcile_task_attempts(r)
    assert r.sent == ["dispatch-T1"]
    assert len([e for e in r.event_log.read_all() if e.type == "worker.continuation.claimed"]) == 1
    assert r.waits()[0]["provider"]["members"][0]["state"] == "checking"


def test_stale_operation_and_expired_lease_cannot_recover(resident):
    r = resident
    r.config.runtime.provider_recovery.auto_resume_quota = True
    row, _ = r.add(raw=rpc(429, "RESOURCE_EXHAUSTED", "QUOTA_EXHAUSTED", quotaResetDelay="2s"))
    r.event_writer.emit("workflow.operation.started", actor="orchestrator", task_id="T1", payload={
        "workflow_run_id": "run-1", "task_id": "T1", "operation_id": row["operation_id"],
        "active_attempt_id": "a-different-attempt", "request_hash": "hash-op-1", "lease_id": "other",
    })
    r.screens["verify-T1"] = ">\n? for shortcuts"
    reconcile_task_attempts(r)
    reconcile_task_attempts(r)
    assert not r.sent
    r.store.renew_lease(row["attempt_id"], updated_at=r.clock.isoformat(), lease_expires_at=r.clock.isoformat())
    from zf.runtime.provider_recovery import reconcile_provider_failures

    assert reconcile_provider_failures(r, r.store, r.event_log.read_all()) == 0
    assert not r.sent and r.store.get(row["attempt_id"])["lease_expires_at"] == r.clock.isoformat()


def test_native_error_replaced_at_same_index_invalidates_private_link(resident):
    from zf.runtime.provider_recovery import provider_action

    r = resident
    row, db = r.add()
    reconcile_task_attempts(r)
    wait, = r.waits()
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE steps SET step_payload=? WHERE idx=30", (rpc(validation_url=URL + "changed"),))
    response = provider_action(r.state_dir, r.event_log, r.event_writer, "provider-verification-link",
                               {"event_id": wait["event_id"], "run_id": "run-1"})
    assert response["_status_code"] == 409 and "verification_url" not in response
    reconcile_task_attempts(r)
    assert r.waits()[0]["event_id"] != wait["event_id"]


def test_screen_only_and_registry_upgrade_need_no_usage_or_secret_in_probe(resident, monkeypatch, tmp_path):
    from tests.test_pane_probe_interactive_prompt import _config, _completed, _state_dir
    from zf.runtime.pane_probe import build_runtime_pane_probe
    from zf.runtime import provider_recovery

    def runner(args, **kwargs):
        if "display-message" in args:
            return _completed(args, "%9\tagy\t/tmp/project\t0\n")
        return _completed(args, SCREEN + "\n" + URL)

    config = _config(["verify"])
    config.roles[0].backend = "antigravity"
    probe = build_runtime_pane_probe(_state_dir(tmp_path, ["verify"]), config=config,
                                     project_root=tmp_path, runner=runner)
    assert probe["panes"][0]["interactive_prompt_marker"] == "validation_required"
    assert "private-test-value" not in str(probe)
    r = resident
    row, db = r.add()
    events = [e for e in r.event_log.read_all() if e.type != "agent.usage"]
    monkeypatch.setattr(provider_recovery, "_sessions", lambda _: {})
    provider_recovery.reconcile_provider_failures(r, r.store, events)
    member = r.waits()[0]["provider"]["members"][0]
    assert not member["can_verify"] and not member["can_recheck"]
    monkeypatch.setattr(provider_recovery, "_sessions", lambda _: {
        row["instance_id"]: {"backend": "antigravity", "provider_session_id": db.stem},
    })
    provider_recovery.reconcile_provider_failures(r, r.store, events + r.event_log.read_all()[-1:])
    updated = r.waits()[0]["provider"]["members"][0]
    assert updated["can_verify"] and updated["event_id"] != member["event_id"]


def test_recovery_config_is_read_from_project_yaml(tmp_path):
    from tests.test_web_workflow_proposals import _write_config
    from zf.core.config.loader import load_config

    path = tmp_path / "zf.yaml"
    _write_config(path)
    assert load_config(path).runtime.provider_recovery.auto_resume_quota is False
    path.write_text(path.read_text() + """
  runtime:
    provider_recovery:
      auto_resume_quota: true
      account_aliases:
        verify-lane-0: shared
        dev-lane-1: shared
""")
    policy = load_config(path).runtime.provider_recovery
    assert policy.auto_resume_quota
    assert policy.account_aliases == {"verify-lane-0": "shared", "dev-lane-1": "shared"}
