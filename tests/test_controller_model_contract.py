"""Exercise the model-bound clients without a real inference credential."""

import json
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.test_controller_managed import managed as managed
from tests.test_controller_workspace import workspace as workspace
from zf.core.config.cpa_models import CPAModelPolicy
from zf.integrations.controller import (
    cpa_client,
    execution,
    model_catalog,
    model_guard,
    model_receipts,
    terminal_execution,
)
from zf.runtime.provider_usage import ProviderCallNotStarted

CLIENTS = {"codex", "claude-code"}
MODELS = {"kimi-k2.8-code": sorted(CLIENTS), "gpt-6-astra": sorted(CLIENTS)}
POLICY = CPAModelPolicy.parse(
    {
        "version": 1,
        "models": MODELS,
        "defaults": dict.fromkeys(CLIENTS, "kimi-k2.8-code"),
    },
    CLIENTS,
)


@pytest.fixture
def upstream():
    calls = []

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, content, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Request-Id", "req_" + "a" * 20)
            if self.headers.get("user-agent") == "provider-id-fixture":
                self.send_header("X-OAI-Request-Id", str(uuid4()))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            self.reply(
                200,
                json.dumps({"data": [{"id": model} for model in MODELS]}).encode(),
                "application/json",
            )

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(
                (
                    self.path,
                    body["model"],
                    self.headers.get("Authorization"),
                    self.headers.get("x-api-key"),
                )
            )
            self.reply(200, b'data: {"completed":true}\n\n', "text/event-stream")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize(
    "client, path", [("codex", "responses"), ("claude", "messages")]
)
@pytest.mark.parametrize("model", MODELS)
def test_native_guard_authorizes_each_call_and_keeps_exact_receipt(
    upstream, tmp_path, monkeypatch, client, path, model
):
    origin, calls = upstream
    key = tmp_path / "test-inference-key"
    key.write_text("fixture-only")
    db = tmp_path / "receipts.sqlite3"
    monkeypatch.setenv("ZF_CPA_CODEX_URL", origin + "/v1")
    monkeypatch.setenv("ZF_CPA_CLAUDE_URL", origin)
    grant = str(uuid4())
    current = [True]

    def check(selected_client, selected, token):
        return (
            current[0]
            and selected_client == ("claude-code" if client == "claude" else "codex")
            and selected == model
            and token == grant
        )

    app = model_guard.create_app(check=check, key_file=key, receipt_db=db)
    env = {
        "ZF_CPA_MODEL_GUARD": "1",
        cpa_client.URL_VARIABLE[client]: "http://127.0.0.1:16837/" + client,
    }
    argv, env = cpa_client.native_command(
        client, ["--zf-cpa-grant", grant, "--model", model], env, tmp_path / "absent"
    )
    assert argv[-2:] == ["--model", model] and "--zf-cpa-grant" not in argv
    auth = (
        {"Authorization": "Bearer " + env["ZF_CPA_INFERENCE_KEY"]}
        if client == "codex"
        else {"x-api-key": env["ANTHROPIC_AUTH_TOKEN"]}
    )
    with TestClient(app) as web:
        assert web.get(f"/{client}/v1/models").json()["data"][0]["id"] in MODELS
        endpoint = f"/{client}/v1/{path}"
        assert web.post(endpoint, json={"model": model}).status_code == 403
        assert (
            web.post(endpoint, headers=auth, json={"model": "other"}).status_code == 403
        )
        assert not calls
        first = web.post(endpoint, headers=auth, json={"model": model})
        assert first.status_code == 200 and "completed" in first.text
        assert calls == [
            (
                "/v1/" + path,
                model,
                "Bearer fixture-only",
                "fixture-only" if client == "claude" else None,
            )
        ]
        assert model_receipts.single_request(grant, db) == first.headers["x-request-id"]
        current[0] = False
        assert (
            web.post(endpoint, headers=auth, json={"model": model}).status_code == 403
            and len(calls) == 1
        )
        current[0] = True
        assert (
            web.post(endpoint, headers=auth, json={"model": model}).status_code == 200
        )
        assert model_receipts.single_request(grant, db) is None


