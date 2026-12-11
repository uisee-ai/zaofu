---
name: zf-dynamic-workflow
description: "Use when an external coding agent (Codex, Claude Code, Antigravity, or operator CLI) needs to decide whether to launch a ZaoFu workflow dynamically, invoke `zf workflow run` with saved packages, adaptive `--wait`, or pre-run failure context slices (`--context-file` / `--context-from-events`), or author statically compiled `program.py` workflows (`run.phase`, `run.map`, `run.pipeline`, `run.session`, inline `schema=`, and zero-token `host.*` read-only tools). Do not use to bypass operator `--apply` authorization or mutate `.zf/` canonical state directly."
---

# ZaoFu Dynamic Workflow Launcher & Authoring Guide

Launch any project demand (bugfix/issue, PRD/feature, refactor, research, or custom multi-stage workflow) through `zf workflow run`, or package reusable multi-agent orchestration as a statically compiled workflow package.

## When to Launch a Dynamic Workflow vs Work Directly

- **Work directly** (do not launch a workflow) when the change is a single small edit, one-off inspection, or trivial local fix that does not need isolated worktrees, multi-role verification, or durable replay.
- **Use `zf workflow run`** when work needs isolated worktree lanes, independent verification/judge stages, repeatable arguments, parallel fanout, or durable crash-safe progress across turns.
- **Use a saved workflow package** (`.zf-workflows/<name>/workflow.json`) when the same multi-step workflow recurs across targets or repositories and needs validated typed arguments (`args_schema`).
- **Add a statically compiled `program.py`** when orchestration itself needs deterministic branching (`if`), bounded loops (`for`), parallel fanout (`run.map`), sequential chaining (`run.pipeline`), stateful multi-turn reader sessions (`run.session`), or zero-token read-only host tools (`host.*`).

## Hard Safety & Authority Boundaries

- **Preview first, honor authorization**: Running `zf workflow run ...` without `--propose`/`--apply` is a pure read-only preview. `--propose` creates the anchor task and proposal event. `--apply` requires an operator-configured `ZF_WORKFLOW_ACTION_TOKEN` and matching `--authorization-token`; inside an unprivileged provider session, stop at `--propose` and report `proposal_event_id` unless explicitly authorized by the operator.
- **Never mutate runtime state directly**: Never edit `.zf/events.jsonl`, `kanban.json`, `session.yaml`, or sidecars by hand; always go through `zf` CLI actions.
- **No arbitrary Python `exec`**: Workflow `program.py` files are statically AST-compiled via `compile_run_program()` into closed, hash-bound IR (`run-program-api.v1`). Imports, arbitrary builtins, unbounded loops, and runtime `exec` are rejected before dispatch.
- **Zero-init & private tmux isolation**: On `--propose`/`--apply`, ZaoFu auto-initializes minimal runtime state if absent, launches the runtime in a per-project private tmux socket (`-S <short_sock>`), and exits cleanly on idle unless `--keep-alive` is passed.

## Launching Workflows with `zf workflow run`

1. **Preview any ad-hoc demand** (issue, PRD, refactor, research, or general):
   ```bash
   zf workflow run "Fix ZeroDivisionError in src/exporter.py" \
     --verification "python3 -m unittest discover -s tests -q" \
     --scope "src/**" --scope "tests/**" --format json
   ```
   Or from a Markdown spec / PRD / `issue-candidate.v1` file:
   ```bash
   zf workflow run --from docs/prd/export.md --propose --format json
   ```

2. **Run a saved workflow package with typed args and adaptive `--wait`**:
   ```bash
   zf workflow run --workflow fix-bug \
     --args '{"symptom":"ZeroDivisionError on empty rows","module":"exporter"}' \
     --apply --wait 120 --authorization-token "$ZF_WORKFLOW_ACTION_TOKEN" --format json
   ```
   - `--args @path/to/args.json` loads JSON arguments from a file.
   - `--wait [seconds]` (default `30`) blocks until a terminal event (`run.goal.completed`, `workflow.program.returned`, `run.goal.blocked`, `workflow.program.blocked`, `human.escalate`, etc.) arrives; if still running after the budget, it returns cleanly with `status="running", timed_out=true` while the workflow continues in the background.

