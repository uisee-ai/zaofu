# Design-Impl Game Review Formats

## Single-Reviewer Output Format

```text
## Fact Baseline
...

## Adjudication Table
| subsystem | divergence | design argument | impl argument | verdict | class | evidence | action |

## Architecture Directions
| direction | north_star | failure_mode | build/prune/reconcile | priority | trigger |

## Docs Lifecycle
| doc_or_path | action | reason | evidence |

## Module Maturity
| module | design | implementation_wiring | tests | status | gap |

## Backlog Candidates
| id | title | class | step | verify |

## Rejected As Drift
| idea | reason |

## Unverified Assumptions
...
```

## Fanout Shard JSON Keys

Emit compact, mergeable keys: `fact_baseline`, `coverage_matrix`, `adjudication_rows`, `findings`, `backlog_candidates`, `docs_lifecycle_actions`, `module_maturity`, `rejected_as_drift`, `unverified_assumptions`, `evidence_refs`.

Baseline collection helpers:
```bash
git status --short --branch && git log --oneline -30
find docs/design -maxdepth 1 -name '[0-9][0-9]-*.md' | sort | tail
```
