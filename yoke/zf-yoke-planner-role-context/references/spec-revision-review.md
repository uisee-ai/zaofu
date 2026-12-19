# Spec Revision & Review Impact

Use when revising an existing specification after Critic findings, owner decisions, or scope changes:

1. **From finding to effective spec**: Promote changes only through controlled revision workflows (respect `spec.promote.completed`; treat unverified promotions as `promotion_not_verified`, never overwrite admitted artifacts in place).
2. **Human-readable change entry**: Add a concise `## 本次变更` (or `## Changes in This Revision`) summary listing changed clauses, resolved findings, preserved invariants, and downstream blast radius.
3. **Impact record inside existing artifacts**: Record affected Task IDs, AC IDs, command IDs, and invalidated receipts directly in the package review/diff artifacts rather than creating parallel ad-hoc trackers.
4. **Falsifiable checks**: Verify both directions — every targeted finding is concretely closed AND unchanged sibling requirements/contracts remain intact without silent regressions.
