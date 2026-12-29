"""Exercise the image's real Codex backend against a loopback-only Responses sink."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shlex
import tempfile
import threading
from types import SimpleNamespace

from zf.integrations.controller.cpa_client import native_command
from zf.web.headless_agent import CodexHeadlessBackend


def main():
    observed = []

    class Capture(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            observed.append((self.path, body.get("model"), body.get("reasoning", {}).get("effort")))
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"end of probe","type":"invalid_request_error"}}')

    with HTTPServer(("127.0.0.1", 0), Capture) as server, tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        key = root / "fixture"
        key.write_text("loopback-only")
        args, env = native_command("codex", [], {
            "HOME": tmp, "CODEX_HOME": tmp, "ZF_CPA_ACCESS_PATH": "direct",
            "ZF_CPA_CODEX_URL": f"http://127.0.0.1:{server.server_port}/v1",
        }, key_file=key)
        os.environ.clear()
        os.environ.update(env, PATH="/opt/zaofu/.venv/bin:/usr/local/bin:/usr/bin:/bin")
        backend = CodexHeadlessBackend(command=shlex.join(args))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            for model in ("gpt-6.3-astra", "gpt-6.2-astra"):
                for level in ("low", "medium", "high", "xhigh", "max", "ultra"):
                    observed.clear()
                    result = backend.run_turn(
                        cwd=root, thread_id="probe", provider_session_id="", prompt="probe",
                        system_prompt="", on_session_id=lambda _: None, on_message=None,
                        timeout_s=12, model=model, thinking_level=level,
                        on_permission_request=SimpleNamespace(project_tools=SimpleNamespace(specs=list)),
                    )
                    # Ultra is a Codex orchestration mode. Both Astra models use xhigh on the wire.
                    expected = "xhigh" if level == "ultra" else level
                    assert not result.ok and observed == [("/v1/responses", model, expected)], (
                        model, level, result.status, observed
                    )
                    print(model, level, "->", expected)
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
