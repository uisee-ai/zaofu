---
name: zf-bug-reproduction
description: "Use when investigating or fixing a software bug in a ZaoFu workflow or Agent session so reproduction, root-cause proof, and regression testing strictly precede implementation. Do not use to bypass independent Verify or skip failing-test proof."
---

# ZaoFu Bug Reproduction Protocol

Follow **Reproduce first, explain second, fix last** so every bugfix carries deterministic before-red / after-green proof for the Delivery Receipt.

## Hard Boundaries

- Never claim a fix without first proving reproduction (or documenting an explicit environment blocker).
- Never use `--no-verify` to bypass hooks, and never silently delete or weaken existing tests.
- Never mutate `kanban.json` or `events.jsonl` directly. Only a worker dispatched with `Active task: <task_id>` may submit a checkpoint through its authorized channel. In an ordinary development session keep red/green proof in the report and emit no task events.

## Steps

1. **Gather Minimum Context**: Collect repro command, environment, logs, and expected vs actual behavior. Resolve unknowns from the checkout first. Ask only for missing facts that block reproduction.
2. **Construct Minimal Failing Reproduction**: Inside the isolated worktree, reproduce the failure and **write a minimal failing test first** so the failure is executable and repeatable. Include the failing command and output. Use `phase="reproduce"` only if required by a valid worker briefing.
3. **Trace Root Cause**: Follow the data/control flow to exact `file:line` and explain *why* the defect occurs, not only *where* it surfaces.
4. **Optional Confirmation Stop (`confirm_before_fix`)**: For high-risk changes or product-behavior tradeoffs, stop and report reproduction steps, frequency, `file:line` root cause, proposed fix, and risk, then ask `Start a fix?` before editing production code.
5. **Minimal Surgical Fix & Proof**: Implement the smallest fix, run the new test (now green) plus affected regression tests, and bind exact `tested_sha` + red-to-green command output in the Delivery Receipt.
