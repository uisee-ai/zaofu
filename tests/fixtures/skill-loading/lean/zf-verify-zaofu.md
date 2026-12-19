# ZaoFu verification

Bind checkout, revision, dirty paths and scope. Use the frozen batch start or actual merge target for both `python scripts/dev-verify.py plan --base "$BASE"` and `run` with the same arguments. HEAD covers only uncommitted work. Fill caller gaps with `--tests`. With no diff run applicable checks directly. Follow AGENTS.md for testing tiers and the premerge gate.

Use [scenarios](references/scenarios.md) for coverage and `skills/zf-harness-verification-checklist/SKILL.md` before a verdict. Startup needs dispatch and admission. Recovery needs redispatch, delivery and idempotent replay. Check process death, provider behavior and Run Manager redrive separately. Parallel lanes require overlap, isolated worktrees, integrated outputs and identical Verify/Judge targets.

For dashboard work use [UI journeys](references/prd-ui-journeys.md). Separate mock, intercepted, live and explicitly authorized provider results. Follow the repository Docker browser rules. For live workflows bind the chosen run and use an independent product check without creating tasks or events.

Report checks, exits, evidence and gaps by requirement. Distinguish environment failures from product failures and focused tests from full coverage. No additional permissions.
