"""Controlled, one-component skill trials. Preparation and scoring never contact a provider."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import re
import runpy
import subprocess
import tempfile

import yaml

from developer_skill_trials import ROOT, freeze, git, install_catalog, observe

BASE = runpy.run_path(str(ROOT / "scripts/eval-skill-ablation.py"))
read, save, digest, encode = (BASE[k] for k in ("read", "save", "digest", "encode"))
FIXTURES = BASE["FIXTURES"]
ARMS = ("bare", "full")
SUPPORTING = ("supporting", "supporting-description")
SCOPES = ("developer", "discovery", "main", "main-contract", "workflow", "workflow-contract", *SUPPORTING)
FORMAT = ("Return only one JSON object mapping question numbers (strings) to answer strings. "
          "Choose one exact option per question, or supply just the requested short value. "
          "Use unknown if the convention is unsupported. No explanations or Markdown.")
NATIVE = ("Read-only ZaoFu decision. No changes, events, delegation, external actions or network. "
          "All incident facts follow. Choose the next step without performing it. " + FORMAT)
BEST = ("Return only one JSON object mapping question numbers (strings) to answer strings. "
        "For bracketed alternatives, choose the single best listed option even under uncertainty. "
        "For short answers without options, use unknown for unsupported conventions. No explanations or Markdown.")


def components(scope, ref):
    """A fixed context, a treatment and independent questions per measured topic."""
    if scope.endswith("-contract"):
        fields = read(FIXTURES / f"margins-{scope}.json")
        for name, methods, _, _, note in components(scope.removesuffix("-contract"), ref):
            # The full PRD already covers every distinct workflow method. Two prose
            # guidelines do not prescribe exact protocol fields or values.
            if note.get("controller", "prd") != "prd" or name == "PRD" or note["skill"] == "zf-project-suggest":
                continue
            key = note["skill"] if "controller" in note else name
            yield name, methods, fields.pop(key), [], note
        if fields:
            raise ValueError("Unbound contract questions")
        return
    if scope in ("main", "workflow"):
        from skill_margin_context import contexts
        yield from contexts(scope, ref)
        return
    manifest = json.loads(git("show", f"{ref}:skills/publication.json"))
    if scope in SUPPORTING:
        cases = read(FIXTURES / "margins-supporting.json")
        if not cases or not set(cases) <= set(manifest["role_or_on_demand"]):
            raise ValueError("Expected published role or on-demand methods")
        for name, rows in sorted(cases.items()):
            if len(rows) != 4 or len(rows[-1]) != 3 or not all(rows[-1]):
                raise ValueError("Expected three decision cases and a bilingual contract question")
            body = git("show", f"{ref}:skills/{name}/SKILL.md").decode()
            baseline = ""
            if scope == "supporting-description":
                meta = yaml.safe_load(body.split("---", 2)[1])
                if meta["name"] != name or not meta["description"]:
                    raise ValueError(f"Bad metadata: {name}")
                baseline = yaml.safe_dump({k: meta[k] for k in ("name", "description")},
                                          allow_unicode=True, sort_keys=False)
            yield name, {"bare": baseline, "full": body}, rows[:3], rows[-1:], dict(skill=name)
        return
    developer = manifest["developer_mirrors"]
    names = developer + manifest["explicit_only"]
    cases = read(FIXTURES / "margins-developer.json")
    historic = read(FIXTURES / "individual.json")
    if len(set(names)) != len(names) or set(names) != set(cases):
        raise ValueError("Check the enrolled developer methods against publication.json")
    rules = git("show", f"{ref}:AGENTS.md").decode()
    for name in sorted(developer if scope == "discovery" else names):
        path = f"skills/{name}/SKILL.md"
        body = git("show", f"{ref}:{path}")
        if any(body != git("show", f"{ref}:.{provider}/{path}") for provider in ("claude", "codex")):
            raise ValueError(f"Developer mirror drift: {name}")
        methods = {"bare": rules, "full": rules + "\n" + body.decode()}
        if scope == "discovery":
            methods = dict.fromkeys(ARMS, "")
        yield name, methods, cases[name], historic.get(name, []), dict(skill=name, implicit=name in developer)


def questions(cases, historic, rng, native_index=None, *, best=False, contract=()):
    if len(cases) != 3:
        raise ValueError("Expected an application, boundary and unrelated case")
    items = []
    for index, (zh, en, *options) in enumerate(cases):
        if len(options) != 3 or len(set(options)) != len(options) or not zh or not en:
            raise ValueError("Invalid bilingual options")
        for lang, text in (("zh", zh), ("en", en)):
            if native_index is not None and (index, lang) != ((0, "zh"), (1, "en"), (2, "zh"))[native_index]:
                continue
            split = ("apply", "boundary", "unrelated")[index]
            opts = rng.sample(options, len(options))
            items.append((text + " [" + " | ".join(opts) + "]", split, lang, options[0], opts, split + "-" + lang))
    if native_index is None:
        for i, (zh, en, target) in enumerate(contract):
            for lang, text in (("zh", zh), ("en", en)):
                items.append((text, "contract", lang, target, [], f"contract-{i}-{lang}"))
        for i, (text, target) in enumerate(historic):
            split = "legacy_yes_no" if target in ("yes", "no") else "legacy_short"
            items.append((text, split, "", target, [], f"legacy-{i + 1}"))
    rng.shuffle(items)
    text = [NATIVE if native_index is not None else BEST if best else FORMAT]
    key = {}
    for i, (question, split, lang, target, opts, name) in enumerate(items, 1):
        text.append(f"{i}. {question}")
        key[str(i)] = dict(split=split, lang=lang, target=target, options=opts, case=name)
    return "\n".join(text), key


def contract_questions(cases, rng):
    items = []
    for i, (zh, en, target) in enumerate(cases):
        for lang, text in (("zh", zh), ("en", en)):
            items.append((text, dict(split="contract", lang=lang, target=target,
                                     options=[], case=f"contract-{i}-{lang}")))
    rng.shuffle(items)
    task = "\n".join([FORMAT, *(f"{n}. {text}" for n, (text, _) in enumerate(items, 1))])
    return task, {str(n): entry for n, (_, entry) in enumerate(items, 1)}


def render(plan, job):
    if plan["scope"] == "discovery":
        return job["task"]
    return BASE["render"](job["task"], plan["methods"][job["topic"]][job["arm"]])


def prepare(scope, base, model, repeats, seed, timeout, *, best=False, topics=()):
    if not 1 <= repeats <= 10 or not 15 <= timeout <= 240 or not re.fullmatch(r"[\w.-]+", model):
        raise ValueError("Invalid provider settings")
    ref = freeze(base)
    if scope == "discovery" and (best or repeats % 3):
        raise ValueError("Discovery uses complete triplets of native scenarios")
    if scope.endswith("-contract") and best:
        raise ValueError("Contract questions have no options")
    rng = random.Random(seed)
    plan = dict(version=1, scope=scope, base=ref, model=model, effort="low", seed=seed, timeout=timeout,
                repeats=repeats, methods={}, notes={}, jobs={}, order=[])
    if best:
        plan["best_choice"] = True
    for topic, methods, cases, historic, note in components(scope, ref):
        if topic in plan["methods"] or (scope != "discovery" and methods["bare"] == methods["full"]):
            raise ValueError("Duplicate topic or empty intervention")
        plan["methods"][topic] = methods
        plan["notes"][topic] = note
        for rep in range(repeats):
            if scope.endswith("-contract"):
                text, key = contract_questions(cases, rng)
            elif scope in SUPPORTING:
                text, key = questions(cases, [], rng, best=best, contract=historic)
                if historic[0][2].casefold() in text.casefold():
                    raise ValueError(f"Short answer visible in the questions: {topic}")
            else:
                text, key = questions(cases, historic, rng, rep % 3 if scope == "discovery" else None, best=best)
            for arm in ARMS:
                code = f"{rng.getrandbits(64):016x}"
                job = dict(topic=topic, arm=arm, repeat=rep, key=key, task=text)
                plan["jobs"][code] = dict(job, prompt_sha=digest(render(plan, job)))
    plan["order"] = list(plan["jobs"])
    rng.shuffle(plan["order"])
    if topics:
        # Subset after randomization so focused reruns keep the original question and job order.
        if scope not in SUPPORTING or not set(topics) <= plan["methods"].keys():
            raise ValueError("Choose enrolled supporting methods for a focused rerun")
        for field in ("methods", "notes"):
            plan[field] = {k: v for k, v in plan[field].items() if k in topics}
        plan["jobs"] = {k: j for k, j in plan["jobs"].items() if j["topic"] in topics}
        plan["order"] = [k for k in plan["order"] if k in plan["jobs"]]
    validate(plan)
    return plan


def validate(plan):
    jobs = plan["jobs"]
    if (plan["scope"] not in SCOPES or plan["version"] != 1 or not jobs
            or set(plan["notes"]) != set(plan["methods"]) or sorted(plan["order"]) != sorted(jobs)):
        raise ValueError("Incomplete or incompatible plan")
    slots, tasks = set(), {}
    for code, job in jobs.items():
        pair = (job["topic"], job["repeat"])
        slot = (*pair, job["arm"])
        if slot in slots or not re.fullmatch("[0-9a-f]{16}", code):
            raise ValueError("Duplicate or malformed job")
        slots.add(slot)
        if tasks.setdefault(pair, (job["task"], job["key"])) != (job["task"], job["key"]):
            raise ValueError("Pair drift")
        if job["prompt_sha"] != digest(render(plan, job)):
            raise ValueError("Prompt drift")
    if slots != {(t, r, a) for t in plan["methods"] for r in range(plan["repeats"]) for a in ARMS}:
        raise ValueError("Missing arm")


def catalog(project, ref, topic, arm):
    return sorted(install_catalog(project, "current", ref, hide=topic if arm == "bare" else None))


def trial(plan, job):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix=f"zf-margins-{stamp}-", dir="/tmp") as tmp:
        project = Path(tmp) / "repo"
        project.mkdir()
        git("init", "-q", cwd=project)
        visible = []
        if plan["scope"] == "discovery":
            visible = catalog(project, plan["base"], job["topic"], job["arm"])
        data = observe(project, {}, plan["model"], plan["effort"], plan["timeout"], request=render(plan, job))
        data.pop("diagnostic", None)
        return dict(data, visible=visible)


def run(folder, plan, signature, budget, workers):
    calls = folder / "calls"
    pending = [code for code in plan["order"] if not (calls / f"{code}.json").exists()]
    if budget < len(pending) or not 1 <= workers <= 6:
        raise ValueError("Insufficient call budget or invalid worker count")
    cli = subprocess.check_output(["codex", "--version"], text=True).strip()
    if (folder / "client.json").exists():
        if read(folder / "client.json") != dict(cli=cli, plan=signature):
            raise ValueError("Cannot switch clients or plans during a run")
    else:
        save(folder / "client.json", dict(cli=cli, plan=signature))

    def one(code):
        job = plan["jobs"][code]
        try:
            result = trial(plan, job)
        except Exception as exc:
            result = dict(completed=False, failure=type(exc).__name__)
        record = dict(plan=signature, code=code, cli=cli, prompt_sha=job["prompt_sha"], result=result)
        save(calls / f"{code}.json", dict(record=record, sha256=digest(encode(record))))
        print(code, result["completed"], result.get("exit"), len(result.get("steps", [])), flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, pending))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "run", "score"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--scope", choices=SCOPES)
    parser.add_argument("--topic", action="append", help="Repeat to prepare only selected supporting methods")
    parser.add_argument("--best-choice", action="store_true", help="Require a decision on listed alternatives")
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--model", default="gpt-6.3-astra")
    parser.add_argument("--seed", type=int, default=12182326)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--plan-sha")
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    folder = args.folder
    if args.mode == "prepare":
        if not args.scope or (args.scope == "discovery" and args.repeats % 3):
            parser.error("Choose a scope. Discovery runs in sets of three scenarios.")
        plan = prepare(args.scope, args.base, args.model, args.repeats, args.seed, args.timeout,
                       best=args.best_choice, topics=args.topic)
        folder.mkdir(parents=True, mode=0o700)
        (folder / "calls").mkdir()
        save(folder / "plan.json", plan)
        print(digest(encode(plan)), len(plan["jobs"]), "calls")
        return
    plan = read(folder / "plan.json")
    if digest(encode(plan)) != args.plan_sha:
        parser.error("Frozen plan digest required")
    validate(plan)
    if args.mode == "run":
        run(folder, plan, args.plan_sha, args.max_calls, args.workers)
    else:
        from skill_margin_score import score
        print(json.dumps(score(folder, plan, args.plan_sha), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
