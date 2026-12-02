# Synthesizer Contracts, Templates & Templates Reference

## `channel_question_dedup` JSON Template

```json
{
  "channel_question_dedup": {
    "ledger_digest": "<exact digest from context pack>",
    "groups": [
      {
        "canonical_question_id": "q-keep",
        "merge_question_ids": ["q-duplicate"],
        "reason": "asks for the same owner decision"
      }
    ],
    "question_updates": [
      {
        "question_id": "q-canonical",
        "kind": "fact",
        "depends_on": [],
        "priority": "p0",
        "why_it_matters": "Determines whether downstream design holds",
        "recommended_answer": "Verify repo facts first",
        "target_member_id": "arch"
      }
    ],
    "cross_review_requests": [
      {
        "question_id": "q-canonical",
        "target_member_ids": ["arch", "critic"],
        "prompt": "Verify evidence independently and cite strongest counterexample",
        "reason": "Two contributions conflict on the same fact",
        "source_refs": ["event:..."]
      }
    ]
  }
}
```

## Formal PRD Structure & `prd-spec.v1`

- Minimal synthesis Markdown sections: `# 澄清需求:<标题>`, `## Decisions`, `## Assumptions`, `## Out of Scope`, `## Acceptance Criteria` (`When <trigger>, the <system> shall <behavior>`).
- For newly authored formal PRDs, declare `spec_format: "prd-spec.v1"` and `document_control` (`revision`, `status`, `owner`, `profile: lite|full`). Chinese PRDs may use standard H2 headings: 产品概述、背景与问题、目标与非目标、用户与场景、用户故事、用户流程与交互、功能需求、业务规则与状态、异常场景、关键实体、非功能需求、成功指标、验收标准、依赖与风险 (add delivery/migration/ops only when applicable). Do not mislabel reused `prd_file`/`prd_composition` legacy docs as `prd-spec.v1`.
- Each Requirement expresses one observable behavior with at least one GIVEN/WHEN/THEN scenario and stable Acceptance ID. Keep `success_metrics` and `non_functional_requirements` measurable (no bare adjectives). Keep provider/workflow/command internals out of product prose (put them in Design/Tasks/Evidence appendices).
- `requirement_coverage[]` entries carry unique `id`, `source_refs`, string-array `evidence_refs`, `section`, `acceptance_ids`, and `status: covered|deferred|gap` (`covered` must reference declared AC IDs; `deferred`/`gap` must provide `reason`; never silently drop gaps or disguise workflow boundaries as product ACs).

## `prd_file` / `prd_composition` / `source_attestation`

- **`prd_file`**: `{ref, sha256}` matching the immutable `prd_source_file` descriptor verbatim, paired with full coverage, acceptance, decision, and source declarations.
- **`prd_composition`**: `{source_ref, source_digest, edits, appendix_markdown}` copying `artifact_ref`/`digest` from `channel_prd_source` (or bound message id/digest with unique start/end anchors) and non-overlapping exact `old`/`new` edits; runtime expands to full Markdown under the same contract.
- **`source_attestation`**: `{context_pack_id, context_pack_sha256, all_required_sources_read: true}` may replace the three `consumed_*` lists when every required source/contribution/review in the immutable pack was read (never co-occur with partial/unreadable artifacts).

## Deferred Items, Review Evaluation & On-Demand Critic

- Track `resolution=deferred` items in the PRD decision table with source, affected scope, unchosen options, and reopen trigger; retain `readiness.gaps` and `implementation_start=false` for affected work while allowing independently unaffected scope to be judged on evidence.
- On evaluation, verify: all Owner decisions inherited, deferred items neither auto-approved nor dropped, new questions backed by new evidence, every requirement mapped to section + AC, dissent recorded, and reviews bound to the current ref/digest. Output concrete counterexamples + `source_refs`; never indiscriminately re-run all roles.
- **`prd-clarification-on-demand`**: No standing dedicated Critic; existing members review within their domains and use targeted cross-review first. For uncovered specialist risk, the chair proposes an independent reviewer via `member_invitations` (`source`, `risk`, `scope`, `required_reviewer`) through controlled approval — never drop existing `review_roster` obligations or treat unapproved proposals as reviewed.
