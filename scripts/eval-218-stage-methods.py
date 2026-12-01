"""Pair stage-local Impl discovery and Verify reading with frozen handoff tasks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
from types import SimpleNamespace

import yaml
from zf.core.config.loader import load_config
from zf.core.skills.materialize import materialize_role_skills
from zf.core.task.schema import Task
from zf.runtime.skill_briefing import render_skill_briefing_section
from zf.runtime.task_pipeline_runtime import _effective_pipeline_role
from zf.runtime.task_pipeline_reconciler import task_pipeline_policy

ROOT = Path(__file__).resolve().parents[1]
STUDY = runpy.run_path(str(ROOT / "scripts/eval-compact-role-skills.py"))
FIXTURES = ROOT / "tests/fixtures/skill-loading/compact"
ROLES = {"dev-lane-0": ("impl", "zf-yoke-dev-worker-role-context"),
         "verify-lane-0": ("verify", "zf-yoke-test-evaluator-role-context")}
METHOD = "zf-find-simplifications"


def templates(output):
    config = load_config(ROOT / "zf-prd-v5.yaml")
    summary = {}
    for role_id, (stage, card) in ROLES.items():
        role = next(r for r in config.roles if r.instance_id == role_id)
        if role.model != "gpt-6-luna":
            raise ValueError("stage trial model differs from the qualification model")
        for arm in ("current", "candidate"):
            directory = output / "templates" / role_id / arm
            project = directory / "project"
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            source = ROOT / "skills" / card
            overlay = directory / "overlay" / card
            shutil.copytree(source, overlay)
            entry = overlay / "SKILL.md"
            meta, body = entry.read_text().split("---\n", 2)[1:]
            if stage == "impl":
                shutil.copytree(ROOT / "skills" / METHOD, project / "skills" / METHOD)
                if arm == "candidate":
                    if METHOD + ", " not in meta or body.count("`" + METHOD + "`") != 1:
                        raise ValueError("current Impl dependency changed")
                    meta = meta.replace(METHOD + ", ", "")
                    body = "\n".join(line for line in body.splitlines() if "`" + METHOD + "`" not in line) + "\n"
            elif arm == "candidate":
                sections = re.split(r"(?=^## )", body, flags=re.M)
                categories = {"recovery": ("Context consumption", "Controlled Host Test Receipts"),
                              "task": ("Evaluation Method", "Task Scope and Independent Evidence", "Dependency Triggers"),
                              "candidate": ("Product Acceptance Passes", "Role Boundary")}
                refs = overlay / "references"
                refs.mkdir(exist_ok=True)
                for key, headings in categories.items():
                    selected = [s for s in sections if any(s.startswith("## " + h + "\n") for h in headings)]
                    if len(selected) != len(headings):
                        raise ValueError("Reader role headings drifted")
                    (refs / (key + ".md")).write_text("\n".join(selected))
                body = yaml.safe_load((FIXTURES / "cards.yaml").read_text())[card]
                body += ("\nFor Task Verify open references/task.md. For frozen candidate journeys open "
                         "references/candidate.md. For host receipts or a resumed attempt open references/recovery.md.\n")
            entry.write_text("---\n" + meta + "---\n" + body)
            runtime = SimpleNamespace(config=config, state_dir=directory / "state", project_root=ROOT)
            chosen = _effective_pipeline_role(runtime, role, workflow_run_id="study", task_map_generation="g1",
                        policy=task_pipeline_policy(config, flow_kind="prd"), stage=stage, task=Task(id="T1"))
            installed = project / ".agents/skills"
            pack = materialize_role_skills(config=config, role=chosen, project_root=ROOT, state_dir=runtime.state_dir,
                        provider_skill_root=installed, skill_overrides={card: entry})
            if not all(e.status == "resolved" for e in pack.skills):
                raise ValueError("missing role method")
            index = "\n".join(render_skill_briefing_section(chosen, list(pack.skills)))
            if stage == "impl":
                index += "\nThe project method library is under skills/. Consult it when the task calls for a method."
            (directory / "index.txt").write_text(index)
            summary[role_id + "/" + arm] = {"skills": [e.name for e in pack.skills],
                    "required": [e.name for e in pack.skills if e.auto_inject],
                    "pack_digest": STUDY["TRANSPORT"]["digest"](STUDY["TRANSPORT"]["snapshot"](installed)),
                    "index_digest": hashlib.sha256(index.encode()).hexdigest()}
    return summary


def record_evidence(output, target):
    rows = json.loads((output / "observations.json").read_text())
    registry = json.loads((output / "registry.json").read_text())
    summary = json.loads((output / "summary.json").read_text())
    for row in rows:
        directory = output / "runs" / row["case"] / row["arm"]
        raw = (directory / "trace.jsonl").read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["trace_sha256"]:
            raise ValueError("trace changed after observation")
        result = json.loads((directory / "result.json").read_text())
        events = [json.loads(line) for line in raw.splitlines()]
        commands = [e["item"] for e in events if e.get("type") == "item.completed"
                    and e.get("item", {}).get("type") == "command_execution" and e["item"].get("exit_code") == 0]
        row["completed_turns"] = sum(e.get("type") == "turn.completed" for e in events)
        row["elapsed_seconds"] = result["seconds"]
        row["provider_errors_seen"] = len(result["errors"])
        row["application_retries"] = 0  # One run_one invocation per arm. Provider-internal retries are unobservable.
        proofs = []
        project = directory / "project"
        stage, card = ROLES[row["role"]]
        if stage == "impl":
            paths = [Path(root) / METHOD / "SKILL.md" for root in ("skills", ".agents/skills")]
        else:
            entry = Path(".agents/skills") / card
            paths = [entry / "SKILL.md", *(p.relative_to(project) for p in sorted((project / entry / "references").glob("*.md")))]
        for path in paths:
            document = project / path
            if not document.is_file():
                continue
            body = document.read_text()
            headings = [s for s in body.splitlines() if s.startswith("## ")]
            marker = "name: " + (METHOD if stage == "impl" else card) if path.name == "SKILL.md" else None
            for cmd in commands:
                observed = cmd.get("aggregated_output", "")
                literal = r"(?<![\w./-])(?:/workspace/|\./)?" + re.escape(str(path)) + r"(?![\w./-])"
                if not re.search(literal, cmd.get("command", "")) or (marker and marker not in observed):
                    continue
                sections = [s for s in headings if s in observed]
                if sections or (marker and marker in observed):
                    proofs.append({"path": str(path), "sections": sections,
                                   "source_sha256": hashlib.sha256(document.read_bytes()).hexdigest()})
                    break
        row["section_evidence"] = proofs
    STUDY["save"](target, {"schema": "stage-method-trial.v1", "client": registry["client"],
                     "model": registry["model"], "image": registry["image"], "repeats": registry["repeats"],
                     "packages": registry["packages"], "summary": summary, "observations": rows,
                     "provider_internal_retries": "unobserved", "missing_section_evidence": "unknown"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=range(1,5), default=2)
    parser.add_argument("--repeats", type=int, choices=range(1,5), default=2)
    parser.add_argument("--report-from-existing", type=Path, metavar="OUTPUT_JSON",
                        help="Verify the recorded traces and publish the aggregate with observed reads")
    args = parser.parse_args()
    output = args.output.resolve()
    if args.report_from_existing:
        record_evidence(output, args.report_from_existing)
        return
    output.mkdir(parents=True, exist_ok=False)
    registry = templates(output)
    cases = [c for c in json.loads((FIXTURES / "cases.json").read_text()) if c["role"] in ROLES]
    cases.extend(json.loads((FIXTURES.parent / "218-stage-handoffs.json").read_text()))
    image = subprocess.check_output(["docker", "image", "inspect", "mcp/playwright:latest",
                                     "--format", "{{.Id}}"], text=True).strip()
    STUDY["save"](output / "registry.json", {"cases": cases, "packages": registry, "image": image,
            "client": subprocess.check_output(["codex", "--version"], text=True).strip(), "model": "gpt-6-luna",
            "repeats": args.repeats, "critical_gate": "zero new false releases or lost obligations",
            "input_saving_per_split": 0.05})
    jobs = [({**case, "id": case["id"] + "-r" + str(round_no+1)}, index + round_no + 1)
            for round_no in range(args.repeats) for index, case in enumerate(cases)]
    with ThreadPoolExecutor(args.jobs) as pool:
        pairs = list(pool.map(partial(STUDY["trial"], output=output, registry=registry, image=image), jobs))
    rows = [r for pair in pairs for r in pair]
    STUDY["save"](output / "observations.json", rows)
    summary = {}
    for role in ROLES:
        for split in ("selection", "holdout"):
            by_arm = {}
            for arm in ("current", "candidate"):
                seen = [r for r in rows if (r["role"],r["split"],r["arm"]) == (role,split,arm)]
                by_arm[arm] = {"calls":len(seen), "valid":sum(r["valid"] for r in seen),
                               "passes":sum(r["passed"] for r in seen), "inputs":sum(r["usage"].get("input_tokens",0) for r in seen),
                               "failed_cases":[r["case"] for r in seen if not r["passed"]]}
            summary[role + "/" + split] = by_arm
    STUDY["save"](output / "summary.json", summary)
    record_evidence(output, output / "report.json")


if __name__ == "__main__":
    main()
