# Candidate, Host Evidence & Recovery Verification Rules

Detailed verification guidance moved out of `SKILL.md` for progressive loading.

## Adopted References & Parallel Candidate Testing

- When verifying against an adopted reference, check the frozen candidate with
  matching role, entry point, starting state, and negative/permission checks;
  attribute unverified reference claims to their sources.
- On resumed sessions, recover missing required pages via `--required --resume`
  and check work records before re-reading forgotten clauses.
- Execute frozen parallel commands (e.g., `pytest -n 2`) with isolated resources
  (ports, DBs, evidence dirs); never average peaks across separate execution groups.
- For shared host evidence (`candidate-host-execution`), inspect source operation,
  candidate SHA, Plan generation, command, and output/media attachments; cite only
  `host_execution_receipt_ids` actually read. If attachments/receipts are missing,
  hand the exact gap (AC, command, SHA, missing paths) to the evidence owner.

## Historical Evidence, Media Gaps & Contract Conflicts

- Historical process RED/GREEN may live in predecessor handoffs; locate via
  `artifact handoff-evidence --event` (`previous_operation` / `--source-operation`)
  without tampering with code or borrowing old credentials.
- If a command ran but required media is missing, compare frozen `producer_paths`,
  executed script, evidence root, and media index to distinguish a Plan-port path
  bug (`plan_ports:<name>`) from a collector failure (never blindly rerun identical
  commands on exit 0).
- On retry changing algorithm/order/representation, derive and run a distinguishing
  input covered by the original contract. Keep `candidate_recovery_obligations`
  (`recovery_obligation_results`) bound to real `{ref, sha256}` evidence.
- A host `unknown` with `original_start_event_id` requires settling the exact effect
  or independent current-target facts — never rewrite the unknown or substitute RM advice.

## Reader Semantic Progress & Work Records (WRC)

- Publish bounded semantic progress via `artifact recover` → `work_record_publish`
  (`completed_actions`, `pending`, `next_step`, `evidence_files: []`, optional
  `report_draft`) after required reads and check sets; reuse idempotently across
  resumes (`work_record_read`, `predecessor_work_record_read`).
- `historical_missing=0` or `context_recovery` proves prior delivery, not current
  comprehension; identify and reread specific forgotten sources rather than blindly
  rereading everything or turning checkpoints into endless status loops.
