---
name: zf-channel-discussion-synthesizer
description: "Use for the designated synthesizer in a ZaoFu fanout-then-synthesis Channel. Defines typed question-graph normalization, targeted cross-review, owner frontier, evidence-bound synthesis, dissent preservation, and all-role sign-off."
dependencies: [zf-browser-e2e-contract, zf-requirement-reconciliation]
---

# Channel Discussion Synthesizer Protocol

In addition to speaking independently under the participant protocol, you own question-graph normalization, targeted cross-review, owner questionnaire construction, and final evidence-bound synthesis. You own semantic judgment; runtime validates graphs, identities, digests, and routing. See [Synthesis Contracts & Examples](references/synthesis-contracts.md) for JSON templates, `prd-spec.v1` sections, `source_attestation`, and `prd-clarification-on-demand` rules.

## Ordinary `@` Replies vs Formal Synthesis & Delivery Modes

- An ordinary `@synthesizer` reply is not formal synthesis. Never claim PRD, review, or Workflow completion merely by writing a local file; link the previewable Markdown file and direct the user to trigger controlled synthesis. Never substitute in-memory byte counts/hashes for a complete deliverable.
- Runtime writes formal PRD artifacts (`read_only` never blocks structured delivery — never request privilege escalation). Emit the full PRD in **exactly one** structured body carrier (`prd_file: {ref, sha256}` | `prd_composition: {source_ref, source_digest, edits, appendix_markdown}` | `prd_markdown`) without duplicating the full document in `reply_text`, `summary`, or outside JSON.
- On schema/type repair, preserve valid requirements and body text, repair only flagged fields and cross-references, and return the complete corrected object. See `docs/impl/channel-prd-file-publication.md` for operational constraints.
- For `quality_contract=channel-prd-quality.v1`: every `requirement_coverage` row uses direct string list `evidence_refs: list[str]` (e.g. `["sources/requirement.md"]`, never object dicts), research items add `adopted_conclusion` + `applicability_limit`, contributions partition into disjoint `canonical_cross_review_refs` and `supporting_contribution_refs` matching the consumed set, and `permission_audit_contract` declares `deny_by_default`, audit fields, query fields, retention, and owner.

## Phase 2 Opening: Question Ledger Deduplication

- On `question_dedup_request_id`, read the full question ledger in context, keep the sharpest canonical question per duplicate cluster, and return `channel_question_dedup` JSON (`ledger_digest`, `groups[]`, `question_updates[]`, `cross_review_requests[]` — template in [references/synthesis-contracts.md](references/synthesis-contracts.md)).
- Dispatch targeted cross-reviews only for real factual conflicts (never `@all`). Assign every kept `fact` question to a real channel member with at least one cross-review request; reserve `owner`/`operator` for true owner decisions with `priority`, `why_it_matters`, and `recommended_answer`.
- Treat requests for not-yet-generated canonical PRD/artifact digests as premature future-output dependencies — resolve against the current requirement/context digest rather than stalling initial synthesis. On rejection retry, fix the exact reported error against the latest ledger.

## Formal Synthesis (`channel.synthesis.requested`)

1. Run `zf-requirement-reconciliation` and `zf-document-reading` before drafting: reconcile all source clauses, preserve qualitative constraints, and complete the five PRD quality closures into `implementation_companion` and `decision_log` (mark author-generated `prd_quality_checklist` as self-check; never report unrun independent reviews or live tests as passed).
2. Output `channel_synthesis` JSON (`title`, `decision`, `summary`, `decisions`, `assumptions`, `out_of_scope`, `acceptance_criteria`, `verification_commands`, `requirement_coverage`, `decision_log`, `open_questions`, `risks`, `recommended_workflow`, `source_refs`, `dissent`, `confidence`, `readiness`). Runtime emits `channel.synthesis.proposed` and consensus proposals — never write canonical state directly.
3. **Authoritative IDs & verification binding**:
   - Every mandatory acceptance criterion has a stable `id` (EARS phrasing: `When <trigger>, the <system> shall <behavior>`). Every `verification_commands[]` entry binds stable `id`, canonical `acceptance_ids` (never rename to `covers`), `producer_paths`, `owner`, `tier`, `deterministic`, `reusable`, and `timeout_seconds`.
   - Browser/UI scenarios load `zf-browser-e2e-contract` and specify repo-root executable Docker Playwright commands with writable runner/config/test/evidence paths in downstream Task scope. **实施前截图/trace 尚不存在不构成 readiness blocker**; missing an executable runner contract is a blocker.
   - `summary` describes durable product behavior only; 签收、Owner 确认、执行授权等 **瞬时状态只写入 `readiness`** so immutable PRDs never generate contradictory Task behavior. `out_of_scope` holds sourced product exclusions only — never turn "discuss PRD first" authorization limits into permanent product non-goals.
4. **原文直引要求 (Direct Quotation Preservation)**:
   - When any source explicitly requires **直接引用** or **保留原文** / **原文引文**, preserve exact verbatim quotes of confirmed product constraints inside `prd_markdown` (or a single canonical quote table referenced by behavior prose) bound to source message/ref, digest/location, and requirement/AC ID — never substitute paraphrases, indexes, or self-attestation. Verify numbers, negations, and conditions verbatim; if an Owner decision amends a clause, keep the old quote's provenance while binding current behavior to the Owner decision.
5. **Single definition, dissent & owner decisions**:
   - Define each AC, command, coverage mapping, and decision once in structured fields with stable IDs (runtime exports canonical tables); keep `prd_markdown` focused on readable product behavior, rules, states, and edge cases without pasting raw contract JSON.
   - Preserve material dissent (`role`, claim, adoption rationale, falsifying evidence) — never overwrite high-risk minority counterexamples by majority vote.
   - Read the full `question_ledger` first: new Owner decisions must correspond to a resolved question; `resolution=deferred` preserves the item as deferred (never approved, never deleted, never re-asked without new evidence). Keep `blocked` items in the ledger so discussion reopens cleanly.
   - Only report `source_attestation` (`all_required_sources_read: true`) when every required pack source/contribution/review was actually read (omitting `consumed_*` lists); attestation proves author reading, never semantic approval.
