"""Remove one published method at a time from an isolated, frozen ZaoFu checkout.

Run on a trusted local revision. Compare actual materializations, adapter selection,
and replay of pinned methods. Changes in these surfaces are evidence, not a
decision about adoption or a claim about which methods a model read.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile

from developer_skill_trials import ROOT, extract, freeze

TEMPLATES = ["zf.yaml", *(f"zf-{kind}-v{version}.yaml" for kind in ("prd", "issue", "prd-light")
                          for version in ("5", "5.2"))]
GENERIC = ["controllers/general-workflow-v3.yaml", "controllers/general-workflow-v3-claude.yaml"]
LEGACY = [f"tests/fixtures/legacy/tmp/zf-full-{client}.yaml" for client in ("codex", "claude")]


def surfaces(root: Path, inventory: dict, names: list[str]) -> dict:
    from zf.core.config.loader import load_config
    from zf.core.skills.adapter_resolver import AdapterSkillResolverInput, build_project_adapter_skill_plan
    from zf.core.skills.provenance import build_skill_lock_entries

    configs = {cfg: inventory["tier3_workflow_footprint"](root / cfg) for cfg in TEMPLATES}
    scope = inventory["delivery_scope"](configs["zf.yaml"], inventory["_catalog_dirs"]())
    bindings = {}
    adapters = {}
    with tempfile.TemporaryDirectory(dir=root.parent) as scratch:
        state = Path(scratch)
        for cfg in GENERIC + LEGACY:
            path = root / cfg
            config = load_config(path)
            # The two legacy fixtures refer to unrelated, retired external methods.
            # Compare only the enrolled bindings and do not certify those workflows.
            for role in config.roles:
                for entry in build_skill_lock_entries(
                    config=config, project_root=root if cfg in LEGACY else path.parent,
                    state_dir=state, role=role,
                ):
                    if cfg in GENERIC or entry.name in names:
                        bindings[f"{cfg}:{role.instance_id}:{entry.name}"] = dict(
                            status=entry.status, sha256=entry.sha256,
                            required=entry.auto_inject if entry.status == "resolved" else None,
                        )
        for kind in ("prd", "issue", "refactor"):
            plan = build_project_adapter_skill_plan(AdapterSkillResolverInput(
                kind=kind, project_id="trial", project_root=state,
                parity_scope=("provider", "webui") if kind == "refactor" else (),
            ))
            adapters[kind] = {
                "status": plan["status"],
                "required_missing": plan["missing_required_skills"],
                "recommended_missing": plan["missing_recommended_skills"],
                "loaded": sorted(s["name"] for s in plan["loaded_skills"]),
            }
    return dict(configs=configs, scope=scope, bindings=bindings, adapters=adapters)


def differences(before: dict, after: dict) -> dict:
    return {group: {k: after[group].get(k) for k in sorted(before[group].keys() | after[group].keys())
                    if before[group].get(k) != after[group].get(k)}
            for group in before}


def _evaluate_snapshot(tmp: Path, revision: str, names: list[str]) -> dict:
    root = tmp / "repo"
    root.mkdir()
    extract(revision, root, ["src", "yoke", "controllers", "channel_roles",
                             "scripts/eval-skill-inventory.py", *TEMPLATES, *LEGACY])
    sys.path.insert(0, str(root / "src"))
    os.environ["ZF_CONTROLLERS_DIR"] = str(root / "controllers")

    from zf.core.config.schema import RoleConfig, WorkflowStageConfig, ZfConfig
    from zf.core.skills import provenance
    from zf.core.skills.publication import read_publication
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.stage_definition_binding import pin_stage_definition, restore_stage_definition

    if not Path(provenance.__file__).resolve().is_relative_to(root / "src"):
        raise RuntimeError("Expected the frozen runtime, not an installed fallback")
    inventory = runpy.run_path(str(root / "scripts/eval-skill-inventory.py"))
    path = root / "yoke/publication.json"
    original = path.read_bytes()
    publication = read_publication(root) or {}
    if not names or any(publication.get(name) != "role_or_on_demand" for name in names):
        raise ValueError("Only published role or on-demand methods may be evaluated")
    baseline = surfaces(root, inventory, names)
    if (not baseline["bindings"] or any(c["issues"] for c in baseline["configs"].values())
            or baseline["scope"]["issues"]
            or any(row["status"] != "resolved" for row in baseline["bindings"].values())):
        raise ValueError("Unresolved baseline, inspect the selected checkout")
    results = {}
    for name in names:
        role = RoleConfig(name="explicit", role_kind="reader", backend="codex", skills=[name])
        config = ZfConfig(roles=[role])
        config.workflow.stages = [WorkflowStageConfig(id="trial", topology="fanout_reader", roles=[role.name])]
        state = root.parent / "state" / name
        ref = pin_stage_definition(state, config, "trial", project_root=root)
        restore_stage_definition(state, config, ref)
        frozen = hydrate_sidecar_ref(state, ref).payload["method_packages"]
        folder = path.parent / name
        if str(folder) not in frozen:
            raise ValueError(f"Expected a local method binding for {name}")
        entry = folder / "SKILL.md"
        metadata = provenance.read_skill_metadata(entry, expected_name=name)
        defaults = dict(auto_inject=metadata.auto_inject, load_on_demand=metadata.load_on_demand,
                        entry_bytes=entry.stat().st_size)
        manifest = json.loads(original)
        manifest["role_or_on_demand"].remove(name)
        parked = root.parent / "omitted"
        folder.rename(parked)
        try:
            path.write_text(json.dumps(manifest))
            if provenance.resolve_skill(project_root=root, state_dir=state, config=config, name=name).path is not None:
                raise ValueError(f"Unexpected fallback for {name}")
            try:
                restore_stage_definition(state, config, ref)
            except ValueError as exc:
                if str(exc) != f"stage method dependency missing: {folder}":
                    raise
                blocked = True
            else:
                blocked = False
            results[name] = dict(defaults=defaults, pinned_replay_blocked=blocked,
                                 package_sha256=frozen[str(folder)]["sha256"],
                                 changed=differences(baseline, surfaces(root, inventory, names)))
        finally:
            parked.rename(folder)
            path.write_bytes(original)
        restore_stage_definition(state, config, ref)
    if surfaces(root, inventory, names) != baseline:
        raise ValueError("Baseline drift after restoring the final package")
    return dict(baseline=baseline, removals=results)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="HEAD", help="Trusted Git revision containing the unified catalog")
    args = parser.parse_args()
    revision = freeze(args.base)
    names = sorted(json.loads((ROOT / "tests/fixtures/skill-loading/margins-supporting.json").read_text()))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix=f"zf-method-exit-{stamp}-", dir="/tmp") as tmp:
        result = _evaluate_snapshot(Path(tmp), revision, names)
    print(json.dumps(dict(revision=revision, **result), ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
