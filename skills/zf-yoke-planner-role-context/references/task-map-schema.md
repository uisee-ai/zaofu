# Task Map Success Payload & Complete JSON Schema

## Success Payload

Emit the required refs at the top level of the event payload. It is acceptable
to duplicate them inside `report`, but top-level fields are the dispatch
contract.

Identity fields (`pdd_id`, `feature_id`, `workflow_run_id`) are runtime bindings,
not product names. Copy them only from the current pinned briefing/context;
never invent a product slug or copy a previous candidate's conflicting identity.
If an optional identity is not supplied, omit it. Keep product names in titles
or descriptions. Before submission, compare identity fields in the serialized
Task Map, result, and source metadata with the current binding; a human-readable
Plan cannot override a mismatch. Do not rewrite an admitted artifact in place:
publish a new candidate through the normal result submission path.

```json
{
  "fanout_id": "<fanout id>",
  "stage_id": "<stage id>",
  "child_id": "<role or synth>",
  "status": "completed",
  "summary": "<one-line plan result>",
  "pdd_id": "<current pinned pdd_id; omit if not supplied>",
  "feature_id": "<current pinned feature_id; omit if not supplied>",
  "plan_artifact_ref": "docs/plans/example-plan.md",
  "task_map_ref": "artifacts/plan/task_map.json",
  "source_index_ref": "artifacts/plan/source_index.json",
  "artifact_refs": [
    "docs/plans/example-plan.md",
    "artifacts/plan/task_map.json"
  ],
  "evidence_refs": [
    "artifacts/plan/source_index.json"
  ],
  "report": {
    "child_id": "synth",
    "status": "passed",
    "summary": "<same outcome>",
    "findings": [],
    "recommendation": "approve"
  }
}
```

## Task Map Shape

`task_map.json` must contain dispatchable tasks:

```json
{
  "schema_version": "task-map.v1",
  "pdd_id": "<current pinned pdd_id; omit if not supplied>",
  "feature_id": "<current pinned feature_id; omit if not supplied>",
  "target_root": "<repo-relative product root, when the workflow has one>",
  "shared_conventions": {
    "test_path_prefix": "<repo-relative test prefix, e.g. app/tests/>",
    "package_root": "<repo-relative package/workdir root, e.g. app>",
    "packaging_file": "<repo-relative scaffold file, e.g. app/pyproject.toml>"
  },
  "source_refs": {
    "plan_artifact_ref": "docs/plans/example-plan.md",
    "source_index_ref": "artifacts/plan/source_index.json"
  },
  "tasks": [
    {
      "task_id": "PDD-CORE-001",
      "title": "Implement one vertical slice",
      "summary": "Concrete behavior and scope.",
      "owner_role": "dev-core",
      "skills_required": ["project-domain-skill"],
      "affinity_tag": "core",
      "wave": 1,
      "blocked_by": [],
      "allowed_paths": ["src/example/**", "tests/example/**"],
      "exclusive_files": ["src/example/service.py"],
      "acceptance": ["PDD-CORE-001-AC1: service returns the documented result"],
      "verification": ["uv run pytest tests/example/test_service.py"],
      "source_keys": ["docs/plans/example-plan.md#slice-core"],
      "evidence_contract": {
        "static": "changed file summary",
        "runtime": "pytest output for tests/example/test_service.py",
        "expected_red": false
      }
    }
  ]
}
```

When the workflow changes an existing non-default target, resolve that ref and
write its immutable commit at top-level `target_commit`. This is the writer
checkout baseline. Do not leave the only baseline binding under `metadata`,
inside a source ref, or in markdown prose. Omit `target_commit` only when the
configured default candidate base is intentionally the implementation base.

Every task must be small enough for one focused worker, have explicit ownership,
list dispatch-safe paths, and include verification evidence. If a task touches
workspace scaffolding such as `package.json`, `pyproject.toml`, `setup.py`,
`setup.cfg`, `tsconfig.json`, lockfiles, or root build config, it must own
those paths explicitly. For greenfield products under a subdirectory, treat that
subdirectory's package scaffold (for example `app/pyproject.toml`) as the
project scaffold owner and list it in both `allowed_paths` and
`shared_conventions.packaging_file`.

