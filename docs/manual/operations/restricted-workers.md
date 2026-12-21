# Run a restricted Codex worker

On Linux, start the project runtime with the installed ZaoFu CLI and keep it running for the duration of a worker turn. The project selects `provider_session.sandbox: workspace-write` in `zf.yaml`. The CLI must also be importable from its own Python environment with isolated mode enabled. The project state directory must support private named pipes.

## Check the read and submission path

Use the commands issued in the current briefing. When `ZF_RESTRICTED_WORKER_PIPE` is present, the CLI forwards only the following actions to the runtime.

- `artifact read` records input consumption using the active attempt's credential. `artifact recover` reconstructs the same attempt's authorized inputs.
- `artifact handoff-evidence` reads pinned predecessor evidence. After reading the entire handoff, `artifact handoff-accept` records acknowledgement of the exact digest.
- The heartbeat command from the briefing and `recover assistance request` are limited to the authenticated worker and its active attempt.
- `result validate` and `result submit` accept complete JSON over `--stdin`. Read the issued scratch template and replace `--scratch` with `--stdin` in the briefing command. Keep the issued identity and the absolute state directory unchanged. A goal Judge may receive a short `--binding` on `result submit`. It selects a single active operation and attempt for this role. Use the binding exactly as issued with `--stdin` or `--scratch`. Mixing it with `--operation` or a file path is rejected. A stale binding requires a current dispatch command. The runtime still verifies the credential, lease and one-time submission capability.

The runtime authenticates each request and rechecks the current capability through the ordinary CLI. Git, shell commands, arbitrary file paths and `result deliver` are outside this transport. Run verification inside the assigned sandbox. A missing reply is ambiguous. Inspect the operation and its receipts before retrying. A stopped runtime or rotated credential requires a fresh authorized launch.

## Recover a Git publication block

A linked worktree can have an index outside the worker's writable checkout. Preserve the two distinct results of local checks and publication. If publication is blocked, report the actual blocker and exact changed files through the issued result channel. An operator can inspect the settled operation with `zf recover host-assist --kind commit` and one `--path` per reviewed file. Use the [host assistance procedure](../16-real-codex-provider-preflight.md) for approval and recovery. Verify the returned commit and review the retry preview before applying it. A commit receipt alone cannot satisfy independent verification.

Missing optional provision paths are included in the reviewed dependency digest. Creating a directory after review invalidates that approval. Required paths must be present.

## Qualify a Linux host

Run `ZF_TEST_CODEX_SANDBOX=1 python -m pytest -q --no-cov tests/test_restricted_worker_cli.py` with an installed Codex sandbox and an editable installation of this checkout. The test uses a temporary project under the home directory so the negative write check runs outside the sandbox's writable temporary area. This test exercises the sandbox binary and CLI with a fixture. Track live model acceptance separately.

## Verify a recovered candidate

Review each declared probe against the detached frozen commit, including its common Git directory. A reused reader worktree must match the current native receipt, configured branch and dispatched target. Host Python probes put bytecode in temporary storage. A dirty checkout, an active turn or an exclusive resource lock still blocks the action. Preserve unexpected changes for review.

When a failed verification has been repaired, use the stage recovery action with its exact failure event and operator approval. A legacy Web retry without an origin can only request fresh verification of the original freeze through a matching kernel closure error. The old attempt cannot satisfy the new verification. For local PRD and Issue flows that go directly from verification to closure, the kernel joins all assigned, admitted journey reports only when their identities match and no provider qualification is needed. Recovery of that closure rechecks the same batch and preserves its publication. A completed task graph alone provides no shipment receipt.
