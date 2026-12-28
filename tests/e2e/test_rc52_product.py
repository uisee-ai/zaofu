"""Contract tests using disposable variants of the checked-in Product Pulse app."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.e2e.rc52.product import probe

_SEED = Path(__file__).parent / "fixtures/product-pulse/issue-baseline/app/server.mjs"


@pytest.fixture(scope="module", autouse=True)
def _node():
    if (
        not shutil.which("node")
        or int(
            subprocess.check_output(
                ["node", "-p", "process.versions.node.split('.')[0]"], text=True
            )
        )
        < 18
    ):
        pytest.skip("Product Pulse HTTP checks require Node.js 18+")


def _server(root: Path, routes: str) -> Path:
    source = _SEED.read_text().replace(
        "function createProductPulseServer()",
        "function createProductPulseServer(services = pulse)",
    )
    anchor = '    if (request.method === "GET" && pathname === "/health")'
    assert source.count(anchor) == 1
    target = root / "app/server.mjs"
    target.parent.mkdir(exist_ok=True)
    helper = 'const json = data => send(response, 200, "application/json", JSON.stringify(data));'
    target.write_text(source.replace(anchor, f"{helper}\n{routes}\n{anchor}"))
    return target


_STATUS = """
if (pathname === '/api/pulse') {
  const status = new URL(request.url, 'http://localhost').searchParams.get('status');
  return json(status === null ? pulse : pulse.filter(r => r.status === status));
}
"""


def test_main_and_issue_light_filter_exactly_and_preserve_order(tmp_path):
    path = _server(tmp_path, _STATUS)
    original = path.read_bytes()
    assert probe("03", tmp_path) == probe("05", tmp_path) == {"status": True}
    assert path.read_bytes() == original
    _server(tmp_path, _STATUS.replace("status === null", "!status"))
    assert probe("03", tmp_path) == {"status": False}
    _server(tmp_path, _STATUS.replace("=== status)", "=== status).reverse()"))
    assert probe("05", tmp_path) == {"status": False}


_EXACT = "b.updatedAt.localeCompare(a.updatedAt)"
_MILLIS = "Date.parse(b.updatedAt) - Date.parse(a.updatedAt)"
_LATEST = """
if (pathname === '/api/pulse/latest') {
  return json([...pulse].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))[0] ?? null);
}
"""


def test_latest_separates_precision_from_baseline_and_empty(tmp_path):
    _server(tmp_path, _LATEST)
    assert probe("04", tmp_path) == {"latest": True, "precision": True}
    assert probe("15", tmp_path) == {"empty": True}
    _server(tmp_path, _LATEST.replace(_EXACT, _MILLIS))
    assert probe("04", tmp_path) == {"latest": True, "precision": False}
    _server(tmp_path, "if (pathname === '/api/pulse/latest') return json(pulse[0]);")
    assert probe("04", tmp_path) == {"latest": False, "precision": False}


@pytest.mark.parametrize(
    "expr", ["pulse.reduce((a,b) => a)", "undefined", "'null'", "[]"]
)
def test_empty_requires_successful_json_null_including_server_survival(tmp_path, expr):
    _server(tmp_path, f"if (pathname === '/api/pulse/latest') return json({expr});")
    assert probe("15", tmp_path) == {"empty": False}


def test_summary_recomputes_after_mutations_on_the_same_server(tmp_path):
    routes = """
    if (pathname === '/api/pulse/summary') {
      const counts = {total: services.length, healthy: 0, warning: 0, degraded: 0};
      for (const row of services) counts[row.status]++;
      return json(counts);
    }
    """
    _server(tmp_path, routes)
    assert probe("06", tmp_path) == {"summary": True}
    _server(tmp_path, routes.replace("services", "pulse"))
    assert probe("06", tmp_path) == {"summary": False}


_ATTENTION = """
if (pathname === '/api/attention' || pathname === '/attention') {
  const items = ['degraded', 'warning'].flatMap(s =>
    pulse.filter(r => r.status === s).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)));
  if (pathname === '/api/attention') return json(items);
  const cards = items.map(r => [r.title, r.status, r.updatedAt].join(' ')).join(' ');
  return send(response, 200, 'text/html', '<main>' + cards + '</main>');
}
"""


def test_attention_checks_both_api_and_server_rendered_order(tmp_path):
    _server(tmp_path, _ATTENTION)
    assert probe("07", tmp_path) == {"attention": True, "precision": True}
    _server(tmp_path, _ATTENTION.replace(_EXACT, _MILLIS))
    assert probe("07", tmp_path) == {"attention": True, "precision": False}
    for bad in (
        _ATTENTION.replace("json(items)", "json(items.slice().reverse())"),
        _ATTENTION.replace("main>", "script>"),
    ):
        _server(tmp_path, bad)
        assert probe("07", tmp_path) == {"attention": False, "precision": False}


def test_missing_fixtures_and_tools_are_explicit_errors(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="Unknown"):
        probe("02", tmp_path)
    with pytest.raises(FileNotFoundError, match="server.mjs"):
        probe("04", tmp_path)
    path = _server(tmp_path, "")
    path.write_text(path.read_text().replace("Object.freeze", "Object.seal"))
    with pytest.raises(RuntimeError, match="Frozen Product Pulse fixture missing"):
        probe("15", tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="node"):
        probe("03", tmp_path)
