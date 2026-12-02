# Web UI & TUI Parity

Inventory:
- Web chat session create/list/resume/delete, send/SSE streaming/cancellation/errors.
- Model/provider selector, persisted settings, run/dashboard views (task status, trace, logs, cost).
- TUI navigation/chat/shortcuts/resize/theme and gateway notifications when scoped.

Rules & Verification:
- Point UI/TUI clients at the replacement backend API (never source server or mock endpoints); share one session/message model where practical.
- Provide browser or terminal evidence proving interactive send/SSE/action flows work; static page render is insufficient.
