# Candidate, Host Evidence & Recovery Verification Rules

## Adopted References & Parallel Candidate Testing

- Verify adopted references on the frozen candidate with matching role, entry point, starting state, and negative/permission checks; attribute unverified reference claims to their sources.
- On resumed sessions, recover missing required pages via `--required --resume` and consult work records before rereading forgotten clauses.
- Run frozen parallel commands (e.g. `pytest -n 2`) with isolated ports, DBs, and evidence dirs; never average peaks across groups.
- For shared host evidence (`candidate-host-execution`), inspect source operation, candidate SHA, Plan generation, command, and output/media attachments; cite only `host_execution_receipt_ids` actually read and hand missing receipts/paths back to the evidence owner.

## Historical Evidence, Media Gaps & Contract Conflicts

- Locate predecessor RED/GREEN evidence via `artifact handoff-evidence --event` (`previous_operation` / `--source-operation`) without mutating code or reusing stale credentials.
- On exit-0 missing media, compare frozen `producer_paths`, executed script, evidence root, and media index to distinguish a Plan-port path bug (`plan_ports:<name>`) from a collector failure (do not blindly rerun identical commands).
- On algorithm/order/representation retries, run a contract-covered distinguishing input and bind `candidate_recovery_obligations` (`recovery_obligation_results`) to real `{ref, sha256}` evidence. Settle host `unknown` (`original_start_event_id`) with concrete effect or current-target facts.

## Reader Semantic Progress & Work Records (WRC)

- Publish bounded progress via `artifact recover` -> `work_record_publish` (`completed_actions`, `pending`, `next_step`, `evidence_files: []`, optional `report_draft`) after required reads and check sets; reuse via `work_record_read` / `predecessor_work_record_read`.
- `historical_missing=0` or `context_recovery` proves prior delivery, not current comprehension — reread only specific forgotten sources rather than looping blindly.
