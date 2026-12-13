---
name: zf-committee
description: "Request a read-only cross-provider panel to compare two independent reviews and resolve material disagreements."
disable-model-invocation: true
---

# Heterogeneous Dual-Model Committee

Run two independent read-only analyses in parallel using distinct provider families (for example, Claude Code + Codex, or Codex + Antigravity) when a decision carries high architectural or production risk.

## Procedure

1. **Select two distinct provider families** available on the host; avoid polling loops and wait for both settled analyses.
2. **Enforce read-only scope**: neither committee member may edit repository files, commit, push, or mutate kernel state.
3. **Independent first pass**: give both members the identical problem statement, constraints, and file evidence without revealing the other's conclusion.
4. **Cross-examination**: if the two members materially disagree, summarize each side's core counter-arguments and run one bounded rebuttal round.
5. **Decision memo**: present agreed points, unresolved trade-offs, and a clear recommendation for the operator to approve (or escalate to a Channel PRD review / Workflow).