`skills_required` is the Planner-owned, machine-readable method contract for a
Task. When the effective role/skill inventory names a project or domain skill
that the Task must use, copy that exact registered skill name into this list.
Use a JSON list of unique, non-empty strings. Do not encode skills only in
`owner_role`, prose, markdown, or `affinity_tag`, and do not invent an
unregistered skill from the Task title. Omit the field when no task-specific
skill is required. The Kernel validates and preserves this declaration through
canonical Task materialization and replan; it does not infer semantic skills.

Every path in `exclusive_files` has exactly one owner across the entire Task
Map. A dependency edge, later wave, or serialized execution does not permit a
second exclusive owner. If two planned changes need the same file, combine
them under one owner task (often assembly) or keep a truly read-only/shared
path out of `exclusive_files` and describe that boundary explicitly.

Writer `allowed_paths` are exclusive writable capabilities, not a read
manifest, and must not overlap across tasks, including tasks separated by
dependency edges or waves. When two proposed tasks both need to change one
integration file, combine them under one task or assign that file to one
integration owner and keep the other task's work independent. Do not add a
sibling-owned file to another task's `allowed_paths` merely because its tests
read that file; plan-wide verification may read sibling-owned paths without
copying them into the current task. Pre-submit validation applies the same path
ownership evaluator as writer fanout admission and reports
`writer_fanout_task_map_invalid` before submission.

Do not make a scaffold task own or verify a placeholder file (`.gitkeep`,
`.keep`, `.placeholder`) below a subtree owned by another task such as
`app/static/**`. The admission layer delegates that placeholder to the subtree
owner to avoid overlapping writers. Therefore the scaffold task must not cite
the delegated file in its acceptance criteria or verification commands. Usually
the correct plan is to omit the placeholder entirely because the subtree owner
will create real files; if the placeholder is itself a required deliverable,
assign it and its acceptance check to that same subtree owner.

When declaring evidence files, specify the actual production phase, writer, writable paths, and downstream consumption method.
Logs, results, screenshots, and state snapshots that the current slice requires on disk must also stay within that writer's authorized paths;
`evidence_contract` declares obligations only and does not automatically grant path permissions. Do not assign a shared evidence
root to all tasks; partition non-overlapping scopes by task/phase. Independent Verify runtime reports must use existing controlled
result/artifact entry points, without expanding permissions on product source code. Assign explicit responsibility and trigger conditions for evidence from future phases.
If existing contracts conflict, submit a minimal controlled amendment that preserves AC, commands, and final acceptance; do not make evidence
optional or let workers bypass write restrictions by omitting Git commits or switching tools.

`evidence_contract` must be a JSON object (dict), never a list. The kernel
contract layer only accepts dict values — `contract.update` ignores a non-dict
`evidence_contract`, the minting path replaces a non-dict with `{}`, and the
discriminator consumes dict keys such as `expected_red` — so a list here is
silently dropped.

When using structured `validation.commands[]`, every command needs a stable
`id`, executable `command`, linked `acceptance_ids`, `owner`, `tier`,
`deterministic`, `reusable`, and `timeout_seconds`. Use only the canonical
task-map tier vocabulary:

- `static` for setup, dependency install, lint, typecheck, and build checks;
- `runtime` for unit, contract, integration, and non-browser behavior checks;
- `e2e` for browser/application end-to-end checks;
- `manual_evidence` only when an acceptance clause genuinely requires a human
  evidence verdict.

Do not invent a `setup`, `browser`, or `real-e2e` tier. Runtime normalizes a
small compatibility alias set, but unknown tiers fail closed before writer
dispatch.

Each `real_e2e_matrix.rows[].command_id` must resolve to a canonical command
whose tier is `e2e` or `manual_evidence`. Keep `static`/`runtime` commands in
the Test Matrix. If a command actually exercises the built application end to
end, classify it consistently as `e2e` in the registry and all references;
do not merely relabel a unit suite to satisfy this gate.

