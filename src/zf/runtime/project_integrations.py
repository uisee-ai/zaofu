"""Operator-controlled, project-scoped projections of external work.

The workspace vault and project journal have the same lock order everywhere.
Polling runs outside both locks. A late result must still own both revisions.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from itertools import islice
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from zf.core.state.locks import locked_path
from zf.core.workspace.registry import registry_path
from zf.integrations.gitlab_webhooks import signing_key
from zf.integrations.tracker_grants import configure_grant, renew
from zf.integrations.trackers import IntegrationError, Tracker, https_origin, require

INTERVAL = 300
SITES = {
    "github": "https://github.com",
    "gitlab": "https://gitlab.com",
    "linear": "https://linear.app",
    "jira": "",
}
KINDS = {"bugfix", "feat", "group", "triage"}
DEFAULT_TYPES = {"bug": "bugfix", "story": "feat", "epic": "group", "feature": "feat"}
DEFAULT_LABELS = {"bug": "bugfix", "enhancement": "feat", "feature": "feat"}


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def now():
    return int(time.time())


def uid():
    return secrets.token_hex(16)


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(handle.name, path)


def configured(state):
    return (Path(state) / "integrations" / "bindings.enc").is_file()


def classify(item, binding, override=""):
    if override:
        return override, "reviewed"
    types = {**DEFAULT_TYPES, **binding["types"]}
    labels = {**DEFAULT_LABELS, **binding["labels"]}
    for reason, candidates in (
        ("type", [types.get(item["type_id"]), types.get(item["type"].casefold())]),
        ("label", [labels.get(x.casefold()) for x in item["labels"]]),
    ):
        choices = set(candidates) - {None, ""}
        if len(choices) == 1:
            return choices.pop(), reason
        if choices:
            return "triage", "conflicting " + reason
    return "triage", "no matching type or label"


def matches(item, filters):
    return all(
        not value
        or value.casefold()
        in (
            [x.casefold() for x in item["labels"]]
            if field == "label"
            else [str(item.get("project", {}).get("name", "")).casefold()]
            if field == "project"
            else [str(item.get(field, "")).casefold()]
        )
        for field, value in filters.items()
        if field != "jql"
    )


def resource(account, key):
    found = next((r for r in account["resources"] if r["id"] == key), None)
    require(found, "Select an authorized resource", 403)
    return found


def check_revision(row, body, field="revision"):
    require(row and row["revision"] == body.get(field), "Selection changed. Reload and review again.", 409)


def blank():
    return {
        "bindings": {},
        "repositories": {},
        "links": {},
        "previews": {},
        "operations": {},
        "audit": [],
        "rules": {},
        "outbox": {},
        "hooks": {},
    }


def public_account(row):
    public = {
        key: row[key]
        for key in (
            "id",
            "provider",
            "site",
            "identity",
            "revision",
            "resources",
            "status",
            "projects",
            "auth",
            "capabilities",
        )
    }
    if row["status"] != "connected":
        public.update(resources=[], capabilities=[])
    return {**public, "renewable": bool(row.get("grant")), "expires": row.get("expires")}


def public_binding(row):
    return {k: v for k, v in row.items() if k not in {"items", "hook_secret"}}


class ProjectIntegrations:
    """Kernel entry for an authenticated actor. Caller supplies trusted project context."""

    def __init__(
        self,
        root,
        state,
        project,
        actor,
        *,
        workspace="default",
        config=None,
        client=Tracker,
        checkout=None,
        guard=None,
    ):
        self.root, self.state = Path(root).resolve(), Path(state).resolve()
        self.project, self.actor, self.config = project, actor, config
        self.workspace = workspace
        self.home = registry_path(workspace=workspace).parent / "integrations"
        self.vault = self.home / "accounts.enc"
        self.journal = self.state / "integrations" / "bindings.enc"
        self.client = client
        self.checkout, self.guard = checkout, guard

    def _cipher(self):
        key = self.home / "key"
        if not key.exists():
            require(not self.vault.exists() and not self.journal.exists(), "Integration key unavailable", 503)
            atomic(key, Fernet.generate_key())
        return Fernet(key.read_bytes())

    def _read(self, path, default):
        if not path.exists():
            return default
        try:
            result = json.loads(self._cipher().decrypt(path.read_bytes()))
        except (InvalidToken, ValueError):
            raise IntegrationError("Integration data unavailable", 503) from None
        require(result["scope"] == self._scope(path), "Integration scope mismatch", 403)
        return result["data"]

    def _scope(self, path):
        return "workspace" if path == self.vault else digest([str(self.root), str(self.state), self.project])

    def _save(self, path, data):
        raw = json.dumps({"scope": self._scope(path), "data": data}, separators=(",", ":")).encode()
        atomic(path, self._cipher().encrypt(raw))

    @contextmanager
    def records(self, *, write=False):
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.journal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(self.journal.parent.resolve() == self.journal.parent, "Unsafe state directory", 409)
        with locked_path(self.vault), locked_path(self.journal):
            accounts = self._read(self.vault, {})
            projects = self._read(self.journal, {})
            own = accounts.setdefault(self.actor, {})
            state = projects.setdefault(self.actor, blank())
            before = digest(own) if write else ""
            yield own, state
            if write:
                if digest(own) != before:
                    self._save(self.vault, accounts)
                self._save(self.journal, projects)

    def audit(self, state, action, **facts):
        state["audit"] = (state["audit"] + [dict(action=action, time=now(), actor=self.actor, **facts)])[-500:]

    def connect(self, body):
        provider = body.get("provider")
        require(provider in SITES, "Choose GitHub, GitLab, Linear or Jira")
        site = https_origin(
            (body.get("site") or SITES[provider]) if provider in {"gitlab", "jira"} else SITES[provider]
        )
        token = str(body.get("token") or "").strip()
        auth = str(body.get("auth") or "token")
        require(
            body.get("renew") is True
            or (token and len(token) < 16384 and token.isascii() and not any(x.isspace() for x in token)),
            "A valid provider grant is required",
        )
        account = dict(
            id=body.get("connection") or uid(),
            site=site,
            provider=provider,
            token=token,
            auth=auth,
            installation=str(body.get("installation") or ""),
            projects=[],
            status="connected",
            tenant=site,
            revision=1,
        )
        require(
            auth in {"token", "oauth"}
            or (provider == "github" and auth == "installation" and account["installation"].isdigit()),
            "Invalid provider authentication mode",
        )
        configure_grant(account, body)
        with self.client(account) as api:
            subject, name, resources = api.discover()
        caps = ["issues"]
        if provider in {"github", "gitlab"}:
            caps.extend(x for x in ("git_read", "git_write", "changes") if body.get(x) is True)
        caps.extend(x for x in ("comment", "close") if body.get(x) is True)
        account.update(subject=subject, identity=name, resources=resources, capabilities=caps)
        with self.records(write=True) as (accounts, state):
            if body.get("connection"):
                old = accounts.get(account["id"])
                check_revision(old, body)
                require(
                    all(old[k] == account[k] for k in ("subject", "site", "provider", "tenant")),
                    "Reconnection must use the same identity and instance",
                    409,
                )
                account.update(revision=old["revision"] + 1, projects=old["projects"])
            accounts[account["id"]] = account
            self.audit(state, "connect", connection=account["id"], revision=account["revision"])
        return public_account(account)

    def refresh_grants(self):
        if not self.vault.exists():
            return

        def expiring(a):
            return a["status"] == "connected" and a.get("grant") and a["expires"] < now() + 120

        with self.records() as (accounts, _):
            pending = [key for key, a in accounts.items() if expiring(a)]
        for key in pending:
            # Rotating refresh tokens are single-use. Serialize exchange with the durable vault update.
            with self.records(write=True) as (accounts, state):
                account = accounts.get(key)
                if not account or not expiring(account):
                    continue
                try:
                    renew(account)
                    self.audit(state, "renew", connection=key)
                except IntegrationError as exc:
                    if exc.status == 401:
                        account.update(status="revoked", revision=account["revision"] + 1)
                        self.purge(accounts, state)
                    self.audit(
                        state, "renew", connection=key, outcome="denied" if exc.status == 401 else "unavailable"
                    )

    def _binding(self, accounts, state, body):
        account = accounts.get(body.get("connection"))
        check_revision(account, body, "account_revision")
        require(account["status"] == "connected", "Reconnect the account", 403)
        source = resource(account, body.get("resource"))
        old = state["bindings"].get(body.get("id"))
        if body.get("id"):
            check_revision(old, body)
        filters = {
            k: str(v).strip()[:600]
            for k, v in (body.get("filters") or {}).items()
            if k in {"state", "label", "type", "project", "assignee", "jql"} and v
        }
        require(not filters.get("jql") or account["provider"] == "jira", "Only Jira supports JQL")
        mappings = {}
        for field in ("types", "labels"):
            m = body.get(field, {})
            require(isinstance(m, dict) and all(x in KINDS for x in m.values()), "Invalid type mapping")
            mappings[field] = {k.strip().casefold(): v for k, v in m.items() if k.strip()}
        require(
            not any(
                b["connection"] == account["id"]
                and b["resource"] == source["id"]
                and b["filters"] == filters
                and b is not old
                for b in state["bindings"].values()
            ),
            "This source is already bound",
            409,
        )
        binding = dict(
            id=old["id"] if old else uid(),
            revision=old["revision"] + 1 if old else 1,
            connection=account["id"],
            account_revision=account["revision"],
            resource=source["id"],
            name=source["name"],
            filters=filters,
            enabled=True,
            items={},
            cursor=0,
            history=body.get("history") is True,
            last_attempt=0,
            last_success=0,
            next_sync=0,
            status="loading",
            error="",
            **mappings,
        )
        if (
            old
            and old.get("hook_id")
            and old["resource"] == source["id"]
            and old["connection"] == account["id"]
            and not body.get("remove_hook")
        ):
            binding.update(hook_secret=old["hook_secret"], hook_id=old["hook_id"])
            if old.get("hook_signed"):
                binding["hook_signed"] = True
        if body.get("hook_secret"):
            secret = str(body["hook_secret"])
            require(len(secret) >= 24, "Use a unique webhook secret of at least 24 characters")
            if account["provider"] == "gitlab":
                # Existing bindings keep their original authentication until their token is rotated.
                binding["hook_signed"] = secret.startswith("whsec_")
                if binding["hook_signed"]:
                    signing_key(secret)
            binding.update(hook_secret=secret, hook_id=uid())
        return account, source, binding

    def _row(self, account, binding, raw):
        provider = account["provider"]
        # GitHub node/database IDs and GitLab issue IDs are instance-wide. Jira and Linear need tenant scope.
        key = digest([self.project, provider, account["site"], account["tenant"], "issue", raw["remote_id"]])
        prefix = binding["name"] + "#" if provider in ("github", "gitlab") else ""
        return {
            **raw,
            "key": key,
            "provider": provider,
            "qualified": prefix + raw["number"],
            "digest": digest(raw),
            "binding": binding["id"],
            "source": binding["name"],
        }

    def preview(self, body):
        with self.records() as (accounts, state):
            account, source, binding = self._binding(accounts, state, body)
        with self.client(account) as api:
            sample = list(
                islice(api.scan(source, history=binding["history"], jql=binding["filters"].get("jql", "")), 10)
            )
        rows = []
        for raw in sample:
            row = self._row(account, binding, raw)
            kind, reason = classify(row, binding)
            rows.append(
                {
                    "title": row["title"],
                    "qualified": row["qualified"],
                    "kind": kind,
                    "reason": reason,
                    "included": matches(row, binding["filters"])
                    and (binding["history"] or row["state"] == "open"),
                }
            )
        return {
            "sample": rows,
            "partial": True,
            "project": self.project,
            "identity": account["identity"],
            "resource": source["name"],
            "interval": INTERVAL,
        }

    def change(self, body):
        op = body["operation"]
        with self.records(write=True) as (accounts, state):
            bindings = state["bindings"]
            if op == "disconnect":
                account = accounts.get(body.get("connection"))
                check_revision(account, body)
                require(
                    sorted(body.get("projects", [])) == sorted(account["projects"]),
                    "Review affected projects before disconnecting",
                    409,
                )
                del accounts[account["id"]]
                self.purge(accounts, state)
                self.audit(state, op, connection=account["id"])
                return {"ok": True}
            if op == "bind":
                account, _, row = self._binding(accounts, state, body)
                bindings[row["id"]] = row
            else:
                row = bindings.get(body.get("id"))
                check_revision(row, body)
                if op == "remove":
                    del bindings[row["id"]]
                elif op in {"pause", "resume"}:
                    row.update(
                        enabled=op == "resume",
                        status="loading" if op == "resume" else "paused",
                        revision=row["revision"] + 1,
                        next_sync=0,
                    )
                else:
                    require(row["enabled"], "Source is paused", 409)
                    row["next_sync"] = 0
            self.purge(accounts, state)
            self.membership(accounts, state)
            self.audit(state, op, binding=row["id"], revision=row["revision"])
            return public_binding(row)

    def membership(self, accounts, state):
        used = {b["connection"] for b in list(state["bindings"].values()) + list(state["repositories"].values())}
        for key, account in accounts.items():
            projects = set(account["projects"])
            if key in used:
                projects.add(self.project)
            else:
                projects.discard(self.project)
            account["projects"] = sorted(projects)

    def purge(self, accounts, state):
        for field in ("bindings", "repositories"):
            for key, row in list(state[field].items()):
                if row["connection"] not in accounts:
                    del state[field][key]
        for row in state["bindings"].values():
            account = accounts[row["connection"]]
            if account["status"] != "connected" or row["account_revision"] != account["revision"]:
                row.update(items={}, cursor=0, status="denied" if account["status"] != "connected" else "loading")
        visible = {key for b in state["bindings"].values() for key in b["items"]}
        state["rules"] = {k: v for k, v in state["rules"].items() if k in visible}
        for key in list(state["links"]):
            if key not in visible:
                state["links"][key].pop("snapshot", None)
                state["links"][key].pop("reviewed", None)

    def rows(self, accounts, state):
        found = {}
        for binding in state["bindings"].values():
            account = accounts.get(binding["connection"])
            if (
                not account
                or account["revision"] != binding["account_revision"]
                or account["status"] != "connected"
            ):
                continue
            if binding["status"] == "denied":
                continue
            for key, item in binding["items"].items():
                if not matches(item, binding["filters"]):
                    continue
                link = state["links"].get(key, {})
                kind, reason = classify(item, binding, link.get("override"))
                row = {
                    **item,
                    "kind": kind,
                    "reason": reason,
                    "identity": account["identity"],
                    "observed": binding["last_success"],
                    "freshness": binding["status"],
                    "link": {
                        k: v
                        for k, v in link.items()
                        if k
                        in {
                            "feature_id",
                            "task_id",
                            "request_id",
                            "run_id",
                            "route",
                            "accepted",
                            "history",
                            "agent_id",
                            "source_revision",
                            "request_revision",
                        }
                    },
                }
                if rule := state["rules"].get(key):
                    from zf.runtime.integration_rules import confirmed_closure

                    if confirmed_closure(rule, binding, row, link):
                        row["link"]["closure_confirmed"] = True
                prior = found.get(key)
                if prior and (prior["revision"], prior["freshness"] == "current") >= (
                    row["revision"],
                    row["freshness"] == "current",
                ):
                    continue
                found[key] = row
        return found

    def view(self):
        if not self.vault.exists() and not configured(self.state):
            return self._view({}, blank())
        with self.records() as (accounts, state):
            return self._view(accounts, state)

    def _view(self, accounts, state):
        self.purge(accounts, state)
        visible = list(self.rows(accounts, state).values())
        if any(row["link"].get("request_id") or row["link"].get("task_id") for row in visible):
            from zf.runtime.integration_startup import pending_starts
            from zf.runtime.integration_tasks import DeliveryTasks, delivery_review_key

            index = DeliveryTasks(self.state)
            for row in visible:
                link = index.project(row["key"], row["link"])
                row["link"] = link
                review = state["links"].get(row["key"], {}).get("delivery_review")
                if (
                    review
                    and not link.get("scope_conflict")
                    and link.get("task_ids")
                    and len(link["task_ids"]) == link["verified_count"]
                    and review
                    == delivery_review_key(state["bindings"][row["binding"]], row, link, link["scope_version"])
                ):
                    link["delivery_reviewed"] = True
            pending = {row["key"]: state["links"][row["key"]] for row in visible
                       if row["link"].get("run_id") and not row["link"].get("task_ids")}
            starts = pending_starts(self, pending)
            for row in visible:
                if row["key"] in starts:
                    row["link"]["runtime_start"] = starts[row["key"]]
        identifiers = {(row["binding"], row["remote_id"]) for row in visible}
        items = []
        for row in visible:
            item = {k: v for k, v in row.items() if k not in {"description", "children"}}
            if row.get("children"):
                item["children"] = [child for child in row["children"] if (row["binding"], child) in identifiers]
                item["partial"] = len(item["children"]) != len(row["children"])
            if row["parent"] and (row["binding"], row["parent"]) not in identifiers:
                item["parent"] = ""
                item["partial"] = True
            items.append(item)
        return {
            "project": self.project,
            "interval": INTERVAL,
            "connections": [public_account(a) for a in accounts.values()],
            "bindings": [public_binding(b) for b in state["bindings"].values()],
            "items": items,
            "repositories": state["repositories"],
            "audit": state["audit"][-20:],
            "rules": [
                {k: rule[k] for k in ("key", "revision", "status", "label", "action")}
                for rule in state["rules"].values()
            ],
        }

    def owners(self):
        if not configured(self.state):
            return []
        with locked_path(self.vault), locked_path(self.journal):
            return list(self._read(self.journal, {}))

    def due(self):
        with self.records() as (accounts, state):
            cleanup = any(
                row["connection"] not in accounts
                for field in ("bindings", "repositories")
                for row in state[field].values()
            )
            due = [
                key
                for key, row in state["bindings"].items()
                if row["enabled"]
                and (account := accounts.get(row["connection"]))
                and account["status"] == "connected"
                and (row["next_sync"] <= now() or account["revision"] != row["account_revision"])
            ]
        # A workspace disconnect also retires paused sources in other registered projects.
        if cleanup:
            with self.records(write=True) as (accounts, state):
                self.purge(accounts, state)
        return due

    def sync(self, binding_id, *, force=False):
        # Lock the binding only across HTTP. Editing or disconnecting remains possible during a slow scan.
        with locked_path(self.journal.parent / ("scan-" + digest(binding_id))):
            self.refresh_grants()
            started = now()
            with self.records(write=True) as (accounts, state):
                self.purge(accounts, state)
                row = state["bindings"].get(binding_id)
                if not row or not row["enabled"]:
                    return
                account = accounts[row["connection"]]
                changed = account["revision"] != row["account_revision"]
                if account["status"] != "connected" or (not changed and not force and row["next_sync"] > started):
                    return
                if changed:
                    row.update(account_revision=account["revision"], cursor=0, items={}, last_success=0)
                row.update(
                    last_attempt=started, attempt=uid(), status="refreshing" if row["cursor"] else "loading"
                )
            error = None
            since = ""
            full = (
                not row["cursor"] or started - row.get("last_full", 0) >= 86400 or bool(row["filters"].get("jql"))
            )
            staged = {} if full else dict(row["items"])
            if not full:
                since = (
                    datetime.fromtimestamp(row["cursor"] - 120, timezone.utc).isoformat().replace("+00:00", "Z")
                )
            try:
                source = resource(account, row["resource"])
                with self.client(account) as api:
                    for raw in api.scan(
                        source,
                        since=since,
                        history=row["history"] or bool(row["cursor"]),
                        jql=row["filters"].get("jql", ""),
                    ):
                        item = self._row(account, row, raw)
                        key = item["key"]
                        prior = staged.get(key) or row["items"].get(key)
                        if not matches(item, row["filters"]):
                            staged.pop(key, None)
                            continue
                        if not prior and item["state"] == "closed" and not row["history"]:
                            continue
                        staged[key] = prior if prior and prior["revision"] > item["revision"] else item
            except IntegrationError as exc:
                error = exc
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                error = IntegrationError("Incomplete provider response", 503)
            with self.records(write=True) as (accounts, state):
                current = state["bindings"].get(binding_id)
                if (
                    not current
                    or current.get("attempt") != row["attempt"]
                    or current["revision"] != row["revision"]
                    or accounts.get(account["id"], {}).get("revision") != account["revision"]
                ):
                    return
                if error:
                    self.denied(accounts, state, current, error)
                else:
                    from zf.runtime.integration_rules import capture

                    capture(state, current, current["items"], staged)
                    current.update(
                        items=staged,
                        status="current",
                        last_success=now(),
                        cursor=started,
                        next_sync=now() + INTERVAL,
                        error="",
                        failures=0,
                    )
                    if full:
                        current["last_full"] = started
                    self.purge(accounts, state)
                self.audit(
                    state,
                    "sync",
                    binding=binding_id,
                    revision=row["revision"],
                    cursor=current["cursor"],
                    outcome=current["status"],
                    count=len(current["items"]),
                )

        if not error:
            from zf.runtime.integration_rules import run_pending

            run_pending(self)

    def denied(self, accounts, state, binding, error):
        denied = error.status in {401, 403, 404}
        attempts = binding.get("failures", 0) + 1
        delay = max(error.retry, min(30 * 2 ** min(attempts, 7), 3600))
        binding.update(
            status="denied" if denied else "stale", error=str(error), failures=attempts, next_sync=now() + delay
        )
        if denied:
            binding.update(items={}, cursor=0)
        if error.status == 401:
            account = accounts[binding["connection"]]
            account.update(status="revoked", revision=account["revision"] + 1)
            for b in state["bindings"].values():
                if b["connection"] == account["id"]:
                    b.update(items={}, cursor=0, status="denied", error=str(error))
        self.purge(accounts, state)

    def execute(self, body):
        op = body.get("operation")
        if op == "connect":
            return self.connect(body)
        if op in {
            "preview",
            "git-preview",
            "git-confirm",
            "git-status",
            "git-existing",
            "detail",
            "assign",
            "prepare",
            "associate",
            "comment",
            "rule",
            "review",
            "review-delivery",
        }:
            self.refresh_grants()
        if op == "preview":
            return self.preview(body)
        if op in {"bind", "remove", "pause", "resume", "refresh", "disconnect"}:
            return self.change(body)
        if op in {
            "git-catalog",
            "git-bind",
            "git-remove",
            "git-preview",
            "git-confirm",
            "git-status",
            "git-existing",
        }:
            from zf.runtime.managed_git import ManagedGit

            return ManagedGit(self).execute(body)
        if op in {
            "override",
            "assign",
            "link",
            "detail",
            "prepare",
            "associate",
            "comment",
            "rule",
            "review",
            "review-delivery",
        }:
            from zf.runtime.integration_delivery import delivery

            return delivery(self, body)
        raise IntegrationError("Unknown integration operation")
