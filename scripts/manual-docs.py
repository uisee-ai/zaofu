#!/usr/bin/env python3
"""Check the public guides and report release coverage for maintainers."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import yaml


ROOT = Path(__file__).resolve().parents[1]
MANUAL_DIR = ROOT / "docs" / "manual"
REFERENCE_DIR = ROOT / "scripts" / "manual"
COVERAGE_SOURCE = REFERENCE_DIR / "capability-coverage.yaml"
README_BY_LANGUAGE = {"zh": ROOT / "README.zh-CN.md", "en": ROOT / "README.md"}
ALLOWED_COVERAGE_STATUSES = {
    "implemented",
    "partial",
    "candidate",
    "historical",
    "superseded",
}
REQUIRED_RELEASE_FIELDS = ("activation", "readback", "rollback", "authority")
# Match the image and its enclosing video link, plus HTML navigation links.
LINK_RE = re.compile(r"""\]\(([^)]+)\)|\b(?:href|src)=["']([^"']+)["']""", re.IGNORECASE)
CAPABILITY_BLOCK_RE = re.compile(
    r"<!--\s*ZF-CAPABILITY:\s*([a-z0-9][a-z0-9-]*)\s*-->"
    r"(.*?)"
    r"<!--\s*ZF-CAPABILITY-END\s*-->",
    re.DOTALL,
)
RELEASE_LABELS = {
    "Activation / 启用": re.compile(r"^\s*-\s*Activation / 启用:\s*\S", re.MULTILINE),
    "Readback / 回读": re.compile(r"^\s*-\s*Readback / 回读:\s*\S", re.MULTILINE),
    "Rollback / 回退": re.compile(r"^\s*-\s*Rollback / 回退:\s*\S", re.MULTILINE),
    "Authority / 权限边界": re.compile(r"^\s*-\s*Authority / 权限边界:\s*\S", re.MULTILINE),
    "Manual / 文档": re.compile(r"^\s*-\s*Manual / 文档:\s*\S", re.MULTILINE),
}
STALE_MANUAL_PATTERNS = {
    "Channel templates must not all auto-fanout": re.compile(
        r"(?:所有|全部|均使用|all use|all templates).*fanout_then_synthesis",
        re.IGNORECASE,
    ),
    "Product Flow must not assign global authority to Layer 2": re.compile(
        r"Layer 2 orchestrator(?: agent)?\s*\|\s*(?:拆解目标|Goal decomposition)",
        re.IGNORECASE,
    ),
}


def _table_text(value: str) -> str:
    compact = " ".join(value.split()) or "Unnamed capability"
    return compact.replace("|", "\\|").replace("`", "\\`")


def load_coverage() -> dict[str, Any]:
    data = yaml.safe_load(COVERAGE_SOURCE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("capability coverage must be a YAML object")
    return data


def _repo_path(value: Any) -> Path:
    return ROOT / str(value)


def render_coverage(language: str) -> str:
    data = load_coverage()
    capabilities = data.get("capabilities", [])
    if language == "zh":
        lines = [
            "# ZaoFu 能力覆盖清单",
            "",
            "> 本报告将发布能力关联到使用指南、实现和测试。",
            "",
            f"最后人工核实：`{data.get('last_verified', '-')}`。",
            "",
            "| 能力 | 状态 | 用户手册 | 实现 | 测试 |",
            "|---|---|---|---|---|",
        ]
    else:
        lines = [
            "# ZaoFu Capability Coverage Catalog",
            "",
            "> This report maps release capabilities to guides, implementations and tests.",
            "",
            f"Last manually verified: `{data.get('last_verified', '-')}`.",
            "",
            "| Capability | Status | Manual | Implementation | Tests |",
            "|---|---|---|---|---|",
        ]

    for capability in capabilities:
        manuals = capability["manuals"]
        manual_paths = list(manuals.get("zh", [])) + list(manuals.get("en", []))
        name = capability["name"] if language == "zh" else capability["name_en"]
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{capability['id']}`<br>{_table_text(str(name))}",
                    f"`{capability['status']}`",
                    "<br>".join(f"[`{Path(path).name}`]({path})" for path in manual_paths),
                    "<br>".join(f"`{path}`" for path in capability["code"]),
                    "<br>".join(f"`{path}`" for path in capability["tests"]),
                ]
            )
            + " |"
        )

    title = "发布 Smoke 元数据" if language == "zh" else "Release Smoke Metadata"
    lines.extend(["", f"## {title}", ""])
    for capability in capabilities:
        name = capability["name"] if language == "zh" else capability["name_en"]
        release = capability["release"]
        lines.extend(
            [
                f"### `{capability['id']}` - {name}",
                "",
                f"- **Activation**: {release['activation']}",
                f"- **Readback**: {release['readback']}",
                f"- **Rollback**: {release['rollback']}",
                f"- **Authority**: {release['authority']}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _extract_link_target(raw: str) -> str:
    value = raw.strip()
    if value.startswith("<") and ">" in value:
        return value[1 : value.index(">")]
    return value.split(maxsplit=1)[0] if value else ""


def _resolve_local_link(source: Path, raw: str) -> Path | None:
    target = unquote(_extract_link_target(raw))
    if not target or target.startswith("#"):
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE):
        return None
    target = target.split("#", 1)[0].split("?", 1)[0]
    if not target:
        return None
    if target.startswith("/"):
        return ROOT / target.lstrip("/")
    return (source.parent / target).resolve()


def _local_links(source: Path, text: str) -> dict[str, Path]:
    links = {}
    for markdown, html in LINK_RE.findall(text):
        raw = markdown or html
        target = _resolve_local_link(source, raw)
        if target is not None:
            links[raw] = target
    return links


def _guide_links(language: str) -> set[Path]:
    source = README_BY_LANGUAGE[language]
    if not source.is_file():
        return set()
    targets = _local_links(source, source.read_text(encoding="utf-8"))
    return {
        path
        for path in targets.values()
        if path.is_relative_to(MANUAL_DIR)
        and path.suffix == ".md"
        and path.name.endswith(".en.md") == (language == "en")
    }


def coverage_errors(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if data.get("schema_version") != "zf-manual-capability-coverage.v1":
        errors.append("coverage schema_version must be zf-manual-capability-coverage.v1")
    capabilities = data.get("capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        return [*errors, "coverage capabilities must be a non-empty list"]

    ids: set[str] = set()
    guide_links = {lang: _guide_links(lang) for lang in README_BY_LANGUAGE}
    for index, capability in enumerate(capabilities):
        label = f"capabilities[{index}]"
        if not isinstance(capability, dict):
            errors.append(f"{label} must be an object")
            continue
        capability_id = str(capability.get("id") or "").strip()
        label = capability_id or label
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", capability_id):
            errors.append(f"{label}: invalid id")
        if capability_id in ids:
            errors.append(f"{label}: duplicate id")
        ids.add(capability_id)
        if not str(capability.get("name") or "").strip() or not str(
            capability.get("name_en") or ""
        ).strip():
            errors.append(f"{label}: name and name_en are required")
        if capability.get("status") not in ALLOWED_COVERAGE_STATUSES:
            errors.append(f"{label}: unsupported status {capability.get('status')!r}")

        manuals = capability.get("manuals")
        if not isinstance(manuals, dict):
            errors.append(f"{label}: manuals must be an object")
            manuals = {}
        for language, reachable in guide_links.items():
            paths = manuals.get(language)
            if not isinstance(paths, list) or not paths:
                errors.append(f"{label}: manuals.{language} must be non-empty")
                continue
            for path_value in paths:
                path = _repo_path(path_value).resolve()
                if not path.exists():
                    errors.append(f"{label}: missing manuals.{language} path {path_value}")
                elif path not in reachable:
                    errors.append(
                        f"{label}: manuals.{language} path must match the language and link from its README: {path_value}"
                    )

        for field in ("code", "tests"):
            paths = capability.get(field)
            if not isinstance(paths, list) or not paths:
                errors.append(f"{label}: {field} must be a non-empty list")
                continue
            for path_value in paths:
                if not _repo_path(path_value).exists():
                    errors.append(f"{label}: missing {field} path {path_value}")

        release = capability.get("release")
        if not isinstance(release, dict):
            errors.append(f"{label}: release must be an object")
            continue
        for field in REQUIRED_RELEASE_FIELDS:
            if not str(release.get(field) or "").strip():
                errors.append(f"{label}: release.{field} is required")
    return errors


def link_errors() -> list[str]:
    errors: list[str] = []
    for source in [*README_BY_LANGUAGE.values(), *sorted(MANUAL_DIR.rglob("*.md"))]:
        if not source.is_file():
            errors.append(f"missing document {source.relative_to(ROOT)}")
            continue
        text = source.read_text(encoding="utf-8")
        for raw, target in _local_links(source, text).items():
            if not target.exists():
                errors.append(
                    f"{source.relative_to(ROOT)}: broken local link {_extract_link_target(raw)!r}"
                )
    return errors


def stale_manual_errors() -> list[str]:
    errors: list[str] = []
    for source in sorted(MANUAL_DIR.rglob("*.md")):
        text = source.read_text(encoding="utf-8")
        for reason, pattern in STALE_MANUAL_PATTERNS.items():
            if pattern.search(text):
                errors.append(f"{source.relative_to(ROOT)}: {reason}")
    return errors


def design_reference_errors() -> list[str]:
    errors: list[str] = []
    pattern = re.compile(r"(?:\.\./)+design/|docs/design/")
    for source in sorted(MANUAL_DIR.rglob("*.md")):
        if pattern.search(source.read_text(encoding="utf-8")):
            errors.append(
                f"{source.relative_to(ROOT)}: user manual must not depend on docs/design"
            )
    return errors


def command_contract_errors() -> list[str]:
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from manual_commands import (
        command_matrix_errors,
        local_command_reference_errors,
        manual_command_contract,
    )

    errors, _stats = manual_command_contract()
    errors.extend(command_matrix_errors())
    errors.extend(local_command_reference_errors())
    return errors


def currentness_errors() -> list[str]:
    errors: list[str] = []
    try:
        data = load_coverage()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return [f"cannot load coverage catalog: {exc}"]
    errors.extend(coverage_errors(data))
    errors.extend(link_errors())
    errors.extend(stale_manual_errors())
    errors.extend(design_reference_errors())
    errors.extend(command_contract_errors())
    return errors


def release_errors(release_notes: Path, surfaces: list[str]) -> list[str]:
    errors: list[str] = []
    try:
        data = load_coverage()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return [f"cannot load coverage catalog: {exc}"]
    by_id = {
        capability["id"]: capability
        for capability in data.get("capabilities", [])
        if isinstance(capability, dict) and capability.get("id")
    }
    if not release_notes.exists():
        return [f"release notes do not exist: {release_notes}"]
    text = release_notes.read_text(encoding="utf-8")
    blocks = {capability_id: body for capability_id, body in CAPABILITY_BLOCK_RE.findall(text)}
    for surface in surfaces:
        capability = by_id.get(surface)
        if capability is None:
            errors.append(f"unknown capability surface: {surface}")
            continue
        body = blocks.get(surface)
        if body is None:
            errors.append(f"release notes missing ZF-CAPABILITY block for {surface}")
            continue
        for label, pattern in RELEASE_LABELS.items():
            if not pattern.search(body):
                errors.append(f"{surface}: missing non-empty {label} field")
        manual_targets = {
            path for path in _local_links(release_notes, body).values() if path.is_file()
        }
        expected_manuals = {
            _repo_path(path).resolve()
            for paths in capability["manuals"].values()
            for path in paths
        }
        if not manual_targets.intersection(expected_manuals):
            errors.append(f"{surface}: Manual / 文档 must link a cataloged manual")
    return errors


def _print_result(errors: list[str], success: str) -> int:
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(success)
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    generate = subparsers.add_parser(
        "generate", help="print a coverage report with repository-relative links"
    )
    generate.add_argument("--language", choices=("en", "zh"), default="en")
    subparsers.add_parser(
        "check",
        help="check public guides, coverage, links, stale contracts and CLI examples",
    )
    release = subparsers.add_parser(
        "release-check",
        help="validate capability announcement blocks in release notes",
    )
    release.add_argument("--release-notes", type=Path, required=True)
    release.add_argument("--surface", action="append", required=True, dest="surfaces")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.command == "generate":
        print(render_coverage(args.language), end="")
        return 0
    if args.command == "check":
        return _print_result(currentness_errors(), "manual docs currentness: ok")
    if args.command == "release-check":
        notes = args.release_notes
        if not notes.is_absolute():
            notes = ROOT / notes
        return _print_result(
            release_errors(notes.resolve(), args.surfaces),
            "release capability documentation: ok",
        )
    raise AssertionError(f"unhandled command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