When the active v4 Task Pipeline profile requires rolling smoke, mark at least
one cheap command per task with JSON boolean `rolling_smoke: true`. The marked
command must be deterministic, reusable, and use the `static` or `runtime`
tier. `rolling_smoke` selects a command from the canonical registry; it is not
a fifth verification tier.

A `reference_only` row, `command_refs`, or `rolling_smoke_command_ids` entry
without an executable `command` in that task does not satisfy this gate. When
a task does not own a suitable acceptance command, define one unique
task-local smoke id (for example `TS-<task>-smoke`) with an executable command,
`acceptance_ids: []`, one producer task, and `rolling_smoke: true`. Do not copy
another task's canonical VC definition merely to satisfy rolling smoke.

**Canonical command identity rule (Refactor R2, 2026-07-29):** downstream
Impl, Candidate, and Verify execute the stored `command` as-is. A Planner must
not prove a rewritten, re-escaped, or merely "equivalent" command and then
attach that result to the canonical command id. Avoid escape-sensitive inline
programs such as nested regular expressions in `node -e` / `python -c`;
put the assertion in a repository test or script owned by the same vertical
slice, then declare the stable test/script command. Before emitting, inspect
the final serialized command string, not an unescaped source-language draft.
For a contract-bound passed Verify result, every mandatory acceptance command
must have an exact-target passing receipt. Preserve the registry's
`command_id`, literal `command`, and `command_digest`, bind it to the exact
`target_commit`, and report `status: passed` plus `exit_code: 0`. A generic
probe or output from a substituted command is supplemental evidence only and
does not satisfy canonical command coverage.

The corresponding Test Matrix has one and only one command registry:
`test_matrix.commands[]`. Repeat each Task Map command there with the same id,
exact command string, and `acceptance_ids`. Do not define a second command
under `test_matrix.tests[]`; other matrix rows reference command ids.

Organize the matrix's scenario descriptions according to [Minimal Complete Scenario Set](references/scenario-economy.md); this applies to both initial planning and
replanning. First cover distinct failure outcomes, boundaries, and verification responsibilities, then merge parameters proven equivalent.
Do not repeat the full AC text for every parameter or substitute counts or short documents for semantic coverage.


Each command id has exactly one producer Task in the immutable Task Map.
Acceptance criteria in any Task may reference that global id directly. Do not
copy the definition into consumer tasks: Product Delivery and Writer
materialize referenced definitions into derived Task Contracts without
changing the Task Map or Plan-port digest.

**Candidate composition monotonicity rule:** every task-contract command runs
again after all task refs are integrated. A focused task command must therefore
remain valid when later tasks add files or tests. Target the exact owned test
file or stable script; do not combine broad test auto-discovery with a name
filter whose behavior depends on which unrelated files happen to exist. Put
candidate-wide discovery commands under `candidate_verify` ownership. Before
emitting, check the command against the planned final file set, not only the
task's pre-integration worktree.

Structured `acceptance_criteria[]` must use one of the four canonical
`verification_owner` values consumed by Task Contract snapshots:

- `impl_self_check` for evidence produced by the implementation attempt;
- `task_verify` for independent task-level test, review, scope, and contract
  checks;
- `candidate_verify` for integrated candidate, assembly, or final judge checks;
- `human` only for an explicitly owner-held decision.

Do not use role labels such as `dev`, `verify`, `review`, `contract`, or
`judge` as `verification_owner`. Runtime retains bounded compatibility aliases
for older plans, but new task maps must emit the canonical values so plan
admission and durable operation preregistration consume the same contract.

For every mandatory acceptance criterion, at least one linked canonical
`validation.commands[]` entry must have an `owner` equal to that criterion's
`verification_owner`. Keep this owner binding identical in the task map,
acceptance matrix, test matrix, and real-E2E matrix. A command owned only by
`candidate_verify` cannot satisfy a criterion owned by `task_verify`, even when
the command text would exercise the same behavior.

