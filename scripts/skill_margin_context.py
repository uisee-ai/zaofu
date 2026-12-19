"""Resolve single-component treatments from real ZaoFu prompt and role entrypoints."""
from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from developer_skill_trials import ROOT, git, sha
from zf.core.config.loader import load_config
from zf.core.skills.provenance import build_skill_lock_entries
from zf.runtime.injection import generate_role_instructions
from zf.web.headless_agent import KanbanHeadlessAgent
from zf.web.headless_methods import turn_action_guidance, turn_document_guidance
from zf.web.main_bot_prd_actions import prd_turn_guidance

CONTROLLERS = {"prd": "zf-prd-v5.2.yaml", "light": "zf-prd-light-v5.2.yaml", "issue": "zf-issue-v5.2.yaml"}
DOC = "zf-document-reading"
MAIN = {
    "document": {"source_documents": [{"id": "input-1", "text": "Draft requirements"}]},
    "Task": {"requested_action": "create-task"},
    "Workflow": {"requested_action": "workflow-request"},
    "PRD": {"source_documents": [{"id": "input-1", "text": "Draft requirements"}]},
    "Handoff": {"current_channel_group": {"id": "demo"}},
    "Channel": {"requested_action": "channel-create-and-start"},
    "prd-draft": {"current_prd": {"revision": 3, "artifact_digest": "a" * 64}},
}


def prompt_parts(context, *, profile="operator", message="Evaluate each of the following independent situations."):
    project = Path("/workspace")
    state = Path(load_config(ROOT / "zf.yaml").project.state_dir)
    if state.is_absolute() or ".." in state.parts:
        raise ValueError("Use a checkout with relative isolated runtime state")
    agent = SimpleNamespace(project_root=project, state_dir=project / state)
    with patch.dict(os.environ, ZF_CLI_CMD="zf"):
        system = KanbanHeadlessAgent._system_prompt(agent, profile)
        user = KanbanHeadlessAgent._build_prompt(agent, task_id="", message=message, context=context,
                                                 permission_profile=profile)
    guide = turn_action_guidance("", context)
    sections = {s.split(":", 1)[0]: s for s in guide.splitlines()[1:]}
    sections["document"] = turn_document_guidance(message, context)
    if draft := prd_turn_guidance(context, profile):
        sections["prd-draft"] = "\n".join(draft)
    return system + "\n" + user, sections


def main_contexts(cases):
    if set(cases) != set(MAIN):
        raise ValueError("Missing Main Agent probe")
    for name, extra in MAIN.items():
        context = {"operation_kind": "kanban_turn", **extra}
        prompt, parts = prompt_parts(context)
        snippet = parts[name] + "\n"
        if prompt.count(snippet) != 1 or (name == "document" and '"logical_ref"' not in snippet):
            raise ValueError(f"Unexpected prompt insertion: {name}")
        # Temporary checkout names are not part of any treatment.
        methods = {arm: text.replace(str(ROOT), "/controller") for arm, text in
                   (("bare", prompt.replace(snippet, "")), ("full", prompt))}
        kind = "skill" if name == "document" else "registration" if name == "prd-draft" else "action"
        yield name, methods, cases[name], [], dict(skill=DOC if name == "document" else name, kind=kind,
                                                   context=context, sections=sorted(parts))


