---
name: zf-committee
description: Convene two heterogeneous high-reasoning read-only agents from distinct provider families to analyze a complex design or debugging problem in parallel and converge on consensus. Use when the user invokes $zf-committee or wants multi-model adversarial review.
---

# Heterogeneous Dual-Model Committee

Run two independent read-only analyses in parallel using distinct provider families (for example, Claude Code + Codex, or Codex + Antigravity) when a decision carries high architectural or production risk.

## Procedure

1. **Select two distinct provider families** available on the host; avoid polling loops and wait for both settled analyses.
2. **Enforce read-only scope**: neither committee member may edit repository files, commit, push, or mutate kernel state.
3. **Independent first pass**: give both members the identical problem statement, constraints, and file evidence without revealing the other's conclusion.
4. **Cross-examination**: if the two members materially disagree, summarize each side's core counter-arguments and run one bounded rebuttal round.
5. **Decision memo**: present agreed points, unresolved trade-offs, and a clear recommendation for the operator to approve (or escalate to a Channel PRD review / Workflow).
