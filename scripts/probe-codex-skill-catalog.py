"""Replay Codex prompt construction with the development catalog and no user state."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from strings(item)


def inspect_prompt(prompt, skills, project, *, expect_empty=False):
    """Count rendered rows, exact descriptions and body prefixes independently."""
    parts = list(strings(prompt))
    lines = [line for part in parts for line in part.splitlines()
             if line.startswith("- zf-") and "/SKILL.md)" in line]
    if not lines and not (expect_empty and any(
            line.startswith("- ") and "/SKILL.md)" in line for part in parts for line in part.splitlines())):
        raise ValueError("No recognizable ZaoFu catalog. Check the Codex prompt format.")
    names = [line[2:].split(":", 1)[0] for line in lines]
    if len(set(names)) != len(lines) or set(names) - skills.keys():
        raise ValueError("Unexpected or duplicate Skill names in isolated prompt")
    rendered = " ".join(" ".join(parts).split())
    normalized = [line.replace(str(project), "<project>") for line in lines]
    return {
        "listed": sorted(names),
        "unlisted": sorted(skills.keys() - set(names)),
        "descriptions": sorted(name for name, line in zip(names, lines, strict=True)
                               if skills[name][0] in " ".join(line.split())),
        "body_prefixes": sorted(name for name, (_, body) in skills.items()
                                if body and body[:96] in rendered),
        "row_bytes": sum(len(line.encode()) for line in lines),
        "normalized_row_bytes": sum(len(line.encode()) for line in normalized),
        "normalized_rows_sha256": hashlib.sha256("\n".join(normalized).encode()).hexdigest(),
    }


def replay(root, model, *, arm=None, base="HEAD", hide=None):
    project = root / "repo"
    env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
           "CODEX_DISABLE_UPDATE_CHECK": "1"}
    for key in ("HOME", "CODEX_HOME", "XDG_RUNTIME_DIR", "TMPDIR"):
        path = root / key
        path.mkdir(mode=0o700)
        env[key] = str(path)
    subprocess.run(["git", "init", "-q", str(project)], env=env, check=True)
    catalog = project / ".codex/skills"
    expected = None
    if arm is None:
        shutil.copytree(ROOT / ".codex/skills", catalog, symlinks=True)
    else:
        from developer_skill_trials import freeze, install_catalog
        base = freeze(base)
        expected = install_catalog(project, arm, base, hide=hide)
    if any(path.is_symlink() for path in catalog.rglob("*")):
        raise ValueError("A linked development catalog is not isolated")
    skills = {}
    for path in sorted(catalog.glob("*/SKILL.md")):
        _, front, body = path.read_text().split("---", 2)
        meta = yaml.safe_load(front)
        skills[meta["name"]] = (" ".join(meta["description"].split()), " ".join(body.split()))

    def codex(*args):
        return subprocess.run(["codex", *args], env=env, cwd=project, capture_output=True,
                              check=True, text=True, timeout=30).stdout.strip()

    report = {"cli": codex("--version"), "model_override": model, "installed": len(skills)}
    if arm is not None:
        report.update(arm=arm, base=base)
    if hide is not None:
        report["hidden"] = hide
    config = ["-c", "model=" + json.dumps(model)] if model else []
    for key, flags in (("default", []), ("descriptions_enabled", ["--disable", "omit_skill_descriptions"])):
        prompt = json.loads(codex("debug", "prompt-input", *config, *flags, "Reply with ready."))
        report[key] = inspect_prompt(prompt, skills, project, expect_empty=arm == "explicit")
        if expected is not None and set(report[key]["listed"]) != expected:
            raise ValueError(f"CLI did not expose the intended catalog: {arm}/{key}")
    return report


def changes(previous, current):
    diff = [key for key in ("cli", "model_override", "installed") if previous.get(key) != current[key]]
    for mode in ("default", "descriptions_enabled"):
        diff.extend(f"{mode}.{key}" for key, value in current[mode].items()
                    if key != "row_bytes" and previous.get(mode, {}).get(key) != value)
    return diff


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--model", default="")
    parser.add_argument("--arm", choices=("current", "core", "explicit"),
                        help="Replay a historical trial catalog in place of the live checkout")
    parser.add_argument("--base", help="Git revision for --arm (default HEAD)")
    parser.add_argument("--hide", help="Remove just one auto-discovered entry from --arm current")
    args = parser.parse_args()
    if args.base and not args.arm:
        parser.error("--base requires --arm")
    if args.hide and args.arm != "current":
        parser.error("--hide requires --arm current")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix=f"zf-catalog-{stamp}-", dir="/tmp") as temp:
        report = replay(Path(temp), args.model, arm=args.arm, base=args.base or "HEAD", hide=args.hide)
    if args.baseline:
        report["changed_fields"] = changes(json.loads(args.baseline.read_text()), report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
