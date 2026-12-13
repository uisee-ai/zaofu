---
name: zf-requirement-reconciliation
description: "Reconcile raw chat/attachment inputs against deliverable specs, preserve qualitative constraints, gate unresolved decisions by latest decision point, and enforce the five PRD quality closures."
stages: [plan, replan, critic]
tags: [reconciliation, traceability, decisions]
auto_inject: false
load_on_demand: true
dependencies: [zf-document-reading]
---

# Requirement Reconciliation & Open-Decision Gating

Used by Channel formal synthesis, Planner, and independent Critic. Always read authoritative inputs and exact versions before transforming them (never reconstruct requirements from summaries). Persist outputs strictly in the caller's existing coverage, decision, risk, and review artifacts — never create a parallel requirement store or mutate canonical state. Pair with [zf-document-reading](../zf-document-reading/SKILL.md) for prose organization and reading evidence.

## 1. Classifying Chat Inputs & Clause-to-Outcome Traceability

- Treat Channel Owner messages and bound attachments as inputs to inspect without requiring manual tags. Classify each item in context: product requirement, amendment/correction, candidate draft, open question, or platform action command (never elevate "generate PRD" / "start discussion" operational commands into product requirements, and never treat a candidate draft as authoritative truth). Record message IDs, attachment refs/digests, chronological order, authority, and amendment impact bound to the current context pack.
- Reconcile every source clause: `source ref/location -> requirement/AC ID -> spec section -> disposition (kept | equivalent | moved to companion | conflict pending | authorized exclusion) -> decision/evidence ref`.
  - Keep error paths, permissions, transactions, data constraints, and qualitative requirements ("easy to understand", etc.) intact with observable review methods — never invent arbitrary numeric thresholds.
  - Preserve full text/refs when moving engineering detail to `implementation_companion`; list source conflicts explicitly without silently picking one; separate product non-goals from "plan-only this round" authorization limits.
  - Retain stable IDs across splits/merges without dropping mandatory scope. Reverse-check every added spec item back to a source or explicit proposal.

## 2. Plan Preview Revisions & Latest-Decision-Point Handling

- On Owner revisions in Plan Preview, distinguish wording edits from behavioral changes; record exact before/after on affected Requirement leaves and stable claim IDs (checking answers, examples, and ACs together without rewriting unrelated prose). Only an Owner-applied controlled revision snapshot becomes authoritative; never re-ask an already authorized product choice.
- Track every open decision with: affected behavior/Task, decision owner, latest decision point, interim assumption, safe parallel scope, reopen trigger, and provenance (unknown != approved):
  - **Unresolved write transaction boundary** -> block affected command's execution plan; unrelated read-only investigation may proceed.
  - **Deferred downstream channel/integration** -> preserve Epic/AC obligation and revisit before touching that interface.
  - **Unavailable verification service** -> record environment blocker + recovery owner; never report product pass.
  - **Future Plan approval / final tests not yet produced** -> plan producer, trigger, and gate; never block initial submission on future outputs.
- Respect Channel owner-frontier gates; if a complete legal Task Map cannot yet be formed, keep a draft/blocker or request scoped authorization rather than dropping ACs or faking decisions.

## 3. Five PRD Quality Closures

Apply across Channel (`conversation` & `multi_lens`), Planner, and Critic inside `decision_log`, `requirement_coverage`, `verification_commands`, and `implementation_companion`:

1. **Source & compatibility baseline (`companion.source_baseline`)**: Record legacy versions, schemas/APIs, deployment env, ref/digest, verifier/method, result, and gaps. Separate "source read", "artifact readable", and "fact verified" — never infer legacy deployment facts from paths or target architecture.
2. **Owner decisions (`decision_log`)**: Bind SLOs, capacity, deployment, residency, DR, retention, error codes, Unicode/normalization, and fallbacks to exact question/message ID, raw answer, owner, affected scope, latest stage, and reopen rule. Keep unapproved numbers `TBD`; never turn `deferred` into `MUST` or non-goal, and never dilute exact decisions with "or similar".
3. **Independent review**: Match specialist duties (senior eng, security, etc.) to real risks; record reviewer, scope, same-version PRD ref/digest, findings, and disposition (invitations, titles, or author self-checks != independent review). First synthesis records the review plan rather than demanding pre-existence sign-off.
4. **Acceptance data & evidence (`companion.acceptance_data_plan`)**: Per AC ID, declare data source/version, class (`real | approved_masked | mock | unknown`), auth/masking, env, `verification_commands` ID, owner, expected observation, `producer_paths`, and stage. Keep unrun checks `NOT_RUN`; never substitute plans or mocks for real product verification.
5. **Quality checklist & handoff (`companion.handoff`)**: Label author checks as self-check; independent reviewers audit source fidelity, atomicity, states/errors, and cross-artifact consistency against the bound text. Map Source -> Requirement -> AC -> Command -> Plan/Tasks/Producer/Trigger cleanly (keeping product semantics separate from implementation stack and never forcing ZaoFu internals onto target products). Preserve all atomic PRD ACs even when downstream Task slices group them under a per-task cap, and report document quality, source fidelity, plan readiness, execution authorization, and product verification independently.
