# Continue a Main Agent team in a Channel

[Source and authorization](codex://threads/01a25966-efd3-7473-bc24-f5c6cc446367) · [Verified task](../../../tasks/done/2026-12-17-0358-approved-swarm-channel.md)

## Problem
A member can already continue in Team. A Channel has no durable pointer to that member across iterations. Reposting a task risks duplicate dispatch and exposes unrelated history.

## Decision
Keep the Main Agent parent as the approval and delivery owner. A named Swarm binds an explicit roster to one project and one Channel topic. A Channel can show multiple teams. Use the existing Team dispatcher and provider session rules. Resolve fresh status and delivery references from the original turns. The Swarm drawer targets exactly one member. Ordinary Channel discussion keeps its own router.

## Scope
Include opt-in creation or linking, topic navigation, dormant and active states, directed read-only follow-ups, explicit execution on isolated writing members, history, return to parent, and archival. Only show mapped exchanges and metadata to the authenticated operator. Exclude private transcript mirroring, always-on workers, implicit grants, helper or goal revival, and automatic workflow creation. Cross-project templates and background learning are separate proposals.

## Acceptance
- Assign before linking -> verify: no Channel or additional worker is required.
- Link to a new or existing topic and reopen -> verify: stable identity and scoped references survive without copying earlier messages.
- Mention a member twice -> verify: only that member runs, each new turn references the previous one, and retry does not duplicate it.
- Request edits explicitly -> verify: enforce checkout, role and current approval policy. Return to the original parent for decisions and delivery review.
- Archive or change a binding input -> verify: archived history remains readable and stale actions cannot run.
- Exercise the browser against local zao-test and Codex -> verify: distinguish model receipts from controlled test cases.

## Open questions and owner
None blocking. The operator selects members, topic and execution mode, and approves edits. The project maintainer owns future cross-project reuse.

## Verification
Completed for local Codex. The archived task records direct UI and provider evidence, tests with simulated backends, and six pre-existing Channel regression failures reproduced on the original build. No cross-account or cross-provider claim is made.
