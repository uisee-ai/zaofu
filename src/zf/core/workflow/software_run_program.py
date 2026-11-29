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


def compile_software_program(source, *, supplemental=False):
    contract = {
        "request": {"type": "object", "properties": {}},
        "outputs": OUTPUTS,
        "max_operations": 5 if supplemental else 2,
        "max_members": 1,
    }
    capabilities = dict(SOFTWARE_OPERATIONS)
    if supplemental:
        capabilities["software.review-milestone"] = "read_only"
    ir = compile_run_program(source, contract, capabilities=capabilities)
    rows = ir["instructions"]
    if (
        len(rows) < 3
        or rows[-1]["kind"] != "return"
        or any(r["kind"] != "tool" for r in rows[:-1])
    ):
        raise RunProgramError(
            "The software program must obtain the formal Plan generation and await its candidate"
        )
    plan, *reviews, wait, returned = rows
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
    if len({row["bind"] for row in rows[:-1]}) != len(rows) - 1:
        raise RunProgramError("Supplemental checks must bind distinct results")
    for check in reviews:
        inputs = check.get("inputs", {}).get("list", [])
        if (
            check["capability"] != "software.review-milestone"
            or check["output"] != "generation"
            or len(inputs) != 2
            or inputs[0] != {"var": plan["bind"]}
            or not isinstance(inputs[1].get("literal"), str)
            or not inputs[1]["literal"].strip()
        ):
            raise RunProgramError(
                "A supplemental review must reference the approved generation and a named product milestone"
            )
    return ir