Choose the Task Pipeline entry explicitly when a task has no implementation
delta. These are scheduler semantics, not permission to weaken evidence:

- A normal writer task omits `execution_mode` (or uses `standard`) and declares
  non-empty `allowed_paths`; it follows Impl then task Verify.
- A genuinely human-owned gate uses `execution_mode: "external_gate"`, exact
  `required_manual_evidence`, `allowed_paths: []`, and mandatory criteria owned
  by `human` at `manual_evidence` tier. Do not create an implementation task to
  run an interactive command or fabricate the receipt. Bind the task to an
  immutable `continuation_checkpoint` such as `git:<full commit>`.
- A write-free candidate audit uses `execution_mode: "runtime_only"` (the
  scheduler normalizes it to `verify_only`), `runtime_only: true`,
  `write_free: true`, `allowed_paths: []`, and exact `candidate_target` plus
  `immutable_baseline`. Its mandatory criteria use `candidate_verify`. A failed
  audit must not silently become an Impl rework of the same read-only task.

#### Scoped input and verify-only example

This Task Map excerpt shows the nesting consumed by the scheduler and source
reader. Bind the target and baseline to an actual verified revision and use
a command that already exists on that target. Check every selected port has
a readable body, including the task partition selected here. Adapt this
excerpt within the full Plan, source index and matrices.

```json
{
  "required_plan_ports": ["execution_spec", "acceptance_matrix", "test_matrix", "real_e2e_matrix"],
  "tasks": [{
    "task_id": "AUDIT-CLI",
    "title": "Verify the pinned command-line contract",
    "allowed_paths": [],
    "verification_read_paths": ["tests/test_cli.py"],
    "evidence_contract": {
      "execution_mode": "runtime_only", "runtime_only": true, "write_free": true,
      "candidate_target": "git:<verified-full-commit>", "immutable_baseline": "git:<verified-full-commit>",
      "plan_input_selection": {"schema_version": "task-plan-input-selection.v1",
        "implementation": ["execution_spec"], "task-verify": ["execution_spec"]}
    },
    "acceptance_criteria": [{"id": "AC-CLI", "statement": "The pinned CLI contract passes",
      "mandatory": true, "verification_owner": "candidate_verify", "verification_tier": "runtime",
      "verification_command_ids": ["check-cli"]}],
    "validation": {"commands": [{"id": "check-cli", "command": "pytest -q tests/test_cli.py",
      "owner": "candidate_verify", "tier": "runtime", "acceptance_ids": ["AC-CLI"],
      "deterministic": true, "reusable": true, "timeout_seconds": 60}]}
  }]
}
```

For each `verify_only` task, read `initial_readonly_verify` in the Plan execution
review. Its mandatory criteria and selected commands execute on the task target,
even when their owner is `candidate_verify`. Trace each assertion to the code
available on that target. A baseline browser audit can require its browser probe
there. A journey that needs later writers belongs on the integrated candidate.
Keep its AC and commands mandatory in the candidate contract and matrices. One
supported arrangement is to bind them to a standard task with its own independent
module checks, leaving the read-only task with its baseline obligations. Recheck
the command producer, unique command IDs and goal references after moving them.

When a completed sibling must retain its approved contract, a read-only audit
may declare `evidence_contract.frozen_candidate_acceptance_ids` on its own row.
List only mandatory `candidate_verify` AC IDs that belong to the frozen integrated
candidate. Bind every AC to explicit command IDs. Keep a separate mandatory local
criterion with an independently executable check. The initial read-only preview
shows both the baseline requirements and the deferred IDs. Full Candidate Verify
still requires the listed criteria and commands. A shared command remains local
when a baseline criterion names it. Review the configured final Reader stage.

