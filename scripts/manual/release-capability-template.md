# Capability release checks

Copy the block into the release notes. Choose an ID from the [coverage catalog](capability-coverage.yaml), update each field and adjust the guide link relative to the release notes.

<!-- ZF-CAPABILITY: controlled-workflow-start -->
- Activation / 启用: Preview an eligible route and have an authorized operator approve the exact proposal for the task.
- Readback / 回读: Check that `workflow.invoke.requested` identifies the same task, route, parameters and proposal event. Check Activity for the first execution attempt.
- Rollback / 回退: Reject or supersede a pending proposal. Once admitted, use the run's controlled cancellation or recovery action.
- Authority / 权限边界: Selecting a route leaves approval pending. Only authorized operators can apply the proposal. Keep action tokens away from provider agents.
- Manual / 文档: [Quickstart](../../docs/manual/quickstart.en.md)
<!-- ZF-CAPABILITY-END -->

Run the static checks from the repository root. Substitute the release notes path to validate a release, repeating `--surface` for each capability. Use `generate --language en` or `generate --language zh` to print a coverage report with repository-relative links. Verify the actual behavior separately.

```bash
uv run python scripts/manual-docs.py check
uv run python scripts/manual-docs.py release-check \
  --release-notes scripts/manual/release-capability-template.md \
  --surface controlled-workflow-start
```
