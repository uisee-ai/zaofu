---
name: zf-spec-format
description: "Use when scoping a medium-sized feature or change in ZaoFu that needs crisp written alignment without a heavyweight multi-round PRD plan review. Produces a strict one-page Spec with owner-bound open questions."
---

# ZaoFu One-Page Spec Format

Use this concise one-page format for single-module or bounded medium features before implementation starts.

## Hard Boundaries

- Do not start implementation while any blocking `Open Question` remains unanswered by its owner.
- Facts answerable from repository code must be verified directly in code — never ask the user questions the repo already answers.
- Keep the Spec to one readable page; escalate to a full PRD (`PrdFlow`) if scope spans multiple modules or requires >=3 parallel subtasks.

## Approval and traceability

Keep drafts local unless publication was requested. After approval in this repository, publish the reviewed scope in `docs/spec/approved/<slug>.md` and link the corresponding `tasks/active/YYYY-MM-DD-HHMM-approved-<slug>.md`. Record non-goals and evidence per acceptance item. On verified completion, link the archived task in `tasks/done/` from the Spec. Put the implementation SHA and title in the task only. Leave unverified scope open. Never promote neighboring proposals by association.

## Required Sections

1. **Source Link**: Bind the originating thread or ticket (`webchat:<thread_id>`, `github:...`, `feishu:...`).
2. **Problem**: Concrete pain point and observable failure or gap.
3. **Decision**: Chosen approach and key trade-off rejected.
4. **Scope (In / Out)**: Explicit list of what is included and explicit non-goals.
5. **Acceptance (`step -> verify`)**: Concrete verifiable checks covering happy path and edge cases.
6. **Open Questions + Owner**: Unresolved product/compatibility decisions paired with the named owner; resolve all before coding.
