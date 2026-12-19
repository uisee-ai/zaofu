---
name: zf-harness-evidence-collection
description: "Use when comparing product workflows or collecting ZaoFu gate, test, review, or judge evidence that must be machine-routable and auditable."
---

# ZaoFu Harness Evidence Collection

> Absorbs `zf-transcript-evidence-package`.

Collect machine-routable, reproducible evidence without writing `events.jsonl`, `kanban.json`, `session.yaml`, `feature_list.json`, or `role_sessions.yaml` directly.

## Cross-product comparisons

Replay the same intent and starting state per product. Cover first delivery, iteration, bug reproduction and team handoff when relevant. Record version, checkout, user action, visible result, persisted effect, recovery after refresh and a negative case. Separate installed-app interaction, fixture-backed UI, source inspection and proposals. Link each gap to the selected project's entry point and a reproducible acceptance check. Report missing access or evidence explicitly. A screenshot cannot prove a branch switch, write or provider call.

## Required Fields & Shape

Follow the assigned output contract. In a discussion report observable facts, source and limitations without inventing dispatch IDs. For a dispatched gate collect commands and exit codes:
- Identifiers: `task_id` / `feature_id`, `role`, `instance_id`, suspected `owner` on rework, and verification `tier` when configured.
- Output shape: `evidence` (structured kv), `checks` (`command`, `exit_code`/`passed`, optional `tier`), concise `summary`, string `artifact_refs` paths (not manifest objects; publish complex objects via `artifact.manifest.published`), `evidence_refs` (paths/event IDs), and `risks` (skipped checks + impact). Missing required fields must fail/report gap, never approve.

## Complete Tool Output Delivery & WRC

- Before parallel/batch reads, verify output token limits across inner tool, wrapper (`max_output_tokens`), and wait calls. Check truncation markers and cursor pagination (`next_cursor`); `exit 0` or saved background logs do not substitute for delivered content — re-read missing slices via controlled bounded selectors before claiming complete read.
- For optional non-terminal checkpoints (WRC), read [Work Record Body & Attachments](references/work-record.md). Current briefing/result profiles take precedence; valid existing event/ref proofs satisfy contracts directly without wrapping in WRC.

## Bounded Transcript Packaging (Do Not Treat As Runtime Truth)

When packaging diagnostics/transcripts (role logs, Channel, hook or tmux probes):
- Keep concise redacted excerpts/digests — never dump full raw transcripts by default or expose secrets/keys (`[REDACTED_SECRET]`; unredactable segments marked `blocked_sensitive` and omitted).
- Reuse the standard `evidence` / `checks` / `artifact_refs` / `evidence_refs` envelope (do **not** mint unvalidated `zf.transcript_evidence_package.v1` envelopes). Skill-owned metadata keys inside `evidence`: `source_kind` (`provider_session|channel|tmux_probe|hook`), `source_ref`, `time_range`, `redaction_status`, `do_not_treat_as_truth: true`, `excerpt_refs`, `observed_actions`. Use `zf-harness-verification-checklist` when turning observations into verified PASS/FAIL claims.