When a candidate audit depends on an external gate, put the gate task in
`blocked_by` and declare `required_external_digest_env` in the audit's
`evidence_contract`. The audit command may read that environment variable; the
Kernel binds its value from the admitted upstream receipt. Keep upstream
commands in the global registry with their original `producer_task_id`, but do
not rerun them from the audit task. The audit executes only commands produced
by itself and owned by its verification layer; retained upstream receipts are
read-only evidence.

An admitted, completed E2E run may be reused without redispatch only as an
immutable baseline. In that case the criterion must use
`evidence_mode: "immutable_baseline_only"`, tier `e2e`, an empty
`verification_command_ids` list, and evidence refs containing both the exact
`git:<target_commit>` and retained artifact paths. The matching real-E2E matrix
row must use `execution_mode: "immutable_baseline_only"`,
`command_required: false`, the same `target_commit`, the exact
`origin_command`, and the retained receipts. A runtime aggregation/audit may
consume those receipts downstream, but its command id and row must remain in
the runtime test registry; never place that runtime command in the real-E2E
matrix or use it as the same-tier verifier for the baseline criterion.

Give every acceptance entry a stable id by prefixing the string (e.g.
`PDD-CORE-001-AC1: ...`; the kernel accepts `acceptance_criteria` as an
equivalent field name). The verify stage's `requirement_coverage_matrix` rows
must cite a `requirement_id` taken from the task contract's acceptance
clauses — if the plan does not mint stable acceptance ids, the verify matrix
has nothing to reference.

**Verification timing rule (avbs-r4 lesson)**: a task's local verification
uses its outputs plus the scaffold and admitted dependencies actually available
under the configured route. Browser/API smoke is valid when that real entrypoint
is already wired and its fixtures are isolated. A journey requiring future
assembly belongs to later candidate verification; author its spec now without
making it a current task completion condition. Keep both earliest feasible
local feedback and mandatory final integrated verification.
Also: `schema_version` must be exactly `task-map.v1`, and verification
commands must not reference paths outside the task's
`allowed_paths`/`exclusive_files` — with one allowance: paths owned by a
sibling task in the same plan (any sibling's `allowed_paths` /
`exclusive_files`) are accepted, because verification runs tests read-only
and cross-task verification is legal. Docker-style mounts like `$PWD:/work`
are rejected by admission. If a command changes directory, still keep
`allowed_paths`, `exclusive_files`, `shared_conventions.test_path_prefix`, and
`target_root` repo-relative; for example `cd app && python -m pytest tests -q`
is valid only when the task owns `app/tests/...` and the map declares
`target_root: "app"`.

A path is part of this check even when the Planner expects the command to read
it without changing it. Before emitting the task map, inventory every literal
repo-relative file or directory operand in every verification command. Bind
each operand through this task's `allowed_paths`, this task's
`exclusive_files`, or a sibling task's declared paths. For an existing
validation-only regression file, assign it once to the task that owns that
verification boundary, omit it from every other task's write scope, and state
in `explicit_non_goals` that it must not be modified. Never duplicate a
read-only operand across task scopes; sibling ownership satisfies the read
contract without creating overlapping writers.

When a verification command also names legitimate host, temporary, container,
or other read-only paths that no writer task owns, declare those exact operands
in `verification_read_paths` at the **task object level**, as a sibling of
`allowed_paths`, `exclusive_files`, and `validation`. Do not place
`verification_read_paths` inside `validation`; the Task Map schema ignores it
there. Do not use `*`/`**` as a blanket escape and do not rewrite an
owner-provided verification command into a wrapper merely to evade path
admission. Preserve the command, copy the validator-reported read operands into
the top-level list, then run the local pre-submit validator again.

**Verification execution-context rule (ZF-E2E-RACING-P2, 2026-07-11)**: the
structured `verification` command is machine-executed from the repository
root (ContractD). It must run as-is from there — if it depends on a
subdirectory, embed the directory in the command itself (`cd <subdir> && …`
or an equivalent flag such as `--prefix`). A bare `npm test` whose
package.json lives in `app/` fails from the root and burns rework rounds.
The structured command and the acceptance-criteria text must state the same
command — re-check them against each other before emitting.

