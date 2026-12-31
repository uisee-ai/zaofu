"""Discover versioned product controllers and opt-in external catalogs."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from zf.core.config.backend_identity import catalog_backend_id
from zf.core.package_source import installed_local_source_root


@dataclass(frozen=True)
class FlowCatalogEntry:
    id: str
    label: str
    description: str
    roles: int
    intent: str
    backend: str
    recommended_for: tuple[str, ...]
    preferred: bool
    order: int
    path: Path
    assembly: str = ""
    derive_claude: bool = False


_BACKEND_ORDER = {
    "claude": 0,
    "codex": 1,
    "dsh": 2,
    "qoder": 3,
    "antigravity": 4,
}


def find_prod_dir() -> Path | None:
    """Prefer explicit controller packages, then installed or local sources."""
    candidates: list[Path] = []
    env = os.environ.get("ZF_CONTROLLERS_DIR") or os.environ.get("ZF_EXAMPLES_DIR")
    if env:
        candidates.append(Path(env) if os.environ.get("ZF_CONTROLLERS_DIR") else Path(env) / "prod")
    candidates.append(Path(__file__).resolve().parents[4] / "controllers")
    installed_root = installed_local_source_root()
    if installed_root is not None:
        candidates.append(installed_root / "controllers")
    candidates.append(Path.cwd() / "controllers")
    for c in candidates:
        if c.is_dir():
            return c
    return None


def flow_id(base: str, backend: str) -> str:
    backend = catalog_backend_id(backend)
    backend = backend if backend in _BACKEND_ORDER else "claude"
    return f"{base}-{backend}"


def _catalog_entries() -> list[FlowCatalogEntry]:
    prod = find_prod_dir()
    if prod is None:
        return []
    entries: list[FlowCatalogEntry] = []
    root = prod.parent.parent if prod.name == "prod" else prod.parent
    paths = [*prod.glob("*.yaml"), *prod.glob("controller/*.yaml"),
             *root.glob("zf-*.yaml")]
    for path in sorted(paths):
        entry = _entry_from_yaml(path)
        if entry is not None:
            entries.append(entry)
            if (entry.backend == "codex" and entry.assembly == "project-bound-v1"
                    and entry.path.name in {"zf-prd-v5.yaml", "zf-prd-light-v5.yaml", "zf-issue-v5.yaml"}):
                entries.append(replace(entry, backend="claude", assembly="", derive_claude=True,
                                       id=entry.id.removesuffix("-codex") + "-claude",
                                       label=entry.label.replace("(Codex)", "(Claude Code)")))
    return sorted(
        entries,
        key=lambda e: (
            0 if e.preferred else 1,
            e.order,
            _BACKEND_ORDER.get(e.backend, 99),
            e.id,
        ),
    )


def _entry_from_yaml(path: Path) -> FlowCatalogEntry | None:
    try:
        documents = yaml.load_all(path.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        for document in documents:
            if not isinstance(document, dict):
                continue
            metadata = document.get("metadata")
            if not isinstance(metadata, dict):
                continue
            zaofu_meta = metadata.get("zaofu")
            if not isinstance(zaofu_meta, dict):
                continue
            catalog = zaofu_meta.get("catalog")
            if isinstance(catalog, dict):
                return _entry_from_catalog(path, catalog)
    except (OSError, TypeError, ValueError, yaml.YAMLError):
        return None
    return None


def _entry_from_catalog(path: Path, catalog: dict) -> FlowCatalogEntry | None:
    flow_id_value = str(catalog.get("id") or "").strip()
    backend = str(catalog.get("backend") or "").strip()
    intent = str(catalog.get("intent") or "").strip()
    description = str(catalog.get("description") or "").strip()
    if not flow_id_value or not backend or not intent or not description:
        return None
    try:
        roles = int(catalog.get("roles") or catalog.get("roleCount") or 0)
        order = int(catalog.get("order") or 1000)
    except (TypeError, ValueError):
        return None
    if roles <= 0:
        return None
    label = str(catalog.get("label") or "").strip() or flow_id_value
    recommended_raw = catalog.get("recommended_for") or catalog.get("recommendedFor")
    recommended_for: tuple[str, ...]
    if isinstance(recommended_raw, list):
        recommended_for = tuple(str(v).strip() for v in recommended_raw if str(v).strip())
    elif isinstance(recommended_raw, str) and recommended_raw.strip():
        recommended_for = (recommended_raw.strip(),)
    else:
        recommended_for = (intent,)
    if intent not in recommended_for:
        recommended_for = (intent, *recommended_for)
    preferred = bool(catalog.get("preferred") or catalog.get("default"))
    return FlowCatalogEntry(
        id=flow_id_value,
        label=label,
        description=description,
        roles=roles,
        intent=intent,
        backend=backend,
        recommended_for=recommended_for,
        preferred=preferred,
        order=order,
        path=path,
        assembly=str(catalog.get("assembly") or ""),
    )


def _entry_by_id(archetype: str) -> FlowCatalogEntry | None:
    return next((entry for entry in _catalog_entries() if entry.id == archetype), None)


def flow_id_for_intent(intent: str, backend: str = "claude") -> str | None:
    backend = catalog_backend_id(backend)
    for entry in _catalog_entries():
        if intent in entry.recommended_for and entry.backend == backend:
            return entry.id
    return None


def is_flow_id(archetype: str) -> bool:
    return _entry_by_id(archetype) is not None


def flow_roles(archetype: str) -> int:
    entry = _entry_by_id(archetype)
    return entry.roles if entry else 0


def bind_project_runtime(spec: dict, project_root: Path) -> None:
    """Bind candidate and shipping references to the target checkout."""
    runtime = spec["runtime"]
    branch = subprocess.run(
        ["git", "-C", str(project_root), "symbolic-ref", "--short", "HEAD"],
        capture_output=True, text=True, timeout=10,
    )
    branch_name = branch.stdout.strip() if branch.returncode == 0 else "main"
    runtime["git"].update(candidate_base_ref=branch_name, ship_target_branch=branch_name)
    runtime["workdirs"]["provision_paths"] = [
        path for path in runtime["workdirs"].get("provision_paths", [])
        if (project_root / path).exists()
    ]


def bind_controller_backend(flow: dict, spec: dict, backend: str, verify_backend: str) -> None:
    flow["backend"] = backend
    if verify_backend:
        flow["verifyBackend"] = verify_backend
    if backend != "codex" or verify_backend:
        # A Codex model must not be sent to a Claude primary or verify lane.
        # Mixed teams use each provider's default until an explicit revision.
        flow["roleDefaults"].pop("model", None)
    for role in (spec["orchestrator"], *spec.get("roles", [])):
        if role.get("backend") != backend:
            role.pop("model", None)
        role["backend"] = backend
    runtime = spec["runtime"]
    manager = runtime["run_manager"]
    manager["backend"] = backend
    if backend == "mock":
        manager.update(backend="", resident_agent={"enabled": False})
        runtime["autoresearch_resident"] = {"enabled": False}
    if backend != "codex":
        for auxiliary in (manager.get("resident_agent", {}), manager.get("source_repair", {}), runtime.get("evolution", {})):
            if (auxiliary.get("backend") or backend) != "codex":
                auxiliary.pop("model", None)


def read_flow_yaml(archetype: str) -> str | None:
    """Return the prod yaml text for a flow id, or None if unavailable."""
    entry = _entry_by_id(archetype)
    if entry is None or not entry.path.is_file():
        return None
    content = entry.path.read_text(encoding="utf-8")
    if entry.derive_claude:
        flow, config = yaml.safe_load_all(content)
        bind_controller_backend(flow["spec"], config["spec"], "claude-code", "")
        catalog = config["metadata"]["zaofu"]["catalog"]
        catalog.update(id=entry.id, backend="claude", label=entry.label)
        catalog.pop("assembly", None)
        return yaml.safe_dump_all([flow, config], sort_keys=False)
    return content


def flow_path(archetype: str) -> Path | None:
    """Return the source YAML path for a flow id, or None if unavailable."""
    entry = _entry_by_id(archetype)
    return entry.path if entry is not None else None


def list_flows_detailed() -> list[dict]:
    """All YAML-registered flow archetypes for the wizard catalog."""
    return [
        {
            "id": entry.id,
            "label": entry.label,
            "description": entry.description,
            "roles": entry.roles,
            "kind": "flow",
            "intent": entry.intent,
            "backend": entry.backend,
            "preferred": entry.preferred,
            "available": True,
        }
        for entry in _catalog_entries()
    ]
