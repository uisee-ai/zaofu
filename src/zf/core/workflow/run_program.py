"""Compile a small Python authoring surface to data. Source is never executed."""

from __future__ import annotations

import ast
import hashlib
from typing import NoReturn

from zf.core.workflow.generic_workflow_catalog import REGISTERED_OPERATIONS
from zf.core.workflow.run_program_schema import RunProgramError, digest, identifier, program_contract


COMPILER = "run-program-compiler.v1"
INTERFACE = "run-program-api.v1"
READ_OPERATIONS = {
    name: op.effect for name, op in REGISTERED_OPERATIONS.items() if op.effect != "source_write"
}
# A probe can only be fulfilled by a separately authorized host adapter.
READ_OPERATIONS["host.probe"] = "read_only"


def reject(node: ast.AST, reason: str) -> NoReturn:
    raise RunProgramError(f"line {getattr(node, 'lineno', 1)}: {reason}")


def constant(node: ast.AST | None, name: str) -> str:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or not node.value.strip():
        raise RunProgramError(f"line {getattr(node, 'lineno', 1)}: {name} requires a nonempty literal string")
    return node.value


def expression(node: ast.expr, env: dict[str, dict]) -> tuple[dict, dict]:
    if isinstance(node, ast.Name) and node.id in env:
        return {"var": node.id}, env[node.id]
    if isinstance(node, ast.Constant):
        kind = {str: "string", int: "integer", bool: "boolean", type(None): "null"}.get(type(node.value))
        if kind:
            return {"literal": node.value}, {"type": kind}
    if isinstance(node, ast.Subscript):
        obj, schema = expression(node.value, env)
        field = constant(node.slice, "field")
        if field not in schema.get("properties", {}):
            reject(node, f"unknown field {field!r}")
        return {"field": field, "of": obj}, schema["properties"][field]
    if isinstance(node, ast.List):
        items = [expression(el, env) for el in node.elts]
        shape = items[0][1] if items and all(v[1] == items[0][1] for v in items) else {}
        return {"list": [v[0] for v in items]}, {"type": "array", "items": shape, "maxItems": len(items)}
    if isinstance(node, ast.Dict):
        values, fields = {}, {}
        for key, elt in zip(node.keys, node.values, strict=True):
            name = constant(key, "object key")
            if name in fields:
                reject(node, f"duplicate field {name}")
            values[name], fields[name] = expression(elt, env)
        return {"object": values}, {"type": "object", "properties": fields}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return {"not": expression(node.operand, env)[0]}, {"type": "boolean"}
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
        lhs, _ = expression(node.left, env)
        rhs, _ = expression(node.comparators[0], env)
        return {"compare": "eq" if isinstance(node.ops[0], ast.Eq) else "ne", "values": [lhs, rhs]}, {"type": "boolean"}
    reject(node, "unsupported expression or undefined variable")


def joined(left: dict, right: dict) -> dict | None:
    if left == right:
        return left
    if left.get("type") == right.get("type") == "array":
        if not left["maxItems"]:
            return right
        if not right["maxItems"]:
            return left
        if left["items"] == right["items"]:
            return {**left, "maxItems": max(left["maxItems"], right["maxItems"])}
    return None


