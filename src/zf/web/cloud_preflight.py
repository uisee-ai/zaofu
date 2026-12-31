"""Model-free cloud onboarding probes. Never return CLI output to the client."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
import time

from zf.runtime.provider_sandbox import probe_codex_sandbox
from zf.web.managed_project_tools import reviewed_mode

_lock = Lock()
_cache: tuple[float, bool, list[dict]] | None = None


def pytest_ready(root: Path) -> bool:
    """Use the Diff runner's interpreter, isolation, and collection flags."""
    from zf.web.main_bot_review_checks import _argv

    try:
        (root / "test_runtime.py").write_text("def test_runtime(): assert True\n", encoding="utf-8")
        return subprocess.run(
            _argv("test_runtime.py"), cwd=root, timeout=6, check=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"HOME": str(root), "PATH": os.defpath, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def cloud_preflight(managed) -> list[dict]:
    global _cache
    if not managed or managed.hosting != "cloud":
        return []
    reviewed = reviewed_mode()
    with _lock:
        if _cache and _cache[0] > time.monotonic() and _cache[1] == reviewed:
            return _cache[2]
        sandbox = tests = False
        try:
            with TemporaryDirectory(prefix="zf-cloud-preflight-") as tmp:
                root = Path(tmp)
                sandbox = not probe_codex_sandbox(root, permission_profile=":read-only", timeout_s=4)["returncode"]
                tests = pytest_ready(root)
        except (OSError, UnicodeError):
            pass
        checks = [
            {"name": "Codex sandbox", "ok": sandbox, "optional": reviewed, "detail": "Read-only shell ready." if sandbox else
             ("Native shell unavailable. Main Agent Ask uses reviewed project files only."
              if reviewed else "Native shell unavailable. Codex Ask requires a compatible sandbox.")},
            {"name": "pytest", "ok": tests, "detail": "Diff test passed." if tests else
             "Diff cannot run Python tests. Check the runtime image."},
        ]
        if os.environ.get("ZF_PROJECT_SANDBOX"):
            checks.append({"name": "Cloud project shell", "optional": True,
                           "ok": os.environ["ZF_PROJECT_SANDBOX"] == "zfc.sandbox.v1",
                           "detail": "Backend selection only. Full Access checks permission and readiness per command."})
        _cache = (time.monotonic() + 60, reviewed, checks)
        return checks


def cloud_start(managed, state, backends: list[dict], checks: list[dict]) -> dict | None:
    """Offer a fast path only for bound cloud workspaces with a known assistant."""
    if not managed or managed.hosting != "cloud" or not managed.project_root:
        return None
    default = os.environ.get("ZF_MANAGED_DEFAULT_ASSISTANT", "")
    if not default:
        # Compatible with existing single-client templates, without relying on profile names.
        clients = [key for key, name in (("codex", "ZF_CPA_CODEX_URL"), ("claude-code", "ZF_CPA_CLAUDE_URL"))
                   if os.environ.get(name)]
        if len(clients) == 1:
            default = clients[0]
    detected = {row["id"] for row in backends if row.get("detected")}
    selected = state.backend or default
    ready = bool(selected and selected in detected and (not state.mixed_enabled or state.verify_backend in detected))
    return {
        "assistant": selected if ready else "",
        "ready": ready and bool(checks) and all(check["ok"] or check.get("optional", False) for check in checks),
        "reviewed_files": reviewed_mode(),
    }
