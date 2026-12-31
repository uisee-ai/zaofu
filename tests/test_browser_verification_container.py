"""Exercise browser readiness and frozen verification with the same Docker isolation."""
import hashlib
from types import SimpleNamespace
import subprocess

import pytest

from zf.core.config.host_verification import HostVerificationConfig
from zf.runtime.host_verification import container_command, verify_in_container

CHECK = "node qa/screen.cjs"


def policy():
    p = HostVerificationConfig(enabled=True, image="sha256:" + "b" * 64, network="none",
                               approval_ref="test", max_executions_per_run=2,
                               commands=["python3 probe.py", CHECK])
    p.browser_commands = [CHECK]
    return p


def test_browser_isolation_only_applies_to_the_approved_browser_command(tmp_path):
    p = policy()
    normal, browser = [container_command(p, tmp_path, tmp_path, cmd, "isolated") for cmd in p.commands]
    assert not any("seccomp=" in a for a in normal)
    assert any(a.endswith("browser_seccomp.json") for a in browser)
    assert "--cap-drop=ALL" in browser and not any("cap-add" in a for a in browser)
    assert "--security-opt=no-new-privileges" in browser and "--read-only" in browser
    assert "--no-sandbox" not in " ".join(browser)
    p.network = "host"
    with pytest.raises(ValueError):
        container_command(p, tmp_path, tmp_path, CHECK, "isolated")


def test_probe_requires_positive_sandbox_and_render_output_with_no_project_mounts(tmp_path, monkeypatch):
    from zf.runtime import browser_container as sandbox

    p = policy()
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="Chromium"):
        sandbox.probe_browser_container(p)
    probe, = calls
    actual = container_command(p, tmp_path, tmp_path, CHECK, "isolated")
    assert "--mount" not in probe and CHECK not in probe and p.image in probe
    assert all(key in probe for key in ("--pull=never", "--cap-drop=ALL", "--read-only"))
    for key in ("--user", "--network", "--security-opt"):
        assert probe[probe.index(key) + 1] == actual[actual.index(key) + 1]
    assert "chromiumSandbox:true" in probe[-1] and "chrome://sandbox/" in probe[-1]


def test_missing_sandbox_profile_does_not_fall_back_to_ordinary_docker(tmp_path, monkeypatch):
    from zf.runtime import browser_container as sandbox

    monkeypatch.setattr(sandbox, "BROWSER_SECCOMP", tmp_path / "missing")
    with pytest.raises(ValueError, match="seccomp"):
        container_command(policy(), tmp_path, tmp_path, CHECK, "isolated")


def test_browser_probe_timeout_removes_only_its_own_ephemeral_container(monkeypatch):
    from zf.runtime.browser_container import probe_browser_container

    calls = []

    def timeout(argv, **kwargs):
        calls.append(argv)
        assert 0 < kwargs["timeout"] <= 20
        if "run" in argv:
            raise subprocess.TimeoutExpired(argv, 1)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ValueError, match="timed out"):
        probe_browser_container(policy())
    probe, cleanup = calls
    name = probe[probe.index("--name") + 1]
    assert name.startswith("zf-browser-preflight-")
    assert cleanup == ["docker", "rm", "-f", name]


@pytest.mark.host
def test_real_isolated_browser_preflight_and_candidate_render(tmp_path):
    from zf.runtime.browser_container import probe_browser_container

    p = policy()
    p.image = subprocess.check_output(["docker", "image", "inspect", "mcp/playwright:latest",
                                      "--format", "{{.Id}}"], text=True).strip()
    source = tmp_path / "source"
    (source / "qa").mkdir(parents=True)
    output = tmp_path / "out"
    output.mkdir()
    script = source / "qa/screen.cjs"
    script.write_text("""
const {chromium}=require('playwright');
(async()=>{
  const browser=await chromium.launch({channel:'chromium', chromiumSandbox:true});
  try {
    const page=await browser.newPage();
    await page.goto('chrome://sandbox/');
    console.log(await page.locator('body').innerText());
    await page.goto('about:blank');
    await page.setContent('<h1>Frozen candidate</h1>');
    await page.screenshot({path:process.env.ZF_EVIDENCE_DIR+'/proof.png'});
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
""")
    p.protected_files = {"qa/screen.cjs": hashlib.sha256(script.read_bytes()).hexdigest()}
    probe_browser_container(p)
    assert not list(output.iterdir())
    result = subprocess.run(container_command(p, source, output, CHECK, "zf-test-" + tmp_path.name),
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "Seccomp-BPF sandbox Yes" in " ".join(result.stdout.split())
    assert "PID namespaces Yes" in " ".join(result.stdout.split())
    assert (output / "proof.png").read_bytes().startswith(b"\x89PNG")


def test_copied_frozen_script_is_revalidated_even_if_the_digest_matches(tmp_path, monkeypatch):
    from zf.runtime.task_host_manifest import digest

    p = policy()
    script = tmp_path / "qa" / "screen.cjs"
    script.parent.mkdir()
    script.write_text("chromium.launch({chromiumSandbox:true,args:['--no-sandbox']})")
    sha = hashlib.sha256(script.read_bytes()).hexdigest()
    p.protected_files = {"qa/screen.cjs": sha}
    service = SimpleNamespace(config=SimpleNamespace(runtime=SimpleNamespace(
        workdirs=SimpleNamespace(provision_paths=[], required_paths=[]))))
    manifest = {"command": {"command": CHECK, "timeout_seconds": 30},
                "manifest_digest": "f" * 64, "dependency_digest": digest([]),
                "files": [{"path": "qa/screen.cjs", "sha256": sha}]}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("must reject before execution"))
    with pytest.raises(ValueError, match="sandbox"):
        verify_in_container(service, tmp_path, manifest, p)


@pytest.mark.parametrize("output", [
    "", "{}", '{"distinct":true,"sandbox":true}', '{"frame1_bytes":0,"frame2_bytes":2,"distinct":true,"sandbox":true}',
    '{"frame1_bytes":3,"frame2_bytes":2,"distinct":true,"sandbox":false}',
])
def test_zero_exit_alone_does_not_confirm_a_sandboxed_browser(output):
    from zf.runtime.browser_container import confirmed_render
    assert not confirmed_render(output)
