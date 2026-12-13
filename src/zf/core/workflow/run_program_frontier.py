"""Project the next operations of frozen IR from a replayable set of admitted results."""

from __future__ import annotations

from zf.core.workflow.run_program_schema import RunProgramError, digest, validate_value


def expression_value(expr, values):
    if "var" in expr:
        return values[expr["var"]]
    if "field" in expr:
        return expression_value(expr["of"], values)[expr["field"]]
    if "literal" in expr:
        return expr["literal"]
    if "list" in expr:
        return [expression_value(item, values) for item in expr["list"]]
    if "object" in expr:
        return {key: expression_value(item, values) for key, item in expr["object"].items()}
    if "not" in expr:
        return not expression_value(expr["not"], values)
    if "compare" in expr:
        lhs, rhs = (expression_value(item, values) for item in expr["values"])
        return (lhs == rhs) if expr["compare"] == "eq" else (lhs != rhs)
    if "range" in expr:
        return list(range(expr["range"]))
    raise RunProgramError("unknown expression in compiled instructions")


def assert_control_bound(body):
    def cost(block):
        total = 0
        for ins in block:
            total += 1
            if ins["kind"] == "for":
                total += ins["bound"] * cost(ins["body"])
            elif ins["kind"] == "if":
                total += max(cost(ins["then"]), cost(ins["else"]))
            elif ins["kind"] in {"map", "pipeline"}:
                total += ins["max_members"]
            if total > 65_536:
                raise RunProgramError("program exceeds the control-step budget")
        return total
    cost(body)


