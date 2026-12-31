# Main Agent conversation continuity

Source Link — webchat:01a21ba3-943a-7942-8fcd-2a1208fe2b6e · [Completed task](../../../tasks/done/2026-12-20-0103-approved-main-agent-session-boundaries.md)

## Problem
A lost Codex or Antigravity session can silently discard assistant decisions. Clearing a thread can restore old answers. Compaction still forwards raw messages already covered by the summary.

## Decision
Keep a durable lower bound on visible conversation history in the existing headless thread. Build bounded full recovery input only on a fresh native session, before any submission. Keep confirmed native turns incremental. Share that boundary across compaction, source references and summaries. Preserve UI history, explicitly pinned goals, project policy and approved artifacts. Store counts and recovery outcomes without copying prompt bodies into diagnostics.

## Scope
In scope are Main Agent project chat, its existing clear and compact actions, diagnostics and opt-in provider verification. Out of scope are Workflow, Channel Group, Swarm, task workers, new providers and automatic changes to accounts or credentials.

## Acceptance
1. P0 — Lose a native session on each backend -> verify the new session receives the missing assistant decision once. Unknown delivery and cancellation never cause automatic resubmission.
2. P0 — Clear, restart, switch and compact again -> verify no earlier dialogue, summary, transient decisions or old source text return. Other threads and explicit goals survive.
3. P1 — Compact then switch -> verify summary plus uncovered turns only. A normal send does not duplicate prior user messages through the requirement list. Keep references available for plan binding.
4. P2 — Inspect turn diagnostics -> verify recovery, bridge scope, summary use and context size alongside existing token accounting. No synthetic token estimates.
5. P2 — Run automated regression, rebuild, redeploy and repeat the real Codex and Antigravity comparison -> verify both directions and restart. Separate intentional fault injection from normal service observations.

## Open questions and owner
None. The operator approved P0–P2 in the source thread. The Main Agent maintainer owns acceptance.

## Status
Implemented in dba37dc7 and verified on dev_nightly_1220. The completed task records the live comparison, scoped tests and baseline failures. No change to Workflow, Channel Group or Swarm session policy.
