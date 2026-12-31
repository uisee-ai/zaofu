"""Opt in with ZF_REAL_MAIN_HANDOFF=1 on a host logged into Codex and Antigravity."""

from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

from zf.core.config.loader import load_config
from zf.web.acp_headless import AcpJsonRpcClient
from zf.web.chat_checkout import checkout_catalog
from zf.web.headless_agent import _CodexRpcClient
from zf.web.server import create_app

pytestmark = [
    pytest.mark.real_provider,
    pytest.mark.skipif(os.getenv("ZF_REAL_MAIN_HANDOFF") != "1", reason="requires explicit live provider opt-in"),
]


def test_real_main_handoff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only replace the native resume ID. Both CLIs receive real requests and produce real replies."""
    root = tmp_path / "product"
    root.mkdir()
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "workspace"))
    monkeypatch.setenv("ZF_KANBAN_WEBCHAT_RUNTIME", "durable")
    token = secrets.token_hex(24)
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", token)
    (root / "README.md").write_text("# Handoff probe\n")
    for command in (
        ["git", "init", "-q"],
        ["git", "add", "--", "README.md"],
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.hooksPath=/dev/null",
         "commit", "-qm", "test: prepare handoff fixture", "--", "README.md"],
        [sys.executable, "-m", "zf.cli.main", "init", ".", "--state-dir", str(tmp_path / "runtime"),
         "--no-workspace-register", "--skip-instruction-docs", "--no-git-hooks", "--preset", "minimal"],
    ):
        subprocess.run(command, cwd=root, check=True)
    cfg = load_config(root / "zf.yaml")
    checkout = checkout_catalog(root)["worktrees"][0]["id"]
    api = "/api/projects/default"
    codex, agy = "codex-headless", "antigravity-headless"
    submissions: list[str] = []
    lose_session = False

    def observe(cls, resume: str, field: str, submit: str) -> None:
        request = cls.request

        def call(self, method, params, **kwargs):
            if lose_session and method == resume:
                params = {**params, field: str(uuid.uuid4())}
            if method == submit:
                submissions.append(method)
            return request(self, method, params, **kwargs)

        monkeypatch.setattr(cls, "request", call)

    observe(_CodexRpcClient, "thread/resume", "threadId", "turn/start")
    observe(AcpJsonRpcClient, "session/load", "sessionId", "session/prompt")
    app = create_app(root / cfg.project.state_dir, project_root=root, config=cfg)
    with TestClient(app, headers={"x-zf-web-token": token}) as client:
        def send(backend: str, message: str, expected: str) -> str:
            turn_id = uuid.uuid4().hex
            model = os.getenv("ZF_REAL_CODEX_MODEL" if backend == codex else "ZF_REAL_AGY_MODEL")
            payload = dict(
                source="main-bot", project_id="default", thread_key="probe", conversation_id="kanban-agent:default",
                checkout_id=checkout, backend=backend, permission_profile="read_only", switch_provider=True,
                allow_profile_override=True, sync=True, turn_id=turn_id,
                message="Do not use tools, commands or files. " + message,
            )
            if model:
                payload["model"] = model
            submissions.clear()
            response = client.post(f"{api}/actions/chat-orchestrator", json={
                "actor": "web", "project_id": "default", "payload": payload,
            })
            response.raise_for_status()
            assert len(submissions) == 1
            diag = client.get(f"{api}/main-bot/turns/{turn_id}/diagnostics").json()
            assert diag["context_usage"]["session"] == expected
            return response.json()["reply"]["answer"].strip()

        question = "Return only the code from the first assistant reply. If unavailable, reply UNKNOWN."
        marker = send(codex, "Invent a random code ZQ followed by 8 uppercase letters or digits. Reply only with it.", "fresh")
        assert re.fullmatch("ZQ[A-Z0-9]{8}", marker)
        assert send(agy, question, "fresh") == marker
        lose_session = True
        for backend in (agy, codex):
            assert send(backend, question, "recovered") == marker
        lose_session = False
        client.post(f"{api}/main-bot/threads/probe/clear", json={}).raise_for_status()
        assert send(codex, question, "fresh") == "UNKNOWN"