3. **Inject pre-run failure/evidence context** so workers do not waste turns re-reproducing known failures:
   ```bash
   # Inject a redacted local failure log or JSON artifact (bounded at 64 KiB)
   zf workflow run --workflow fix-bug --args '{"symptom":"timeout","module":"sync"}' \
     --context-file logs/pytest-failure.txt --propose --format json

   # Or extract the failure/evidence slice from a prior run in events.jsonl
   zf workflow run "Repair failed integration from prior run" \
     --context-from-events workflow-7b9206034641665c --propose --format json
   ```
   Both flags persist an immutable redacted `workflow-context-slice.v1` sidecar on `--propose`/`--apply` and bind it into workflow parameters and the anchor task contract (`handoff_artifacts` + `source_excerpt`). Sensitive files (`.env`, `*.pem`, `*.key`, SSH keys) are rejected fail-closed.

## Saved Workflow Package Layout (`.zf-workflows/<name>/`)

Create `.zf-workflows/<name>/workflow.json` (`schema_version: "workflow-package.v1"`):
```json
{
  "schema_version": "workflow-package.v1",
  "name": "code-audit",
  "description": "Multi-phase sequential audit with zero-token discovery",
  "kind": "workflow",
  "objective": "Audit changed files since {base_ref}",
  "args_schema": {
    "type": "object",
    "properties": {
      "base_ref": { "type": "string", "minLength": 1 }
    },
    "required": ["base_ref"],
    "additionalProperties": false
  },
  "entry": "program.py",
  "contract": {
    "request": {
      "type": "object",
      "properties": {
        "base_ref": { "type": "string" }
      }
    },
    "outputs": {},
    "max_operations": 12,
    "max_members": 8
  }
}
```
Validate statically before dispatch with `zf workflow run --workflow code-audit --args '{"base_ref":"HEAD~1"}' --format json`.

## Authoring Statically Compiled `program.py` Workflows

Define a single `async def main(run, request):` using only these kernel-compiled primitives:

- **Phases** (`run.phase("Name")`): Marks logical stages recorded in IR and surfaced in `wait_result.phases` and step briefings.
- **Inline output schemas** (`schema={...}`): Declare a closed JSON Schema (`object` with `properties`, `array` with `items` + `maxItems`, or scalar `string`/`integer`/`boolean`/`null`) directly on a call instead of repeating every schema in `contract.outputs`.
- **Parallel vs sequential fanout**:
  - `await run.map("agent.read", step=..., task=..., items=..., item_key="id", schema=...)`: dispatches bounded items in parallel.
  - `await run.pipeline("agent.read", step=..., task=..., items=..., item_key="id", schema=...)`: dispatches strictly one item at a time, chaining each item on the prior item's completion.
- **Stateful multi-turn reader sessions** (`run.session`):
  ```python
  auditor = run.session("agent.read", task="Audit module invariants.")
  first = await auditor(step="scan", task="List risky call sites", inputs=[diff], schema=...)
  final = await auditor(step="recheck", task="Synthesize final findings", inputs=[first], schema=...)
  ```
  All turns on a handle bind to the same Reader role and chain sequentially with session affinity.
- **Zero-token deterministic read-only host tools** (`run.tool`):
  - `host.glob`: `{"pattern": "src/**/*.py", "max_results": 32}`
  - `host.git_diff_files`: `{"base_ref": "HEAD~1", "path_prefix": "src/", "max_results": 64}`
  - `host.read_check`: `{"path": "src/app.py", "contains": "def main", "max_matches": 16}`
  Each returns a typed object `{status, denied, failed, items, count, truncated, summary, receipt}` at zero LLM token cost:
  - `status == "denied"` (`denied=True`): policy/scope/security rejection. Returned cleanly so your program can branch (`if diff["denied"]: ...`) and fall back gracefully.
  - `status == "failed"` (`failed=True`): genuine execution failure (missing file, bad git ref, I/O error). Fails closed (`workflow.program.blocked`) by default unless `allow_failure: True` is explicitly set in the tool arguments.
- **Independent verification rule**: Delivery programs must end with an independent `agent.verify` step (bound to a distinct Reader instance from the artifact producer) consuming every delivered artifact and returned as `"verdict"`.

## Quick Verification Checklist

1. Preview the package or demand (`zf workflow run ... --format json`) and confirm `ok: true`, expected `route_id`, and `compiled_program.compiled_sha256` (when using `program.py`).
2. Confirm `--propose` emits no `workflow.invoke.requested` until an authorized operator runs `--apply`.
3. When testing `--context-file` or `--context-from-events`, verify secrets are redacted and `context_slice.ref` points to an immutable sidecar under `.zf/artifacts/workflow/context-slices/`.
