"""Browser isolation and a fixed, project-free readiness probe for pinned images."""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess

BROWSER_SECCOMP = Path(__file__).resolve().parents[1] / "web" / "browser_seccomp.json"

# Run only this self-contained script before dispatch. The application and its
# checker are mounted exclusively for the separate, budgeted verification.
RENDER_PROBE = r"""
const pw=require('playwright');
(async()=>{
  const b=await pw.chromium.launch({channel:'chromium',chromiumSandbox:true,timeout:10000});
  try {
    const p=await b.newPage({viewport:{width:320,height:180}});
    p.setDefaultTimeout(3000);
    await p.goto('chrome://sandbox/');
    const status=await p.locator('body').innerText();
    if(!/Seccomp-BPF sandbox\s+Yes\b/i.test(status)||!/PID namespaces\s+Yes\b/i.test(status))
      throw Error('Chromium sandbox unavailable');
    await p.goto('about:blank');
    await p.setContent('<main style="background:#fff;color:#000">Frame-A</main>');
    const f1=await p.screenshot();
    await p.setContent('<main style="background:#111;color:#fff">Frame-B</main>');
    const f2=await p.screenshot();
    if(!f1.length||!f2.length||f1.equals(f2))throw Error('Missing or identical frames');
    console.log(JSON.stringify({frame1_bytes:f1.length,frame2_bytes:f2.length,distinct:true,sandbox:true}));
  } finally {await b.close()}
})().catch(e=>{console.error(e.message);process.exit(1)});
"""


def verification_container_prefix(policy, name: str, *, browser: bool) -> list[str]:
    """Keep resource limits and user isolation identical for probe and execution."""
    args = ["docker", "run", "--pull=never", "--rm", "--name", name,
            "--network", policy.network, "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=256", "--memory=2g", "--cpus=2",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=1073741824,mode=1777",
            "--tmpfs", "/work:rw,nosuid,nodev,exec,size=1073741824,mode=1777",
            "-e", "HOME=/tmp", "-e", "NODE_PATH=/app/node_modules"]
    if browser:
        if policy.network != "none" or not os.getuid():
            raise ValueError("Chromium verification requires network=none and a non-root user")
        if not BROWSER_SECCOMP.is_file() or BROWSER_SECCOMP.is_symlink():
            raise ValueError("Chromium verification requires the bundled browser seccomp profile")
        args.extend(["--security-opt", f"seccomp={BROWSER_SECCOMP}", "--shm-size=128m"])
    return args


def confirmed_render(output: str) -> bool:
    try:
        summary = json.loads(output)
    except (ValueError, TypeError):
        return False
    return (isinstance(summary, dict) and summary.get("sandbox") is True and summary.get("distinct") is True
            and all(type(summary.get(k)) is int and summary[k] > 0 for k in ("frame1_bytes", "frame2_bytes")))


def probe_browser_container(policy) -> None:
    """Require a sandboxed Chromium render without consuming a command or issuing a receipt."""
    if not policy.enabled or not policy.browser_commands:
        return
    name = "zf-browser-preflight-" + secrets.token_hex(12)
    argv = verification_container_prefix(policy, name, browser=True)
    argv += ["--workdir", "/tmp", "--entrypoint", "node", policy.image, "-e", RENDER_PROBE]
    try:
        probe = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               text=True, timeout=15, check=False)
    except subprocess.TimeoutExpired as exc:
        # A terminated Docker client may leave its container running.
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
        raise ValueError("Chromium sandbox preflight timed out in the pinned image") from exc
    except OSError as exc:
        raise ValueError("Docker unavailable for Chromium sandbox preflight") from exc
    if probe.returncode or not confirmed_render(probe.stdout):
        raise ValueError("Chromium sandbox preflight failed. Check the pinned image, Node, Playwright, "
                         "Chromium and user namespace support. Keep the Chromium sandbox enabled.")
