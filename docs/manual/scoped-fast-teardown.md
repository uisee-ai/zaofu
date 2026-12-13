# Scoped fast teardown

Confirm the project root and resolve `project.state_dir` from its `zf.yaml`. From that project's root run `zf stop --fast` to request shutdown. For a managed project use the authorized Controller unload command so the project lease is released.

Do not use `pkill` or match processes by name. Other projects can share the host and provider executable. Verify the project watcher has exited and its lease is released before starting again. If ownership is uncertain, preserve the state and inspect the scoped runtime status and stop result.

No script should append directly to `events.jsonl`. Use the supported CLI or Kernel actions for all lifecycle changes.
