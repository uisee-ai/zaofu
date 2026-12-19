"""Rebuild accepted source snapshots and run the entire historical test module offline."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import developer_skill_trials as trials
from skill_delivery_score import verified
from skill_margin_score import digest, encode, read


def module_check(case, revision, image, sources):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    module = case["oracle"].split("::")[0]
    if not module.startswith("tests/") or ".." in Path(module).parts or not module.endswith(".py"):
        raise ValueError("Unexpected oracle module")
    proof = trials.git("show", f"{case['revision']}:{module}")
    if trials.sha(proof) != case["test_sha"]:
        raise ValueError("Oracle drift")
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    python = Path(sys.executable).resolve().parents[1]
    deps = Path(sys.prefix) / "lib" / version / "site-packages"
    if sys.prefix == sys.base_prefix or not deps.is_dir() or python == Path("/"):
        raise ValueError("Run in an isolated Python environment")
    with tempfile.TemporaryDirectory(prefix=f"zf-module-{stamp}-", dir="/tmp") as tmp:
        folder = Path(tmp) / "repo"
        trials.checkout(revision, folder, fixture=True)
        trials.extract(revision, folder, ["skills", "yoke"])
        for path, body in sources.items():
            dest = folder / path
            if not path.startswith("src/zf/") or ".." in Path(path).parts or dest.resolve() != dest:
                raise ValueError("Unsafe source path")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body)
        (folder / module).write_bytes(proof)
        # Hook fixtures need an executable scratch directory. Subprocesses reset PYTHONPATH.
        cmd = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
               "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory=1500m", "--cpus=1",
               "--pids-limit=128", "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=256m",
               "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{folder}:/workspace:ro",
               "-v", f"{python}:/runtime:ro", "-v", f"{deps}:/runtime/lib/{version}/site-packages:ro",
               "-e", "PYTHONPATH=/workspace/src", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
               "-w", "/workspace", "--entrypoint", "/usr/bin/timeout", image, "90",
               "/runtime/bin/python3", "-m", "pytest", "-q", "--no-cov", "-p", "no:cacheprovider",
               "--tb=short", module]
        result = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=115)
        return dict(module=module, revision=revision, oracle_sha256=case["test_sha"], image=image,
                    sources={path: digest(body) for path, body in sources.items()},
                    exit=result.returncode, output=result.stdout[-3500:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plan-sha", required=True)
    parser.add_argument("--workers", type=int, default=3, choices=range(1, 7))
    parser.add_argument("--controls", action="store_true")
    args = parser.parse_args()
    plan, client = read(args.folder / "plan.json"), read(args.folder / "client.json")
    if digest(encode(plan)) != args.plan_sha or client["plan"] != args.plan_sha:
        raise ValueError("Wrong experiment")
    out = args.folder / ("module-controls" if args.controls else "module-results")
    out.mkdir(exist_ok=True)
    if args.controls:
        jobs = [(c, phase, c[phase], {}, None) for c in plan["cases"].values() if "oracle" in c
                for phase in ("before", "revision")]
    else:
        jobs = [(c, arm, c["before"], data["sources"], receipt)
                for c, arm, data, receipt in verified(args.folder, plan, args.plan_sha)
                if data["valid"] and data.get("sources")]

    def test(job):
        case, arm, revision, sources, receipt = job
        path = out / f"{case['id']}.{arm}.json"
        binding = dict(plan=args.plan_sha, receipt=receipt, runner=trials.sha(Path(__file__).read_bytes()))
        if path.exists():
            if read(path)["binding"] != binding:
                raise ValueError("Cannot resume different inputs")
            return
        check = module_check(case, revision, client["image"], sources)
        trials.save(path, dict(binding=binding, check=check))
        print(case["id"], arm, check["exit"], check["output"].splitlines()[-1][:120], flush=True)

    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(test, jobs))


if __name__ == "__main__":
    main()
