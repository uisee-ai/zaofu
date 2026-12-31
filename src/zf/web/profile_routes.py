"""Project profile Web API (doc 102 B6) — detect + recommend.

Sibling router (server oversized 纪律). Materialize/init mutations go through
the server's existing token-gated init action, and filesystem probing honors
read_only, configured Web credentials, and sensitive-path exclusions.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

_SENSITIVE_SYSTEM_PREFIXES = (
    "/etc",
    "/proc",
    "/sys",
    "/root",
    "/boot",
    "/dev",
    "/run",
    "/var/run",
)
_SENSITIVE_HOME_REL = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".config/gcloud",
)


def _sensitive_probe_roots() -> tuple[Path, ...]:
    roots = [Path(prefix) for prefix in _SENSITIVE_SYSTEM_PREFIXES]
    try:
        home = Path.home().resolve(strict=False)
        roots.extend((home / rel).resolve(strict=False) for rel in _SENSITIVE_HOME_REL)
    except Exception:
        pass
    return tuple(roots)


def _resolve_safe_probe_root(raw_path: str) -> Path:
    try:
        candidate = Path(raw_path).expanduser().resolve(strict=False)
    except OSError as exc:
        raise HTTPException(status_code=403, detail="invalid probe path") from exc
    if candidate == Path("/"):
        raise HTTPException(status_code=403, detail="probing sensitive host path is forbidden")
    for blocked in _sensitive_probe_roots():
        try:
            resolved_blocked = blocked.resolve(strict=False)
        except OSError:
            resolved_blocked = blocked
        if candidate == resolved_blocked or candidate.is_relative_to(resolved_blocked):
            raise HTTPException(status_code=403, detail="probing sensitive host path is forbidden")
    try:
        exists = candidate.exists() and candidate.is_dir()
    except OSError as exc:
        raise HTTPException(status_code=403, detail="probe path access denied") from exc
    if not exists:
        raise HTTPException(status_code=404, detail="path not found")
    return candidate


def build_profile_router(
    *,
    read_only: bool = False,
    authorize_probe: Callable[..., dict | None] | None = None,
    session_cookie: Callable[[Request], str | None] | None = None,
) -> APIRouter:
    router = APIRouter()

    def _require_probe_access(
        request: Request,
        authorization: str | None,
        x_zf_web_token: str | None,
    ) -> None:
        if read_only:
            raise HTTPException(status_code=403, detail="filesystem probing disabled in read-only mode")
        from zf.web.local_login import current_grant

        auth_configured = bool(
            os.environ.get("ZF_WEB_ACTION_TOKEN", "")
            or os.environ.get("ZF_WEB_PASSCODE", "")
            or "zf.access" in request.scope
            or current_grant.get() is not None
        )
        if auth_configured and authorize_probe is not None:
            error = authorize_probe(
                "profile-detect",
                authorization=authorization,
                x_zf_web_token=x_zf_web_token,
                web_session_token=session_cookie(request) if session_cookie is not None else None,
            )
            if error is not None:
                raise HTTPException(
                    status_code=int(error.get("_status_code", 403)),
                    detail=str(error.get("reason") or "unauthorized"),
                )

    @router.get("/profile-bootstrap", response_class=HTMLResponse)
    def profile_bootstrap_ui() -> str:
        return _BOOTSTRAP_HTML

    @router.get("/api/presets")
    def presets() -> dict:
        """Archetype catalog for the wizard: validated prod flows + lightweight
        preset fallback (doc 102 §6.2)."""
        from zf.core.config.presets import PRESET_DESCRIPTIONS, get_preset
        from zf.core.profile.flows import list_flows_detailed

        items: list[dict] = []
        for f in list_flows_detailed():
            items.append({
                "name": f["id"], "description": f["description"],
                "roleCount": f["roles"], "kind": "flow", "backend": f["backend"],
            })
        for name in ("minimal", "code-assist"):
            roles = [r.get("name", "") for r in get_preset(name).get("roles", [])
                     if isinstance(r, dict) and r.get("name")]
            items.append({
                "name": name, "description": PRESET_DESCRIPTIONS.get(name, ""),
                "roleCount": len(roles), "kind": "preset", "backend": "",
            })
        return {"presets": items}

    @router.get("/api/profile/detect")
    def profile_detect(
        request: Request,
        path: str = Query(default="."),
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> dict:
        _require_probe_access(request, authorization, x_zf_web_token)
        root = _resolve_safe_probe_root(path)
        from zf.core.profile.detector import detect

        return detect(root).to_dict()

    @router.get("/api/profile/recommend")
    def profile_recommend(
        request: Request,
        path: str = Query(default="."),
        intent: str = Query(default="build"),
        stack: str | None = Query(default=None),
        surface: str | None = Query(default=None),
        scale: str | None = Query(default=None),
        backend: str = Query(default="claude"),
        authorization: str | None = Header(default=None),
        x_zf_web_token: str | None = Header(default=None),
    ) -> dict:
        from zf.core.profile.detector import declared_profile, detect
        from zf.core.profile.recommender import recommend

        if stack:
            try:
                profile = declared_profile(stack, surface or "")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            declared = True
        else:
            _require_probe_access(request, authorization, x_zf_web_token)
            root = _resolve_safe_probe_root(path)
            profile = detect(root)
            declared = False
        rec = recommend(profile, intent, declared=declared, scale=scale, backend=backend)
        return {"profile": profile.to_dict(), "recommendation": rec.to_dict()}

    return router


_BOOTSTRAP_HTML = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8"/>
<title>ZaoFu — Project Bootstrap</title>
<style>
 body{font:14px/1.5 system-ui,sans-serif;max-width:840px;margin:2rem auto;padding:0 1rem;color:#1a1a2e}
 h1{font-size:20px}
 .row{display:flex;gap:.5rem;align-items:center;margin:.5rem 0;flex-wrap:wrap}
 input,select{padding:.4rem;border:1px solid #ccc;border-radius:6px;font:inherit}
 input[type=text]{flex:1;min-width:260px}
 button{padding:.45rem .9rem;border:0;border-radius:6px;background:#3b3b98;color:#fff;cursor:pointer}
 button:disabled{opacity:.5}
 .card{border:1px solid #e0e0ec;border-radius:10px;padding:1rem;margin-top:1rem;background:#fafaff}
 .pill{display:inline-block;background:#e8e8ff;border-radius:99px;padding:.1rem .6rem;margin:.1rem;font-size:12px}
 .warn{color:#b00020;background:#ffeef0;border-radius:6px;padding:.5rem;margin-top:.5rem}
 .muted{color:#666;font-size:12px}
 code{background:#eee;padding:.05rem .3rem;border-radius:4px}
</style>
</head>
<body>
<h1>ZaoFu — Project Bootstrap 推荐器</h1>
<p class="muted">探测项目栈 → 推荐 zf.yaml(几个 stage / 几个 role)→ 初始化。CLI 等价:<code>zf profile bootstrap</code></p>
<div class="row">
  <input type="text" id="profile-path" placeholder="项目目录路径,如 /path/to/zaofu" />
  <select id="profile-intent">
    <option value="build">build</option>
    <option value="refactor">refactor</option>
    <option value="review">review</option>
    <option value="maintain">maintain</option>
  </select>
  <button id="detect-btn">探测 + 推荐</button>
</div>
<div id="result"></div>

<div class="card" id="init-card" style="display:none">
  <h3>初始化(Web 入口)</h3>
  <div class="row">
    <input type="text" id="init-token" placeholder="X-Zf-Web-Token(token-gated)" />
    <button id="init-btn">Initialize（含 profile overlay）</button>
  </div>
  <div id="init-result" class="muted"></div>
</div>

<script>
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function detect() {
  const path = $('profile-path').value.trim();
  const intent = $('profile-intent').value;
  const token = $('init-token')?.value.trim() || '';
  const headers = token ? { 'X-Zf-Web-Token': token } : {};
  $('result').innerHTML = '<p class="muted">探测中…</p>';
  const resp = await fetch(`/api/profile/recommend?path=${encodeURIComponent(path)}&intent=${encodeURIComponent(intent)}`, { headers });
  if (!resp.ok) { $('result').innerHTML = `<div class="warn">探测失败:${esc(resp.status)}</div>`; return; }
  const { profile, recommendation } = await resp.json();
  const units = profile.units.map(u => `<span class="pill" data-testid="unit">${esc(u.root)}: ${esc(u.language)}/${esc(u.surface)}</span>`).join('');
  const checks = recommendation.required_checks.map(c => `<code>${esc(c)}</code>`).join(' ');
  const roles = recommendation.roles.map(esc).join(', ');
  $('result').innerHTML = `
    <div class="card">
      <div>探测: layout=<b>${esc(profile.layout)}</b> · confidence=<b>${esc(profile.confidence)}</b> · fullstack=<b data-testid="fullstack">${esc(profile.is_fullstack)}</b></div>
      <div style="margin:.4rem 0">${units}</div>
      <hr/>
      <div>推荐 archetype: <b data-testid="archetype">${esc(recommendation.archetype)}</b>
        <span class="muted">(${esc(profile.units.length)} 个单元)</span></div>
      <div>roles(<b data-testid="role-count">${esc(recommendation.roles.length)}</b> 个): ${roles}</div>
      <div>harness_profile: <b data-testid="harness-profile">${esc(recommendation.harness_profile)}</b></div>
      <div>required_checks: ${checks || '(空)'}</div>
      ${recommendation.misroute ? `<div class="warn" data-testid="misroute">⚠ ${esc(recommendation.misroute)}</div>` : ''}
    </div>`;
  $('init-card').style.display = 'block';
}
async function doInit() {
  const root = $('profile-path').value.trim();
  const token = $('init-token').value.trim();
  $('init-result').textContent = '初始化中…';
  const resp = await fetch('/api/workspace/projects/init', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Zf-Web-Token': token },
    body: JSON.stringify({ root, preset: $('result').querySelector('[data-testid=archetype]')?.textContent, apply_profile: true })
  });
  const body = await resp.json().catch(() => ({}));
  $('init-result').innerHTML = resp.ok
    ? `<span data-testid="init-ok">✅ initialized: ${esc(body.state_dir || '')}</span>`
    : `<span class="warn" data-testid="init-err">❌ ${esc(resp.status)}: ${esc(body.reason || body.detail || 'unauthorized')}</span>`;
}
$('detect-btn').addEventListener('click', detect);
$('init-btn').addEventListener('click', doInit);
</script>
</body>
</html>
"""
