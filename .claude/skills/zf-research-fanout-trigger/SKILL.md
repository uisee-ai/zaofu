---
name: zf-research-fanout-trigger
description: "ZaoFu project-level trigger for starting the fixed-role research fanout workflow from a channel or Kanban Agent request. Use when the user explicitly invokes this skill, asks to trigger/start/run research fanout, wants a channel/Kanban Agent research request turned into a fixed multi-role fanout, or wants research results prepared for PRD/refactor prompt generation. Do not use for generic web searching or ordinary channel discussion that has not requested research fanout."
---

# ZaoFu Research Fanout Trigger

Turn an explicit Channel or Kanban Agent research request into a controlled ZaoFu `research:fixed` (or opt-in `research:adaptive-pilot`) workflow start proposal. See [Fanout Payloads & Sequence](references/fanout-payloads.md) for template schema and CLI flags.

## Ground Rules

- Follow `AGENTS.md` and resolve configured `state_dir` from `zf.yaml`; never edit `events.jsonl`, `kanban.json`, or `session.yaml`.
- Require explicit skill invocation or user fanout request (refuse generic "research this" chat text or requests to skip gates/cost warnings).
- **Request-first for preparatory research**: Create/reuse exact Workflow Request revision (`request_id`, `request_revision`, `origin_binding`) before creating the Research Task so results can later adopt into PRD/refactor flows.
- Select `route_id=research:fixed` (`research-fanout.fixed.v1`: `source_researcher`, `product_analyst`, `technical_analyst`, `risk_critic`, `synthesizer`). Select `route_id=research:adaptive-pilot` (`zf-research-adaptive-root`) ONLY when explicitly requested and catalog-available (never relabel fixed runs as adaptive).

## Trigger Procedure

1. Extract bounded `topic`, `scope`, `expected_output` (`research synthesis plus PRD/refactor prompt inputs`), `channel_id`/`thread_id`, and preparatory vs standalone classification.
2. Resolve Workflow Request via controlled `workflow-request` when preparatory, then create/reuse bound Research Task (`create-task`). Verify `zf workflow routes --task TASK-ID --format json` exposes the chosen `route_id`.
3. Generate `--propose` via `zf workflow start` (`--apply` requires separate authorized operator execution). If any token, task, request revision, or route is missing, return `preview_only`/`blocked` with exact blocker.
4. Report to channel/user: `status` (`requested|preview_only|blocked`), `route_id` & template/topology, `task_id`/`channel_id`/`thread_id`, `request_id`/`request_revision`/`origin_binding`, `workflow_run_id`/`manifest_ref`/`prompt_ref` (if returned), `result_event_id`/adoption state, and exact blockers.
