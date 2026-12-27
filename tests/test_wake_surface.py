"""K2:唤醒面收窄 — 快照锁 + 删除证明 + cangjie 重放基线。"""

from __future__ import annotations

from zf.runtime.wake_patterns import (
    WAKE_CATEGORY_BATCH_PROCESSED,
    WAKE_CATEGORY_HANDLER_TRIGGERING,
    WAKE_CATEGORY_LAYER1_WAKE_LAYER2_NOISE,
    WAKE_CATEGORY_PROJECTION_ONLY,
    WAKE_CATEGORY_OBSERVED_ONLY,
    WAKE_PATTERNS,
    wake_contract_diagnostics,
    wake_event_category,
)

# K2 移除的 7 个(变更此列表 = 显式决策,需同步 wake_patterns.py 头注)
REMOVED = frozenset({
    "memory.note", "agent.usage",
    "gan.round.started", "gan.round.completed",
    "discriminator.passed",
    "fanout.aggregate.started", "fanout.aggregate.completed",
})
# 显式保留(各有消费者证明)
KEPT = frozenset({
    "fanout.serialize",        # 需 Layer 2 路由
    "cost.budget.exceeded",    # kernel halt 路径未证明前不删
    "fanout.timed_out",        # reactor 有 handler(审计原表偏差)
    "dispatch.silent_stall",   # K2 补了 explicit handler
})


def test_removed_events_not_in_wake_list():
    assert REMOVED.isdisjoint(set(WAKE_PATTERNS))


def test_kept_events_still_wake():
    assert KEPT <= set(WAKE_PATTERNS)


def test_wake_list_changes_are_explicit():
    # 快照锁:数量带 ±0 容差——增删唤醒源必须改本测试(显式决策)。
    assert len(WAKE_PATTERNS) == len(set(WAKE_PATTERNS))  # 无重复
    assert "task_map.amend.failed" in WAKE_PATTERNS  # 3fe3a300: failed amendments wake recovery.
    assert "candidate.reader.reassessment.requested" in WAKE_PATTERNS
    assert {t for t in WAKE_PATTERNS if t.startswith("workflow.mailbox.")} == {"workflow.mailbox.question"}
    assert wake_event_category("fanout.child.delivery_unconfirmed") == WAKE_CATEGORY_LAYER1_WAKE_LAYER2_NOISE
    assert "fanout.child.dispatch_deferred" not in WAKE_PATTERNS
    assert "workflow.program.milestone.retry_requested" in WAKE_PATTERNS
    assert "workflow.program.step.ready" not in WAKE_PATTERNS
    assert "claude.hook.stop_failure" in WAKE_PATTERNS
    # b1a4b417 closes a failed provider turn without waking an advisory agent.
    assert wake_event_category("claude.hook.stop_failure") == WAKE_CATEGORY_LAYER1_WAKE_LAYER2_NOISE
    assert wake_event_category("worker.restarted") == WAKE_CATEGORY_LAYER1_WAKE_LAYER2_NOISE
    assert "run.delivery.reviewed" in WAKE_PATTERNS
    assert "run.delivery.approved" in WAKE_PATTERNS
    assert len(WAKE_PATTERNS) == 205, (
        f"WAKE_PATTERNS={len(WAKE_PATTERNS)}; 唤醒面变更需同步本快照"
        f"(K2 基线 103-7=96;B14 plan 审核门显式 +3:plan.approval.requested /"
        f" plan.approved / plan.rejected —— 均 workflow 控制事件需唤醒"
        f"[plan.rejected∈CANDIDATE_FAIL_EVENTS、plan.approved 触发 fanout 重入]"
        f" → 96+3=99; merge 2026-06-22 fanout.child.completed/failed +2"
        f" → 101; repair/autoresearch runtime bridge +1 → 102; doc 119 "
        f"goal-convergence bridge +5:module.parity.scan.completed / "
        f"legacy cangjie.module.parity.scan.completed / "
        f"gap_plan.ready / task.ref.updated / cost.usage.capture_miss → 107; "
        f"goal/flow scoped gap-plan success +2:goal.gap_plan.ready / "
        f"flow.gap_plan.ready plus later runtime control events → 117; "
        f"avbs-r4 F3 补 doc 121 discovery bridge 唤醒缺口 +1:"
        f"flow.discovery.completed(coverage 测试抓到的 dev 红)→ 118; "
        f"bizsim-r4 FIX-6 解锁 level 重扫 +1:workflow.reconcile.requested"
        f"(run-manager 批准后发,reactor 补孵化被 wait 掉的 stage 边沿)"
        f"→ 119; Tier-2 诊断 requested/completed +2 → 121(task "
        f"2026-07-06-0930,诊断派发与结论消费都要唤醒); "
        f"task.done.evidence +1 → 122(137/138 lane closeout 的事件优先证据需唤醒); "
        f"workflow.invoke.requested +1 → 123(140 durable operation 必须从入口事件孵化); "
        f"141 closure/result/gate/delivery truth edges +14 → 137; "
        f"task_map.ready claim-set pin + run.goal.completed settlement +2 → 139; "
        f"continuation effect/cancel/failure edges +5, drift/refresh 改为 "
        f"batch-only -2 → 142; D0 read-only dynamic continuation "
        f"proposal +1:workflow.fragment.proposed → 143; aggregate rebuild "
        f"redrive +1:fanout.aggregate.rebuild.requested → 144; restart-safe "
        f"mechanical completion reconciliation +1:"
            f"run.manager.tick.completed → 145; reader fanout async spawn "
            f"liveness +1:worker.launch_artifact.written → 146; channel "
            f"synthesis request bridge +1:channel.synthesis.requested → 147; "
            f"Codex provider-native turn close bridge +1:"
            f"provider.turn.closed → 148; Channel question dedup request/"
            f"apply lifecycle +2 → 150; typed Channel question update, "
            f"cross-review request/result, and consensus-review rejection "
            f"lifecycle +5 → 155; controlled run cancellation +1:"
            f"run.cancelled → 156; OA semantic checkpoint/failure/rework, "
            f"decision submit/fail, owner narrative submit/fail +7 → 163; "
            f"OA admitted Run Plan restart-safe redrive +1 → 164; "
            f"typed stage barrier/pre-closeout redrive +2 → 166; "
            f"channel reply provider failure remediation wake edge +1:"
            f"channel.agent.reply.failed → 167; "
            f"Channel dedup rejection/remediation exhaustion +2:"
            f"channel.question.dedup.rejected / "
            f"channel.question.dedup.remediation.exhausted → 169; durable "
            f"provider operation failure redrive +1:"
            f"workflow.operation.failed → 170; bounded Channel synthesis "
            f"repair dispatch +1:channel.synthesis.repair.requested → 171; "
            f"external Task Pipeline gate resolution +1:human.resolved → 172; "
            f"self-evolution resident settlement +5:autoresearch.loop.completed / "
            f"evolution.trial.execution.completed / "
            f"evolution.trial.execution.failed / evolution.canary.completed / "
            f"evolution.canary.failed → 178; evolution environment preflight "
            f"failure +1 → 179; Skill optimizer selection/execution terminals "
            f"+3 → 182; Channel adaptive next-round proposal +1 → 183; "
            f"Channel PRD independent evaluation dispatch "
            f"+1:channel.prd_evaluation.requested → 184; Task Pipeline "
            f"generation and typed verify/acceptance completion edges +5 "
            f"→ 189; durable RM reflection completion and controlled run resume +2 → 191; "
            f"worker.assistance.requested +1 → 192; semantic-submit protocol correction "
            f"+1:workflow.call.result.repair.requested → 193 (LS-v1 R53); "
            f"external worker recovery request/admitted operation redrive +2 → 195; "
            f"failed task-map amendment +1:task_map.amend.failed → 196; "
            f"scoped evidence Reader +1:candidate.reader.reassessment.requested → 197; "
            f"approved Plan research reserve +1:fanout.plan.extension.requested → 198; "
            f"durable question ownership/answer changes +1:workflow.mailbox.question → 199; "
            f"expired Reader transport confirmation +1:fanout.child.delivery_unconfirmed → 200; "
            f"authorized milestone retry +1:workflow.program.milestone.retry_requested → 201; "
            f"Claude StopFailure hook +1:claude.hook.stop_failure → 202; "
            f"restricted IPC handoff +1:worker.restarted → 203; "
            f"human delivery sign-off +1:run.delivery.reviewed → 204; Light pre-delivery approval +1:run.delivery.approved → 205"
        )


