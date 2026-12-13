"""Saved project workflow packages (`workflow.json` + optional compiled `program.py`).

Enables reusable, schema-validated workflow packages inside a project repo
(e.g. `.zf-workflows/<name>/workflow.json` or any explicit `--workflow <dir>`).
Any referenced Python program is compiled statically via `compile_run_program()`
to frozen data IR — source code is NEVER `exec`'d.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zf.core.workflow.generic_workflow_catalog import bounded_identifier
from zf.core.workflow.run_program import compile_run_program
from zf.core.workflow.run_program_schema import RunProgramError, data_schema


WORKFLOW_PACKAGE_SCHEMA_VERSION = "workflow-package.v1"
MANIFEST_FILENAME = "workflow.json"
DEFAULT_SEARCH_DIRS = (".zf-workflows", "workflows")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_MAX_MANIFEST_BYTES = 131_072
_MAX_PROGRAM_BYTES = 65_536


class WorkflowPackageError(ValueError):
    """Raised when a saved workflow package manifest, args, or program is invalid."""


@dataclass(frozen=True)
class LoadedWorkflowPackage:
    """Validated saved workflow package ready for preview, propose, or apply."""

    name: str
    description: str
    package_dir: Path
    package_rel: str
    manifest_rel: str
    kind: str
    route: str
    objective: str
    args: dict[str, Any]
    defaults: dict[str, Any] = field(default_factory=dict)
    verification: str = ""
    scope: tuple[str, ...] = ()
    source_root: str = ""
    target_root: str = ""
    entry_rel: str = ""
    compiled_program: dict[str, Any] | None = None

    def summary_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": WORKFLOW_PACKAGE_SCHEMA_VERSION,
            "name": self.name,
            "description": self.description,
            "package_ref": self.package_rel,
            "manifest_ref": self.manifest_rel,
            "args": dict(self.args),
        }
        if self.entry_rel:
            out["entry_ref"] = self.entry_rel
        if self.compiled_program is not None:
            out["compiled_program"] = {
                "compiled_sha256": self.compiled_program["compiled_sha256"],
                "source_sha256": self.compiled_program["source_sha256"],
                "max_operations": self.compiled_program["max_operations"],
                "steps": [s["step"] for s in self.compiled_program.get("steps", [])],
                **(
                    {"phases": list(self.compiled_program["phases"])}
                    if self.compiled_program.get("phases")
                    else {}
                ),
            }
        return out


def validate_args_against_schema(
    value: Any,
    schema: dict[str, Any],
    path: str = "args",
    *,
    depth: int = 0,
) -> None:
    """Validate JSON workflow arguments against a bounded JSON Schema subset."""
    if not isinstance(schema, dict) or depth > 12:
        raise WorkflowPackageError(f"{path}: invalid args_schema definition")
    kind = schema.get("type")
    if "enum" in schema:
        allowed = schema["enum"]
        if not isinstance(allowed, list) or value not in allowed:
            raise WorkflowPackageError(f"{path}: value {value!r} must be one of {allowed!r}")
    if kind == "object":
        if type(value) is not dict:
            raise WorkflowPackageError(f"{path}: expected object, got {type(value).__name__}")
        props = schema.get("properties")
        if props is not None and not isinstance(props, dict):
            raise WorkflowPackageError(f"{path}: schema properties must be an object")
        props = props or {}
        required = schema.get("required") or []
        if not isinstance(required, list) or not all(isinstance(k, str) for k in required):
            raise WorkflowPackageError(f"{path}: schema required must be a list of strings")
        for req_key in required:
            if req_key not in value:
                raise WorkflowPackageError(f"{path}.{req_key}: required argument is missing")
        allow_extra = bool(schema.get("additionalProperties", False))
        for key, item in value.items():
            if key not in props:
                if not allow_extra:
                    raise WorkflowPackageError(f"{path}.{key}: unexpected argument")
                continue
            validate_args_against_schema(item, props[key], f"{path}.{key}", depth=depth + 1)
        return
    if kind == "array":
        if type(value) is not list:
            raise WorkflowPackageError(f"{path}: expected array, got {type(value).__name__}")
        max_items = schema.get("maxItems")
        if max_items is not None:
            if type(max_items) is not int or max_items < 0:
                raise WorkflowPackageError(f"{path}: maxItems must be a non-negative integer")
            if len(value) > max_items:
                raise WorkflowPackageError(f"{path}: array length {len(value)} exceeds maxItems {max_items}")
        min_items = schema.get("minItems")
        if min_items is not None and (type(min_items) is not int or len(value) < min_items):
            raise WorkflowPackageError(f"{path}: array length {len(value)} below minItems {min_items}")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                validate_args_against_schema(item, item_schema, f"{path}[{idx}]", depth=depth + 1)
        return
    if kind == "string":
        if type(value) is not str:
            raise WorkflowPackageError(f"{path}: expected string, got {type(value).__name__}")
        min_len = schema.get("minLength")
        if min_len is not None and len(value) < int(min_len):
            raise WorkflowPackageError(f"{path}: string shorter than minLength {min_len}")
        return
    if kind == "integer":
        if type(value) is not int:
            raise WorkflowPackageError(f"{path}: expected integer, got {type(value).__name__}")
        return
    if kind == "number":
        if type(value) not in (int, float):
            raise WorkflowPackageError(f"{path}: expected number, got {type(value).__name__}")
        return
    if kind == "boolean":
        if type(value) is not bool:
            raise WorkflowPackageError(f"{path}: expected boolean, got {type(value).__name__}")
        return
    if kind == "null":
        if value is not None:
            raise WorkflowPackageError(f"{path}: expected null, got {type(value).__name__}")
        return
    raise WorkflowPackageError(f"{path}: unsupported schema type {kind!r}")


def _to_closed_request_schema(args_schema: dict[str, Any]) -> dict[str, Any]:
    """Project a JSON Schema args_schema onto run_program's closed `data_schema`."""
    kind = args_schema.get("type")
    if kind == "object":
        props = args_schema.get("properties") or {}
        return data_schema(
            {
                "type": "object",
                "properties": {k: _to_closed_request_schema(v) for k, v in props.items()},
            },
            "request",
        )
    if kind == "array":
        max_items = args_schema.get("maxItems", 64)
        return data_schema(
            {
                "type": "array",
                "items": _to_closed_request_schema(args_schema.get("items") or {"type": "string"}),
                "maxItems": max_items,
            },
            "request.items",
        )
    if kind in {"string", "integer", "boolean", "null"}:
        return {"type": kind}
    raise WorkflowPackageError(
        f"args_schema type {kind!r} cannot map to closed run-program request schema"
    )


