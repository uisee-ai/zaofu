# Task Map Success Payload & Complete JSON Schema

## Success Payload

Copy runtime identity fields (`pdd_id`, `feature_id`, `workflow_run_id`) from the current pinned briefing. Omit unsupplied optional IDs. Never invent product slugs, reuse stale candidate identities, or edit admitted artifacts in place. Submit a new candidate.

When the briefing requests inline delivery, put the complete `task_map` and `source_index` bodies in top-level `plan_ports` and the Markdown plan in `report.plan_md`. Omit their file refs. The Kernel writes and binds those files.

For file delivery, emit the required refs at the top level of the event payload as shown below.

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
  "artifact_refs": ["docs/plans/example-plan.md", "artifacts/plan/task_map.json"],
  "evidence_refs": ["artifacts/plan/source_index.json"],
  "report": {"child_id": "synth", "status": "passed", "summary": "<same outcome>", "findings": [], "recommendation": "approve"}
}
```

## Task Map Shape

`schema_version` must be `"task-map.v1"`. Write immutable top-level `target_commit` when targeting a non-default checkout baseline (never bury it in prose or `metadata`).

```json
{
  "schema_version": "task-map.v1",
  "pdd_id": "<pinned pdd_id; omit if unsupplied>",
  "feature_id": "<pinned feature_id; omit if unsupplied>",
  "target_root": "<repo-relative product root when applicable>",
  "shared_conventions": {
    "test_path_prefix": "<e.g. app/tests/>",
    "package_root": "<e.g. app>",
    "packaging_file": "<e.g. app/pyproject.toml>"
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

### Path Ownership, Scaffolds & `evidence_contract`

- **`allowed_paths` & `exclusive_files`**: Exclusive writable capabilities; zero overlap across tasks, even across waves or `blocked_by` edges. Never give a scaffold task placeholder files (`.gitkeep`/`.keep`) beneath another task's subtree.
- **Read-only verification operands**: Verification commands may read sibling-owned paths without duplicating them into `allowed_paths`. For unowned host/repo read-only operands, list exact paths in top-level `verification_read_paths` (never inside `validation`, never `*`/`**` wildcards, never Docker `$PWD:/work` mounts).
- **Subdirectory commands**: Commands execute from repo root — embed `cd <subdir> && ...` or `--prefix` whenever execution depends on a subdirectory, and keep `allowed_paths`/`target_root` repo-relative.
- **`evidence_contract`**: Must be a JSON object (dict), never a list. Declares evidence obligations only (does not grant write paths). Partition on-disk evidence paths per task; independent Verify reports use controlled result entry points.
- **`skills_required`**: Optional list of unique exact registered skill names required by the task; never infer from titles or invent unregistered names.

### Canonical Commands, Tiers, Owners & Rolling Smoke

- **Tiers** (`validation.commands[].tier`): strictly `static` | `runtime` | `e2e` | `manual_evidence` (never `setup`/`browser`/`real-e2e`). `real_e2e_matrix.rows[].command_id` must resolve to an `e2e` or `manual_evidence` command.
- **Owners** (`acceptance_criteria[].verification_owner` & `validation.commands[].owner`): strictly `impl_self_check` | `task_verify` | `candidate_verify` | `human` (never `dev`/`verify`/`judge`). Every mandatory AC must link to at least one canonical command whose `owner == verification_owner`, kept identical across Task Map and all matrices.
- **Single registry & identity**: `test_matrix.commands[]` is the single command registry; each command ID has exactly one producer Task (other tasks reference it by ID without redefining). Execute stored commands verbatim — avoid escape-sensitive inline scripts; put complex checks in owned test scripts.
- **Candidate monotonicity & timing**: Task commands must stay valid after later tasks add files (target explicit owned test files; put candidate-wide discovery under `candidate_verify`). Local verification runs what is wired in the slice; full cross-task journeys belong to `candidate_verify`.
- **Rolling smoke**: When required, mark at least one deterministic, reusable `static`/`runtime` command per task with `rolling_smoke: true` (or add one task-local smoke ID with `acceptance_ids: []`). Never copy another task's VC ID.
- **Scenario economy**: Follow [Minimal Complete Scenario Set](scenario-economy.md) to cover distinct failure outcomes/boundaries without duplicating full AC prose.

### Execution Modes (`standard` / `external_gate` / `verify_only`)

- **Standard writer task**: omit `execution_mode` (or use `"standard"`), specify non-empty `allowed_paths`, and omit `frozen_candidate_acceptance_ids` entirely. Give each command a positive integer `timeout_seconds` or omit it, including for `manual_evidence`.
- **Split responsibility**: if the requirement calls for both a local regression and an independent rerun, bind the behavior to one canonical `task_verify` command ID. Impl supplies its own receipt for that ID. Verify independently checks the candidate after handoff. If several local IDs already exist, each needs a receipt even when the command text matches. Preserve the source requirement and link separate mandatory `candidate_verify` or `human` criteria for assembled-product and manual checks. Keep those rows blocked in the Impl self-check. Never make a future verdict part of a local pass.
- **External human gate**: `execution_mode: "external_gate"`, `allowed_paths: []`, `required_manual_evidence`, `human` owner + `manual_evidence` tier, pinned `continuation_checkpoint` (`git:<commit>`).
- **Write-free candidate audit (`verify_only`)**: `execution_mode: "runtime_only"`, `runtime_only: true`, `write_free: true`, `allowed_paths: []`, exact `candidate_target` & `immutable_baseline`, `candidate_verify` criteria. Check `initial_readonly_verify` so local checks match available target code; defer integrated candidate ACs via `evidence_contract.frozen_candidate_acceptance_ids` (while retaining at least one executable local mandatory check). Use `required_external_digest_env` when consuming an upstream external gate receipt.
- **Immutable E2E baseline reuse**: `evidence_mode: "immutable_baseline_only"`, tier `e2e`, `verification_command_ids: []`, pinned `git:<target_commit>` + retained artifact refs, matching `real_e2e_matrix` row with `command_required: false` and `origin_command`.

#### Scoped input and verify-only example

This Task Map excerpt shows the nesting consumed by the scheduler and source reader. Bind target/baseline to a verified revision and ensure every selected port has a readable partition.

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