def project_frontier(ir, request, *, run_id, admissions=(), cancelled=False, step_versions=None):
    """Evaluate data only. The caller supplies verified Kernel admissions for this Run."""
    if not isinstance(run_id, str) or not run_id:
        raise RunProgramError("frontier requires a Run identity")
    validate_value(request, ir["contract"]["request"], "request")
    if cancelled:
        return {"status":"cancelled","ready":[],"branches":[],"result":None}
    versions = {s["step"]:ir["compiled_sha256"] for s in ir["steps"]}
    versions.update(step_versions or {})
    stored = {}
    for row in admissions:
        if (row.get("workflow_run_id") != run_id or row.get("compiled_sha256") not in versions.values()
                or not row.get("result_ref") or not row.get("invocation_key")):
            raise RunProgramError("unbound program admission")
        key = row["invocation_key"]
        if key in stored and stored[key] != row:
            raise RunProgramError("conflicting admissions for the same operation")
        stored[key] = row
    ready, branches, phases, visited = [], [], [], set()
    session_last_key: dict[str, str] = {}
    missing = object()
    env = {"request":request}
    dependencies = {"request":set()}

    def sources(expr):
        if "var" in expr:
            return dependencies[expr["var"]]
        if "literal" in expr or "range" in expr:
            return set()
        if "field" in expr:
            return sources(expr["of"])
        if "not" in expr:
            return sources(expr["not"])
        parts = expr.get("object", {}).values() if "object" in expr else expr.get("list",expr.get("values",[]))
        return set().union(*(sources(part) for part in parts))

    def invoke(ins, path, arguments, observed, member=None):
        step_hash = versions[ins["step"]]
        session_key = ins.get("session_affinity_key")
        prior_session_key = session_last_key.get(session_key) if session_key else None
        effective_observed = set(observed)
        if prior_session_key:
            effective_observed.add(prior_session_key)
        key = digest([run_id, step_hash, ins["step"], path])
        body = {"workflow_run_id":run_id, "compiled_sha256":step_hash, "step":ins["step"],
                "invocation_key":key, "member_path":path, "member":member, "inputs":arguments,
                "capability":ins["capability"], "task":ins.get("task",""), "output":ins["output"],
                "depends_on":sorted(effective_observed)}
        if ins.get("phase"):
            body["phase"] = ins["phase"]
        if session_key:
            body["session_affinity_key"] = session_key
            body["session_turn"] = ins["session_turn"]
            if prior_session_key:
                body["prior_session_invocation_key"] = prior_session_key
        body["input_digest"] = digest(body)
        visited.add(key)
        if len(visited) > ir["max_operations"]:
            raise RunProgramError("program exceeds its admitted operation budget")
        if key not in stored:
            ready.append(body)
            return key, missing
        row = stored[key]
        if row.get("compiled_sha256") != step_hash or row.get("input_digest") != body["input_digest"]:
            raise RunProgramError("admitted result does not match the current operation inputs")
        if "value" not in row:
            raise RunProgramError("admitted program result is missing its typed value")
        validate_value(row["value"], ir["contract"]["outputs"][ins["output"]], ins["step"])
        if session_key:
            session_last_key[session_key] = key
        return key, row["value"]

    def walk(instructions, path, controls, location=()):
        for index, ins in enumerate(instructions):
            cursor = (*location,index)
            kind = ins["kind"]
            if kind == "phase":
                phases.append({"name": ins["name"], "path": list(path)})
                continue
            if kind == "assign":
                env[ins["bind"]] = expression_value(ins["value"],env)
                dependencies[ins["bind"]] = sources(ins["value"]) | controls
            elif kind == "if":
                selected = "then" if expression_value(ins["test"],env) else "else"
                branches.append({"condition":ins["test"],"path":path,"instruction":list(cursor),"selected":selected})
                done, _ = walk(ins[selected], path, controls | sources(ins["test"]), (*cursor,selected))
                if not done:
                    return False, None
            elif kind == "for":
                items = expression_value(ins["items"],env)
                if not isinstance(items,list) or len(items)>ins["bound"]:
                    raise RunProgramError("loop input exceeds its admitted bound")
                for member_index,item in enumerate(items):
                    env[ins["item"]] = item
                    dependencies[ins["item"]] = sources(ins["items"]) | controls
                    done, _ = walk(ins["body"], [*path,["for",ins["item"],member_index]], dependencies[ins["item"]], (*cursor,"body"))
                    if not done:
                        return False, None
                env.pop(ins["item"],None)
                dependencies.pop(ins["item"],None)
            elif kind == "return":
                return True, expression_value(ins["value"],env)
            else:
                argument_expr = ins.get("inputs", {"list":[]})
                inputs = expression_value(argument_expr,env)
                observed = sources(argument_expr) | controls
                if kind in {"map", "pipeline"}:
                    items = expression_value(ins["items"],env)
                    if not isinstance(items,list) or len(items)>ins["max_members"]:
                        raise RunProgramError(f"{kind} input exceeds its admitted bound")
                    keys = [v[ins["item_key"]] for v in items]
                    if len(set(keys)) != len(keys):
                        raise RunProgramError(f"duplicate {kind} member identity")
                    observed |= sources(ins["items"])
                    if kind == "map":
                        pairs = [invoke(ins,[*path,["map",key]],inputs,observed,member)
                                 for key,member in zip(keys,items,strict=True)]
                        result = [value for _,value in pairs]
                        keys = [key for key,_ in pairs]
                        if any(v is missing for v in result):
                            return False, None
                    else:
                        result = []
                        seq_keys = []
                        prev_key = None
                        for item_id, member in zip(keys, items, strict=True):
                            step_obs = observed | ({prev_key} if prev_key else set())
                            call_key, val = invoke(ins, [*path, ["pipeline", item_id]], inputs, step_obs, member)
                            if val is missing:
                                return False, None
                            result.append(val)
                            seq_keys.append(call_key)
                            prev_key = call_key
                        keys = seq_keys
                else:
                    call_key,result = invoke(ins,path,inputs,observed)
                    keys = [call_key]
                    if result is missing:
                        return False, None
                env[ins["bind"]] = result
                dependencies[ins["bind"]] = set(keys) | observed
        return True, None

    done, value = walk(ir["instructions"], [], set())
    if stored.keys() - visited:
        raise RunProgramError("admitted operation is unreachable on the current path")
    out = {"status":"returned" if done else "ready", "ready":ready, "branches":branches, "result":value}
    if phases:
        out["phases"] = phases
    return out
