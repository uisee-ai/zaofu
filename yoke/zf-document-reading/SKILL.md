---
name: zf-document-reading
description: "Structure business-first PRD/Plan prose, keep SHA/ledger metadata in appendices, deduplicate canonical clauses, and capture version-bound reading evidence."
stages: [plan, replan, critic]
tags: [document-structure, reading, readability]
---

# Business-First Document Structure & Reading Evidence

Shared authoring and reading discipline for Channel PRDs, Kanban PRDs, Planners, and Critics. Operates strictly within existing full Markdown, source/decision registers, and review reports — adds no new machine fields or semantic runtime gates.

## 1. Business-First Authoring Order

- Open immediately after the title with users, problem statement, behavioral change, and scope — followed by solution design, key failure invariants, acceptance criteria, and required owner decisions. Apply this exact order to both optional summaries and the full canonical Markdown (never fix only a UI summary while leaving the full doc opening with audit metadata).
- Move source paths, SHAs/digests, event IDs, and authorization timelines to an engineering appendix at the end, referencing them inline by clause/ID. If a missing authorization genuinely blocks the current action, state the impact and needed decision in one opening sentence and keep identity details in the appendix.
- Preserve every mandatory scope item, acceptance criterion, risk, dissent, and evidence status — collapsing or deprioritizing never waives an obligation.
- Format scenarios as distinct list items or paragraphs (`GIVEN` / `WHEN` / `THEN`, never bare soft line breaks). Wrap paths, commands, and identifiers in inline code or fenced blocks; use tables only for comparable fields. Do not paste full runtime-exported source/decision/companion catalogs into author prose, and never overwrite admitted artifacts in place.

## 2. Single Authoritative Location & Deduplication

- Define each shared behavior and AC once in its authoritative location, then reference it in tasks by stable ID, applicable scope, and slice-specific implementation/verification duty (avoid copying the same scenario four times across shared contract, sibling tasks, and source tables).
- Keep cross-task failure invariants in the shared contract while each task carries a retrievable same-version reference (never orphaned bare IDs and never drop edge cases to shorten text).
- Expose per-task Plan reading entries via bound `execution_spec` (`tasks[].body.human_review.module_spec_markdown`) or exact `## Task Spec: <task_id>` headings, with explicit references to shared setup/cleanup rules. Preserve schema-mandated headings, commands, and machine IDs verbatim.

## 3. Source Constraints vs Engineering Refinements

- Distinguish three layers explicitly from the user's original text: (a) hard user constraints, (b) authorized decisions, and (c) author-proposed engineering refinements (recorded inside existing source/decision/task artifacts, never disguised as user quotes or silently tightened into global blockers).
- Cite adopted references by target user scenario, adoption rationale, and retained differences in prose (keeping versions/sources in appendix). When a Critic detects an upstream PRD over-tightening original user input, route a controlled same-version revision rather than forcing downstream roles to obey an unauthorized escalation.

## 4. Self-Check, Opening Anti-Examples & Rework Reading Evidence

- Before submitting, inspect the actual serialized full Markdown along the default reading path (opening block + at least one concrete acceptance scenario). Critics perform this check independently on the exact candidate — never treat loaded skills, present headings, UI cards, or author self-checks as pass.
- **Check the very first content block after the title** (tables, callouts, lists included): if hashes, source ledgers, or authorization logs precede the business overview, cite the exact location and short quote as a concrete counterexample and require targeted revision. Separate style nits from comprehension defects; never substitute word counts or keyword hits for judgment.
- Record concisely in the existing review report: reviewed file `ref`/`digest`, opening + scenario locations with short quotes, comprehension verdict (deliverable/acceptance/open decisions), and concrete gaps. On rework, reread changed blocks and affected clauses on the new `ref`/`digest` (unchanged sections may cite the prior round's verified `ref`/`digest` + confirmation that nothing changed or was invalidated by new context). Never claim Web visual parity without inspecting the live Web surface.
