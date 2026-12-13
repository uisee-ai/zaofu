---
name: zf-browser-e2e-contract
description: "Prepare or review a contracted Docker/Playwright browser check in a clean checkout. Use when the project selects this runner or requests the ZaoFu Docker browser convention."
---

# ZaoFu Browser E2E Contract

Contract for authorized Docker/Playwright browser gates and clean-checkout browser verification. Keep CLI, library, service, or alternative browser runners on their contracted entry points. Runner-vs-product failure taxonomy and structured verification report fields are owned by `zf-yoke-test-evaluator-role-context` (cite it rather than forking a second taxonomy). See [Browser Evidence & Recovery Details](references/browser-evidence-and-recovery.md) for clean-checkout dependency setup, delta-gate behavior, `container-media-index.v1`, and report schema pointers.

## Core Docker / Playwright Rules

- **Contract precedence**: Preserve an exact browser command, image, network, read-only mount, or `tmpfs` security boundary supplied by the canonical Task, PRD, or owner contract byte-for-byte. Treat the `mcp/playwright:latest` host-network pattern below strictly as an authorized fallback when no exact command is pinned.
- **Shared host evidence first**: For Candidate Readers, check authorized shared host evidence (`zf-harness-verification-checklist`) before launching a new container run.
- **State & networking**: Respect `zf.yaml` and `project.state_dir` (never hardcode `.zf`). Start local API/UI services on `0.0.0.0` so containers can reach them; use host networking only when the contract does not pin another network boundary.
- **UID/GID & entrypoint**: Run with host UID/GID (`--user "$(id -u):$(id -g)"`) and writable container HOME/cache so mounted workdirs remain writable. `mcp/playwright:latest` defaults to an MCP server entrypoint — **always** override with `--entrypoint bash -lc` (or the image's documented runner); never append `node`/`npm`/`playwright` directly after the image name (parsed as MCP flags -> runner failure, not product evidence).
- **Bounded setup & no Docker-in-Docker**: Bound any browser install with `timeout` (never leave `playwright install chromium` unbounded) and never wrap an existing Docker command inside another Docker invocation.

```bash
docker run --rm --network host \
  --user "$(id -u):$(id -g)" \
  --entrypoint bash \
  -v "$PWD:/work" -w /work \
  mcp/playwright:latest \
  -lc 'set -euo pipefail; "$1" test --config "$2"' bash "$playwright_bin" "$playwright_config"
```

## Task Map & Origin Readiness Checklist

- **Planning readiness is not execution success**: Before implementation, missing screenshots, traces, or browser receipts are expected future outputs, not environment blockers. Keep the plan dispatchable once it binds a runnable Docker Playwright command and assigns writable runner/config/test/evidence paths to a producer task; block only when the declared runner is unavailable/forbidden with no sanctioned equivalent.
- **Canonical tier `e2e`**: Emit strictly `e2e` for browser checks (never `browser` or `live-smoke`, which are silently dropped; separate static/package checks under `static`/`runtime`). Never stringify a Python list into a verification field or attach viewport/pointer/network/storage/refresh/screenshot ACs solely to unit tests.
- **Owner-facing origin & secure-context probe**: Record `bind_host`, `service_url`, and `browser_origin`. Always verify the **owner-facing origin** in addition to any localhost origin (`http://localhost` pass != `http://<LAN-IP>` pass). When WebCrypto or secure-context APIs apply, run a capability probe (`window.isSecureContext` and the required `crypto.subtle` operation) at the exact owner-facing origin; an unsupported insecure origin is a product failure unless a contracted fallback is tested and proven.
- **Pin-commit before any gate**: Run `git rev-parse HEAD` and confirm it equals the briefing's `target_commit`. On mismatch, report `workdir mismatch` (environment class) and stop immediately.

## Mandatory Evidence Layers & Runtime Boundary

- For every mandatory browser journey, emit:
  1. **DOM/business assertions** proving content, state, navigation, and real interaction (not just HTTP 200 or mounted root);
  2. **Screenshot / canvas-pixel evidence** proving nonblank framing and layout at declared desktop/mobile viewports (plus deterministic pixel/frame checks for canvas/media);
  3. **Dynamic demo-difference assertion** comparing before/after state, route, data, or frames so static placeholders cannot pass.
- Report exact command, URLs/ports, `bind_host`, tested origins, secure-context probe results, Docker vs pre-Docker failure, setup commands, pass/fail counts, and sidecar refs/digests (never embed image bodies in events).
- **Failure classification**: Classify Docker unavailability, `EACCES`, install timeout/exit 137, missing deps before setup, HEAD != `target_commit`, or image/CLI mismatch as environment/runner blockers (never product rework). Never use this skill to waive failing gates or install host browsers without explicit authorization.
