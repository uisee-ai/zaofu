# Tool & Skill Parity

Inventory:
- Built-in tools, external plugin/tool discovery, JSON schemas, defaults, validation.
- Permission checks, dangerous-action gates, sandbox/workdir/env isolation, error normalization & retries.
- Skill discovery paths, frontmatter parsing, routing metadata, precedence, and project-local overrides.

Rules & Verification:
- Keep tools registered with structured schemas (never collapse into free-form prompts).
- Keep generic workflow profiles free of project-specific skill names.
- Run a real-provider tool-call path when credentials exist plus a deterministic local registry/schema test.
