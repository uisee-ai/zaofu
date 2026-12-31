"""Probe only the independent Reader's admitted local entrypoint after dispatch."""
import shlex
import socket
import subprocess

import pytest

from tests.test_product_acceptance import CANDIDATE, RUN_ID, TARGET, _package
from tests.test_product_acceptance_agent import current_spec
from tests.test_scoped_candidate_verify import _discovery_operation
from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
from zf.runtime.stage_execution_card import prepare_profiled_stage_result


def preview_card(state, url, *, declared=None, role=PRODUCT_AGENT):
    plan = current_spec()
    plan["independent_checks"]["browser_url"] = url
    plan["entrypoints"][0]["browser_url"] = url if declared is None else declared
    package, _ = _package(state, spec=plan)
    op = _discovery_operation(package)
    _, lines = prepare_profiled_stage_result(
        state_dir=state, child_payload={
            **op, **op["result_identity"], "role_instance": role, "operation_id": "product-op",
            "attempt_id": "attempt", "candidate_ref": CANDIDATE, "target_commit": TARGET,
            "output_profile_revision": "1", "result_scratch_ref": "drafts/result.json"},
        success_payload={}, run_id=RUN_ID, cli_command="zf",
    )
    return lines


def test_reader_can_probe_after_late_preview_start_without_http_or_dns(tmp_path):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{server.getsockname()[1]}/private-path"
        lines = preview_card(tmp_path, url)
        command, = [line for line in lines if "product_preview.py" in line]
        assert "private-path" not in command
        assert "dependency_blocked" in str(lines) and "agent-browser" in str(lines)
        server.listen()
        result = subprocess.run(shlex.split(command), capture_output=True, text=True, timeout=12)
        assert result.returncode == 0 and "listening" in result.stdout
        server.settimeout(1)
        conn, _ = server.accept()
        with conn:
            conn.settimeout(1)
            assert conn.recv(1) == b""


@pytest.mark.parametrize("url,declared,role", [
    ("https://example.test:48100/path", None, PRODUCT_AGENT),
    ("http://127.0.0.1:81/app", None, PRODUCT_AGENT),
    ("http://127.0.0.1:48100/app", "", PRODUCT_AGENT),
    ("http://127.0.0.1:48100/app", "http://127.0.0.1:49100/app", PRODUCT_AGENT),
    ("http://127.0.0.1:48100/app", None, "verify-lane-0"),
])
def test_no_probe_for_unbound_origins_and_other_readers(tmp_path, url, declared, role):
    assert "product_preview.py" not in str(preview_card(tmp_path, url, declared=declared, role=role))


def test_preview_wait_is_bounded_and_recovers_on_late_listener(monkeypatch):
    from zf.runtime import product_preview as probe

    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        sleeps = []
        monkeypatch.setattr(probe.time, "sleep", sleeps.append)
        assert not probe.wait_for_listener("127.0.0.1", port)
        assert 0 < len(sleeps) < 10 and sum(sleeps) < 10
        monkeypatch.setattr(probe.time, "sleep", lambda _: server.listen())
        assert probe.wait_for_listener("127.0.0.1", port)


def test_probe_never_resolves_or_follows_a_supplied_authority(monkeypatch):
    from zf.runtime.product_preview import preview_endpoint, wait_for_listener

    def endpoint(url):
        return preview_endpoint({"independent_checks": {"entrypoint_id": "p", "browser_url": url},
                                 "entrypoints": [{"entrypoint_id": "p", "browser_url": url}]})

    assert endpoint("https://[::1]:41008/welcome?x=y") == ("::1", 41008)
    for url in ("http://localhost:41008/", "http://127.0.0.1:41008@external.test/",
                "http://127.0.0.1:65536/", "http://[::1", "file://127.0.0.1:41008/path"):
        assert endpoint(url) is None
    monkeypatch.setattr(socket, "socket", lambda *_: pytest.fail("unauthorized socket"))
    for host, port in [("localhost", 41008), ("127.0.0.1", 443), ("192.0.2.1", 41008)]:
        with pytest.raises(ValueError):
            wait_for_listener(host, port)


def test_qa_entrypoint_url_must_match_the_independent_check_even_with_both_fields():
    from zf.runtime.product_preview import preview_endpoint

    url = "http://127.0.0.1:34011/app"
    entry = {"entrypoint_id": "qa", "url": url, "start_owner": "external_qa_or_protected_kernel_script"}
    spec = {"entrypoints": [entry], "independent_checks": {"entrypoint_id": "qa", "browser_url": url}}
    assert preview_endpoint(spec) == ("127.0.0.1", 34011)
    entry["browser_url"] = url + "/other"
    assert preview_endpoint(spec) is None
    entry["browser_url"], entry["url"] = entry["url"], entry["browser_url"]
    assert preview_endpoint(spec) is None
