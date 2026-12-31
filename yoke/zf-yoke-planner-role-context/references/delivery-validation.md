# Planning Reproducible Delivery

Use when binding end-to-end delivery and acceptance handoff artifacts (`product_acceptance_spec`):

1. **Tell the next actor what is executable**: State exact entry points, prerequisites, environment/fixture setup, deterministic verification commands, and artifact paths so a fresh Impl or Verify worker reproduces checks without guesswork.
2. **Planning-to-implementation handoff**: Keep contracts self-contained within bound package ports — never rely on ephemeral chat context, pre-seeded manual state, or unversioned local scripts.
3. **Verification boundary**: Distinguish static/build readiness, slice-level unit/contract checks (`task_verify`), integrated candidate acceptance (`candidate_verify`), and human sign-off (`human`). Never claim delivery readiness without clear ownership for every mandatory milestone and user journey.