def test_discovery_budget_and_default_intersection(upstream, monkeypatch):
    origin, _ = upstream
    config = SimpleNamespace(workspace_id="test", cpa_model_policy=POLICY)
    context = SimpleNamespace(
        config=SimpleNamespace(
            observability=SimpleNamespace(controller=SimpleNamespace(project_id="qa"))
        )
    )
    binding = config, {"deployment_id": "qa-deploy"}, context

    class Transport:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def request(self, method, path, body):
            assert method == "POST" and body["project_id"] == "qa"
            return dict(
                version=1,
                client=body["client"],
                digest=POLICY.digest,
                default=POLICY.defaults[body["client"]],
                models=["gpt-6-astra"],
            )

    monkeypatch.setenv("ZF_CPA_CODEX_URL", origin + "/v1")
    monkeypatch.setenv("ZF_CPA_MODEL_GUARD", "1")
    monkeypatch.setattr(model_catalog, "WorkspaceTransport", Transport)
    monkeypatch.setattr(execution, "current_policy", lambda *_: {"version": 2})
    allowed, checked = model_catalog.options(binding, "codex")
    assert allowed == ["gpt-6-astra"] and checked
    with pytest.raises(model_catalog.ModelAccessError, match="model_not_allowed"):
        model_catalog.resolve(binding, "codex", "")
    assert model_catalog.resolve(binding, "codex", "gpt-6-astra") == "gpt-6-astra"


def test_direct_cli_surfaces_revocation_on_the_current_turn(tmp_path):
    key = tmp_path / "fixture"
    key.write_text("isolated-fixture")
    env = {"ZF_CPA_ACCESS_PATH":"direct", "ZF_CPA_CLAUDE_URL":"https://pool.example.test",
           "CLAUDE_CODE_MAX_RETRIES":"10", "CLAUDE_CODE_OAUTH_TOKEN":"personal-fixture"}
    _, effective = cpa_client.native_command("claude", [], env, key_file=key)
    assert effective["CLAUDE_CODE_MAX_RETRIES"] == "0" and "CLAUDE_CODE_OAUTH_TOKEN" not in effective
    assert effective["ANTHROPIC_AUTH_TOKEN"] == key.read_text()
    with pytest.raises(ValueError):
        cpa_client.native_command("codex", [], env, key_file=key)
    mixed = {**env, "ZF_CPA_PERSONAL_CLIENT": "codex"}
    argv, effective = cpa_client.native_command("codex", ["--version"], mixed, key_file=tmp_path / "absent")
    assert argv == [str(cpa_client.NATIVE_BIN / "codex"), "--version"]
    assert effective == mixed
    with pytest.raises(ValueError, match="endpoint unavailable"):
        cpa_client.native_command("claude", [], {**mixed, "ZF_CPA_CLAUDE_URL": ""}, key_file=key)


