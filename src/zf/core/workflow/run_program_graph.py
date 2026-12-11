"""Resolve a frozen straight-line program onto the canonical Workflow stage compiler."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from zf.core.workflow.generic_workflow_catalog import GenericWorkflowError, bounded_identifier
from zf.core.workflow.run_program import (
    COMPILER,
    INTERFACE,
    READ_OPERATIONS,
    READONLY_HOST_TOOL_RESULT_SCHEMA,
    READONLY_HOST_TOOLS,
    compile_run_program,
)
from zf.core.workflow.run_program_schema import digest, validate_value


VERSION = "run-program-workflow.v1"


def authored_workflow_spec(frozen: Mapping) -> dict:
    return {"contractVersion": VERSION, "program": dict(frozen)}


def _sources(expr: dict) -> set[str]:
    if "var" in expr:
        return {expr["var"]}
    if "field" in expr:
        return _sources(expr["of"])
    if "literal" in expr:
        return set()
    children = expr.get("list", expr.get("values", []))
    if "object" in expr:
        children = expr["object"].values()
    if "not" in expr:
        children = [expr["not"]]
    return set().union(*(_sources(v) for v in children))


def stage_graph(frozen: Mapping[str, Any]) -> tuple[dict, dict]:
    if not isinstance(frozen, Mapping) or frozen.get("schema_version") != "workflow-run-program.v1":
        raise GenericWorkflowError("missing frozen run program")
    draft, ir, policy = (frozen.get(k) for k in ("draft", "ir", "policy"))
    if not all(isinstance(v, dict) for v in (draft, ir, policy)):
        raise GenericWorkflowError("invalid frozen program body")
    # Project YAML may also enter through zf start. Recompile data before trusting it.
    try:
        ops, readers = policy["operations"], policy["reader_roles"]
        if (not isinstance(ops, dict) or any(op not in READ_OPERATIONS or READ_OPERATIONS[op] != effect
                for op, effect in ops.items()) or not isinstance(readers, list)
                or not all(isinstance(r, str) for r in readers)
                or policy["interface"] != INTERFACE or policy["compiler"] != COMPILER):
            raise ValueError("unsupported interface or capability declaration")
        compiled = compile_run_program(draft["source"], draft["contract"], capabilities=ops)
        if compiled != ir or digest(policy) != frozen["capability_digest"]:
            raise ValueError("frozen source, instructions or capability digest changed")
        validate_value(draft["inputs"], ir["contract"]["request"], "inputs")
        if not isinstance(draft["roles"], dict):
            raise ValueError("missing role bindings")
    except (KeyError, ValueError, TypeError) as exc:
        raise GenericWorkflowError(f"invalid program: {exc}") from exc
    required = frozen.get("required_artifacts")
    if (not isinstance(required, list) or not required or not all(isinstance(k, str) and k for k in required)
            or len(set(required)) != len(required) or "verdict" in required):
        raise GenericWorkflowError("required artifacts must be distinct named delivery outputs")
    rows = ir["instructions"]
    from zf.core.workflow.run_program_stages import (
        data_dependent,
        stage_definitions,
        validate_session_role_bindings,
    )
    if data_dependent(ir) or policy.get("revision_mode") == "bounded":
        graph, steps, control = stage_definitions(frozen)
        return {**graph, "program_control": control}, steps
    roles = draft["roles"]
    non_phase = [item for item in rows if item.get("kind") != "phase"]
    if (len(non_phase) < 3 or non_phase[-2].get("capability") != "agent.verify"
            or non_phase[-1]["value"]["object"].get("verdict") != {"var": non_phase[-2]["bind"]}
            or set(roles) != {item["step"] for item in non_phase[:-1] if item["kind"] == "agent"}):
        raise GenericWorkflowError("program requires complete role bindings and a final independent verifier")
    validate_session_role_bindings([item for item in non_phase[:-1] if item["kind"] == "agent"], roles)
    tasks, producers, instructions = [], {}, {}
    host_values, pending_hosts = {}, []
    for item in non_phase[:-1]:
        step, capability = item["step"], item["capability"]
        if item["kind"] == "tool":
            if capability == "host.probe":
                if (not policy.get("host_verification")
                        or ir["contract"]["outputs"][item["output"]] != {
                            "type":"object", "properties":{"receipt":{"type":"string"}}}):
                    raise GenericWorkflowError("host.probe requires a registered probe and a typed receipt reference")
            elif capability in READONLY_HOST_TOOLS:
                if ir["contract"]["outputs"][item["output"]] != READONLY_HOST_TOOL_RESULT_SCHEMA:
                    raise GenericWorkflowError(f"{capability} requires the registered readonly host tool result schema")
            else:
                raise GenericWorkflowError(f"unsupported host tool capability {capability!r}")
            if item["bind"] in producers or item["bind"] in host_values:
                raise GenericWorkflowError("host bindings require distinct variables")
            host_values[item["bind"]] = item
            pending_hosts.append(item["bind"])
            continue
        if step not in roles or roles[step] not in policy["reader_roles"]:
            raise GenericWorkflowError(f"{step} lacks a registered Reader")
        role = bounded_identifier(roles[step], "reader")
        symbol = item["bind"]
        reads = _sources(item.get("inputs", {"list": []}))
        needed_hosts = set(pending_hosts) | (reads & host_values.keys())
        if item is non_phase[-2]:
            needed_hosts.update(host_values)
        for host_name in reversed(host_values):
            if host_name in needed_hosts:
                deps = _sources(host_values[host_name].get("inputs", {"list": []}))
                reads.update(deps)
                needed_hosts.update(deps & host_values.keys())
        ordered_hosts = [value for key, value in host_values.items() if key in needed_hosts]
        names = sorted(reads - host_values.keys())
        pending_hosts.clear()
        inputs = []
        for name in names:
            if name == "request":
                inputs.append({"name": "request", "kind": "text/request", "from": "external.request"})
            else:
                if name not in producers:
                    raise GenericWorkflowError(f"unknown input producer {name!r}")
                producer, kind = producers[name]
                inputs.append({"name": name, "kind": kind, "from": producer + ".result"})
        dependencies = list(dict.fromkeys([*([tasks[-1]["name"]] if tasks else []),
                                           *(producers[k][0] for k in names if k in producers)]))
        kind = "verification/verdict" if capability == "agent.verify" else "artifact/json"
        tasks.append({"name": step, "operation": capability, "role": role, "dependencies": dependencies,
                      "inputs": inputs, "outputs": [{"name": "result", "kind": kind}], "deadlineSeconds": 600})
        instructions[step] = {"instruction": item, "request": draft["inputs"],
                              "result_schema": ir["contract"]["outputs"][item["output"]],
                              "source_sha256": ir["source_sha256"], "compiled_sha256": ir["compiled_sha256"]}
        if ordered_hosts:
            instructions[step]["host_calls"] = ordered_hosts
            if any(h["capability"] == "host.probe" for h in ordered_hosts):
                instructions[step]["host_policy_digest"] = digest(policy["host_verification"])
            if policy.get("readonly_host_tools") and any(
                h["capability"] in READONLY_HOST_TOOLS for h in ordered_hosts
            ):
                instructions[step]["readonly_host_policy"] = dict(policy["readonly_host_tools"])
        if symbol in host_values:
            raise GenericWorkflowError("Agent and host bindings cannot alias")
        producers[symbol] = (step, kind)
    returned = non_phase[-1]["value"]["object"]
    required = frozen.get("required_artifacts")
    if not isinstance(required, list) or not required or any(
            k not in returned or returned[k].get("var") not in producers for k in required):
        raise GenericWorkflowError("required artifacts do not match the program return")
    verifier = non_phase[-2]
    for key in required:
        symbol = returned[key]["var"]
        if (symbol not in _sources(verifier["inputs"]) or roles[producers[symbol][0]] == roles[verifier["step"]]):
            raise GenericWorkflowError("required artifact is not independently reviewed")
    outputs = [producers[returned[k]["var"]][0] + ".result" for k in required]
    graph = {"contractVersion": "generic-workflow.v1", "intent": "artifact_delivery", "entry": tasks[0]["name"],
             "completionProfile": {"id": "artifact_delivery", "requiredArtifacts": outputs, "independentVerify": True},
             "tasks": tasks}
    return graph, instructions


def validate_program_config(config) -> None:
    roles = {identity: role for role in config.roles for identity in (role.name, role.instance_id)}
    for contract in config.workflow.generic_workflows:
        if not contract.get("program_steps"):
            continue
        readers = {}
        for task in contract["tasks"]:
            role = roles.get(task["roles"][0])
            if role is None or role.role_kind != "reader":
                raise GenericWorkflowError("authored operations require configured Reader instances")
            readers[task["name"]] = role.instance_id
        verifier = readers[contract["tasks"][-1]["name"]]
        for ref in contract["completion_profile"]["required_artifacts"]:
            if readers[ref.rsplit(".", 1)[0]] == verifier:
                raise GenericWorkflowError("producer and independent verifier resolve to the same instance")
