# Evidence for Candidate Reader's Independent Command Execution

Verify the commands, environment, and candidate SHA against this attempt's `contract`, `target`, and input index. When the contract permits local execution and no applicable shared receipt exists, use `probe_receipts` to register the probes actually run in this round. `reusable: false` constrains reuse; it does not imply that `candidate-host-execution` is required. When the contract explicitly specifies a host, container, or medium, collect evidence through the authorized entry point specified in the briefing.

1. In Reader's authorized working directory, use `git rev-parse HEAD` to verify the frozen SHA. Independently execute each original contract command, preserving the actual working directory, native invocation ID, exit code, and output. Codex's JavaScript adapter can pass through the complete result in the form below; `command` and `candidateCwd` come from this contract and the actual working directory, respectively.

   ```javascript
   const result = await tools.exec_command({cmd: command, workdir: candidateCwd});
   text(result);
   ```

If a command is still running, follow the returned session ID until the process exits, preserving the actual output chunks and final result. If output is too long, save the complete output through an entry point allowed by the contract. Passing only `result.output` loses the exit code. Completion of the outer call, OK in test output, or the author's account cannot establish the inner process's state.

2. Use the briefing's CLI and state dir to locate this execution path's PostToolUse events. The following read-only commands allow role and ID substitution.

   ```text
   zf events --actor <role-instance> --type codex.hook.post_tool_use --last 20 --index --json --state-dir <state-dir>
   zf events --id <hook-event-id> --json --state-dir <state-dir>
   zf events --id <dispatch-event-id> --json --state-dir <state-dir>
   ```

The current index filters by actor and type and may include other attempts by the same role. Verify that the hook's `causation_id` points to this dispatch, and compare the dispatch's `operation_id`, `attempt_id`, target, and command working directory. Also check the session, turn, and native call ID when available. `task_id` may be empty. Read the selected event's inline output, or follow the authorized `refs.raw_output` to verify the content and digest. If the hook lacks an exit code, use the matching native completion result accessible under the current authorization. An index summary cannot serve as output. The current query has no parameters for filtering directly by operation/attempt. `artifact handoff-evidence` is only for a previously bound handoff.

3. Fill in the frozen `command_id`, `command`, `command_digest`, and `target_commit` individually. `exit_code` comes from the process completion result. `evidence_refs` references command events actually retrieved and verified, authorized native completion records, or other persistent evidence accepted by the current contract. In `requirement_results`, explain which assertions the output actually proves. Include only genuine, retrievable references; a native call ID alone does not automatically qualify as a submittable reference. Leave `host_execution_receipt_ids` empty for independent probes. The reader's work log may retain evidence locations but cannot replace native execution facts.

When stdout and stderr have separate assertions, distinguish the evidence for each. If a frozen test captures the two streams separately and asserts their contents, reference the receipt and output summary showing that the test actually ran and passed on this target, and identify the test name and corresponding assertions. That summary is part of the test receipt. When an assertion requires a stream's raw bytes, use a contract-permitted probe that captures streams separately or a separate artifact, and reference that stream's locator and a digest computed from its raw bytes. Combined logs cannot prove the bytes of stderr alone; even when stderr is expected to be empty, do not pair a combined-log reference with an empty-string digest. Without authorized evidence that separates the streams, leave raw-stream claims unknown and list separately the behavior already proven by tests.

If a required exit code or auditable output is missing, first check the binding records authorized for the current scope. If it is still missing and the command can be safely rerun, rerun only that command and capture everything required; otherwise, report the specific evidence gap and who is responsible for collecting it.