def test_direct_turns_and_terminal_use_profile_model_without_reserving(managed, monkeypatch):
    from tests.test_web_terminal_runtime import FakeBackend, _config
    from zf.web.terminal_service import TerminalService

    config, peer, context, credentials = managed
    policy = CPAModelPolicy.parse({"version": 2, "access_path": "direct", "models": MODELS,
                                   "defaults": dict.fromkeys(CLIENTS, "gpt-6-astra")}, CLIENTS)
    config = replace(config, cpa_model_policy=policy, provider_modes=dict.fromkeys(CLIENTS, "managed_cpa"))
    binding = config, credentials, context
    monkeypatch.setenv("ZF_CPA_ACCESS_PATH", "direct")
    monkeypatch.delenv("ZF_CPA_MODEL_GUARD", raising=False)
    monkeypatch.setattr(execution, "project_binding", lambda _: binding)
    monkeypatch.setattr(terminal_execution, "project_binding", lambda _: binding)
    monkeypatch.setattr(model_catalog, "options", lambda *_: (list(MODELS), "checked"))

    class Agent:
        backend_id = "codex-headless"

        @execution.managed_turn
        def run_turn(self, **values):
            assert values["model"] == "gpt-6-astra" and cpa_client.ACTIVE_GRANT.get() is None
            return SimpleNamespace(status="completed", provider_session_id="", usage={})

    for thread in ("kanban", "channel"):
        Agent().run_turn(cwd=context.project_root, thread_id=thread)
    backend = FakeBackend()
    service = TerminalService(project_id=context.config.observability.controller.project_id,
        project_root=context.project_root, state_dir=context.state_dir, config=_config(),
        allowed_providers=["codex"], backend=backend, usage_binding_wait_seconds=0)
    term = service.create_session(slot="qa", provider="codex", model="gpt-6-astra")
    try:
        assert backend.provider_args[-1][-2:] == ("--model", "gpt-6-astra")
        assert "--zf-cpa-grant" not in backend.provider_args[-1]
        assert service.create_session(slot="qa", provider="codex").session_id == term.session_id
        assert not peer.budgets
    finally:
        service.stop_session(term.session_id)
    import time
    deadline = time.monotonic() + 5
    while any(r["status"] == "running" for r in execution.Ledger(config.state_dir).rows("execution")):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    with execution.WorkspaceTransport(config, credentials) as transport:
        assert execution.reconcile_executions(config, credentials, transport, [context]) == 0
    rows = execution.Ledger(config.state_dir).rows("execution")
    assert all(r["status"] == "settled" and "budget" not in r["body"] for r in rows)
    assert not peer.budgets



