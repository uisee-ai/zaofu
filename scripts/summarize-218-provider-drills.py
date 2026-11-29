#!/usr/bin/env python3
"""Collect reproducible delivery, Reader cost and missing-evidence observations from the isolated 218 trials."""

import argparse
import collections
import hashlib
import json
from pathlib import Path

from zf.core.events.log import EventLog
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def collect(project, evidence, preview):
    submitted = json.loads(preview.read_text())
    program = submitted["artifacts"]["run_program"]
    state = project / ".zf"
    log = EventLog(state / "events.jsonl")
    events = log.read_all()
    run = submitted["request_id"]
    scoped = [e for e in events if e.payload.get("workflow_run_id") == run]
    host = []
    for e in scoped:
        if (
            e.type == "runtime.action.attempt.completed"
            and e.origin == "kernel"
            and e.actor == "workflow-host"
        ):
            receipt = e.payload["receipt_ref"]
            raw = hydrate_sidecar_ref(state, receipt).payload
            host.append(
                {
                    "operation": raw["operation_id"],
                    "target": raw["target_commit"],
                    "receipt": receipt["sha256"],
                    "output": raw["output"].strip(),
                    "probe_exit": raw["execution"].get("exit_code"),
                }
            )
    attempts = []
    for path in sorted(evidence.glob("*/audit.json")):
        a = json.loads(path.read_text())
        trace = (path.parent / "trace.jsonl").read_bytes()
        if a["trace_sha256"] != hashlib.sha256(trace).hexdigest():
            raise ValueError("Reader trace digest mismatch")
        attempts.append(
            {
                "stage": a["stage"],
                "role": a["role"],
                "operation": a["operation_id"],
                "attempt": a["attempt_id"],
                "model": a["model"],
                "structured_output": a.get("structured_output", False),
                "model_call": int(path.parent.name.rsplit("-", 1)[-1]),
                "input_tokens": a["usage"].get("input_tokens", 0),
                "output_tokens": a["usage"].get("output_tokens", 0),
                "cached_input_tokens": a["usage"].get("cached_input_tokens", 0),
                "elapsed_seconds": a["seconds"],
                "delivered_pages": a["observed_pages"],
                "required_pages": a["required_pages"],
                "reused_configuration_pages": sum(
                    len(v["pages"]) for v in a.get("inherited_configuration_pages", [])
                ),
                "inherited_from_trace": [
                    v["source_trace"]
                    for v in a.get("inherited_configuration_pages", [])
                ],
                "trace_sha256": a["trace_sha256"],
                "admitted": a["admitted"],
                "submission_diagnostic": a.get("submission_error", ""),
            }
        )
    finals = [
        e
        for e in scoped
        if e.origin == "kernel" and e.type == "artifact.delivery.verified"
    ]
    report = {}
    if finals:
        body = finals[-1].payload["artifact_delivery_result"]
        for item in body["artifacts"]:
            artifact = hydrate_sidecar_ref(state, item).payload
            report[item["name"]] = {
                "sha256": item["sha256"],
                "ref": item["ref"],
                "value": artifact.get("value"),
            }
    terminals = [
        e.id for e in scoped if e.origin == "kernel" and e.type == "run.goal.completed"
    ]
    return {
        "request": run,
        "revision": submitted["request"]["revision"],
        "program_sha256": program["ir"]["compiled_sha256"],
        "oa_source": "reused admitted Astra program"
        if submitted.get("qualification_source")
        else "Astra formal CLI synthesis",
        "prior_program": submitted.get("qualification_source"),
        "proposal_digest": submitted["proposal"]["proposal_digest"],
        "host": host,
        "reader_dispatches": dict(
            collections.Counter(a["stage"] for a in attempts if a["admitted"])
        ),
        "reader_calls": attempts,
        "reader_totals": {
            key: sum(a[key] for a in attempts)
            for key in (
                "input_tokens",
                "cached_input_tokens",
                "output_tokens",
                "elapsed_seconds",
            )
        },
        "verified_reports": report,
        "verification_receipt_ids": [e.id for e in finals],
        "run_completion_receipt_ids": terminals,
        "missing_result_test": json.loads(
            (evidence / "missing-result.json").read_text()
        )
        if (evidence / "missing-result.json").is_file()
        else None,
        "restart_test": json.loads((evidence / "restart.json").read_text())
        if (evidence / "restart.json").is_file()
        else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case",
        action="append",
        nargs=3,
        metavar=("PROJECT", "EVIDENCE", "PREVIEW"),
        type=Path,
        required=True,
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = {
        "schema_version": "spec218-provider-drills.v1",
        "reader_client": "Codex",
        "transport": "isolated read-only fixture mount",
        "cost_scope": "Reader model calls only; cached inputs are a subset of all inputs. OA synthesis and currency costs excluded.",
        "cases": [collect(*case) for case in args.case],
    }
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