class _Compiler:
    def __init__(self, contract: dict, capabilities: dict[str, str]):
        self.contract = contract
        self.capabilities = capabilities
        self.steps: dict[str, dict] = {}

    def invoke(self, call: ast.Call, env: dict[str, dict]) -> tuple[dict, dict, int]:
        if (isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "run" and call.func.attr == "await_task_pipeline"):
            kws = {kw.arg: kw.value for kw in call.keywords}
            if (call.args or len(call.keywords) != 2 or set(kws) != {"step", "generation_ref"}
                    or "software.await-task-pipeline" not in self.capabilities):
                reject(call, "await_task_pipeline needs an authorized software profile, step and generation_ref")
            call = ast.copy_location(ast.Call(
                func=ast.Attribute(value=call.func.value, attr="tool", ctx=ast.Load()),
                args=[ast.Constant("software.await-task-pipeline")],
                keywords=[ast.keyword(arg="step", value=kws["step"]), ast.keyword(arg="output",value=ast.Constant("candidate")),
                          ast.keyword(arg="inputs",value=ast.List(elts=[kws["generation_ref"]],ctx=ast.Load()))]), call)
        if (not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name)
                or call.func.value.id != "run" or call.func.attr not in {"agent", "tool", "map"}
                or len(call.args) != 1):
            reject(call, "expected run.agent, run.tool or run.map with one capability")
        method, op = call.func.attr, constant(call.args[0], "capability")
        if op not in self.capabilities or (method == "agent" and not op.startswith("agent.")) or (
                method == "tool" and op.startswith("agent.")):
            reject(call, f"unknown or incompatible capability {op!r}")
        kws = {x.arg: x.value for x in call.keywords}
        allowed = {"step", "task", "inputs", "output"}
        if method == "map":
            allowed |= {"items", "item_key"}
        if len(kws) != len(call.keywords) or not set(kws) <= allowed:
            reject(call, "unexpected or duplicate call arguments")
        step = identifier(constant(kws.get("step"), "step"), "step")
        if step in self.steps:
            reject(call, f"duplicate step {step!r}")
        output = constant(kws["output"], "output") if "output" in kws else op
        schema = self.contract["outputs"].get(output)
        if schema is None:
            reject(call, f"unknown output schema {output!r}")
        ins = {"kind": method, "step": step, "capability": op, "output": output}
        if op.startswith("agent."):
            ins["task"] = constant(kws.get("task"), "task")
        elif "task" in kws:
            reject(call, "host operations accept data only")
        if "inputs" in kws:
            ins["inputs"] = expression(kws["inputs"], env)[0]
        cost = 1
        if method == "map":
            if "items" not in kws:
                reject(call, "map requires items")
            items, collection = expression(kws["items"], env)
            key = constant(kws.get("item_key"), "item_key")
            field = collection.get("items", {}).get("properties", {}).get(key, {})
            if collection.get("type") != "array" or field.get("type") not in {"integer", "string"}:
                reject(call, "map requires a bounded array of records with a stable scalar item_key")
            cost = collection["maxItems"]
            if cost > self.contract["max_members"]:
                reject(call, "map exceeds max_members")
            ins.update(items=items, item_key=key, max_members=cost)
            schema = {"type": "array", "items": schema, "maxItems": cost}
        self.steps[step] = {"step": step, "capability": op, "effect": self.capabilities[op], "output": output}
        return ins, schema, cost

    def block(self, nodes: list[ast.stmt], env: dict[str, dict], depth: int = 0) -> tuple[list, int]:
        if depth > 12:
            raise RunProgramError("too many nested blocks")
        instructions, worst = [], 0
        for stmt in nodes:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                name = stmt.targets[0].id
                if name in {"request", "run"} or name.startswith("_"):
                    reject(stmt, "reserved assignment target")
                if isinstance(stmt.value, ast.Await) and isinstance(stmt.value.value, ast.Call):
                    ins, schema, cost = self.invoke(stmt.value.value, env)
                    worst += cost
                else:
                    value, schema = expression(stmt.value, env)
                    ins = {"kind": "assign", "value": value}
                env[name] = schema
                instructions.append({**ins, "bind": name})
            elif isinstance(stmt, ast.If):
                test, _ = expression(stmt.test, env)
                yes, no = dict(env), dict(env)
                a, ca = self.block(stmt.body, yes, depth + 1)
                b, cb = self.block(stmt.orelse, no, depth + 1)
                env.clear()
                for name in yes.keys() & no.keys():
                    shape = joined(yes[name], no[name])
                    if shape is not None:
                        env[name] = shape
                instructions.append({"kind": "if", "test": test, "then": a, "else": b})
                worst += max(ca, cb)
            elif isinstance(stmt, ast.For) and isinstance(stmt.target, ast.Name) and not stmt.orelse:
                name = stmt.target.id
                if name in env or name in {"run","request"} or name.startswith("_"):
                    reject(stmt, "loop variable must be fresh")
                if isinstance(stmt.iter, ast.Call) and isinstance(stmt.iter.func, ast.Name) and stmt.iter.func.id == "range":
                    args = stmt.iter.args
                    if (stmt.iter.keywords or len(args) != 1 or not isinstance(args[0], ast.Constant)
                            or type(args[0].value) is not int or not 0 <= args[0].value <= self.contract["max_members"]):
                        reject(stmt, "range requires a bounded literal")
                    bound = args[0].value
                    items, member = {"range": bound}, {"type": "integer"}
                else:
                    items, shape = expression(stmt.iter, env)
                    if shape.get("type") != "array" or shape["maxItems"] > self.contract["max_members"]:
                        reject(stmt, "for requires a bounded array")
                    bound, member = shape["maxItems"], shape["items"]
                inner = dict(env, **{name: member})
                body, calls = self.block(stmt.body, inner, depth + 1)
                if any(inner.get(k) != v for k, v in env.items()):
                    reject(stmt, "loop may only reassign outer variables of the same type")
                instructions.append({"kind": "for", "item": name, "items": items, "body": body, "bound": bound})
                worst += bound * calls
            elif isinstance(stmt, ast.Return) and depth == 0 and stmt is nodes[-1] and isinstance(stmt.value, ast.Dict):
                instructions.append({"kind": "return", "value": expression(stmt.value, env)[0]})
            else:
                reject(stmt, "unsupported statement")
        return instructions, worst


def compile_run_program(source: str, contract: dict, *, capabilities: dict[str, str] | None = None) -> dict:
    if not isinstance(source, str) or len(source.encode()) > 65_536:
        raise RunProgramError("program source exceeds the 64 KiB limit")
    checked = program_contract(contract)
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError) as exc:
        raise RunProgramError(f"invalid program: {exc}") from exc
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.AsyncFunctionDef) or sum(1 for _ in ast.walk(tree)) > 4096:
        raise RunProgramError("expected a single bounded async def main(run, request)")
    main = tree.body[0]
    args = main.args
    if (main.name != "main" or [a.arg for a in args.args] != ["run", "request"]
            or any(a.annotation for a in args.args) or args.posonlyargs or args.vararg or args.kwonlyargs
            or args.kwarg or args.defaults or main.decorator_list or main.returns or getattr(main, "type_params", None)):
        reject(main, "expected async def main(run, request) without decorators or defaults")
    compiler = _Compiler(checked, READ_OPERATIONS if capabilities is None else capabilities)
    try:
        instructions, worst = compiler.block(main.body, {"request": checked["request"]})
    except RecursionError as exc:
        raise RunProgramError("program expression nesting exceeds the compiler limit") from exc
    if not instructions or instructions[-1]["kind"] != "return" or not compiler.steps:
        reject(main, "program requires operations and a final structured return")
    from zf.core.workflow.run_program_frontier import assert_control_bound
    assert_control_bound(instructions)
    if worst > checked["max_operations"]:
        reject(main, f"worst-case operation count {worst} exceeds max_operations")
    ir = {"schema_version": "run-program.v1", "compiler": COMPILER, "interface": INTERFACE,
          "source_sha256": hashlib.sha256(source.encode()).hexdigest(), "contract": checked,
          "instructions": instructions, "steps": list(compiler.steps.values()), "max_operations": worst}
    return {**ir, "compiled_sha256": digest(ir)}
