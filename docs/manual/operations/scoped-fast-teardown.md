# Stop one isolated validation runtime

1. Work from the test project root. Resolve `project.state_dir` from its
   `zf.yaml`. Compare the root, project identity, configured tmux session and
   service owner with the launch record. Keep the original workspace and tmux
   environment. Stop if ownership differs or another operator is using the run.
2. Record the run ID, active tasks, logs and any pending approvals. Prefer
   normal shutdown. If the test requires interruption, use `zf stop --fast`
   only for this project. Preserve the state directory and worktrees for replay.
3. Verify the original runtime has stopped and a neighboring project is still
   responsive. A separately launched Web service has its own lifecycle.
   Stop only the unit you started after matching its recorded identity.
4. If cleanup times out, retain the evidence and report the remaining owner.
   Do not use `pkill` or a host-wide tmux shutdown.
   No script should append directly to `events.jsonl`. Resume through the
   documented project commands and verify the original run and task IDs.
