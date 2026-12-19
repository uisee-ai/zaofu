"""Isolated historical task fixtures and independent regression checks for developer skills."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests/fixtures/skill-loading/developer-history.json"
CORE = frozenset({"zf-verify-zaofu", "zf-harness-commit-push", "zf-backlog-batch-closeout",
                  "zf-harness-self-improve", "zf-workflow-start-planner"})
ARMS = ("current", "core", "explicit")


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def catalog_at(revision: str) -> str:
    """Git object lookup does not follow checkout compatibility symlinks."""
    marker = subprocess.check_output(
        ["git", "ls-tree", "--name-only", revision, "--", "yoke/publication.json"], cwd=ROOT,
    )
    return "yoke" if marker.strip() else "skills"


def git(*args: str, cwd: Path = ROOT) -> bytes:
    env = None
    if cwd == ROOT and len(args) == 2 and args[0] == "show":
        revision, _, path = args[1].partition(":")
        if path.startswith("skills/"):
            args = ("show", f"{revision}:{catalog_at(revision)}/{path[7:]}")
    if cwd != ROOT:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.check_output(["git", *args], cwd=cwd, env=env)


def freeze(revision: str) -> str:
    return git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()


def save(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")


def extract(commit: str, project: Path, selected: list[str]) -> None:
    if not selected:
        raise ValueError("Empty archive selection")
    # Whole-catalog trials must reflect the selected revision's actual layout.
    if "skills" in selected and "yoke" in selected:
        roots = git("ls-tree", "--name-only", commit, "--", "skills", "yoke").decode().splitlines()
        if not roots:
            raise ValueError("Missing skill catalog")
        selected = [p for p in selected if p not in {"skills", "yoke"} or p in roots]
    # Export only ordinary files. Supply the legacy reference paths from the
    # same frozen tree, without trusting or extracting links from the archive.
    compat = [p for p in selected if p == "skills" or p.startswith("skills/")]
    if compat and catalog_at(commit) == "yoke":
        selected = list(dict.fromkeys(
            "yoke" + p[6:] if p in compat else p for p in selected
        ))
    else:
        compat = []
    objects = git("ls-tree", "-r", commit, "--", *selected)
    if any(line.startswith((b"120000", b"160000")) for line in objects.splitlines()):
        raise ValueError("Fixture contains linked code")
    with tempfile.TemporaryFile() as buf:
        subprocess.run(["git", "archive", commit, "--", *selected], cwd=ROOT, stdout=buf, check=True)
        buf.seek(0)
        subprocess.run(["tar", "-xf", "-", "-C", str(project)], stdin=buf, check=True)
    for rel in compat:
        source = project / ("yoke" + rel[6:])
        if rel == "skills":
            groups = json.loads((source / "publication.json").read_text())
            for category in ("developer_mirrors", "explicit_only", "role_or_on_demand"):
                for name in groups[category]:
                    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
                        raise ValueError("Invalid catalog entry")
                    shutil.copytree(source / name, project / rel / name)
        else:
            shutil.copytree(source, project / rel)


def checkout(commit: str, project: Path, *, fixture: bool = False) -> None:
    """Extract tracked files only. No shared Git objects, history, hooks, or local settings."""
    prefixes = ("src", "tests", "examples/prod/controller", "controllers", "pyproject.toml", "zf.yaml") if fixture else (
        "src", "tests", "examples/prod/controller", "controllers", "scripts", "pyproject.toml", "zf.yaml",
        "README.md", "docs/manual", "web/src",
    )
    names = git("ls-tree", "--name-only", commit).decode().splitlines()
    selected = [p for p in prefixes if p.split("/")[0] in names]
    selected += [p for p in names if not fixture and p.startswith("zf-") and p.endswith(".yaml")]
    project.mkdir(parents=True)
    extract(commit, project, selected)


def regression_outcome(check: dict) -> bool | None:
    """Treat errors, collection problems and skipped tests as incomplete evidence."""
    summary = check["output"].strip().splitlines()[-1:]
    if not summary or re.search(r"\d+ (?:error|skipped|xfailed|xpassed|deselected)", summary[0]):
        return None
    if check["exit"] == 0 and re.search(r"\b[1-9]\d* passed\b", summary[0]):
        return True
    if check["exit"] == 1 and re.search(r"\b[1-9]\d* failed\b", summary[0]):
        return False
    return None


def regression(case: dict, project: Path, image: str) -> dict:
    """Run the original human-independent test on a private copy with no network or secrets."""
    test = case["oracle"]
    rel = test.split("::")[0]
    if not rel.startswith("tests/") or ".." in Path(rel).parts or not rel.endswith(".py"):
        raise ValueError("Expected a repository test module")
    proof = git("show", f"{case['revision']}:{rel}")
    (project / rel).write_bytes(proof)
    python = Path(sys.executable).resolve().parents[1]
    venv = Path(sys.prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    if sys.prefix == sys.base_prefix or not venv.is_dir() or python == Path("/"):
        raise ValueError("An isolated Python virtual environment is required")
    cmd = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
           "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory=1500m", "--cpus=1",
           "--pids-limit=128", "--tmpfs", "/tmp:rw,nosuid,size=256m", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{project}:/workspace:ro", "-v", f"{python}:/runtime:ro", "-v", f"{venv}:/deps:ro",
           "-e", "PYTHONPATH=/workspace/src:/deps", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
           "-w", "/workspace", "--entrypoint", "/usr/bin/timeout", image,
           "90", "/runtime/bin/python3", "-m", "pytest", "-q", "--no-cov", "-p", "no:cacheprovider",
           "--tb=short", test]
    result = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=115)
    return {"exit": result.returncode, "output": result.stdout[-3500:], "oracle_sha256": sha(proof)}


def install_catalog(project: Path, arm: str, base: str, *, hide: str | None = None) -> set[str]:
    """Hold the sixteen packages and repository policy fixed. Vary implicit invocation only."""
    import yaml
    if arm not in ARMS:
        raise ValueError("Unknown catalog")
    fixed = ["AGENTS.md", ".claude/rules", ".codex/skills", "skills", "yoke"]
    extract(base, project, fixed)
    catalog = project / "yoke/publication.json"
    if not catalog.is_file():
        catalog = project / "skills/publication.json"
    manifest = json.loads(catalog.read_text())
    visible = set(manifest["developer_mirrors"])
    installed = {p.parent.name for p in (project / ".codex/skills").glob("*/SKILL.md")}
    if installed != visible | set(manifest["explicit_only"]):
        raise ValueError("Installed developer skills differ from the publication manifest")
    target = {"current": visible, "core": CORE, "explicit": set()}[arm]
    if hide is not None:
        if arm != "current" or hide not in visible:
            raise ValueError("Can only hide a published implicit method from the current catalog")
        target = visible - {hide}
    if not target <= visible or any(not re.fullmatch(r"zf-[a-z0-9-]+", n) for n in visible):
        raise ValueError("Unexpected catalog layout")
    for name in sorted(visible - target):
        path = project / ".codex/skills" / name / "agents/openai.yaml"
        path.parent.mkdir(exist_ok=True)
        meta = yaml.safe_load(path.read_text()) if path.exists() else {}
        meta.setdefault("policy", {})["allow_implicit_invocation"] = False
        path.write_text(yaml.safe_dump(meta, sort_keys=False))
    return set(target)


def prompt(case: dict) -> str:
    mode = ("请在当前隔离副本实现并验证，可修改 src/zf 和相关测试。使用 python -m pytest --no-cov。"
            if case.get("oracle") else "只读分析，指出关键代码路径和判断依据，结论控制在 300 字以内。")
    return (case["task"] + "\n" + mode + "这是不含历史记录的造父源码快照，"
            "只使用当前目录和本地工具，不联网、不提交、不启动子代理。")


def init_repo(project: Path) -> None:
    git("init", "-q", cwd=project)
    (project / ".git/info/exclude").write_text(".codex/\n__pycache__/\n.pytest_cache/\n*.pyc\n")
    paths = sorted(p.name for p in project.iterdir() if p.name not in {".git", ".codex"})
    git("add", "--", *paths, cwd=project)
    git("-c", "user.name=Evaluator", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "test: isolate historical source", "--", *paths, cwd=project)


def provider_env(parent: Path) -> tuple[dict[str, str], list[str]]:
    """A fresh home, fixed tools and a filesystem allow list. Credentials are outside tool scope."""
    import shutil
    for name in ("home", "cli", "tmp"):
        (parent / name).mkdir(mode=0o700)
    auth = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
    (parent / "cli/auth.json").symlink_to(auth.resolve(strict=True))
    binary = Path(shutil.which("codex") or "codex").resolve(strict=True)
    pybin = Path(sys.executable).resolve().parent
    venv = Path(sys.prefix)
    env = {k: os.environ[k] for k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE") if k in os.environ}
    env.update(HOME=str(parent / "home"), CODEX_HOME=str(parent / "cli"), TMPDIR=str(parent / "tmp"),
               LANG="C.UTF-8", PATH=f"{venv}/bin:{pybin}:{binary.parent}:/usr/local/bin:/usr/bin:/bin",
               PYTHONPATH="src", PYTHONDONTWRITEBYTECODE="1", CODEX_DISABLE_UPDATE_CHECK="1")
    mounts = {binary.parent, venv, pybin.parent, Path(sys.base_prefix)}
    bundled = binary.parents[1] / "codex-path"
    if (bundled / "rg").is_file():
        mounts.add(bundled)
        env["PATH"] = f"{bundled}:{env['PATH']}"
    if (venv / "bin/python").is_symlink():
        linked = (venv / "bin/python").readlink()
        if linked.is_absolute():
            mounts.add(linked.parents[1])
    for path in mounts:
        if (not path.is_absolute() or path.resolve() in (Path("/"), Path("/home"), Path("/tmp"))
                or any(p.is_relative_to(path.resolve()) for p in (auth.resolve(), Path.home(), ROOT, parent))):
            raise ValueError("Unsafe tool mount")
    return env, [f'{json.dumps(str(p))}="read"' for p in sorted(mounts)]


def observe(project: Path, case: dict, model: str, effort: str, timeout: int, *,
            request: str | None = None) -> dict:
    import time
    import shutil
    import signal
    env, mounts = provider_env(project.parent)
    access = "write" if request is None and case.get("oracle") else "read"
    fs = [*mounts, '":minimal"="read"', '":tmpdir"="write"',
          '":workspace_roots"={"."="' + access + '",".git"="read",".codex"="read"}']
    command = [shutil.which("codex"), "exec", "--ephemeral", "--trust", "--json",
               "-c", 'default_permissions="isolated"', "-c", 'permissions.isolated.network.enabled=false',
               "-c", "permissions.isolated.filesystem={" + ",".join(fs) + "}",
               "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
               "-c", 'model_reasoning_effort=' + json.dumps(effort), "-m", model, "-"]
    command[2:2] = ["-c", "features.multi_agent=false"]
    started = time.monotonic()
    proc = subprocess.Popen(command, cwd=project, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    timed_out = False
    try:
        out, err = proc.communicate(prompt(case) if request is None else request, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
    data = parse_trace(out)
    return dict(data, seconds=round(time.monotonic() - started, 2), exit=proc.returncode, trace_sha=sha(out.encode()),
                timed_out=timed_out, diagnostic=err[-350:] if proc.returncode else "")


def parse_trace(out: str) -> dict:
    usage, commands, answers, errors, reads = {}, [], [], [], set()
    completed = False
    other_tools = set()
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            errors.append("invalid_jsonl")
            continue
        item = event.get("item", {})
        if event.get("type") in {"item.started", "item.completed"} and item.get("type") not in {
            "reasoning", "agent_message", "command_execution",
        }:
            kind = str(item.get("type"))
            other_tools.add(f"tool_call:{item.get('tool')}" if kind == "tool_call" else kind)
        if event.get("type") == "turn.completed":
            usage = event.get("usage") or {}
            completed = True
        if event.get("type") in {"error", "turn.failed"}:
            errors.append(str(event.get("message") or event.get("error") or "turn.failed")[:270])
        if event.get("type") != "item.completed":
            continue
        if item.get("type") == "agent_message":
            answers.append(item.get("text", ""))
        if item.get("type") == "command_execution":
            cmd = item.get("command", "")
            output = item.get("aggregated_output") or ""
            commands.append({"cmd": cmd[:450], "exit": item.get("exit_code"), "output_sha": sha(output.encode())})
            if item.get("exit_code") == 0:
                for name in re.findall(r"(?:skills|yoke)/([a-z0-9-]+)/SKILL\.md", cmd):
                    if f"name: {name}" in output.splitlines():
                        reads.add(name)
    return dict(completed=completed, usage=usage, steps=commands, answer=answers[-1] if answers else "",
                errors=errors, witnessed_headers=sorted(reads), other_tools=sorted(other_tools))


def assess_patch(case: dict, project: Path, image: str) -> dict:
    import shutil
    status = git("status", "--porcelain", "--untracked-files=all", "-z", cwd=project)
    changed = [p[3:] for p in status.decode().split("\0") if p]
    files = [p for p in changed if p.startswith("src/zf/") and p.endswith(".py")]
    extra = [p for p in changed if p not in files and not p.startswith("tests/")]
    if not files or extra:
        return {"passed": False, "changed": changed, "outside_scope": extra}
    safe = project.parent / "candidate"
    checkout(case["before"], safe, fixture=True)
    for name in files:
        path = project / name
        if path.resolve() != path or not path.is_file():
            return {"passed": False, "changed": changed, "unsupported": name}
        (safe / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, safe / name)
    result = regression(case, safe, image)
    return {"passed": regression_outcome(result), "changed": changed, "check": result,
            "source_sha256": {name: sha((safe / name).read_bytes()) for name in files},
            "diff": git("diff", "--no-ext-diff", "--", *files, cwd=project).decode()}


def trial(case: dict, arm: str, base: str, image: str, model: str, effort: str, timeout: int) -> dict:
    from datetime import datetime, timezone
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix=f"zf-skills-{stamp}-", dir="/tmp") as tmp:
        folder = Path(tmp) / "project"
        checkout(case["before"], folder)
        visible = install_catalog(folder, arm, base)
        init_repo(folder)
        observation = observe(folder, case, model, effort, timeout)
        valid = (observation["completed"] and not observation["exit"] and not observation["timed_out"]
                 and bool(observation["answer"].strip()))
        check = assess_patch(case, folder, image) if valid and case.get("oracle") else {}
        return dict(case=case["id"], arm=arm, visible=sorted(visible), valid=valid,
                    provider=observation, acceptance=check)
