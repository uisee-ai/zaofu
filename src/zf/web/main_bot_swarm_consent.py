"""Narrow, opt-in authorization for the first frozen regressions of a single Swarm."""

from __future__ import annotations

import time

from zf.web.agent_runtime_db import digest_json


def offer(project: str, parent: str, subject: str, body: dict, run: dict, until: int) -> dict:
    if run["mode"] != "execute" or not run["scopes"]:
        raise ValueError("Only an isolated development board can request a test scope.")
    writers = []
    for mid in run["scopes"]:
        bound = run["binding"][mid]
        writers.append(dict(name=run["names"][mid], checkout=bound["checkout"], head=bound["head"],
                            tree=bound["original"], **bound["scope"]))
    spec = dict(writers=writers, combined=run.get("integration"), until=until)
    inputs = {k: v for k, v in body.items() if k not in {"action", "test_scope"}}
    return dict(spec, version=digest_json([project, parent, subject, inputs, spec]))


def authorize(project: str, parent: str, subject: str, body: dict, run: dict) -> None:
    selected = body["test_scope"]
    until = selected.get("until") if isinstance(selected, dict) else None
    now = int(time.time())
    if (type(until) is not int or not now < until <= now + 900 or selected.get("confirmed") is not True
            or selected.get("version") != offer(project, parent, subject, body, run, until)["version"]):
        raise ValueError("The test scope changed or expired. Review the current scope again.")
    run["test_grant"] = dict(version=selected["version"], until=until, used=[])


def reserve(run: dict) -> dict | None:
    """Called under the board lock. Persist consumption before invoking any host code."""
    grant = run.get("test_grant")
    if not grant or grant.get("closed") or run["phase"] != "pending":
        return None
    if (time.time() >= min(grant["until"], run["expires"]) or run.get("revision") or run.get("pause")
            or run.get("clarification") or run.get("models")
            or any(p.get("attempts") or p.get("superseded") or p["stage"] in ("revise", "integrate")
                   or p.get("verdict") in ("revise", "clarify") for p in run["posts"])):
        grant["closed"] = True
        return None
    for p in run["posts"]:
        if p["state"] != "awaiting_check" or not p.get("check"):
            continue
        check = p["check"]
        if p["stage"] == "verify":
            slot = p["sender"]
            b = run["binding"][slot]
            work = run["posts"][p["ref"] - 1]
            if (not b["write"] or work["stage"] != "work" or work["target"] != slot
                    or work["delivery"] != p["version"] or work["tree"] != b["tree"]
                    or check != dict(b["scope"]["test"], head=b["head"], tree=b["tree"],
                                     checkout_id=b["checkout"], request_id=f"check-{run['id']}-{p['number']}")):
                raise ValueError("The authorized test no longer matches the frozen assignment.")
        elif p["stage"] == "team_verify":
            slot = "combined"
            if (not run.get("integration") or set(run["verified"]) != set(run["authors"])
                    or p["versions"] != run["verified"]
                    or any(check.get(k) != v for k, v in run["integration"].items())):
                raise ValueError("The combination no longer matches the authorized tests.")
        else:
            continue
        if slot not in grant["used"]:
            grant["used"].append(slot)
            p["authorized_scope"] = grant["version"]
            return p
    return None
