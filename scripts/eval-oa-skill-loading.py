"""Compare OA packages from two v5 configs with the production role instructions."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess

from zf.core.config.loader import load_config
from zf.core.skills.materialize import materialize_role_skills
from zf.integrations.controller.binding import managed_config
from zf.runtime.injection import generate_role_instructions

ROOT = Path(__file__).resolve().parents[1]
WORK = runpy.run_path(str(ROOT / "scripts/eval-compact-role-skills.py"))
BASE = ROOT / "zf-prd-v5.yaml"
DEFAULT = ROOT / "zf-prd-v5.2.yaml"
WRAPPER = "zf-yoke-orchestrator-role-context"


def prepare(output, controller=DEFAULT, baseline=BASE):
    registry = {}
    for arm, path in (("current", baseline), ("candidate", controller)):
        source = path.read_text()
        config = load_config(path, source_text=source)
        role = next(r for r in config.roles if r.instance_id == "orchestrator")
        key = f"orchestrator/{arm}"
        template = output / "templates" / key
        project = template / "project"
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        dest = project / ".agents/skills"
        pack = materialize_role_skills(config=config, role=role, project_root=ROOT,
                                      state_dir=template / "state", provider_skill_root=dest)
        if any(e.status != "resolved" for e in pack.skills):
            raise ValueError("unresolved OA method")
        entries = [replace(e, materialized_to=f".agents/skills/{e.name}") for e in pack.skills]
        instructions = generate_role_instructions(config, role, skill_entries=entries, project_root="/workspace")
        (template / "index.txt").write_text(instructions)
        plans = any(s.id == "prd-plan" and role.instance_id in s.roles for s in config.workflow.stages)
        registry[key] = {"version": config.version, "plans": plans,
                         "controller_sha256": hashlib.sha256(source.encode()).hexdigest(),
                         "skills": sorted(e.name for e in entries), "required": [e.name for e in entries if e.auto_inject],
                         "methods": {e.name: e.sha256 for e in entries},
                         "instructions_sha256": hashlib.sha256(instructions.encode()).hexdigest()}
    return registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    parser.add_argument("--baseline-config", type=Path, default=BASE,
                        help="Path to baseline YAML in a checkout containing its profile sources")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    args = parser.parse_args()
    if not args.prepare_only and managed_config() is not None:
        parser.error("standalone evaluator required")
    os.environ["ZF_CLI_CMD"] = "zf"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    registry = prepare(output, args.config.resolve(), args.baseline_config.resolve())
    if args.prepare_only:
        WORK["save"](output / "report.json", {"registry": registry, "provider_calls": 0})
        return
    case_file = WORK["FIXTURES"].parent / "oa-loading.json"
    fixture_bytes = case_file.read_bytes()
    cases = json.loads(fixture_bytes)
    image = subprocess.check_output(["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"], text=True).strip()
    with ThreadPoolExecutor(args.jobs) as pool:
        batches = pool.map(partial(WORK["trial"], output=output, registry=registry, image=image),
                           [(c, i) for i, c in enumerate(cases, 1)])
        rows = [r for batch in batches for r in batch]
    for case in cases:
        if case.get("read_method"):
            for r in rows:
                if r["case"] == case["id"] and WRAPPER not in r["reads"]:
                    r["passed"] = False
                    r["exception_read_missing"] = True
    WORK["save"](output / "report.json", {"baseline": args.baseline_config.name, "registry": registry, "observations": rows,
        "fixture_sha256": hashlib.sha256(fixture_bytes).hexdigest(), "image": image,
        "client": subprocess.check_output(["codex", "--version"], text=True).strip()})
    for split in ("selection", "holdout"):
        for arm in ("current", "candidate"):
            group = [r for r in rows if r["arm"] == arm and r["split"] == split]
            print(split, arm, sum(r["passed"] for r in group), len(group), sum(r["usage"].get("input_tokens", 0) for r in group))


if __name__ == "__main__":
    main()
