# Matrix Port Envelope, Minimal Closed Example & Kind Guidance

Reference material for `zf-yoke-planner-role-context` matrix enrichment.

## Plan Port Return Shape

```json
{
  "plan_ports": [
    {
      "logical_name": "acceptance_matrix",
      "schema_version": "acceptance-matrix.v1",
      "body": {
        "schema_version": "acceptance-matrix.v1",
        "status": "ready",
        "metadata": {"enrichment_contract": {"status": "fulfilled"}},
        "acceptance": []
      }
    }
  ]
}
```

## Minimal Closed Admission Fixture

```json
{
  "task_map_task": {
    "task_id": "TASK-1",
    "capability_ids": ["CAP-1"],
    "validation": {"commands": [{
      "id": "test-command",
      "command": "pytest -q tests/test_command.py",
      "acceptance_ids": ["AC-1"],
      "owner": "task_verify",
      "tier": "runtime",
      "deterministic": true,
      "reusable": true,
      "timeout_seconds": 60
    }]},
    "acceptance_criteria": [{
      "id": "AC-1",
      "verification_owner": "task_verify",
      "verification_tier": "runtime",
      "verification_command_ids": ["test-command"]
    }]
  },
  "capability_matrix": {
    "status": "ready",
    "metadata": {"enrichment_contract": {"status": "fulfilled"}},
    "capabilities": [{"id": "CAP-1", "task_ids": ["TASK-1"], "acceptance_ids": ["AC-1"]}]
  },
  "acceptance_matrix": {
    "status": "ready",
    "metadata": {"enrichment_contract": {"status": "fulfilled"}},
    "acceptance": [{"id": "AC-1", "capability_id": "CAP-1", "task_id": "TASK-1", "verification_command_ids": ["test-command"]}]
  },
  "test_matrix": {
    "status": "ready",
    "metadata": {"enrichment_contract": {"status": "fulfilled"}},
    "commands": [{"id": "test-command", "command": "pytest -q tests/test_command.py", "acceptance_ids": ["AC-1"]}]
  }
}
```

## Kind Focus

- `issue`: reproduction path, failing behavior, root-cause files, regression test, fix task.
- `prd`: spec, product surfaces, user flows, API/data model, demo evidence, release checks.
- `refactor`: source modules, target mapping, parity gaps, compatibility tests, real integration surfaces, replacement readiness.