def test_wake_events_have_explicit_classification():
    diagnostics = wake_contract_diagnostics()

    assert diagnostics["duplicate_wake_patterns"] == []
    assert diagnostics["unclassified"] == []
    assert diagnostics["batch_processed_that_wake"] == []
    assert diagnostics["wake_count"] == len(WAKE_PATTERNS)


def test_wake_classification_examples_are_locked():
    assert (
        wake_event_category("dev.build.done")
        == WAKE_CATEGORY_HANDLER_TRIGGERING
    )
    assert (
        wake_event_category("codex.hook.pre_tool_use")
        == WAKE_CATEGORY_LAYER1_WAKE_LAYER2_NOISE
    )
    assert (
        wake_event_category("channel.prd_evaluation.requested")
        == WAKE_CATEGORY_HANDLER_TRIGGERING
    )
    assert wake_event_category("memory.note") == WAKE_CATEGORY_PROJECTION_ONLY
    assert wake_event_category("gan.round.started") == WAKE_CATEGORY_BATCH_PROCESSED
    assert wake_event_category("hook.orphan_event") == WAKE_CATEGORY_OBSERVED_ONLY
    assert (
        wake_event_category("workflow.call.result.repair.requested")
        == WAKE_CATEGORY_LAYER1_WAKE_LAYER2_NOISE
    )


def test_silent_stall_handler_registered():
    from zf.runtime.orchestrator_reactor import _BUILTIN_HANDLER_METHODS
    assert ("dispatch.silent_stall", "_on_dispatch_silent_stall") in (
        _BUILTIN_HANDLER_METHODS
    )


# 注:审计的"cangjie 142 次空唤醒"基线来自轮转前 trace;当前
# events.jsonl 是 respawn 风暴形(1531×worker.respawn.failed),其唤醒
# 浪费源是 respawn 族 —— 那是 Layer 2 notify/escalation 的消费面,
# 不属第一波删除。重放削减断言对该 trace 无意义,不在此造伪证;
# respawn 族唤醒的处置归 K3 相 3(remediation 接入)重新评估。
