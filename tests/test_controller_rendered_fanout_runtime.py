"""Runtime regression for rendered controller lane fanout.

This covers the 2026-07-07 PRD failure class: config render output must be
directly runnable, keep affinity lane queue semantics, and avoid falling back
to non-affinity writer fanout cancellation when task_count > lane_count.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from zf.core.config.loader import load_config
from zf.core.config.render import renderable_config_to_primitive
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.artifact_read_ledger import read_attempt_artifact
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.run_contract import build_run_contract, write_run_contract
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


ROOT = Path(__file__).resolve().parents[1]
CONTROLLER_DIR = ROOT / "tests/fixtures/legacy" / "prod" / "controller"


class _RecordingTransport:
    def __init__(self) -> None:
        self.alive: set[str] = set()
        self.spawned: list[tuple[str, list[str], Path | None]] = []
        self.sent: list[tuple[str, Path, str, object]] = []

    def spawn(self, role, argv, *, cwd=None):  # noqa: ANN001
        self.alive.add(str(role.instance_id))
        self.spawned.append((str(role.instance_id), list(argv), cwd))

    def wait_ready(self, role_name, pattern, timeout):  # noqa: ANN001
        return str(role_name) in self.alive

    def send_task(self, role_name, briefing_path, prompt, *, context=None):  # noqa: ANN001
        assert str(role_name) in self.alive
        self.sent.append((str(role_name), Path(briefing_path), str(prompt), context))

    def is_alive(self, role_name):  # noqa: ANN001
        return str(role_name) in self.alive

    def terminate(self, role_name):  # noqa: ANN001
        self.alive.discard(str(role_name))

    def capture_log(self, role_name, lines=200):  # noqa: ANN001
        return ""

    def poll_events(self):
        return []


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _init_repo(root: Path) -> str:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test User")
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "branch", "-M", "main")
    return _git(root, "rev-parse", "HEAD")


def _commit_file(workdir: Path, file_name: str, content: str) -> str:
    (workdir / file_name).parent.mkdir(parents=True, exist_ok=True)
    (workdir / file_name).write_text(content, encoding="utf-8")
    _git(workdir, "add", file_name)
    _git(workdir, "commit", "-q", "-m", f"complete {file_name}")
    return _git(workdir, "rev-parse", "HEAD")


def _task_items(kind: str) -> list[dict]:
    scopes = ["api", "ui", "state", "tests"]
    return [
        {
            "task_id": f"TASK-{kind.upper()}-{index}",
            "title": f"{kind} {scope}",
            "scope": scope,
            "affinity_tag": f"{kind}-{scope}",
            "allowed_paths": [f"{kind}-{scope}.txt"],
            "verification": f"test -f {kind}-{scope}.txt",
            "payload": {
                "instruction": f"Create {kind}-{scope}.txt",
                "affinity_tag": f"{kind}-{scope}",
            },
        }
        for index, scope in enumerate(scopes, start=1)
    ]


def _render_controller(source: Path, output: Path) -> Path:
    rendered = renderable_config_to_primitive(load_config(source))
    output.write_text(
        yaml.safe_dump(rendered, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return output


def _manifest(state_dir: Path, fanout_id: str) -> dict:
    return json.loads(
        (state_dir / "fanouts" / fanout_id / "manifest.json").read_text(
            encoding="utf-8",
        )
    )


def _record_required_reads(state_dir: Path, child: dict) -> None:
    payload = dict(child.get("payload") or {})
    payload.update({key: value for key, value in child.items() if key != "payload"})
    manifest = hydrate_sidecar_ref(
        state_dir,
        payload["attempt_source_manifest"],
    ).payload
    for required in payload.get("required_reads") or []:
        read_attempt_artifact(
            state_dir,
            manifest=manifest,
            source_id=required["source_id"],
            artifact_id=required["artifact_id"],
            json_path=required["json_path"],
            max_items=int(required.get("max_items") or 0),
            max_chars=int(required.get("max_chars") or 0),
        )


@pytest.mark.parametrize(
    ("kind", "yaml_name", "initial_roles", "released_role"),
    [
        ("prd", "prd-fanout-v3.yaml", ["dev-lane-0", "dev-lane-1"], "dev-lane-0"),
        (
            "issue",
            "issue-fanout-v3.yaml",
            ["fix-lane-0"],
            "fix-lane-0",
        ),
        (
            "refactor",
            "refactor-lane-v3.yaml",
            ["dev-lane-0", "dev-lane-1"],
            "dev-lane-0",
        ),
    ],
)
def test_rendered_controller_queue_releases_next_impl_task(
    tmp_path: Path,
    kind: str,
    yaml_name: str,
    initial_roles: list[str],
    released_role: str,
) -> None:
    project = tmp_path / kind / "project"
    _init_repo(project)
    rendered = _render_controller(
        CONTROLLER_DIR / yaml_name,
        tmp_path / kind / "zf.yaml",
    )
    config = load_config(rendered)
    # Queue release is a Kernel/WRC contract; OA blocking adoption has its own
    # semantic-control integration suite and must not consume this fixture.
    config.workflow.orchestration.mode = "exception_advisor"
    config.workflow.flow_metadata["result_protocol"][
        "semantic_submit_profiles"
    ] = {}
    # Queue release is independent of Product Acceptance. Standard controller
    # profiles are blocking, so this synthetic fixture explicitly opts out of
    # the Product port it does not materialize.
    config.workflow.flow_metadata["product_acceptance"]["mode"] = "shadow"
    artifact_package = config.workflow.flow_metadata["artifact_package"]
    artifact_package["required_ports"] = [
        item
        for item in artifact_package["required_ports"]
        if item != "product_acceptance_spec"
    ]
    artifact_package["conditional_ports"] = list(dict.fromkeys([
        *artifact_package.get("conditional_ports", []),
        "product_acceptance_spec",
    ]))
    config.project.root = str(project)
    config.project.state_dir = str(project / f".zf-{kind}-rendered-sim")
    config.workflow.plan_approval_enabled = False
    # This test exercises affinity queue release with a synthetic completion;
    # impl-self-check admission has dedicated integration coverage.
    config.workflow.impl_self_check_required = False
    config.runtime.git.candidate_base_ref = "main"
    state_dir = Path(config.project.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "kanban.json").write_text("[]\n", encoding="utf-8")
    write_run_contract(
        state_dir,
        build_run_contract(
            config,
            config_path=rendered,
            project_root=project,
            state_dir=state_dir,
        ),
    )

    task_map_ref = f"{state_dir.name}/artifacts/F-SIM/task_map.json"
    task_map = project / task_map_ref
    task_map.parent.mkdir(parents=True, exist_ok=True)
    objective_ref = f"{state_dir.name}/artifacts/F-SIM/objective.md"
    (project / objective_ref).write_text(
        f"Deliver the {kind} queue regression fixture.\n",
        encoding="utf-8",
    )
    items = _task_items(kind)
    task_map.write_text(
        json.dumps({"schema_version": "task-map.v1", "tasks": items}),
        encoding="utf-8",
    )

    transport = _RecordingTransport()
    orchestrator = Orchestrator(state_dir, config, transport)  # type: ignore[arg-type]
    orchestrator.run_once(events=[ZfEvent(
        type="task_map.ready",
        actor="sim",
        correlation_id=f"trace-{kind}",
        payload={
            "pdd_id": "F-SIM",
            "flow_kind": kind,
            "objective_ref": objective_ref,
            "task_map_ref": task_map_ref,
            "plan_revision": "sim-r1",
        },
    )])

    log = EventLog(state_dir / "events.jsonl")
    events = log.read_all()
    impl_stage = next(
        stage.id for stage in config.workflow.stages
        if stage.topology == "fanout_writer_scoped" and stage.id.endswith("-impl")
    )
    verify_stage = next(
        stage.id for stage in config.workflow.stages
        if stage.id.endswith("-verify")
    )
    started = [
        event for event in events
        if event.type == "fanout.started"
        and event.payload.get("stage_id") == impl_stage
    ]
    dispatched = [
        event for event in events
        if event.type == "fanout.child.dispatched"
        and event.payload.get("stage_id") == impl_stage
    ]
    queued = [
        event for event in events
        if event.type == "fanout.child.queued"
        and event.payload.get("stage_id") == impl_stage
    ]

    assert len(started) == 1
    assert [item[0] for item in transport.spawned] == initial_roles
    assert [item[0] for item in transport.sent] == initial_roles
    assert len(dispatched) == len(initial_roles)
    assert len(queued) == len(items) - len(initial_roles)
    assert not [event for event in events if event.type == "fanout.cancelled"]
    ready_roles = [
        event.payload.get("instance_id")
        for event in events
        if event.type == "role.lifecycle.ready"
    ]
    assert ready_roles == initial_roles

    fanout_id = started[0].payload["fanout_id"]
    child = next(
        item for item in _manifest(state_dir, fanout_id)["children"]
        if item.get("status") == "dispatched"
    )
    _record_required_reads(state_dir, child)
    source_commit = _commit_file(
        Path(child["workdir"]),
        child["payload"]["allowed_paths"][0],
        kind,
    )
    orchestrator.run_once(events=[ZfEvent(
        type="dev.build.done",
        actor=child["role_instance"],
        task_id=child["task_id"],
        correlation_id=f"trace-{kind}",
        payload={
            "fanout_id": fanout_id,
            "child_id": child["child_id"],
            "run_id": child["run_id"],
            "dispatch_id": child["run_id"],
            "pdd_id": "F-SIM",
            "source_commit": source_commit,
            "source_branch": child["source_branch"],
            "workdir": child["workdir"],
        },
    )])

    after = log.read_all()
    queued_task_ids = {event.payload["task_id"] for event in queued}
    reassigned = [
        event for event in after
        if event.type == "fanout.slot.assigned"
        and event.payload.get("task_id") in queued_task_ids
    ]
    assert [event.payload["role_instance"] for event in reassigned] == [released_role]
    assert not [
        event for event in after
        if event.type == "fanout.started"
        and event.payload.get("stage_id") == verify_stage
    ]
