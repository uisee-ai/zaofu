"""Project an unapplied revision into its originating conversation and the existing Run workbench."""

from zf.core.events.model import ZfEvent


def return_to_origin(runtime, event):
    p = event.payload
    origin = p["origin_binding"]
    summary = (
        f"Workflow {p['workflow_run_id']} 申请调整，等待需求负责人决定。{p['reason']}。"
        f"如需变更目标或授权，请修订需求并重新批准提案。决定编号 {p['decision_token']}。"
    )
    refs = {
        key: p[key]
        for key in (
            "workflow_run_id",
            "request_id",
            "request_revision",
            "parent",
            "decision_token",
        )
    }
    if origin["surface"] == "channel":
        identity = event.id + "-channel"
        if not any(e.id == identity for e in runtime.event_log.read_all()):
            runtime.event_writer.append(
                ZfEvent(
                    id=identity,
                    type="channel.state_update.posted",
                    actor="zf-cli",
                    origin="kernel",
                    causation_id=event.id,
                    correlation_id=origin["channel_id"],
                    payload={
                        "channel_id": origin["channel_id"],
                        "thread_id": origin["thread_id"],
                        "status": "needs_decision",
                        "summary": summary,
                        "refs": refs,
                        "run_id": p["workflow_run_id"],
                        "source": "runtime",
                    },
                )
            )
    elif origin["surface"] == "kanban_agent":
        from zf.web.agent_conversation_store import AgentConversationStore

        store = AgentConversationStore(runtime.state_dir)
        store.add_message(
            project_id=origin["project_id"],
            conversation_id=origin["conversation_id"],
            thread_id=origin["thread_key"],
            role="assistant",
            origin="workflow-program",
            content=summary,
            message_id=event.id + "-message",
            attachment_refs=[refs],
        )


def add_program_nodes(node, edge, run, run_id, rows):
    kinds = {
        "workflow.program.step.ready": ("operation", "ready", "等待执行"),
        "workflow.program.branch.selected": ("decision", "selected", "选择分支"),
        "workflow.program.revision.admitted": ("revision", "admitted", "准入程序修订"),
        "workflow.program.revision.decision_requested": (
            "decision",
            "needs_decision",
            "等待需求负责人",
        ),
        "workflow.program.milestones.updated": ("milestone", "active", "产品里程碑接力"),
        "workflow.program.milestone.review_requested": ("review", "ready", "里程碑等待独立验证"),
        "workflow.program.plan.bound": ("plan", "admitted", "绑定正式任务代"),
        "workflow.program.candidate.bound": ("candidate", "ready", "绑定冻结候选"),
        "workflow.program.blocked": ("decision", "blocked", "程序受阻"),
        "workflow.program.returned": ("workflow", "done", "程序返回"),
    }
    views = ["workflow", "trace", "lifecycle"]
    versions = {}
    for _, event in rows:
        p = event.payload
        if (
            event.type not in kinds
            or event.origin != "kernel"
            or p.get("workflow_run_id") != run_id
        ):
            continue
        kind, status, title = kinds[event.type]
        if event.type == "workflow.program.milestones.updated":
            status = p.get("status", status)
        step = (
            p.get("program_logical_step") or p.get("stage_id") or p.get("step_id") or ""
        )
        data = {
            k: p[k]
            for k in (
                "origin_binding",
                "next_owner",
                "parent",
                "successor",
                "compiled_sha256",
                "program_invocation_key",
                "program_input_digest",
                "changed_steps",
                "inherited_evidence",
                "condition",
                "selected",
                "path",
                "reason",
                "decision_token",
                "revision_ref",
                "generation_ref",
                "freeze_receipt_ref",
                "milestones",
                "handoff_ref",
                "milestone_id",
                "scope_ref",
                "progress_id",
                "reviews",
                "target_commit",
            )
            if k in p
        }
        current = node(
            "program:" + event.id,
            kind,
            title + (" · " + step if step else ""),
            status=status,
            views=views,
            event_id=event.id,
            **data,
        )
        edge(
            versions.get(p.get("parent") or p.get("compiled_sha256"), run),
            current,
            "program",
            views=views,
        )
        if event.type == "workflow.program.revision.admitted":
            versions[p["successor"]] = current
            for evidence in p["inherited_evidence"].values():
                artifact = node(
                    "artifact:" + evidence,
                    "artifact",
                    evidence,
                    status="admitted",
                    views=views,
                    ref=evidence,
                )
                edge(artifact, current, "inherited", views=views)
