# Design Research, Implementation Handoff & Acceptance

Use when the plan includes visual/UI surfaces, reference assets, or bounded UX research:

1. **Bounded research**: Inspect bound inputs, reference screenshots, and existing design tokens first. Keep external/prototype spikes strictly time-bounded and cite source provenance — never invent unconfirmed product requirements from inspiration boards.
2. **Design conventions**: Define shared layout rules, design tokens, states (loading, empty, error, denied, responsive breakpoints), and accessibility invariants once in the shared spec so tasks do not drift.
3. **Page handoff & readiness**: Link each page/form to its owning `task_ids`, reference asset ID, design status, implementation status, and visual verification method (Docker Playwright under `zf-browser-e2e-contract` when applicable). Having raw mockup files is not design completion, and design completion is not runtime pass.
4. **Same-version handoff**: Bind design specs and assets in the same Plan Package snapshot; keep visual verification evidence separate from functional assertions and never claim visual parity without verified screenshots/traces.
