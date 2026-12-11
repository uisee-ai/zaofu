"""Closed data schemas and budgets for a versioned authored Run program."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from zf.core.workflow.generic_workflow_catalog import bounded_identifier


class RunProgramError(ValueError):
    """The source or its declared contract is outside the supported interface."""


def digest(value: Any) -> str:
    body = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(body.encode()).hexdigest()


def integer(value: Any, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise RunProgramError(f"{name} must be an integer in {low}..{high}")
    return value


def identifier(value: Any, context: str) -> str:
    if not isinstance(value, str) or value.strip() != value:
        raise RunProgramError(f"{context}: expected an identifier")
    try:
        return bounded_identifier(value, context)
    except ValueError as exc:
        raise RunProgramError(str(exc)) from exc


def data_schema(raw: Any, name: str, depth: int = 0) -> dict:
    if not isinstance(raw, dict) or depth > 12:
        raise RunProgramError(f"{name}: expected a bounded data schema")
    kind = raw.get("type")
    if kind == "object":
        fields = raw.get("properties")
        if set(raw) != {"type", "properties"} or not isinstance(fields, dict) or len(fields) > 64:
            raise RunProgramError(f"{name}: an object requires its closed properties map")
        return {"type": kind, "properties": {
            identifier(k, name): data_schema(v, f"{name}.{k}", depth + 1) for k, v in fields.items()
        }}
    if kind == "array" and set(raw) == {"type", "items", "maxItems"}:
        return {"type": kind, "items": data_schema(raw["items"], name, depth + 1),
                "maxItems": integer(raw["maxItems"], f"{name}.maxItems", 0, 256)}
    if isinstance(kind, str) and kind in {"string", "integer", "boolean", "null"} and set(raw) == {"type"}:
        return {"type": kind}
    raise RunProgramError(f"{name}: unsupported schema")


def program_contract(raw: Any, *, allow_empty_outputs: bool = False) -> dict:
    if not isinstance(raw, dict) or set(raw) != {"request", "outputs", "max_operations", "max_members"}:
        raise RunProgramError("contract requires request, outputs, max_operations and max_members")
    try:
        size = len(json.dumps(raw, ensure_ascii=False, allow_nan=False).encode())
    except (ValueError, TypeError, RecursionError) as exc:
        raise RunProgramError("contract must be finite JSON data") from exc
    if size > 262_144:
        raise RunProgramError("contract exceeds the 256 KiB limit")
    request = data_schema(raw["request"], "request")
    outputs = raw["outputs"]
    min_outputs = 0 if allow_empty_outputs else 1
    if request["type"] != "object" or not isinstance(outputs, dict) or not min_outputs <= len(outputs) <= 64:
        raise RunProgramError("contract requires a request object and declared output schemas")
    return {"request": request, "outputs": {
        identifier(k, "output name"): data_schema(v, k) for k, v in outputs.items()
    }, "max_operations": integer(raw["max_operations"], "max_operations", 1, 1024),
        "max_members": integer(raw["max_members"], "max_members", 1, 64)}


def validate_value(value: Any, schema: dict, name: str) -> None:
    kind = schema["type"]
    if kind == "object" and type(value) is dict:
        if set(value) == set(schema["properties"]):
            for key, field in schema["properties"].items():
                validate_value(value[key], field, f"{name}.{key}")
            return
    elif kind == "array" and type(value) is list and len(value) <= schema["maxItems"]:
        for item in value:
            validate_value(item, schema["items"], name)
        return
    elif kind in {"string", "integer", "boolean", "null"}:
        if type(value) is {"string": str, "integer": int, "boolean": bool, "null": type(None)}[kind]:
            return
    raise RunProgramError(f"{name} does not satisfy its declared {kind} schema")