def role_contexts(cases, ref):
    """Keep the role instructions and its index fixed while varying one supplied body."""
    covered = set()
    with tempfile.TemporaryDirectory(prefix="zf-skill-roles-", dir="/tmp") as tmp:
        for controller, file in CONTROLLERS.items():
            config = load_config(ROOT / file)
            roles = {r.instance_id: r for r in config.roles}
            stages = {r: s.id for s in config.workflow.stages for r in s.roles}
            groups = {}
            for role_id, role in roles.items():
                entries = build_skill_lock_entries(config=config, role=role, project_root=ROOT, state_dir=Path(tmp))
                if any(e.status != "resolved" for e in entries):
                    raise ValueError(f"Unresolved role methods: {controller}/{role_id}")
                for entry in entries:
                    root = role_id.rsplit("-", 1)[0] if "-lane-" in role_id else role_id
                    key = (root, entry.name, entry.sha256, entry.auto_inject)
                    groups.setdefault(key, []).append((role_id, entry, entries))
            for group in groups.values():
                role_id, entry, entries = group[0]
                skill = entry.name
                covered.add(skill)
                body = (ROOT / entry.source).read_bytes()
                if ref is not None and body != git("show", f"{ref}:{entry.source}"):
                    raise ValueError(f"Skill source drift: {skill}")
                locked = [replace(e, materialized_to=f".agents/skills/{e.name}") for e in entries]
                with patch.dict(os.environ, ZF_CLI_CMD="zf"):
                    index = generate_role_instructions(config, roles[role_id], skill_entries=locked, project_root="/workspace")
                if skill not in index or not body.strip() or body.decode() in index:
                    raise ValueError(f"Role index does not separate method from body: {skill}")
                methods = dict(bare=index, full=index + "\n" + body.decode())
                note = dict(skill=skill, role=role_id, role_ids=[v[0] for v in group], controller=controller,
                            version=config.version, stage=stages.get(role_id), required=entry.auto_inject,
                            source_sha=sha(body), controller_sha=sha((ROOT / file).read_bytes()))
                yield f"{controller}/{role_id}/{skill}", methods, cases[skill], [], note
    if covered != set(cases):
        raise ValueError("Workflow fixture coverage differs from role bindings")


def contexts(scope, ref):
    # Only prepare in the checkout supplying both prompt builders and their inputs.
    if git("diff", "--name-only", ref, "--", "src/zf", "skills", "yoke", "zf.yaml", *CONTROLLERS.values()).strip():
        raise ValueError("The selected checkout must match the frozen controller and prompt sources")
    cases = json.loads((ROOT / f"tests/fixtures/skill-loading/margins-{scope}.json").read_text())
    if scope == "main":
        yield from main_contexts(cases)
    elif scope == "workflow":
        yield from role_contexts(cases, ref)
    else:
        raise ValueError("Unknown treatment scope")


def main_delivery():
    """Measure the project suggestion API and the actual prompt paths independently."""
    from collections import Counter

    from zf.web.main_bot_skills import skill_catalog

    catalogs = {}
    for backend in ("codex-headless", "claude-headless"):
        rows = skill_catalog(ROOT, backend)
        catalogs[backend] = dict(suggested=len(rows), publication=Counter(r["publication"] for r in rows),
                                 provider_sources=sum(bool(r["provider_source"]) for r in rows),
                                 mirrors=Counter(r["mirror_status"] for r in rows))
    scenarios = {
        "ordinary": ("read_only", "Summarize the current status.", {}),
        "quoted": ("read_only", 'Explain "$zf-document-reading" as text.', {}),
        "selector": ("read_only", "Review the plan $zf-document-reading", {}),
        "profile": ("read_only", "Review the PRD.", {"agent_profile": {"skills": [DOC]}}),
        "operator": ("operator", "Explain this error.", {}),
        "plan": ("operator", "Review an existing plan.", {"plan_discussion": {"id": "p1"}}),
        **{k: ("operator", "Review this request.", context) for k, context in MAIN.items()},
    }
    results = {}
    for name, (profile, message, extra) in scenarios.items():
        context = {"operation_kind": "kanban_turn", **extra}
        text, parts = prompt_parts(context, profile=profile, message=message)
        if any(text.count(section) != 1 for section in parts.values()):
            raise ValueError(f"Ambiguous delivery: {name}")
        results[name] = dict(profile=profile, document_inline='"logical_ref"' in parts["document"],
                             actions=sorted(set(parts) - {"document", "prd-draft"}),
                             registration="prd-draft" in parts,
                             bytes=len(text.replace(str(ROOT), "/controller").encode()))
    return dict(catalogs=catalogs, prompts=results)


if __name__ == "__main__":
    print(json.dumps(main_delivery(), ensure_ascii=False, indent=2))