@pytest.mark.parametrize("direct", [True, False])
def test_managed_claude_sdk_admits_once_and_uses_workspace_cli(managed, monkeypatch, direct):
    import claude_agent_sdk as sdk
    from zf.web.claude_sdk_headless import ClaudeSdkHeadlessBackend

    config, peer, context, credentials = managed
    config = replace(config, cpa_model_policy=replace(POLICY, direct=direct),
                     provider_modes=dict.fromkeys(CLIENTS, "managed_cpa"))
    binding = config, credentials, context
    monkeypatch.setattr(execution, "project_binding", lambda _: binding)
    monkeypatch.setattr(model_catalog, "project_binding", lambda _: binding)
    monkeypatch.setattr(model_catalog, "options", lambda *_: (list(MODELS), "checked"))
    monkeypatch.setenv("ZF_CPA_CLAUDE_URL", "https://workspace.invalid")
    monkeypatch.setenv("ZF_CPA_ACCESS_PATH", "direct" if direct else "guard")
    monkeypatch.setenv("ZF_CPA_MODEL_GUARD", "0" if direct else "1")
    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "sdk")
    monkeypatch.delenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", raising=False)
    key = context.project_root / "fixture-key"
    if direct:
        key.write_text("mock-direct-credential")
    monkeypatch.setattr(cpa_client, "KEY_FILE", key)
    monkeypatch.setattr("shutil.which", lambda name: str(cpa_client.WRAPPER_BIN / name))
    seen = []

    async def capture(*, prompt, options):
        seen.append(options)
        yield {"content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 4, "output_tokens": 1}}

    monkeypatch.setattr(sdk, "query", capture)
    agent = ClaudeSdkHeadlessBackend(sdk_module=sdk)
    args = dict(prompt="hello", cwd=context.project_root, system_prompt="test", thread_id="chat",
                provider_session_id="", on_session_id=lambda _: None, on_message=None, timeout_s=10,
                permission_profile="project_writer")
    with pytest.raises(ProviderCallNotStarted):
        agent.run_turn(**args, model="hidden")
    assert not seen
    result = agent.run_turn(**args)
    assert result.ok and result.usage["_controller_accounted"]
    options, = seen
    assert options.cli_path == str(cpa_client.WRAPPER_BIN / "claude")
    assert options.model == POLICY.defaults["claude-code"]
    assert options.permission_mode == "default" and callable(options.can_use_tool)
    assert len(peer.budgets) == (0 if direct else 1)
    assert options.env == ({} if direct else {cpa_client.GRANT_ENV: peer.budgets[0]["id"]})
    assert cpa_client.ACTIVE_GRANT.get() is None


def test_managed_turn_and_terminal_use_same_selected_model(managed, monkeypatch):
    from tests.test_web_terminal_runtime import FakeBackend, _config
    from zf.web.terminal_service import TerminalService
    from zf.web.terminal_backend import TerminalRuntimeError

    config, peer, context, credentials = managed
    config = replace(
        config,
        cpa_model_policy=POLICY,
        provider_modes=dict.fromkeys(CLIENTS, "managed_cpa"),
    )
    binding = config, credentials, context
    monkeypatch.setenv("ZF_CPA_MODEL_GUARD", "1")
    monkeypatch.setattr(execution, "project_binding", lambda _: binding)
    monkeypatch.setattr(terminal_execution, "project_binding", lambda _: binding)
    monkeypatch.setattr(model_catalog, "options", lambda *_: (list(MODELS), "checked"))

    class Agent:
        backend_id = "claude-headless"

        @execution.managed_turn
        def run_turn(self, **values):
            assert cpa_client.ACTIVE_GRANT.get() == peer.budgets[-1]["id"]
            assert values["model"] == peer.budgets[-1]["input"]["model"]
            return SimpleNamespace(status="completed", provider_session_id="", usage={})

    Agent().run_turn(
        cwd=context.project_root, thread_id="channel-member", model="gpt-6-astra"
    )
    Agent().run_turn(cwd=context.project_root, thread_id="kanban")
    assert [b["input"]["model"] for b in peer.budgets] == [
        "gpt-6-astra",
        "kimi-k2.8-code",
    ]
    assert all(b["input"]["model_policy_digest"] == POLICY.digest for b in peer.budgets)
    assert cpa_client.ACTIVE_GRANT.get() is None
    with pytest.raises(ProviderCallNotStarted):
        Agent().run_turn(cwd=context.project_root, thread_id="kanban", model="hidden")
    backend = FakeBackend()
    service = TerminalService(
        project_id=context.config.observability.controller.project_id,
        project_root=context.project_root,
        state_dir=context.state_dir,
        config=_config(),
        allowed_providers=["codex"],
        backend=backend,
        usage_binding_wait_seconds=0,
    )
    terminal = service.create_session(slot="qa", provider="codex", model="gpt-6-astra")
    try:
        assert terminal.model == "gpt-6-astra" and backend.provider_args[-1][-4:] == (
            "--zf-cpa-grant",
            peer.budgets[-1]["id"],
            "--model",
            terminal.model,
        )
        with pytest.raises(TerminalRuntimeError, match="terminal_slot_conflict"):
            service.create_session(slot="qa", provider="codex", model="kimi-k2.8-code")
        assert len(peer.budgets) == 3
    finally:
        service.stop_session(terminal.session_id)


def test_channel_member_choice_survives_projection_and_permission_updates(
    tmp_path, monkeypatch
):
    from tests.test_channel_member_admission import execute
    from zf.core.config.schema import ProjectConfig, ZfConfig
    from zf.core.events import EventLog, EventWriter
    from zf.integrations.controller import binding
    from zf.runtime.channel_projection import project_channel
    from zf.runtime.control_actions import ControlledActionService

    state = tmp_path / "state"
    writer = EventWriter(EventLog(state / "events.jsonl"))
    service = ControlledActionService(
        state,
        writer,
        project_root=tmp_path,
        actor="web",
        config=ZfConfig(project=ProjectConfig(name="qa")),
    )
    channel_id = "ch-model-qa"
    created = execute(
        service,
        writer,
        "channel-create-from-template",
        {
            "channel_id": channel_id,
            "template_id": "prd-clarification",
            "name": "QA",
            "overrides": {"backend": "claude-code"},
        },
    )
    assert created["ok"], created.get("reason")
    member = project_channel(state, channel_id)["members"][0]
    client = "codex" if "codex" in member["backend"] else "claude-code"
    seen = []
    monkeypatch.setattr(
        binding,
        "project_binding",
        lambda _: (SimpleNamespace(cpa_model_policy=POLICY), {}, None),
    )

    def resolve_model(_, requested_client, model):
        seen.append((requested_client, model))
        if model == "hidden":
            raise model_catalog.ModelAccessError("model_not_allowed")
        return model or POLICY.defaults[requested_client]

    monkeypatch.setattr(model_catalog, "resolve", resolve_model)
    identity = {"channel_id": channel_id, "member_id": member["member_id"]}

    def update(**fields):
        return execute(
            service, writer, "channel-update-member-permission", {**identity, **fields}
        )

    assert update(model="gpt-6-astra")["ok"]
    assert seen == [(client, "gpt-6-astra")]
    assert update(model="hidden")["_status_code"] == 403
    current = project_channel(state, channel_id)["members"][0]
    assert (
        current["model"] == "gpt-6-astra"
        and current["permission_profile"] == member["permission_profile"]
    )
    assert update(model="")["ok"]
    assert project_channel(state, channel_id)["members"][0]["model"] == ""


def test_guard_retains_individual_attempts_even_if_replies_arrive_out_of_order(tmp_path):
    db = tmp_path / "requests.sqlite"
    grant = str(uuid4())
    first, second = (model_receipts.begin_request(db, grant) for _ in range(2))
    assert first != second
    a, b = str(uuid4()), str(uuid4())
    model_receipts.observe_response(db, grant, second, b, "fixture-key")
    assert not model_receipts.request_proofs(grant, db)
    model_receipts.observe_response(db, grant, first, a, "fixture-key")
    proofs = model_receipts.request_proofs(grant, db)
    assert {p["request_id"] for p in proofs} == {a, b}
    assert all(len(p["proof"]) == 64 for p in proofs)
    assert model_receipts.single_request(grant, db) is None
    model_receipts.observe_response(db, grant, first, b, "fixture-key")
    assert model_receipts.request_proofs(grant, db) == proofs


@pytest.mark.parametrize("client,path", [("codex", "responses"), ("claude", "messages")])
def test_guard_matches_codex_executor_header_for_both_client_protocols(upstream, tmp_path, monkeypatch, client, path):
    origin, _ = upstream
    key, db = tmp_path / "key", tmp_path / "receipts"
    key.write_text("fixture-key")
    monkeypatch.setenv("ZF_CPA_CODEX_URL", origin + "/v1")
    monkeypatch.setenv("ZF_CPA_CLAUDE_URL", origin)
    grant = str(uuid4())
    with TestClient(model_guard.create_app(check=lambda *args: True, receipt_db=db, key_file=key)) as web:
        for _ in range(2):
            result = web.post(f"/{client}/v1/{path}", json={"model": next(iter(MODELS))}, headers={
                "Authorization": "Bearer " + grant, "User-Agent": "provider-id-fixture",
                "X-OAI-Request-Id": "untrusted-input"})
            assert result.status_code == 200
    proofs = model_receipts.request_proofs(grant, db)
    assert len(proofs) == 2 and len({item["request_id"] for item in proofs}) == 2
    assert all(model_receipts.CODEX_ID.fullmatch(item["request_id"]) for item in proofs)
    assert model_receipts.response_id({"x-request-id": str(uuid4())}, True) is None


def test_direct_codex_catalog_and_turn_efforts(managed, monkeypatch, upstream):
    from zf.web.main_bot_runtime import provider_model_catalog

    config, peer, context, credentials = managed
    policy = CPAModelPolicy.parse(
        {"version": 2, "access_path": "direct", "models": MODELS,
         "defaults": dict.fromkeys(CLIENTS, "gpt-6-astra")}, CLIENTS,
    )
    config = replace(config, cpa_model_policy=policy, provider_modes=dict.fromkeys(CLIENTS, "managed_cpa"))
    binding = config, credentials, context
    key = context.project_root / "fixture"
    key.write_text("loopback-only")
    monkeypatch.setattr(cpa_client, "KEY_FILE", key)
    monkeypatch.setenv("ZF_CPA_ACCESS_PATH", "direct")
    monkeypatch.delenv("ZF_CPA_MODEL_GUARD", raising=False)
    monkeypatch.setenv("ZF_CPA_CODEX_URL", upstream[0] + "/v1")
    monkeypatch.setenv("ZF_CPA_CLAUDE_URL", upstream[0])
    monkeypatch.setattr(execution, "project_binding", lambda _: binding)
    monkeypatch.setattr(model_catalog, "project_binding", lambda _: binding)
    levels = ["low", "medium", "high", "xhigh", "max", "ultra"]
    rule = {"efforts": levels, "default": "low"}
    settings = {"gpt-6-astra": rule, "kimi-k2.8-code": rule}

    class Catalog(execution.WorkspaceTransport):
        def request(self, method, path, body=None, **kwargs):
            if path.endswith("/model-catalog"):
                return dict(version=1, digest=policy.digest, client=body["client"],
                            default="gpt-6-astra", models=["gpt-6-astra"],
                            codex_reasoning=settings)
            return super().request(method, path, body, **kwargs)

    monkeypatch.setattr(model_catalog, "WorkspaceTransport", Catalog)
    root = context.project_root
    result = provider_model_catalog(root)
    assert result["source"] == "runtime_profile" and not result["cached"]
    assert result["session_defaults"] == dict(model="gpt-6-astra", effort="low", source="runtime_profile")
    assert result["models"] == [dict(model="gpt-6-astra", label="gpt-6-astra", default=True,
                                     efforts=levels, default_effort="low")]
    assert provider_model_catalog(root, backend="claude-headless")["models"][0]["efforts"] == []
    observed = []

    class Agent:
        backend_id = "codex-headless"

        @execution.managed_turn
        def run_turn(self, **values):
            observed.append((values["model"], values.get("thinking_level")))
            return SimpleNamespace(status="completed", provider_session_id="", usage={})

    def turn(**kwargs):
        Agent().run_turn(cwd=root, thread_id="main", **kwargs)

    turn()
    turn(thinking_level="xhigh")
    turn(model="gpt-6-astra", thinking_level="ultra")
    with pytest.raises(ProviderCallNotStarted, match="model_not_allowed"):
        turn(model="kimi-k2.8-code", thinking_level="ultra")
    settings["gpt-6-astra"] = {"default": "high", "efforts": ["high"]}
    with pytest.raises(ProviderCallNotStarted, match="reasoning_effort_not_allowed"):
        turn(thinking_level="ultra")
    turn()
    for invalid in ([], ["high", "high"], ["fake"], ["low"], [[]]):
        settings["gpt-6-astra"] = {"default": "high", "efforts": invalid}
        with pytest.raises(model_catalog.ModelAccessError, match="model_policy_version_mismatch"):
            provider_model_catalog(root)
    settings.clear()
    assert provider_model_catalog(root)["models"][0]["efforts"] == []
    turn()
    assert observed == [("gpt-6-astra", level) for level in ("low", "xhigh", "ultra", "high", None)]
    assert not peer.budgets and not upstream[1]
