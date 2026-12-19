# Provider Contract Parity

Inventory:
- Provider names, env vars, model routing, and default model selection.
- Request/response schema, streaming chunks, and error normalization for CLI/TUI/web/gateway.
- Structured function/tool-call schemas, `tool_choice`, stable tool-call IDs across replay, retry/timeout/abort/fallback.

Rules & Verification:
- Keep adapters behind a stable interface; document explicit fallback when a feature is unsupported.
- Run at least one real-provider smoke test (normal chat + tool call) when credentials exist; otherwise record exact missing env vars and keep row open unless mocks are permitted.
