---
name: zf-advisor
description: Spawn or consult a read-only cross-provider advisor agent for an independent second opinion before committing to a risky design, refactor, or fix. Use when the user invokes $zf-advisor or asks for a second opinion without editing files.
---

# Cross-Provider Read-Only Advisor

Consult an independent read-only advisor when facing architectural ambiguity, subtle bugs, or risky trade-offs.

## Rules

1. **Prefer a different provider family** than the active Main Bot backend (for example, if Main Bot runs on Claude Code, consult Codex or Antigravity; if on Codex, consult Claude Code or Antigravity) to reduce correlated blind spots.
2. **Strictly read-only**: instruct the advisor not to edit files, run destructive commands, or emit terminal workflow completion events.
3. **Self-contained brief**: provide the concrete question, exact file paths/line ranges, observed evidence, and candidate options.
4. **Optional skill forwarding**: if the user asks `$zf-advisor $<other-skill>`, include the target skill's objective so the advisor evaluates through that lens.
5. **Synthesize back to the operator**: compare the advisor's findings against your own view, call out disagreements explicitly, and recommend a concrete next action.
