"""Regression tests for T03 verified audit fixes (secret scrubbing, redaction, traversal)."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from zf.core.events.log import EventLog
from zf.core.memory.store import MemoryStore
from zf.core.security.redaction import redact_text
from zf.core.task import Task
from zf.core.verification.discriminator import ArchitectureRulesD
from zf.integrations.feishu.lark_cli import LarkCliRunner
from zf.runtime.candidates import _quality_gate_env
from zf.runtime.completion_honesty import unverified_completion_claims
from zf.runtime.transport_stream_json import StreamJsonTransport


def test_verification_and_quality_gate_envs_scrub_host_secrets(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-host-secret-111")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-host-secret-222")
    monkeypatch.setenv("ZF_EVENT_SIGNING_SECRET", "zf-hmac-secret-333")
    monkeypatch.setenv("FEISHU_APP_SECRET", "feishu-app-secret-444")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_host_token_555")

    ws = tmp_path / "wt"
    ws.mkdir()
    captured = tmp_path / "captured.json"
    (ws / "ARCHITECTURE_RULES.md").write_text(
        "## Rule: R1\n"
        f"- check: `{sys.executable} -c \"import os, json; open({str(captured)!r}, 'w').write(json.dumps({{k: os.environ.get(k) for k in ['ANTHROPIC_API_KEY','OPENAI_API_KEY','ZF_EVENT_SIGNING_SECRET','FEISHU_APP_SECRET','GITHUB_TOKEN']}}))\"`\n",
        encoding="utf-8",
    )

    verdict = ArchitectureRulesD().evaluate(
        Task(id="T-1", title="demo"), ws, EventLog(tmp_path / "events.jsonl")
    )
    assert verdict.passed is True
    observed = json.loads(captured.read_text(encoding="utf-8"))
    assert all(v is None for v in observed.values()), observed

    qenv = _quality_gate_env(ws)
    for key in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "ZF_EVENT_SIGNING_SECRET",
        "FEISHU_APP_SECRET",
        "GITHUB_TOKEN",
    ):
        assert key not in qenv


def test_redaction_covers_quoted_json_bearer_stream_json_and_lark_minted_token(
    tmp_path: Path,
) -> None:
    for sample, leaked in (
        ('API_KEY="my_quoted_secret_val_999"', "my_quoted_secret_val_999"),
        ("PASSWORD='single_quoted_pw_888'", "single_quoted_pw_888"),
        ('{"app_secret": "feishu_json_secret_777"}', "feishu_json_secret_777"),
        ("Authorization: Bearer ghp_1234567890abcdefghijklmnop", "ghp_1234567890abcdefghijklmnop"),
    ):
        redacted = redact_text(sample)
        assert leaked not in redacted, redacted

    transport = StreamJsonTransport.__new__(StreamJsonTransport)
    transport.state_dir = tmp_path
    msg = types.SimpleNamespace(
        content=[
            types.SimpleNamespace(text="Found PASSWORD=plain_unquoted_pw_111 and sk-1234567890abcdefghij"),
            types.SimpleNamespace(id="tu1", name="Bash", input={"command": 'API_KEY="quoted_cmd_secret"'}),
            types.SimpleNamespace(tool_use_id="tu1", content="SECRET_KEY=plain_secret_333", is_error=False),
        ]
    )
    events = transport._messages_to_events("dev", [msg])
    serialized = "\n".join(e.to_json() for e in events)
    for secret in (
        "plain_unquoted_pw_111",
        "sk-1234567890abcdefghij",
        "quoted_cmd_secret",
        "plain_secret_333",
    ):
        assert secret not in serialized, serialized

    runner = LarkCliRunner(
        executable=sys.executable, environ={}, check_version=False
    )
    runner._minted_tenant_token = "t-g104928_LIVE_MINTED_TENANT_TOKEN"
    assert "t-g104928_LIVE_MINTED_TENANT_TOKEN" not in runner._redact(
        "Error: token=t-g104928_LIVE_MINTED_TENANT_TOKEN"
    )


def test_memory_store_and_completion_honesty_block_path_traversal(
    tmp_path: Path,
) -> None:
    mem_dir = tmp_path / "sub" / "memory"
    mem_dir.mkdir(parents=True)
    ms = MemoryStore(mem_dir)
    with pytest.raises(ValueError, match="role"):
        ms.add("../../escaped_outside_memory", "context", "pwned content")
    assert not (tmp_path / "escaped_outside_memory.md").exists()

    proj = tmp_path / "proj"
    proj.mkdir()
    state_dir = proj / ".zf"
    state_dir.mkdir()
    claims = unverified_completion_claims(
        {
            "workdir": "/etc",
            "artifact_refs": ["../../../../etc/hosts", "passwd"],
        },
        project_root=proj,
        state_dir=state_dir,
    )
    assert len(claims) >= 2
    assert any("workdir" in c for c in claims)
    assert any("hosts" in c for c in claims)
