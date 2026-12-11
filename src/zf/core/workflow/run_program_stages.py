"""Register the Reader definitions a data-dependent authored program can dispatch."""

from zf.core.workflow.generic_workflow_catalog import GenericWorkflowError
from zf.core.workflow.run_program import READONLY_HOST_TOOL_RESULT_SCHEMA, READONLY_HOST_TOOLS
from zf.core.workflow.run_program_schema import digest


READY = "workflow.program.step.ready"


def data_dependent(ir):
    return any(i["kind"] not in {"agent", "tool", "phase", "return"} for i in ir["instructions"])


def _calls(block):
    for ins in block:
        if ins["kind"] in {"map", "pipeline", "agent", "tool"}:
            yield ins
        for key in ("body","then","else"):
            yield from _calls(ins.get(key, []))


def validate_session_role_bindings(calls, roles):
    """Every turn on a stateful session handle must bind to the same Reader role."""
    session_roles = {}
    for ins in calls:
        key = ins.get("session_affinity_key")
        if not key:
            continue
        bound_role = roles.get(ins["step"])
        if key in session_roles and session_roles[key] != bound_role:
            raise GenericWorkflowError(
                f"stateful session {key!r} turns must bind to the same Reader role"
            )
        session_roles[key] = bound_role


def unconditional_producers(block):
    """Return direct producers whose binding has not been overwritten on any path."""
    def written_names(instructions):
        for item in instructions:
            if "bind" in item:
                yield item["bind"]
            for branch in ("body", "then", "else"):
                yield from written_names(item.get(branch, []))

    producers = {}
    for item in block:
        for name in written_names([item]):
            producers.pop(name, None)
        if item["kind"] == "agent":
            producers[item["bind"]] = item
    return producers


def stage_definitions(frozen):
    ir, draft = frozen["ir"], frozen["draft"]
    body = ir["instructions"]
    agents = [c for c in _calls(body) if c["capability"].startswith("agent.")]
    roles = draft["roles"]
    if not agents or set(roles) != {a["step"] for a in agents} or any(
            role not in frozen["policy"]["reader_roles"] for role in roles.values()):
        raise GenericWorkflowError("program requires registered Readers for every Agent call")
    validate_session_role_bindings(agents, roles)
    non_phase = [item for item in body if item.get("kind") != "phase"]
    final = non_phase[-2]
    returns = non_phase[-1]["value"]["object"]
    if (final.get("kind") != "agent" or final.get("capability") != "agent.verify"
            or returns.get("verdict") != {"var":final["bind"]}):
        raise GenericWorkflowError("program must end with an independent verification")
    from zf.core.workflow.run_program_graph import _sources
    reads = _sources(final.get("inputs", {"list":[]}))
    producers = unconditional_producers(non_phase[:-2])
    outputs = {}
    for alias in frozen["required_artifacts"]:
        symbol = returns.get(alias, {}).get("var")
        producer = producers.get(symbol)
        if (not producer or symbol not in reads or roles[producer["step"]] == roles[final["step"]]
                or producer["capability"] == "agent.verify"):
            raise GenericWorkflowError("each delivery output requires an unconditional producer and independent verification")
        outputs[symbol] = producer["step"] + ".result"
    if not outputs:
        raise GenericWorkflowError("a program requires a delivery artifact")
    tasks, steps = [], {}
    for ins in agents:
        name = ins["step"]
        is_final = name == final["step"]
        # These edges describe possible producer ports for the static contract. Only WRC selects actual calls.
        prior = [tasks[-1]["name"]] if tasks else []
        inputs = [{"name":"request","kind":"text/request","from":"external.request"}]
        if is_final:
            inputs += [{"name":symbol,"kind":"artifact/json","from":port} for symbol,port in outputs.items()]
            prior += [v.rsplit(".",1)[0] for v in outputs.values()]
        tasks.append({"name":name,"role":roles[name],"operation":ins["capability"],"dependencies":list(dict.fromkeys(prior)),
                      "inputs":inputs,"outputs":[{"name":"result","kind":"verification/verdict" if is_final else "artifact/json"}],
                      "deadlineSeconds":600})
        steps[name] = {"instruction":ins,"request":draft["inputs"],"result_schema":ir["contract"]["outputs"][ins["output"]],
                       "source_sha256":ir["source_sha256"],"compiled_sha256":ir["compiled_sha256"]}
    host = frozen["policy"].get("host_verification") or {}
    for ins in _calls(body):
        if ins["capability"] == "host.probe" and (not host or ir["contract"]["outputs"][ins["output"]] != {
            "type":"object","properties":{"receipt":{"type":"string"}}}):
            raise GenericWorkflowError("host.probe requires the registered receipt schema and policy")
        if ins["capability"] in READONLY_HOST_TOOLS and (
            ir["contract"]["outputs"][ins["output"]] != READONLY_HOST_TOOL_RESULT_SCHEMA
        ):
            raise GenericWorkflowError(f"{ins['capability']} requires the registered readonly host tool result schema")
    control = {"ir":ir,"request":draft["inputs"],"roles":roles,"host_policy_digest":digest(host)}
    if frozen["policy"].get("readonly_host_tools"):
        control["readonly_host_policy"] = dict(frozen["policy"]["readonly_host_tools"])
    if frozen["policy"].get("revision_mode") == "bounded":
        control["revision_mode"] = "bounded"
    return ({"contractVersion":"generic-workflow.v1","intent":"artifact_delivery","entry":tasks[0]["name"],
             "completionProfile":{"id":"artifact_delivery","independentVerify":True,"requiredArtifacts":list(outputs.values())},
             "tasks":tasks}, steps, control)
