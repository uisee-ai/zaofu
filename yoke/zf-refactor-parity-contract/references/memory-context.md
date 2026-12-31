# Memory & Context Parity

Inventory:
- Prompt builder layers (system, project/goal, retrieved memory, tool/provider results).
- Session/conversation memory persistence, working memory, checkpoints, and resume context.
- Context ranking, truncation, compression, token budget policy, background review/curator loops, and storage format.

Rules & Verification:
- Keep prompt construction deterministic enough to test; compaction must preserve current goal, task IDs, source refs, open risks, and pending verification.
- Test at least one resume/compaction scenario end-to-end across real CLI/web/TUI persistence (not in-memory stubs).
