---
name: zf-cr
description: "Review ZaoFu code, diffs or architecture for regressions, state ownership and readiness. Read-only. Use for a review, not implementation."
---

# ZaoFu code review

Read the checkout's AGENTS.md and applicable path rules. Establish the target revision,
user goal and review scope. Report in Chinese by default.

Stay read-only. Do not write files, caches or lockfiles, emit events, start services,
archive tasks, commit or edit runtime state. Use read-only searches and side-effect-free
in-memory checks with bytecode and caches disabled. Report verification that would need
writes, network access or external effects unless authorized and isolated. Only delegate
if explicitly requested.

- **Scoped** — follow the requested diff, function or failure to callers, shared contracts
  and tests. Stop once the evidence chain closes.
- **Architecture** — for general codebase review, use the [architecture checklist](references/architecture.md).
  Map the system and prioritize high-risk boundaries. State actual coverage.
- **Full** — for an explicit comprehensive review or refactor plan, also use the
  [full review procedure](references/full-review.md). Audit coverage and address gaps.

Use current entry points, owners and tests. Start with targeted searches and
`git log -20 -- <target>`. Check `docs/design/00-index.md` and
`docs/design/142-layered-runtime-authority-and-orchestration-modes.md` if present.
In exports, consult `docs/manual/quickstart.md` and `docs/manual/architecture.md` and report
missing context. Missing local documents alone are not defects. Remember that
doc 44 is only a historical scoring snapshot.

Trace configuration from `zf.yaml` and resolve `project.state_dir`. Check deterministic
kernel ownership, the single task `contract`, completion evidence, replay and controlled
actions. Agent advice cannot mutate state. Distinguish the append-only event ledger,
canonical stores, required atomic artifacts and sidecars, and rebuildable projections.
Follow callers across Web and integration boundaries, checking authorization and failure paths.

Report new findings in severity order. For each, give file and line, trigger, reachable
branch, observable impact and verification. Check environment assumptions such as paths,
symlinks and dependency versions. Distinguish confirmed, inferred, uncovered and deferred
issues. Identify tests actually run. If none are confirmed, state the reviewed scope and gaps.

Only inspect external runtime evidence for an explicitly supplied `ZF_VALIDATION_PROJECT`.
Use the [resolver](scripts/validation_paths.py) in the current Python environment with
`python <skill-directory>/scripts/validation_paths.py "$ZF_VALIDATION_PROJECT"`.
Read bounded relevant evidence and redact sensitive data. Report missing configuration.
Never infer another project's state location from the current environment.

For command-only requests, check local `codex exec --help`, retain provider configuration
and use ephemeral read-only execution with approval never. Do not launch the review.
