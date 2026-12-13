---
name: source-verification
description: "Use when a build or scan relies on a version-specific API, a protocol detail, or a claim about an existing capability. Consult the method to select and cite evidence when sources are missing or disagree."
---

# Source Verification

Before writing code or scan conclusions about external frameworks, APIs, or protocols, verify sources. **Training memory
is not a source**—it has no version number, and frameworks change APIs with every major release. Calls written from memory that
"look right" are a common cause of verify rejections and silent production errors.

## Decision: when lookup is required

- Calling **external framework/library APIs** (parameters, return values, lifecycle, defaults);
- Relying on **protocol/format details** (HTTP semantics, JSONL, SDK event streams);
- Making **version-dependent** judgments (which version introduced a feature, what was deprecated);
- Making factual claims in scan reports such as "system X supports/does not support Y."

**No lookup needed**: basic language syntax or behavior of the repo's own code (read the code/run tests directly;
that is a higher authority).

## Authority hierarchy (high → low)

1. **Existing code and tests in the target repo**—follow the project's usage; report proposed convention changes first;
2. **The version pinned in the dependency manifest + official documentation/CHANGELOG for that version**;
3. **Dependency source code** (when documentation is missing, read the implementation in node_modules / site-packages directly);
4. Well-maintained community resources (cite sources);
5. Training memory—**fit only for hypotheses, never evidence**; use it to draft, but verify against
   1-3 before writing to disk.

## Workflow

1. **Identify the version**: read the dependency manifest (package.json / pyproject.toml / lockfile);
   do not guess or substitute "the latest version";
2. **Grep existing code first**: check whether the target repo already has the capability you intend to introduce (symbols/similar implementations)—
   reuse it or explain why not; do not build a parallel implementation (a frequent failure in tasks that adapt existing work);
3. **Consult authoritative sources**: gather evidence using the hierarchy above and record sources;
4. **Implement from sources**: use documented patterns without mixing versions;
5. **Escalate conflicts**: when official recommendations conflict with repo conventions, distinguish verifiable facts from owner preferences. Present both sources and request a decision only if an unresolved preference affects the result.

## Claims and sources (integration with evidence_refs)

- For non-obvious external usage, cite sources in reports/completion events: use actual paths for repo evidence
  and `<scheme>:<value>` syntax for external evidence (e.g., `url:https://...`,
  `doc:express@5-migration`), consistent with the done-contract ref convention;
- If a judgment must be written to disk without an authoritative source, explicitly mark it **UNVERIFIED** and state
  the assumptions behind it—labeled assumptions allow targeted verify checks; fabricated "facts"
  are exposed only when something breaks later.

## Countering rationalizations

| Excuse | Reality |
|---|---|
| "I know this framework" | You know the version from your training cutoff. Check the version in the dependency manifest first. |
| "Looking up docs takes too long" | A verify rejection and rework cycle takes far longer than one documentation lookup—and costs real money. |
| "This is probably the API" | Probably = no source in evidence_refs. Write UNVERIFIED or look it up. |
| "Everyone in the community writes it this way" | Community patterns often depend on old versions. Prefer official sources when available. |
