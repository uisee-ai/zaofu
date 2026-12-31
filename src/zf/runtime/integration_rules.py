"""One-shot grants for a reviewed item. Polls and hooks only report observations."""

from __future__ import annotations

from zf.integrations.trackers import IntegrationError, require
from zf.runtime.integration_delivery import comment, prepare, review, target
from zf.runtime.integration_tasks import delivery_evidence, delivery_review_key, scope_version
from zf.runtime.project_integrations import digest, now, uid


def content(item, label):
    return digest(
        [item[k] for k in ("key", "title", "description", "type", "state", "parent", "assignee")]
        + [sorted(x for x in item["labels"] if x != label)]
    )


def confirmed_closure(rule, binding, item, link):
    """Recognize a completed close on readback without changing the reviewed write grant."""
    return (
        item["state"] == "closed"
        and rule.get("action") == "close"
        and rule.get("status") == "completed"
        and rule.get("binding") == binding["id"]
        and rule.get("source_revision") == binding["revision"]
        and rule.get("account_revision") == binding["account_revision"]
        and rule.get("kind") == item["kind"]
        and rule.get("task") == link.get("task_id", "")
        and all(rule.get(k, "") == link.get(k, "") for k in ("run_id", "request_id", "feature_id", "agent_id"))
        and content({**item, "state": "open"}, rule["label"]) == rule["content"]
    )


def configure(s, account, binding, item, link, state, body):
    key = item["key"]
    previous = state["rules"].get(key)
    require((previous or {}).get("revision", "") == body.get("revision", ""), "Rule changed", 409)
    if body.get("revoke") is True:
        state["rules"].pop(key, None)
        return {"status": "revoked"}
    action = body.get("action")
    require(action in {"prepare", "start", "comment", "close"}, "Choose one action")
    label = str(body.get("label") or "").strip()
    require(label and label not in item["labels"], "Choose a new trigger label")
    require(item["state"] == "open" and binding["status"] == "current", "Refresh this open issue first", 409)
    if action == "start":
        require(
            link.get("request_id") and link.get("accepted") == item["digest"], "Prepare this version first", 409
        )
    reviewed_scope = ""
    if action in {"comment", "close"}:
        require(
            action in account["capabilities"],
            "Enable this capability separately in Settings",
            403,
        )
        if action == "close" and link.get("delivery_review") and link.get("accepted") != item["digest"]:
            commits = delivery_evidence(s, link, key=key, close=True)
            version = scope_version(link, commits)
            if link["delivery_review"] == delivery_review_key(binding, item, link, version):
                reviewed_scope = version
        require(
            (link.get("run_id") or link.get("task_id")) and (link.get("accepted") == item["digest"] or reviewed_scope),
            "Link the reviewed work first",
            409,
        )
    if action == "comment":
        require(str(body.get("message") or "").strip(), "Review the comment")
    params = {
        k: body[k]
        for k in ("route", "objective", "acceptance", "scope", "reproducer", "message", "transition")
        if k in body
    }
    rule = {
        "key": key,
        "binding": binding["id"],
        "source_revision": binding["revision"],
        "account_revision": account["revision"],
        "label": label,
        "action": action,
        "actor": s.actor,
        "project": s.project,
        "request_id": link.get("request_id", ""),
        "task": link.get("task_id", ""),
        "agent_id": link.get("agent_id", ""),
        "feature_id": link.get("feature_id", ""),
        "run_id": link.get("run_id", ""),
        "kind": item["kind"],
        "content": content(item, label),
        "params": params,
    }
    if reviewed_scope:
        rule.update(reviewed_scope=reviewed_scope, reviewed_revision=item["digest"])
    fingerprint = digest(rule)
    if body.get("confirmed") is not True:
        return {"preview": fingerprint, "item": item["qualified"], "label": label, "action": action}
    require(fingerprint == body.get("preview"), "Preview this rule first", 409)
    rule.update(status="armed", revision=uid(), created=now())
    state["rules"][key] = rule
    return rule


def capture(state, binding, before, after):
    for key, rule in state["rules"].items():
        if rule["status"] != "armed" or rule["binding"] != binding["id"]:
            continue
        if (
            rule["source_revision"] != binding["revision"]
            or rule["account_revision"] != binding["account_revision"]
        ):
            rule["status"] = "review"
        elif key in before and key in after:
            if rule["label"] not in before[key]["labels"] and rule["label"] in after[key]["labels"]:
                rule.update(status="pending", trigger=after[key]["digest"])


def run_pending(s):
    with s.records() as (_, state):
        pending = [k for k, r in state["rules"].items() if r["status"] == "pending"]
    for key in pending:
        with s.records(write=True) as (_, state):
            rule = state["rules"].get(key)
            if not rule or rule["status"] != "pending":
                continue
            # Persist before the side effect. A crash requires reconciliation, never a second start.
            rule["status"] = "review"
            rev = rule["revision"]
        try:
            with s.records(write=True) as (accounts, state):
                rule = state["rules"].get(key)
                if not rule or rule["revision"] != rev:
                    continue
                body = {
                    **rule["params"],
                    "key": key,
                    "digest": rule["trigger"],
                    "request_id": rule["request_id"],
                    "reviewed": True,
                    "confirmed": True,
                    "rule_revision": rev,
                }
                account, binding, source, item = target(s, accounts, state, body)
                link = state["links"].get(key, {})
                action = rule["action"]
                require(
                    binding["id"] == rule["binding"]
                    and binding["enabled"]
                    and binding["status"] == "current"
                    and binding["revision"] == rule["source_revision"]
                    and account["revision"] == rule["account_revision"]
                    and item["kind"] == rule["kind"]
                    and rule["actor"] == s.actor
                    and rule["project"] == s.project
                    and content(item, rule["label"]) == rule["content"]
                    and link.get("task_id", "") == rule["task"]
                    and link.get("agent_id", "") == rule.get("agent_id", "")
                    and link.get("feature_id", "") == rule.get("feature_id", "")
                    and link.get("run_id", "") == rule.get("run_id", "")
                    and link.get("request_id", "") == rule["request_id"],
                    "Rule requires review",
                    409,
                )
                with s.client(account) as api:
                    api.check_item(source, item)
                    if action == "prepare":
                        prepare(s, item, link, body)
                    elif action == "start":
                        review(s, item, link, body, trigger=rule["trigger"])
                    elif action == "close":
                        require(
                            "close" in account["capabilities"],
                            "Closure permission required",
                            403,
                        )
                        commits = delivery_evidence(s, link, key=key, close=True)
                        if rule.get("reviewed_scope"):
                            require(
                                rule["reviewed_scope"] == scope_version(link, commits), "Delivery evidence changed", 409
                            )
                        commit = "\n".join(sorted(set(commits.values())))
                        api.close(source, item, rule["params"].get("transition", ""))
                        rule["commit"] = commit
                if action != "comment":
                    rule.update(status="completed", finished=now())
                    s.audit(state, "rule-" + action, key=key, revision=rev)
            if action == "comment":
                comment(s, body)
                with s.records(write=True) as (_, state):
                    current = state["rules"].get(key)
                    if current and current["revision"] == rev:
                        current.update(status="completed", finished=now())
        except (IntegrationError, ValueError, KeyError, OSError):
            # A durable review marker intentionally survives denied, ambiguous and failed operations.
            continue
