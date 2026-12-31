# Browser Evidence, Clean Checkout & Recovery Details

Reference details for `zf-browser-e2e-contract`.

## Clean Checkout Setup & Pin-Commit Binding

- Reader workspaces are detached at `target_commit` (`pin_reader_target` / `git worktree add --detach <commit>`). Always run `git rev-parse HEAD` first; if drifted, stop and report `workdir mismatch` (same environment blocker class as `fanout.child.workdir_mismatch`).
- Clean checkouts often lack installed packages: run the project's declared package manager/lockfile setup when authorized by contract. Treat `tsc: not found`, missing `node_modules`, workspace package resolution errors, or registry/network failures as setup/environment issues until setup has been attempted, then rerun the exact `task_map` command verbatim.
- If the container image only provides full Chromium without a headless shell, use `channel: 'chromium'` or explicit `executablePath` — never tamper with `browsers.json` or forge browser revisions.

## Delta Gate After Fixing a Runner Blocker

- The kernel suppresses re-opening review/verify on a `target_commit` that already recorded a failure (`fanout.retrigger.suppressed` with `reason=no_delta_since_failure`). Fixing a runner/environment blocker does **not** earn an automatic re-review at an unchanged HEAD: either produce a new commit or route the environment blocker through ZaoFu recovery.

## Container Media Index (`container-media-index.v1`)

- When runtime provides `container-media-index.v1`, verify the original receipt digest, candidate SHA, and image first, then inspect media directly via the index's `state_dir`-relative paths using image tools (never write to product dirs, scratch, or probe `/proc` memory files to view images).
- `container-media-index.v1` is a rebuildable read-only projection — never substitute it for original receipts or business assertions. Distinguish media retention (receipt + digest + identity), interaction proof (contracted DOM assertions, trace, screenshots, or video), and explicit playback/decode review (only treat missing player as blocking when a clause explicitly requires playback/decode). Report missing readable media paths as an evidence delivery gap rather than claiming visual pass from file existence.

## Structured Child Report Contract Pointer

- Under `verification.event_schema.mode` (`disabled` | `warning` | `blocking`), verify/review child events (`verify.child.completed/failed`, `review.child.completed/failed`, `dev.failed`) are validated against `required` and `non_empty` fields (`requirement_coverage_matrix` >= 1 row citing contract acceptance IDs with non-empty `evidence_refs`, report-level `evidence_refs`, and file-level `gap_findings` on `reject`).
- Copy and populate the briefing's schema-education sample (`_SCHEMA_EDU_PLACEHOLDERS`) rather than emitting prose-only reports. Authoritative verification report semantics live in `zf-yoke-test-evaluator-role-context`.
