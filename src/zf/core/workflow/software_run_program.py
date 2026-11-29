"""Software programs delegate execution to a registered PRD controller and the formal Plan."""

from zf.core.workflow.run_program import compile_run_program
from zf.core.workflow.run_program_schema import RunProgramError

SOFTWARE_OPERATIONS = {
    "software.plan-generation": "read_only",
    "software.await-task-pipeline": "read_only",
}
TEXT = {"type": "string"}
OUTPUTS = {
    key: {"type": "object", "properties": {"ref": TEXT}}
    for key in ("generation", "candidate")
}


def compile_software_program(source):
    contract = {
        "request": {"type": "object", "properties": {}},
        "outputs": OUTPUTS,
        "max_operations": 2,
        "max_members": 1,
    }
    ir = compile_run_program(source, contract, capabilities=SOFTWARE_OPERATIONS)
    rows = ir["instructions"]
    if len(rows) != 3 or [r["kind"] for r in rows] != ["tool", "tool", "return"]:
        raise RunProgramError(
            "The software program must obtain the formal Plan generation and await its candidate"
        )
    plan, wait, returned = rows
    if (
        plan["capability"] != "software.plan-generation"
        or plan["output"] != "generation"
        or plan.get("inputs")
        not in (None, {"list": []}, {"list": [{"var": "request"}]})
        or wait["capability"] != "software.await-task-pipeline"
        or wait["output"] != "candidate"
        or wait.get("inputs") != {"list": [{"var": plan["bind"]}]}
        or plan["bind"] == wait["bind"]
        or returned["value"] != {"object": {"candidate": {"var": wait["bind"]}}}
    ):
        raise RunProgramError(
            "The candidate must come from the same formal Plan generation"
        )
    return ir
