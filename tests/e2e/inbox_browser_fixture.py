"""Isolated real API fixture for Inbox Docker Playwright scenarios.

PYTHONPATH=src:. .venv/bin/python tests/e2e/inbox_browser_fixture.py \
    --scenario plan --root /tmp/zf-inbox-plan-<UTC> --port 8002

Use a fresh root for each scenario: the browser deliberately submits decisions.
The only Task in the Kanban scenario is created inside that temporary root.
"""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import os
from pathlib import Path
import subprocess

import uvicorn

from tests.test_channel_collaboration_closure import seed
from tests.test_task_workflow_plans import _workflow_plan
from zf.core.config.loader import load_config
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.store import TaskStore
from zf.core.workspace import stable_project_id
from zf.core.workspace.onboarding import apply_action
from zf.runtime.control_actions import ControlledActionService
from zf.web.server import create_app

REPO = Path(__file__).resolve().parents[2]
TOKEN = "zf-isolated-inbox-browser"


def _seed_owner_questions(service, writer, project):
    from tests.e2e.channel.seed_channel_product_contract import _execute

    for phase, question in (
        ("running", "Which launch scope should the team optimize for?"),
        ("waiting", "Who should try the first release?"),
    ):
        channel = f"ch-{phase}-decisions"
        scope = {"channel_id": channel, "thread_id": "main"}
        _execute(service, writer, "channel-create-from-template", {
            "template_id": "quick-change", "channel_id": channel, "overrides": {"backend": "fake"},
        })
        writer.emit("channel.message.posted", actor="web", payload={
            **scope, "message_id": phase, "member_id": "operator", "role": "user",
            "text": "Define the first release audience.", "source": "test",
        })
        writer.emit("channel.discussion.started", actor="channel-discussion", payload={
            **scope, "roster": ["tech_leader", "dba"], "synthesizer": "tech_leader",
            "requirement_message_id": phase, "source": "test",
        })
        if phase == "waiting":
            writer.emit("channel.discussion.phase.changed", actor="channel-discussion", payload={
                **scope, "phase": "phase2_relay", "reason": "synthesis_questions_opened", "source": "test",
            })
        request = {**scope, "message_id": phase, "target_member_id": "tech_leader",
                   "request_id": "reply-" + phase}
        writer.emit("channel.agent.reply.requested", actor="channel-discussion", payload=request)
        writer.emit("channel.message.posted", actor="tech_leader", payload={
            **scope, "message_id": "answer-" + phase, "role": "assistant", "member_id": "tech_leader",
            "text": "Confirm the audience.", "refs": {"request_id": request["request_id"], "run_id": phase},
        })
        writer.emit("channel.agent.reply.completed", actor="tech_leader", payload={**request, "run_id": phase})
        writer.emit("channel.question.opened", actor="tech_leader", payload={
            **scope, "question_id": f"q-{phase}", "kind": "owner_decision", "asked_by": "tech_leader",
            "question": question, "options": [{"id": "dev", "label": "Developers"},
                                               {"id": "ops", "label": "Operators"}],
        })
    # A legacy agent question must not reappear in today's decision inbox.
    writer.emit("kanban.agent.plan.requested", actor="kanban-agent", payload={
        "project_id": project, "conversation_id": f"kanban:{project}", "thread_key": "main",
        "plan_request": {"request_id": "plan-route", "revision": 1, "question_id": "route",
                         "question": "Which workflow should execute this task?", "valid": True,
                         "options": [{"id": "quick", "label": "Quick"}, {"id": "full", "label": "Full"}]},
    })


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=("plan", "channel", "kanban", "needs-input"), required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args()
    root = args.root.resolve()
    if root.parent != Path("/tmp") or not root.name.startswith("zf-inbox-") or args.port < 8002:
        parser.error("use a fresh /tmp/zf-inbox-<purpose>-<UTC> and a port >= 8002")
    if root.exists():
        parser.error("fixture root already exists")
    root.mkdir()
    os.environ["ZF_WORKSPACE_HOME"] = str(root / "workspace")
    os.environ["ZF_WEB_ACTION_TOKEN"] = TOKEN
    apply_action("skip")
    config_path = root / "zf.yaml"
    if args.scenario == "channel":
        state, _, writer, _ = seed(root)
        config_path.write_text("version: '1.0'\nproject:\n  name: inbox-browser\n  state_dir: .zf\n")
    else:
        state = root / ".zf"
        state.mkdir()
        writer = EventWriter(EventLog(state / "events.jsonl"))
        if args.scenario == "kanban":
            config_path.write_text((REPO / "zf.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            # Delivery previews require a named, committed base, even with mock workers.
            subprocess.run(["git", "init", "-q", "-b", "dev"], cwd=root, check=True)
            subprocess.run(["git", "add", "--", "zf.yaml"], cwd=root, check=True)
            subprocess.run([
                "git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "test: seed the isolated inbox workflow", "--", "zf.yaml",
            ], cwd=root, check=True)
            for name in ("controllers", "yoke"):
                (root / name).symlink_to(REPO / name, target_is_directory=True)
        else:
            config_path.write_text("version: '1.0'\nproject:\n  name: inbox-browser\n  state_dir: .zf\npreset: minimal\n")
    store = TaskStore(state / "kanban.json")
    with store._locked():
        store._save_raw([])
    (state / "feature_list.json").write_text("[]\n", encoding="utf-8")
    config = load_config(config_path)
    project = stable_project_id(name="inbox-browser", root=root)
    writer.emit("simulation.started", actor="browser-fixture", payload={"scenario": args.scenario})
    if args.scenario == "channel":
        writer.emit("channel.message.posted", actor="web", payload={
            "channel_id": "ch-collaboration", "thread_id": "main", "message_id": "requirement",
            "member_id": "operator", "role": "user",
            "text": "Preserve database requirements and record explicit Owner deferral.", "source": "test",
        })
    elif args.scenario == "needs-input":
        service = ControlledActionService(state, writer, config=config, project_root=root,
                                          actor="web", source="kanban-agent", surface="web")
        _seed_owner_questions(service, writer, project)
    elif args.scenario == "plan":
        (root / "docs/plans").mkdir(parents=True)
        (root / "docs/plans/inbox.md").write_text(
            "# Restore the owner filter\n\nClear the owner filter and verify that all four tickets return.\n",
            encoding="utf-8",
        )
        writer.append(ZfEvent(type="plan.approval.requested", id="evt-plan-inbox", actor="zf-cli", payload={
            "plan_id": "plan-inbox", "stage_id": "plan", "task_count": 1,
            "plan_artifact_ref": "docs/plans/inbox.md",
        }))
        writer.append(ZfEvent(type="channel.question.opened", id="evt-question-inbox", actor="agent", payload={
            "channel_id": "ch-inbox", "thread_id": "main", "question_id": "q-inbox",
            "kind": "owner_decision", "target_member_id": "owner", "question": "Choose release scope",
        }))
        writer.append(ZfEvent(type="plan.approval.requested", id="evt-plan-other", actor="zf-cli", payload={
            "plan_id": "plan-other", "stage_id": "plan", "task_count": 2,
        }))
        writer.emit("human.escalate", actor="run-manager", payload={
            "decision_token": "runtime-inbox-test", "checkpoint_id": "checkpoint-inbox-test",
            "reason": "Inspect the isolated recovery request",
        })
        writer.emit("approval.requested", actor="run-manager", payload={
            "approval_ref": "unsupported-inbox-test", "title": "Legacy repair proposal",
            "summary": "No registered operation", "approve_action": "approve-source-repair-once",
        })
    elif args.scenario == "kanban":
        service = ControlledActionService(state, writer, config=config, project_root=root,
                                          actor="web", source="kanban-agent", surface="web")
        workflow_plan = _workflow_plan()
        workflow_plan["options"][0]["parameters"] = {"backend": "mock", "target_root": str(root)}
        payload = {
            "title": "Assess the workflow planning model",
            "contract": {"behavior": "Compare runtime behavior.", "verification": "Run focused tests.",
                         "verification_tiers": ["runtime"]},
            "workflow_plan": workflow_plan, "project_id": project,
            "conversation_id": f"kanban:{project}", "thread_id": "thread-inbox",
        }
        requested = writer.emit("web.action.requested", actor="web", payload={"action": "create-task"})
        result = service.execute(action="create-task", requested_action="create-task", payload=payload, requested=requested)
        if not result.get("ok") or not result.get("workflow_plan_event_id"):
            raise RuntimeError(f"failed to seed real Task workflow request: {result}")
    app = create_app(state, project_root=root, config=config)
    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        try:
            async with original_lifespan(application) as lifespan_state:
                yield lifespan_state
        finally:
            writer.emit("simulation.done", actor="browser-fixture", payload={"scenario": args.scenario})

    app.router.lifespan_context = lifespan
    uvicorn.run(app, host="0.0.0.0", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
