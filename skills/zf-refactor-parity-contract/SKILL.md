---
name: zf-refactor-parity-contract
description: "Unified parity contract for agent refactors across provider/model adapters, tools/skills, memory/context, and Web UI/TUI surfaces."
stages: [impl, verify]
tags: [parity, "parity:provider", "parity:tools", "parity:skills", "parity:memory", "parity:context", "parity:webui", "parity:tui"]
---

# Refactor Parity Contract

Use this skill when implementing or verifying replacement modules in a refactor.
Build a source-to-target parity matrix for each scoped dimension; every row must
cite source ref, target ref, status, and a verification command or evidence ref.

## Scoped Dimensions (load only matching reference)

| Scope | Reference | Key verification bar |
|---|---|---|
| `provider` | [Provider Contract](references/provider-contract.md) | Structured tool calls, streaming/retries, real-provider smoke when creds exist |
| `tools` / `skills` | [Tool & Skill](references/tool-skill.md) | Structured tool schemas, deterministic skill precedence, real or schema test |
| `memory` / `context` | [Memory & Context](references/memory-context.md) | Deterministic prompt layering, fact-preserving compaction, resume proof |
| `webui` / `tui` | [Web UI & TUI](references/webui-tui.md) | Live backend API/SSE wiring, interactive transcript/dashboard/TUI evidence |

## Shared Rules

- Keep adapters behind stable interfaces; never leak divergent payloads or mock
  endpoints into core, memory, or UI callers.
- Preserve executable IDs, schemas, permissions, and failure normalization.
- Do not emit final pass while any P0/P1 parity row is missing, stubbed,
  unwired, or verified by static rendering alone.