def _render_objective(template: str, args: dict[str, Any]) -> str:
    """Substitute only simple `{key}` placeholders from validated args."""
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in args:
            return match.group(0)
        val = args[key]
        if isinstance(val, (dict, list)):
            return json.dumps(val, ensure_ascii=False)
        return str(val)

    return _PLACEHOLDER_RE.sub(_replace, template).strip()


def resolve_workflow_package_dir(spec: str, project_root: Path) -> Path:
    """Resolve `--workflow <path-or-name>` strictly inside `project_root`."""
    raw = str(spec or "").strip()
    if not raw:
        raise WorkflowPackageError("workflow package path or name is required")
    root = project_root.resolve()
    candidates: list[Path] = []
    p = Path(raw)
    if p.is_absolute():
        candidates.append(p.resolve())
    else:
        candidates.append((root / p).resolve())
        if "/" not in raw and "\\" not in raw:
            for base in DEFAULT_SEARCH_DIRS:
                candidates.append((root / base / raw).resolve())

    for candidate in candidates:
        target = candidate.parent if candidate.is_file() and candidate.name == MANIFEST_FILENAME else candidate
        try:
            target.relative_to(root)
        except ValueError:
            continue
        if target.is_dir() and (target / MANIFEST_FILENAME).is_file():
            return target

    # Surface explicit traversal error if user passed a path outside project root.
    direct = p.resolve() if p.is_absolute() else (root / p).resolve()
    try:
        direct.relative_to(root)
    except ValueError as exc:
        raise WorkflowPackageError(
            f"workflow package must live inside project root {root}: {direct}"
        ) from exc
    raise WorkflowPackageError(
        f"workflow package not found (missing {MANIFEST_FILENAME}): {raw}"
    )


