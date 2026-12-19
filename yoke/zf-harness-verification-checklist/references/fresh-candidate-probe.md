# Evidence for Candidate Reader's Independent Command Execution

Verify commands, environment, and candidate SHA against the attempt's `contract`, `target`, and input index. When local execution is permitted and no reusable receipt applies, register executed checks in `probe_receipts` (`reusable: false` forbids cache reuse; it does not by itself mandate `candidate-host-execution`).

1. Confirm `git rev-parse HEAD` matches the frozen SHA in the authorized workdir, then execute each original contract command verbatim, preserving cwd, native call ID, exit code, and full output (follow async session IDs until exit; outer wrapper completion or "OK" text alone never proves exit code 0):

   ```javascript
   const result = await tools.exec_command({cmd: command, workdir: candidateCwd});
   text(result);
   ```

2. Locate this attempt's PostToolUse hook and dispatch events via the briefing's CLI and state dir:

   ```text
   zf events --actor <role-instance> --type codex.hook.post_tool_use --last 20 --index --json --state-dir <state-dir>
   zf events --id <hook-event-id> --json --state-dir <state-dir>
   zf events --id <dispatch-event-id> --json --state-dir <state-dir>
   ```

   Verify `causation_id` matches the current dispatch (`operation_id`, `attempt_id`, target, cwd; `task_id` may be empty) and read inline output or `refs.raw_output` (index rows are not output). If the hook omits `exit_code`, pair with the authorized native completion result.

3. Populate frozen `command_id`, `command`, `command_digest`, `target_commit`, `exit_code`, and genuine retrievable `evidence_refs` (leave `host_execution_receipt_ids` empty for independent probes). When raw stdout vs stderr bytes are asserted separately, capture streams separately rather than pairing a combined log with an empty-string digest; report missing/unrunnable evidence as an explicit gap instead of guessing.
