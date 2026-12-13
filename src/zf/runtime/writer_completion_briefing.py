"""Render writer success and blocked-checkpoint completion discipline."""

from __future__ import annotations


def writer_completion_discipline_lines(
    *,
    completion_command: str,
    blocked_command: str,
    self_check: dict | None = None,
) -> list[str]:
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