def load_workflow_package(
    spec: str,
    *,
    project_root: Path,
    raw_args: dict[str, Any] | None = None,
    capabilities: dict[str, str] | None = None,
) -> LoadedWorkflowPackage:
    """Load, validate, and optionally AST-compile a saved workflow package."""
    root = project_root.resolve()
    pkg_dir = resolve_workflow_package_dir(spec, root)
    manifest_path = pkg_dir / MANIFEST_FILENAME
    if manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
        raise WorkflowPackageError(f"{MANIFEST_FILENAME} exceeds size limit")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkflowPackageError(f"invalid {MANIFEST_FILENAME}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise WorkflowPackageError(f"{MANIFEST_FILENAME} must be a JSON object")

    schema_ver = str(manifest.get("schema_version") or WORKFLOW_PACKAGE_SCHEMA_VERSION).strip()
    if schema_ver != WORKFLOW_PACKAGE_SCHEMA_VERSION:
        raise WorkflowPackageError(
            f"unsupported workflow package schema_version {schema_ver!r}; "
            f"expected {WORKFLOW_PACKAGE_SCHEMA_VERSION!r}"
        )

    raw_name = str(manifest.get("name") or pkg_dir.name).strip()
    try:
        name = bounded_identifier(raw_name, "workflow.name")
    except ValueError as exc:
        raise WorkflowPackageError(str(exc)) from exc

    description = str(manifest.get("description") or "").strip()
    kind = str(manifest.get("kind") or "auto").strip().lower() or "auto"
    route = str(manifest.get("route") or "").strip()
    defaults = manifest.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise WorkflowPackageError("workflow.json defaults must be a JSON object")
    supplied = raw_args or {}
    if not isinstance(supplied, dict):
        raise WorkflowPackageError("--args must be a JSON object")
    merged_args = {**defaults, **supplied}

    args_schema = manifest.get("args_schema")
    if args_schema is None:
        args_schema = {"type": "object", "properties": {}, "additionalProperties": False}
    validate_args_against_schema(merged_args, args_schema, "args")

    objective_tpl = str(manifest.get("objective") or description or f"Run workflow {name}").strip()
    objective = _render_objective(objective_tpl, merged_args)

    scope_raw = manifest.get("scope") or []
    if not isinstance(scope_raw, list) or not all(isinstance(x, str) for x in scope_raw):
        raise WorkflowPackageError("workflow.json scope must be a list of strings")

    entry_rel = ""
    compiled_ir: dict[str, Any] | None = None
    entry_spec = str(manifest.get("entry") or "").strip()
    if entry_spec:
        entry_path = (pkg_dir / entry_spec).resolve()
        try:
            entry_path.relative_to(pkg_dir)
        except ValueError as exc:
            raise WorkflowPackageError(
                f"workflow entry must stay inside package directory {pkg_dir}: {entry_spec}"
            ) from exc
        if not entry_path.is_file():
            raise WorkflowPackageError(f"workflow entry file not found: {entry_spec}")
        if entry_path.stat().st_size > _MAX_PROGRAM_BYTES:
            raise WorkflowPackageError(f"workflow entry exceeds 64 KiB limit: {entry_spec}")
        entry_rel = entry_path.relative_to(root).as_posix()
        source = entry_path.read_text(encoding="utf-8")

        contract_data: dict[str, Any]
        contract_spec = manifest.get("contract")
        if isinstance(contract_spec, str) and contract_spec.strip():
            contract_path = (pkg_dir / contract_spec).resolve()
            try:
                contract_path.relative_to(pkg_dir)
            except ValueError as exc:
                raise WorkflowPackageError("workflow contract must stay inside package directory") from exc
            try:
                contract_data = json.loads(contract_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise WorkflowPackageError(f"invalid contract file {contract_spec}: {exc}") from exc
        elif isinstance(contract_spec, dict):
            contract_data = dict(contract_spec)
        else:
            contract_data = {
                "request": _to_closed_request_schema(args_schema),
                "outputs": dict(manifest.get("outputs") or {}),
                "max_operations": int(manifest.get("max_operations", 64)),
                "max_members": int(manifest.get("max_members", 32)),
            }

        try:
            compiled_ir = compile_run_program(
                source,
                contract_data,
                capabilities=capabilities,
            )
        except RunProgramError as exc:
            raise WorkflowPackageError(f"invalid workflow program {entry_spec}: {exc}") from exc

    return LoadedWorkflowPackage(
        name=name,
        description=description,
        package_dir=pkg_dir,
        package_rel=pkg_dir.relative_to(root).as_posix(),
        manifest_rel=manifest_path.relative_to(root).as_posix(),
        kind=kind,
        route=route,
        objective=objective,
        args=merged_args,
        defaults=dict(defaults),
        verification=str(manifest.get("verification") or "").strip(),
        scope=tuple(s.strip() for s in scope_raw if s.strip()),
        source_root=str(manifest.get("source_root") or "").strip(),
        target_root=str(manifest.get("target_root") or "").strip(),
        entry_rel=entry_rel,
        compiled_program=compiled_ir,
    )
