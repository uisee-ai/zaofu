# Comprehensive review and refactor readiness

Use when explicitly requested. Map the architecture first and derive review scopes
from current directories. Complete the deep review and coverage audit before reporting.
Write files or delegate only with explicit authorization.

## History

Start with `git log -30 --oneline` and `git log -20 -- <path>`. Expand a specific range
when necessary for drift or compatibility. Reserve `git log --all` for an explicit history
audit or necessary root-cause research. Exports may lack older commits. Report relevant
changes, owners, hotspots and missing history.

### Step 8 — Coverage Audit

After the deep review, run a coverage audit before synthesis. The audit is
fail-closed: uncovered areas stay explicit and must not be hidden in a
"complete" conclusion.

Minimum coverage matrix:

```json
{
  "subsystem": "runtime/orchestration",
  "expected_paths": ["src/zf/runtime/", "tests/test_star_topology.py"],
  "inspected_paths": ["src/zf/runtime/orchestrator.py"],
  "evidence_refs": ["src/zf/runtime/orchestrator.py:Orchestrator.run_once"],
  "coverage": "partial",
  "uncovered": ["writer fanout resume route"],
  "followup_prompt": "Review writer fanout resume route..."
}
```

Coverage categories:

- `git_history_drift`
- `control_plane`
- `state_event_truth`
- `runtime_orchestration`
- `star_fanout`
- `skills_materialization`
- `workspace_project`
- `integrations_web_api`
- `kanban_agent_channels`
- `autoresearch_eval_loop`
- `provider_headless_streaming`
- `security_permissions`
- `observability_diagnostics`
- `performance_cost_context`
- `compatibility_examples_runbooks`
- `tests_docs_backlogs`

### Step 9 — Supplement Review

If coverage audit finds meaningful gaps, generate a supplement prompt targeted
only at the missing evidence. Do not rerun broad review unless the repo map was
wrong.

Supplement prompt must include:

- exact uncovered category
- expected paths to inspect
- invariant or behavior to verify
- required evidence shape
- stop condition


## Delivery

Report the system map, invariants, findings by severity, coverage matrix, test gaps and
open questions. Separate confirmed, inferred, uncovered and deferred items. Limit any
supplement to real gaps. Accept a clean review within scope. If requested, include
refactor slices with allowed_paths, dependencies, gates and verification.
