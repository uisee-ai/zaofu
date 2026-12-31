"""Render writer success and blocked-checkpoint completion discipline."""

from __future__ import annotations


def writer_completion_discipline_lines(
    *,
    completion_command: str,
    blocked_command: str,
    contract=None,
    self_check: dict | None = None,
) -> list[str]:
    if contract and self_check and completion_command == blocked_command and " result submit " in completion_command:
        from zf.runtime.writer_delivery_plan import delivery_plan
        try:
            specs, criteria = delivery_plan(contract, self_check)
        except ValueError:
            pass  # Complex contracts keep the original result scratch instructions.
        else:
            import shlex

            args = shlex.split(completion_command)
            pos = args.index("result")
            if args[pos:pos + 2] == ["result", "submit"] and args[-1] == "--scratch":
                argv = [*args[:pos], "result", "deliver", *args[pos + 2:-1]]
                for spec in specs:
                    argv.extend(["--command", spec["command"]])
                for key in criteria:
                    argv.extend(["--accept", key])
                if len(shlex.join(argv)) < 1024:
                    return [
                        "## Completion discipline (candidate integration depends on it)",
                        "After required reads and a focused reproduction, commit ONLY the task files in allowed_paths "
                        "with explicit Git pathspecs. Review the diff, command scope and every acceptance claim.",
                        "Preferred for a complete fix: from the clean assigned root run the command below once. "
                        "Replace SUMMARY with your conclusion. Use --accept only for criteria you affirm. "
                        "It runs the listed checks at HEAD, saves receipts and submits for independent Verify. "
                        "No scratch edits, event searches or second submission are needed when admitted.",
                        "```bash", shlex.join(argv) + " --summary 'SUMMARY' --submit", "```",
                        "If unsupported, blocked or any claim is uncertain, use the signed scratch rules above. "
                        "For a blocker preserve useful in-scope work in a clean checkpoint commit; no empty commit. "
                        "Never report success for a failed check. Submit the completed scratch only via:",
                        "```bash", completion_command, "```", "",
                    ]
    local, later = [], []
    for row in (self_check or {}).get("acceptance_results", []):
        if row["status"] == "blocked":
            later.append(row["acceptance_id"])
        elif row["command_receipt_ids"]:
            local.append(f"   Local receipt IDs for {row['acceptance_id']}: "
                         + ", ".join(row["command_receipt_ids"]))
    return [
        "## Completion discipline (candidate integration depends on it)",
        "1. Commit all task-owned `files_touched` with explicit pathspecs (`git add -- <path>...`). "
        "Never stage runtime output. Materialized runtime files include `.claude/` and `.zf-setup.done`. "
        "For this task never use `git add -A`, `git add .`, or `git commit -a`.",
        "2. Report the current branch HEAD as `source_commit`. Do not edit or commit after dev.build.done.",
        "3. Stay inside `allowed_paths` and leave other slices untouched.",
        "4. Keep the supplied fanout_id, run_id and child_id. A retry needs the same canonical "
        "contract revision and task-map generation to adopt earlier work.",
        "5. Fill `impl_self_check` for each mandatory AC at HEAD. Attach durable evidence for every "
        "local pass. Run all listed IDs including `task_verify`, even for identical commands. "
        "Verify runs independently after handoff. Never wait for or claim a future Reader, human or Judge result.",
        *local,
        *(["   Keep blocked for later verification: " + ", ".join(later)] if later else []),
        "6. If the contract is blocked after producing useful task-owned changes, "
        "preserve them before `dev.blocked`: first remove generated runtime/cache "
        "files, verify every remaining dirty path is inside `allowed_paths`, stage "
        "only those paths with explicit pathspecs, and create a checkpoint commit. "
        "Record which focused checks passed and which mandatory gate blocked. This "
        "checkpoint is continuation evidence only; it is not `dev.build.done` and "
        "must not be described as candidate-ready.",
        "7. After the blocked checkpoint commit, do not edit or commit again before "
        "submitting `dev.blocked`. The kernel captures that exact HEAD, branch, and "
        "cleanliness for the semantic-replan continuation. If no useful task-owned "
        "change exists, submit the blocker without creating an empty commit.",
        "",
        "When finished, update `<HEAD commit>` and `files_touched`, then emit "
        "dev.build.done with the runtime state dir explicitly:",
        "```bash",
        completion_command,
        "```",
        "",
        "If the contract cannot be satisfied inside `allowed_paths`, do not search "
        "runtime source or emit success. Fill the blocker evidence in the signed "
        "result scratch, then submit:",
        "```bash",
        blocked_command,
        "```",
        "",
    ]


__all__ = ["writer_completion_discipline_lines"]
