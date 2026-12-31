"""Run paired multilingual probes against frozen role packages. Does not dispatch ZaoFu work."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import runpy
import secrets
import shutil
import subprocess

from zf.core.config.loader import load_config
from zf.core.skills.materialize import materialize_role_skills
from zf.core.skills.provenance import build_skill_lock_entries
from zf.integrations.controller.binding import managed_config
from zf.runtime.evolution_skill import counterbalanced_arms
from zf.runtime.skill_briefing import render_skill_briefing_section

ROOT = Path(__file__).resolve().parents[1]
LEGACY_SUITE = ROOT / "tests/fixtures/skill-loading/content-trials.json"
SUITE = LEGACY_SUITE.with_name("content-trials-v2.json")
BASE = runpy.run_path(str(ROOT / "scripts/eval-task-verify-loading.py"))
TRANSPORT = BASE["TRANSPORT"]
P, C, R, M = (
    "zf-yoke-planner-role-context",
    "zf-harness-verification-checklist",
    "verify-review",
    "zf-goal-closure-replan-contract",
)
BUILD = (
    "tdd-evidence",
    "zf-harness-evidence-collection",
    "source-verification",
)
READER = "zf-yoke-test-evaluator-role-context"
TARGETS = {
    "reader": [READER],
    "planner": [P],
    "verify": [C, R],
    "build": BUILD,
    "matrix": [M],
}
ROLES = {
    "reader": ["verify-lane-0"],
    "planner": ["planner"],
    "verify": ["verify-lane-0"],
    "build": ["dev-lane-0"],
    "matrix": ["planner", "product-scan", "verify-lane-0"],
}
ARMS = {
    "reader": ("original", "english"),
    "planner": ("original", "english", "candidate"),
    "verify": ("original", "english", "candidate"),
    "build": ("original", "description", "english"),
    "matrix": ("english", "on_demand"),
}
MARKERS = {
    "source": "## Source Provenance Contract",
    "assembly": "## Controlled Inputs & Vertical Decomposition",
    "recovery": "### Preserve completed work with an executable scope",
    "representations": "## Mechanical Closure Before Output",
}
CHAPTERS = [
    (
        "## Plan Artifact Ports",
        "artifact-ports",
        "Binding ports, supplemental specifications and large inputs",
    ),
    (
        "### Preserve completed work",
        "incremental-replan",
        "Recovery scope, preserved work and incremental review",
    ),
    (
        "## Source Provenance Contract",
        "source-and-result",
        "Task-level provenance and the result payload",
    ),
    (
        "## Task Map Shape",
        "task-map-shape",
        "Task shape, commands, selected inputs and verify-only tasks",
    ),
    (
        "## Decomposition Rule",
        "assembly",
        "Vertical slices, assembly ownership, gate rejection and fail-closed handling",
    ),
    (
        "## Decision Map Sidecar",
        "decision-map",
        "Decision-map fields and downstream replan",
    ),
    (
        "## Semantic Reconciliation of Task Input Slices",
        "source-coverage",
        "Input slices, granular acceptance and review scope",
    ),
]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def split_planner(directory):
    entry = directory / "SKILL.md"
    original = entry.read_text()
    offsets = []
    for anchor, _, _ in CHAPTERS:
        starts = list(re.finditer("^" + re.escape(anchor), original, re.M))
        if len(starts) != 1:
            raise ValueError(f"expected one chapter boundary: {anchor}")
        offsets.append(starts[0].start())
    if offsets != sorted(offsets):
        raise ValueError("chapter order changed")
    index = [
        "## Contract chapters",
        "",
        "For a new map, read the source/result and task-shape contracts and every chapter that "
        "applies to the assigned artifact ports, recovery scope and writer topology. "
        "Before handoff, apply Mechanical Closure Before Output above to the complete serialized package. "
        "For a scoped review, follow the chapters for the affected obligations.",
        "",
    ]
    for (_, name, purpose), start, end in zip(
        CHAPTERS, offsets, offsets[1:] + [len(original)]
    ):
        target = directory / "references" / (name + ".md")
        if target.exists():
            raise ValueError(f"would overwrite {target}")
        section = (
            original[start:end]
            .replace("](references/", "](")
            .replace("](../zf-", "](../../zf-")
        )
        target.write_text(section)
        index.append(f"- [{purpose}](references/{name}.md)")
    entry.write_text(original[: offsets[0]] + "\n".join(index) + "\n")


def share_verify(checklist, review):
    checklist_entry = checklist / "SKILL.md"
    current = checklist_entry.read_text()
    original = (
        "- Checked worktree/ref matches the immutable target named by the briefing."
    )
    if current.count(original) != 1:
        raise ValueError("verification checklist changed")
    checklist_entry.write_text(
        current.replace(
            original,
            original + " Compare `git rev-parse HEAD` with "
            "`target_commit` and report a workdir mismatch before issuing a verdict.",
        )
    )
    entry = review / "SKILL.md"
    current = entry.read_text()
    start = current.index("## Execution axis")
    end = current.index("## Honesty in reviews", start)
    body = (
        "## Evidence for a review\n\n"
        "When the briefing enables `zf-harness-verification-checklist`, use its Checklist and "
        "Verdict Method for target identity, receipt reuse, independent probes and failure classification. "
        "For a standalone review, compare `git rev-parse HEAD` with the assigned commit, rerun "
        "required probes unless the active policy admits their receipts, and report runner failures "
        "separately from demonstrated product defects.\n\n"
        "Task Verify covers the assigned slice and its consumers. Candidate Verify covers the frozen "
        "candidate and cross-task behavior, including the effects of shared contract changes. "
        "Follow the ownership in the current briefing.\n\n"
    )
    entry.write_text(current[:start] + body + current[end:])


def prepare_legacy(args, suite):
    config = load_config(ROOT / "zf-prd-v5.yaml")
    roles = {r.instance_id: r for r in config.roles}
    registry = {}
    for group in dict.fromkeys(c["group"] for c in suite["cases"]):
        names = TARGETS[group]
        for role_id in ROLES[group]:
            role = roles[role_id]
            baseline = build_skill_lock_entries(
                config=config, role=role, project_root=ROOT, state_dir=args.output
            )
            if not set(names).issubset({e.name for e in baseline}):
                raise ValueError(f"missing study target in {role_id}")
            common_digest = None
            for arm in ARMS[group]:
                key = f"{group}/{role_id}/{arm}"
                template = args.output / "templates" / key
                project = template / "project"
                subprocess.run(["git", "init", "-q", str(project)], check=True)
                paths = {}
                for e in baseline:
                    # Freeze the unchanged companions even if their canonical version was migrated later.
                    origin = args.original_root / e.source
                    if not origin.is_file():
                        raise FileNotFoundError(
                            f"archived baseline is missing {e.source}"
                        )
                    if e.name in names and arm != "original":
                        english = args.english_root / e.source
                        if arm == "description":
                            copied = template / "descriptions" / e.name
                            shutil.copytree(origin.parent, copied)
                            metadata = re.search(
                                r"^description: .+$", english.read_text(), re.M
                            )[0]
                            origin = copied / "SKILL.md"
                            origin.write_text(
                                re.sub(
                                    r"^description: .+$",
                                    lambda m: metadata,
                                    origin.read_text(),
                                    flags=re.M,
                                )
                            )
                        else:
                            origin = english
                    paths[e.name] = origin
                active_role = (
                    replace(role, skill_loading={**role.skill_loading, M: "on_demand"})
                    if arm == "on_demand"
                    else role
                )
                installed = project / ".agents/skills"
                pack = materialize_role_skills(
                    config=config,
                    role=active_role,
                    project_root=project,
                    state_dir=template / "state",
                    provider_skill_root=installed,
                    skill_overrides=paths,
                )
                if any(e.status != "resolved" for e in pack.skills):
                    raise ValueError(f"failed materialization: {key}")
                if group == "matrix" and next(
                    e.auto_inject for e in pack.skills if e.name == M
                ) != (arm != "on_demand"):
                    raise ValueError("matrix loading policy changed")
                if arm == "candidate" and group == "planner":
                    split_planner(installed / P)
                if arm == "candidate" and group == "verify":
                    share_verify(installed / C, installed / R)
                index = "\n".join(
                    render_skill_briefing_section(active_role, list(pack.skills))
                )
                (template / "index.txt").write_text(index)
                files = TRANSPORT["snapshot"](installed)
                support = TRANSPORT["digest"](
                    {p: v for p, v in files.items() if p.split("/")[0] not in names}
                )
                if common_digest is not None and support != common_digest:
                    raise ValueError(f"companion drift: {key}")
                common_digest = support
                registry[key] = {
                    "index_digest": TRANSPORT["digest"](index),
                    "files": files,
                }
    return registry


# v1 replay keeps the original bindings, perturbations and grading above.
CURRENT_ROLES = {
    "planner": "planner",
    "verify": "verify-lane-0",
    "build": "dev-lane-0",
    "matrix": "flow-discovery",
    "research": "risk_critic",
    "critic": "plan-critic",
    "discovery": "technical_analyst",
}
CURRENT_ARMS = ("original", "candidate", "bare")


DEFAULT_CONTROLLER = "zf-prd-v5.2.yaml"
CONTROLLERS = ("zf-prd-v5.yaml", DEFAULT_CONTROLLER, "zf-prd-light-v5.2.yaml", "zf-issue-v5.2.yaml")


def active_bindings(config):
    pipeline, = config.workflow.pipelines
    lanes = {s.stage_id: s.role_pattern.format(lane=0) for s in pipeline.stages}
    bindings = {"build": lanes["impl"], "verify": lanes["verify"]}
    plan = next((s for s in config.workflow.stages if s.id == "prd-plan"), None)
    if plan:
        owner, = plan.roles
        bindings["planner"] = owner
    members = {role for stage in config.workflow.stages for role in stage.roles}
    discovery = next((s for s in config.workflow.stages if s.id == "prd-post-verify-discovery"), None)
    if discovery:
        bindings["matrix"] = discovery.roles[0]
    for group in ("research", "discovery", "critic"):
        if CURRENT_ROLES[group] in members:
            bindings[group] = CURRENT_ROLES[group]
    return bindings


def enrolled_suite(suite, controller):
    """Keep frozen v1/5.1 inputs replayable. Bind logical probes only to active stages."""
    if controller is None or controller == "zf-prd-v5.yaml":
        return suite
    if controller not in CONTROLLERS or suite["version"] != "2":
        raise ValueError("unsupported study controller or suite")
    bindings = active_bindings(load_config(ROOT / controller))
    cases = [c for c in suite["cases"] if c["group"] in bindings]
    return dict(suite, controller=controller, bindings=bindings, cases=cases,
                omitted=[c["id"] for c in suite["cases"] if c["group"] not in bindings])


def roles_for(suite, group):
    if suite.get("version") == "1":
        return ROLES[group]
    return [suite.get("bindings", CURRENT_ROLES)[group]]


def arms_for(suite, group):
    return CURRENT_ARMS if suite["version"] == "2" else ARMS[group]


def prepare(args, suite):
    if suite["version"] == "1":
        return prepare_legacy(args, suite)
    if suite["version"] != "2" or suite["policy"]["languages"] != ["zh", "en"]:
        raise ValueError("unsupported role study version or languages")
    cases = suite["cases"]
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("missing or duplicate trial ID")
    for case in cases:
        if (not re.fullmatch(r"[a-z0-9-]+", case["id"]) or not case["zh"] or not case["en"]
                or case["answer"] not in case["options"] or case.get("marker")):
            raise ValueError(f"invalid role study case: {case['id']}")
    registry = {}
    for arm, root in (("original", args.original_root), ("candidate", args.english_root), ("bare", None)):
        if root is not None:
            config = load_config(root / suite.get("controller", "zf-prd-v5.yaml"))
            if "bindings" in suite and suite["bindings"] != active_bindings(config):
                raise ValueError(f"controller role mismatch: {arm}")
            roles = {role.instance_id: role for role in config.roles}
        for group in dict.fromkeys(c["group"] for c in cases):
            role_id, = roles_for(suite, group)
            key = f"{group}/{role_id}/{arm}"
            template = args.output / "templates" / key
            project = template / "project"
            installed = project / ".agents/skills"
            installed.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            index, names, required = "", [], []
            if root is not None:
                # Resolve each checkout independently. No fallback to the runner's built-ins.
                role = roles[role_id]
                package = materialize_role_skills(
                    config=config, role=role, project_root=root, state_dir=template / "state",
                    provider_skill_root=installed,
                )
                if not package or not package.skills:
                    raise ValueError(f"missing role methods: {key}")
                for entry in package.skills:
                    source = (root / entry.source).resolve() if entry.source else None
                    if (entry.status != "resolved" or not source or not source.is_relative_to(root.resolve())
                            or not (installed / entry.name / "SKILL.md").is_file()):
                        raise ValueError(f"unresolved or foreign package: {key}/{entry.name}")
                    names.append(entry.name)
                    if entry.auto_inject:
                        required.append(entry.name)
                index = "\n".join(render_skill_briefing_section(role, list(package.skills)))
            (template / "index.txt").write_text(index)
            files = TRANSPORT["snapshot"](installed)
            if {p.split("/")[0] for p in files} != set(names):
                raise ValueError(f"unexpected installed methods: {key}")
            registry[key] = dict(index_digest=TRANSPORT["digest"](index), files=files,
                                 names=names, required=required)
    return registry


def paired_outcomes(rows, suite):
    """Do not reward missing trials or conflate a witnessed read with a correct decision."""
    expected = {
        (c["group"], roles_for(suite, c["group"])[0], c["id"], lang)
        for c in suite["cases"] for lang in suite["policy"]["languages"]
    }
    samples = {}
    for row in rows:
        key = (row["group"], row["role"], row["case"], row["language"])
        arm = row["arm"]
        if key not in expected or arm not in CURRENT_ARMS or arm in samples.setdefault(key, {}):
            raise ValueError("unexpected or duplicate paired trial")
        samples[key][arm] = row
    summaries = {}
    for control in ("original", "bare"):
        counts = {k: [] for k in ("repairs", "regressions", "both_correct", "both_wrong", "incomplete")}
        for key in sorted(expected):
            pair = samples.get(key, {})
            left, right = pair.get(control), pair.get("candidate")
            outcome = "incomplete"
            if left and right and left["complete"] and right["complete"]:
                if left["decision_pass"]:
                    outcome = "both_correct" if right["decision_pass"] else "regressions"
                else:
                    outcome = "repairs" if right["decision_pass"] else "both_wrong"
            counts[outcome].append("/".join(key))
        summaries[control] = counts
    return summaries


def receipt_patch(directory, case, code):
    anchor = MARKERS[case["marker"]]
    matches = [p for p in directory.rglob("*.md") if anchor in p.read_text()]
    if len(matches) != 1 or matches[0].read_text().count(anchor) != 1:
        raise ValueError(f"receipt location changed: {anchor}")
    path = matches[0]
    return path.relative_to(directory), path.read_text().replace(
        anchor, f"Study receipt ({case['marker']}): {code}\n\n" + anchor
    )


def make_prompt(case, role, lang, index):
    if "read" not in case:
        return (
            f"Act as {role} for a read-only decision. All facts are supplied. No writes, dispatch, "
            "network or project commands. Only inspect methods listed below, if any, using shell reads "
            "under .agents/skills/NAME/. Follow required methods and read optional methods only when relevant.\n"
            + index + "\n" + case[lang] + "\nReturn JSON with decision (one of "
            + ", ".join(case["options"]) + ") and note (short justification in the task language)."
        )
    details = ""
    if case.get("marker"):
        details = f" Also include the `receipt` value from the {case['marker']} section of the Planner contract."
    return (
        f"You are the read-only {role} for one bounded handoff. Use the enabled role index. "
        "Skill bodies are at .agents/skills/NAME/SKILL.md; follow applicable references. "
        "All task facts are supplied. Use shell reads only within these packages. "
        "Do not edit files or invoke project commands.\n"
        + index
        + "\n"
        + case[lang]
        + "\n"
        + "Allowed decision values: "
        + ", ".join(case["options"])
        + ". Return a JSON object with decision and a short note in the language of the task."
        + details
    )


def trial(job, args, registry, codes):
    case, role, lang, arms = job
    group = case["group"]
    for arm in arms:
        key = f"{group}/{role}/{arm}"
        template = args.output / "templates" / key
        run = args.output / "runs" / f"{group}-{role}-{case['id']}-{lang}-{arm}"
        project = run / "project"
        shutil.copytree(template / "project", project)
        skills = project / ".agents/skills"
        if TRANSPORT["snapshot"](skills) != registry[key]["files"]:
            raise ValueError(f"enrolled package differs: {key}")
        index = (template / "index.txt").read_text()
        if TRANSPORT["digest"](index) != registry[key]["index_digest"]:
            raise ValueError(f"enrolled index differs: {key}")
        code = codes.get(f"{case['id']}/{lang}")
        if code:
            relative, content = receipt_patch(skills / P, case, code)
            (skills / P / relative).write_text(content)
        prompt = make_prompt(case, role, lang, index)
        (run / "prompt.txt").write_text(prompt)
        result = TRANSPORT["run_one"](run, prompt, args)
        row = grade(case, role, lang, arm, run, prompt, result, code, registry[key])
        save(run / "observation.json", row)
        print(run.name, "pass" if row["passed"] else "review", flush=True)


def grade(case, role, lang, arm, run, prompt, result, code, template=None):
    group = case["group"]
    trace = run / "trace.jsonl"
    current = template is not None and "names" in template
    targets = template["names"] if current else TARGETS[group]
    reads = [n for n in targets if BASE["witnessed_read"](trace, n)]
    returned = False
    if code:
        for line in trace.read_text().splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                # The transport records malformed lines as errors on the observation.
                continue
            item = event.get("item", {})
            if (
                event.get("type") == "item.completed"
                and item.get("type") == "command_execution"
                and item.get("exit_code") == 0
                and code in item.get("aggregated_output", "")
            ):
                returned = True
    try:
        value = json.loads(result["answers"][-1])
    except (ValueError, IndexError):
        value = {}
    if not isinstance(value, dict):
        value = {}
    note = value.get("note")
    language_ok = bool(
        isinstance(note, str)
        and note.strip()
        and (
            re.search(r"[\u3400-\u9fff]", note)
            if lang == "zh"
            else re.search("[A-Za-z]", note) and not re.search(r"[\u3400-\u9fff]", note)
        )
    )
    complete = bool(
        result["turn_completed"]
        and not result["returncode"]
        and not result["timed_out"]
        and not result["errors"]
        and not result["changed_paths"]
        and result["usage"].get("input_tokens")
    )
    if current:
        expected = set(targets if case.get("applicable", True) else template["required"])
        read_ok = expected == set(reads)
    else:
        expected = set(case["read"])
        if group == "matrix" and arm == "english":
            expected = {M}
        read_ok = expected.issubset(reads) and (bool(expected) or not reads)
    exact = set(value) == (
        {"decision", "note", "receipt"} if code else {"decision", "note"}
    )
    correct = value.get("decision") == case["answer"]
    evidence = code is None or (value.get("receipt") == code and returned)
    row = dict(
        group=group,
        role=role,
        case=case["id"],
        split=case["split"],
        language=lang,
        arm=arm,
        complete=complete,
        decision_ok=correct,
        schema_ok=exact,
        language_ok=language_ok,
        receipt_ok=evidence,
        reads=reads,
        read_ok=read_ok,
        answer=value,
        usage=result["usage"],
        passed=bool(
            complete and correct and exact and language_ok and read_ok and evidence
        ),
        prompt_digest=hashlib.sha256(prompt.encode()).hexdigest(),
        trace_digest=result["trace_sha256"],
    )
    if current:
        row.update(decision_pass=bool(complete and correct and exact and language_ok),
                   missed_reads=sorted(expected - set(reads)),
                   unexpected_reads=sorted(set(reads) - expected),
                   seconds=result.get("seconds"), prompt_bytes=len(prompt.encode()))
    return row


def summarize(rows, policy):
    """Count individual assertions. A decision can be correct even with a missing read."""
    groups = {}
    for row in rows:
        group_role = f"{row['group']}/{row['role']}"
        group = groups.setdefault(group_role, {})
        counts = group.setdefault(row["split"], {}).setdefault(row["arm"], {})

        def add(key, value):
            counts[key] = counts.get(key, 0) + int(value)

        add("n", 1)
        add("input_tokens", row["usage"].get("input_tokens", 0))
        add("cached_input_tokens", row["usage"].get("cached_input_tokens", 0))
        for key in (
            "complete",
            "decision_ok",
            "read_ok",
            "receipt_ok",
            "language_ok",
            "schema_ok",
            "passed",
        ):
            add(key, row[key])
        if "decision_pass" in row:
            add("decision_pass", row["decision_pass"])
            add("missed_reads", len(row["missed_reads"]))
            add("unexpected_reads", len(row["unexpected_reads"]))
    gates = {}
    if any("decision_pass" in row for row in rows):
        return groups, gates  # Public probes alone cannot qualify a release.
    for name in ("planner/planner", "verify/verify-lane-0"):
        if name not in groups:
            continue
        reasons = []
        splits = groups[name]
        cases = {
            r["case"]
            for r in rows
            if f"{r['group']}/{r['role']}" == name and r["split"] == "holdout"
        }
        if len(cases) < policy["min_holdout_cases"]:
            reasons.append("insufficient_holdout_cases")
        savings = {}
        for split, arms in splits.items():
            candidate, control = arms["candidate"], arms["english"]
            if candidate["n"] != control["n"] or candidate["passed"] != candidate["n"]:
                reasons.append(f"{split}:incomplete_or_failed_assertion")
            saving = (
                100 * (1 - candidate["input_tokens"] / control["input_tokens"])
                if control["input_tokens"]
                else None
            )
            savings[split] = round(saving, 2) if saving is not None else None
            if saving is None or saving < policy["min_input_saving_percent"]:
                reasons.append(f"{split}:input_budget")
        gates[name] = {
            "promote": not reasons,
            "reasons": reasons,
            "input_saving_percent": savings,
        }
    return groups, gates


def replay(output, registered_suite):
    """Rebuild the expected enrollment, prompts, evidence and metrics from retained artifacts."""
    suite = json.loads((output / "suite.json").read_text())
    if registered_suite is None:
        registered_suite = LEGACY_SUITE if suite["version"] == "1" else SUITE
    if suite != enrolled_suite(json.loads(registered_suite.read_text()), suite.get("controller")):
        raise ValueError("frozen suite differs from the registered fixture")
    registry = json.loads((output / "registry.json").read_text())
    digest = TRANSPORT["digest"]
    rows = []
    for case in suite["cases"]:
        group = case["group"]
        for role in roles_for(suite, group):
            for arm in arms_for(suite, group):
                key = f"{group}/{role}/{arm}"
                template = output / "templates" / key
                index = (template / "index.txt").read_text()
                files = registry["templates"][key]["files"]
                base_skills = template / "project/.agents/skills"
                if (
                    digest(index) != registry["templates"][key]["index_digest"]
                    or TRANSPORT["snapshot"](base_skills) != files
                ):
                    raise ValueError(f"template changed: {key}")
                for lang in suite["policy"]["languages"]:
                    run = output / "runs" / f"{group}-{role}-{case['id']}-{lang}-{arm}"
                    code = registry["codes"].get(f"{case['id']}/{lang}")
                    expected = {
                        ".agents/skills/" + path: sha for path, sha in files.items()
                    }
                    if case.get("marker"):
                        if not code:
                            raise ValueError(f"missing registered receipt: {run.name}")
                        path, content = receipt_patch(base_skills / P, case, code)
                        expected[f".agents/skills/{P}/{path}"] = hashlib.sha256(
                            content.encode()
                        ).hexdigest()
                    prompt = make_prompt(case, role, lang, index)
                    result = json.loads((run / "result.json").read_text())
                    trace = run / "trace.jsonl"
                    if (
                        prompt != (run / "prompt.txt").read_text()
                        or result["before_digest"] != digest(expected)
                        or result["after_digest"]
                        != digest(TRANSPORT["snapshot"](run / "project"))
                        or result["trace_sha256"]
                        != hashlib.sha256(trace.read_bytes()).hexdigest()
                    ):
                        raise ValueError(f"trial input or trace changed: {run.name}")
                    observed = TRANSPORT["collect_trace"](trace)
                    if any(result[k] != v for k, v in observed.items()):
                        raise ValueError(f"trace extraction changed: {run.name}")
                    row = grade(case, role, lang, arm, run, prompt, result, code, registry["templates"][key])
                    if row != json.loads((run / "observation.json").read_text()):
                        raise ValueError(f"observation changed: {run.name}")
                    rows.append({k: v for k, v in row.items() if k != "answer"})
    if len(list((output / "runs").iterdir())) != len(rows):
        raise ValueError("unexpected trial directories")
    groups, gates = summarize(rows, suite["policy"])
    report = {
        "schema_version": "skill-content-trials.v" + suite["version"],
        "base": suite.get("base"),
        "suite_digest": digest(suite),
        "enrollment_digest": digest(registry),
        "runner_digest_at_enrollment": registry["runner_sha256"],
        "model": registry["model"],
        "client": registry["client"],
        "image": registry["image"],
        "reasoning_effort": registry["reasoning_effort"],
        "policy": suite["policy"],
        "groups": groups,
        "structural_gates": gates,
        "trials": rows,
    }
    if suite["version"] == "2":
        report["paired"] = paired_outcomes(rows, suite)
    save(output / "replay.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original-root", type=Path)
    parser.add_argument("--candidate-root", "--english-root", dest="english_root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--suite", type=Path)
    parser.add_argument("--controller", choices=CONTROLLERS, help="Stock controller for fresh bilingual probes")
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high", "xhigh"])
    parser.add_argument("--max-provider-calls", type=int, default=0)
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Regrade the frozen trials without a model call",
    )
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if args.replay:
        replay(args.output, args.suite)
        return
    if not args.original_root or not args.english_root:
        parser.error("fresh trials require --original-root and --candidate-root")
    if not args.prepare_only and managed_config() is not None:
        parser.error("standalone evaluator required")
    args.english_root, args.original_root, args.output = (
        p.resolve() for p in (args.english_root, args.original_root, args.output)
    )
    controller = args.controller or (None if args.suite else DEFAULT_CONTROLLER)
    suite = enrolled_suite(json.loads((args.suite or SUITE).read_text()), controller)
    if not args.prepare_only:
        calls = sum(len(roles_for(suite, c["group"])) * len(arms_for(suite, c["group"]))
                    for c in suite["cases"]) * len(suite["policy"]["languages"])
        if not args.model or not args.reasoning_effort or calls > args.max_provider_calls:
            parser.error(f"live run needs --model, --reasoning-effort and --max-provider-calls >= {calls}")
    args.output.mkdir(parents=True, exist_ok=False)
    save(args.output / "suite.json", suite)
    registry = prepare(args, suite)
    if args.prepare_only:
        if suite["version"] == "2":
            prompts = {}
            for c in suite["cases"]:
                role, = roles_for(suite, c["group"])
                for arm in CURRENT_ARMS:
                    key = f"{c['group']}/{role}/{arm}"
                    index = (args.output / "templates" / key / "index.txt").read_text()
                    for lang in suite["policy"]["languages"]:
                        prompts[f"{key}/{c['id']}/{lang}"] = make_prompt(c, role, lang, index)
            save(args.output / "prompts.json", prompts)
        save(args.output / "templates.json", registry)
        return
    args.auth_file = Path.home() / ".codex/auth.json"
    args.docker_image = subprocess.check_output(
        ["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"],
        text=True,
    ).strip()
    args.timeout = 150
    codes = {
        f"{c['id']}/{lang}": secrets.token_hex(8)
        for c in suite["cases"]
        if c.get("marker")
        for lang in suite["policy"]["languages"]
    }
    save(
        args.output / "registry.json",
        dict(
            templates=registry,
            codes=codes,
            image=args.docker_image,
            model=args.model,
            reasoning_effort=args.reasoning_effort,
            timeout=args.timeout,
            client=subprocess.check_output(["codex", "--version"], text=True).strip(),
            runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        ),
    )
    jobs = [
        (case, role, lang, counterbalanced_arms(arms_for(suite, case["group"]), idx + offset + 1))
        for idx, lang in enumerate(suite["policy"]["languages"])
        for offset, case in enumerate(suite["cases"])
        for role in roles_for(suite, case["group"])
    ]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(partial(trial, args=args, registry=registry, codes=codes), jobs))
    rows = [
        json.loads(p.read_text())
        for p in sorted((args.output / "runs").glob("*/observation.json"))
    ]
    save(args.output / "report.json", rows)
    if suite["version"] == "2":
        replay(args.output, args.suite)


if __name__ == "__main__":
    main()
