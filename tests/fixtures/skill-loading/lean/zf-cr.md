# ZaoFu review

Confirm target and scope. Stay read-only, including caches, events and services. Report any checks requiring writes or external effects. Delegate only on explicit request.

Trace the changed behavior through reachable callers, authority, contracts, failure paths and tests. Check replay and evidence against the ledger, canonical stores, required sidecars and projections. Use design 142 and the index if available, or the manual in exports. Missing private documents alone do not establish defects. For broader work use [architecture](references/architecture.md) or [full review](references/full-review.md) as requested.

Report new findings by severity, with file/line, trigger, observed impact and verification. Separate inference and gaps from verified facts. State coverage and tests even with no findings.

External logs require an explicit `ZF_VALIDATION_PROJECT` and [resolver](scripts/validation_paths.py). Redact evidence. For command-only requests check local CLI help and provide an ephemeral read-only command with approval never, without running it.
