"""Bound, reviewable Git operations for one project checkout and one remote ref."""

from __future__ import annotations

import base64
import os
import re
import shlex
import subprocess
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from zf.core.state.locks import FileLock, locked_path
from zf.integrations.controller.binding import ManagedDenied, project_directory
from zf.integrations.trackers import IntegrationError, require
from zf.runtime.project_integrations import check_revision, now, resource, uid


def run(cwd, *args, env=None, check=True):
    clean = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "SSH_AUTH_SOCK", "LANG", "TMPDIR"}}
    clean.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C", GIT_ALLOW_PROTOCOL="https:ssh")
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), *args],
            env={**clean, **(env or {})},
            capture_output=True,
            text=True,
            errors="replace",
            timeout=90,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise IntegrationError(
            "Git unavailable or timed out. Check the actual branch before retry.", 503
        ) from None
    if check and result.returncode:
        # Git stderr may contain credentials or untrusted remote output.
        raise IntegrationError("Git refused this operation. Check access, branch rules and local changes.", 409)
    return result


def git(cwd, *args):
    return run(cwd, *args).stdout.strip()


def endpoint(value):
    """Return only safe, supported addresses. Never display raw local remote URLs."""
    match = re.fullmatch(r"git@([a-zA-Z0-9.-]+):(.+)", value)
    url = urlsplit("ssh://git@" + match[1] + "/" + match[2] if match else value)
    require(
        not any(c.isspace() for c in value)
        and url.scheme in {"https", "ssh"}
        and url.hostname
        and url.password is None
        and ((url.scheme == "ssh" and url.username == "git") or (url.scheme == "https" and url.username is None))
        and not url.query
        and not url.fragment,
        "Choose a credential-free HTTPS or verified SSH remote",
    )
    path = url.path.strip("/").removesuffix(".git")
    require(
        re.fullmatch(r"[\w.-]+(?:/[\w.-]+)+", path) and all(p not in {".", ".."} for p in path.split("/")),
        "Invalid repository path",
    )
    return url.scheme, url.hostname, url.port or (22 if url.scheme == "ssh" else 443), path


def ssh_keys():
    if not os.environ.get("SSH_AUTH_SOCK"):
        return {}
    try:
        result = subprocess.run(["ssh-add", "-L"], capture_output=True, timeout=5, text=True, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    keys = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0].startswith(("ssh-", "ecdsa-", "sk-")):
            continue
        raw = base64.b64decode(parts[1], validate=True)
        fingerprint = base64.b64encode(sha256(raw).digest()).decode().rstrip("=")
        keys["SHA256:" + fingerprint] = " ".join(parts[:2])
    return keys


def effective(cwd, alias, direction):
    require(isinstance(alias, str) and re.fullmatch(r"[a-zA-Z0-9][\w./-]*", alias), "Invalid remote alias")
    flag = ("--push",) if direction == "push" else ()
    urls = git(cwd, "remote", "get-url", *flag, "--all", alias).splitlines()
    require(len(urls) == 1, "Choose a remote with one verified destination", 409)
    return urls[0]


def verified_endpoint(account, repo, url):
    scheme, host, port, path = endpoint(url)
    site = urlsplit(account["site"])
    require(
        path == repo["name"] and host == site.hostname, "Remote does not match the authorized repository", 409
    )
    if scheme == "https":
        require(port == (site.port or 443), "Unverified HTTPS port", 409)
    else:
        require(
            endpoint(repo["ssh"]) == (scheme, host, port, path), "SSH remote does not match the provider", 409
        )
    return scheme


@contextmanager
def transport(account, binding):
    # Credentials are scoped to the child invocation, never saved in remote URLs or Git config.
    with tempfile.TemporaryDirectory(prefix="zf-git-auth-") as temp:
        folder = Path(temp)
        env = {
            "GIT_CONFIG_COUNT": "3",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
            "GIT_CONFIG_KEY_1": "http.followRedirects",
            "GIT_CONFIG_VALUE_1": "false",
            "GIT_CONFIG_KEY_2": "http.sslVerify",
            "GIT_CONFIG_VALUE_2": "true",
        }
        if binding["transport"] == "ssh":
            public = ssh_keys().get(binding["fingerprint"])
            require(public, "Select an available SSH agent key", 409)
            identity = folder / "identity.pub"
            identity.write_text(public + "\n")
            env["GIT_SSH_COMMAND"] = (
                "ssh -F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes "
                "-o StrictHostKeyChecking=yes -o ForwardAgent=no -i " + shlex.quote(str(identity))
            )
        else:
            # Git supplies protocol, host and path on stdin. Never export the grant to Git or its hooks.
            user = "x-access-token" if account["provider"] == "github" else "oauth2"
            url = urlsplit(binding["url"])
            grant = folder / "grant"
            grant.write_text(account["token"] + "\n")
            grant.chmod(0o600)
            helper = folder / "credential"
            helper.write_text(
                "#!/bin/sh\n"
                'test "$1" = get || exit 0\n'
                'while IFS="=" read -r field value && test -n "$field"; do\n'
                '  case "$field" in protocol) protocol=$value;; host) host=$value;; path) path=$value;; esac\n'
                "done\n"
                'test "$protocol" = https && '
                f'test "$host" = {shlex.quote(url.netloc)} && '
                f'test "$path" = {shlex.quote(url.path.lstrip("/"))} || exit 1\n'
                f'printf "username={user}\\npassword="\ncat {shlex.quote(str(grant))}\n'
            )
            helper.chmod(0o700)
            env.update(
                GIT_ASKPASS="/bin/false",
                GIT_CONFIG_COUNT="6",
                GIT_CONFIG_KEY_3="credential.useHttpPath",
                GIT_CONFIG_VALUE_3="true",
                GIT_CONFIG_KEY_4="credential.helper",
                GIT_CONFIG_VALUE_4=str(helper),
                GIT_CONFIG_KEY_5="http.extraHeader",
                GIT_CONFIG_VALUE_5="",
            )
        yield env


@contextmanager
def reviewed_push(cwd, plan, env):
    """Check the server-advertised ref inside Git's non-forced push, then chain the local hook."""
    original = (cwd / git(cwd, "rev-parse", "--git-path", "hooks/pre-push")).resolve()
    with tempfile.TemporaryDirectory(prefix="zf-review-ref-") as temp:
        hook = Path(temp) / "pre-push"
        expected = plan["remote"] or "0" * len(plan["head"])
        hook.write_text(
            "#!/bin/sh\n"
            "read -r local_name local_id remote_name remote_id || exit 1\n"
            "if read -r extra; then exit 1; fi\n"
            f'test "$local_id" = {shlex.quote(plan["head"])} && '
            f'test "$remote_name" = {shlex.quote("refs/heads/" + plan["target"])} && '
            f'test "$remote_id" = {shlex.quote(expected)} || exit 1\n'
            f"original={shlex.quote(str(original))}\n"
            'if test -x "$original"; then\n'
            '  printf "%s %s %s %s\\n" "$local_name" "$local_id" "$remote_name" "$remote_id" | '
            '  env GIT_CONFIG_COUNT=0 "$original" "$@"\n'
            "fi\n"
        )
        hook.chmod(0o700)
        count = int(env["GIT_CONFIG_COUNT"])
        yield {
            **env,
            "GIT_CONFIG_COUNT": str(count + 1),
            f"GIT_CONFIG_KEY_{count}": "core.hooksPath",
            f"GIT_CONFIG_VALUE_{count}": temp,
        }


def ensure_clean(cwd):
    require(
        not git(cwd, "status", "--porcelain", "--untracked-files=normal"),
        "Commit or move local changes before Pull",
        409,
    )
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "index.lock"):
        path = git(cwd, "rev-parse", "--git-path", name)
        require(not (cwd / path).exists(), "Another Git operation is in progress", 409)


def check_branch(cwd, branch):
    require(
        isinstance(branch, str)
        and branch
        and not branch.startswith("-")
        and git(cwd, "check-ref-format", "--branch", branch) == branch,
        "Invalid branch",
    )


def tip(cwd, url, ref, env):
    # Refuse local rewrites even if a raw alias looked like the verified endpoint.
    require(git(cwd, "ls-remote", "--get-url", url) == url, "Git would rewrite the verified endpoint", 409)
    rows = run(cwd, "ls-remote", "--heads", url, ref, env=env).stdout.splitlines()
    return next((line.split()[0] for line in rows if line.split()[-1] == ref), "")


def git_policy(config):
    return getattr(getattr(getattr(config, "runtime", None), "git", None), "remote_policy", "local")


class ManagedGit:
    def __init__(self, service):
        self.service = service
        self.root = service.root

    def catalog(self, accounts):
        aliases = []
        result = run(self.root, "remote", check=False)
        for name in result.stdout.splitlines():
            for direction in ("pull", "push"):
                matches = []
                try:
                    url = effective(self.root, name, direction)
                    scheme, host, _, path = endpoint(url)
                    for account in accounts.values():
                        if account["provider"] not in {"github", "gitlab"}:
                            continue
                        for repo in account["resources"]:
                            if repo["name"] != path:
                                continue
                            try:
                                verified_endpoint(account, repo, url)
                            except IntegrationError:
                                continue
                            matches.append({"connection": account["id"], "resource": repo["id"]})
                    aliases.append(
                        {
                            "alias": name,
                            "direction": direction,
                            "host": host,
                            "path": path,
                            "transport": scheme,
                            "matches": matches,
                        }
                    )
                except (ValueError, IndexError):
                    aliases.append({"alias": name, "direction": direction, "matches": [], "blocked": True})
        return {"remotes": aliases, "keys": list(ssh_keys()), "policy": git_policy(self.service.config)}

    def bind(self, body, accounts, state):
        direction = body.get("direction")
        require(direction in {"pull", "push"}, "Choose Pull or Push")
        bindings = state["repositories"]
        require(
            body.get("revision", 0) == bindings.get(direction, {}).get("revision", 0),
            "Repository binding changed",
            409,
        )
        if body["operation"] == "git-remove":
            bindings.pop(direction, None)
        else:
            account = accounts.get(body["connection"])
            check_revision(account, body, "account_revision")
            repo = resource(account, body["resource"])
            require(
                account["provider"] in {"github", "gitlab"} and account["status"] == "connected",
                "Reconnect this Git provider",
                403,
            )
            require(
                ("git_write" if direction == "push" else "git_read") in account["capabilities"],
                "Enable Git access in Settings before binding a repository",
                403,
            )
            url = effective(self.root, body["alias"], direction)
            scheme = verified_endpoint(account, repo, url)
            key = body.get("fingerprint", "")
            if scheme == "ssh":
                require(key in ssh_keys(), "Select an available SSH identity", 409)
            branch = body.get("branch", "")
            if branch:
                check_branch(self.root, branch)
            bindings[direction] = {
                "connection": account["id"],
                "resource": repo["id"],
                "alias": body["alias"],
                "url": url,
                "branch": branch,
                "transport": scheme,
                "fingerprint": key,
                "revision": uid(),
                "name": repo["name"],
            }
        self.service.membership(accounts, state)
        self.service.audit(state, body["operation"], direction=direction)
        return bindings

    def destination(self, name):
        require(re.fullmatch(r"[a-zA-Z0-9][\w.-]{0,119}", name), "Select a sibling directory")
        destination = self.root.parent / name
        require(not destination.is_symlink(), "Select a real directory", 409)
        try:
            project_directory(destination, self.service.workspace)
        except ManagedDenied:
            raise IntegrationError("Destination is outside the authorized project directory", 403) from None
        return destination

    def existing(self, body, accounts):
        account = accounts.get(body["connection"])
        check_revision(account, body, "account_revision")
        require(
            account["status"] == "connected" and "git_read" in account["capabilities"],
            "Git read access required",
            403,
        )
        repo = resource(account, body["resource"])
        cwd = self.destination(body["directory"])
        require(
            (cwd / ".git").exists() and git(cwd, "rev-parse", "--show-toplevel") == str(cwd),
            "Choose an existing repository root",
            409,
        )
        for alias in git(cwd, "remote").splitlines():
            try:
                verified_endpoint(account, repo, effective(cwd, alias, "pull"))
            except (ValueError, IndexError):
                continue
            with self.service.client(account) as api:
                api.verify_git(repo, False)
            return {"destination": str(cwd), "resource": repo["id"], "alias": alias}
        raise IntegrationError("This directory does not match the authorized repository", 409)

    def _plan(self, body, accounts, state):
        s = self.service
        direction = body["direction"]
        require(direction in {"pull", "push", "clone"}, "Unsupported Git action")
        clone = direction == "clone"
        if clone:
            account = accounts.get(body["connection"])
            check_revision(account, body, "account_revision")
            repo = resource(account, body["resource"])
            url = repo["ssh"] if body.get("transport") == "ssh" else account["site"] + "/" + repo["name"] + ".git"
            scheme = verified_endpoint(account, repo, url)
            binding = {
                "connection": account["id"],
                "resource": repo["id"],
                "url": url,
                "transport": scheme,
                "fingerprint": body.get("fingerprint", ""),
                "branch": repo["branch"],
                "revision": 0,
            }
            destination = self.destination(body["directory"])
            require(
                not destination.exists() and not destination.is_symlink(),
                "Open the existing directory instead",
                409,
            )
            cwd, branch, head = self.root, "", ""
        else:
            binding = state["repositories"].get(direction)
            if direction == "push" and not binding and git_policy(s.config) == "required":
                raise IntegrationError("Publication required. Authorize a Push destination in Settings.", 409)
            require(binding, "Choose the repository in Settings first", 409)
            account = accounts.get(binding["connection"])
            require(account, "Connection removed", 403)
            repo = resource(account, binding["resource"])
            require(body.get("checkout"), "Select the current worktree")
            cwd = s.checkout(self.root, body["checkout"])
            branch = git(cwd, "symbolic-ref", "--short", "HEAD")
            head = git(cwd, "rev-parse", "HEAD")
            url = effective(cwd, binding["alias"], direction)
            require(url == binding["url"], "The remote changed. Rebind in Settings.", 409)
            verified_endpoint(account, repo, url)
            if direction == "pull":
                ensure_clean(cwd)
        require(
            account["provider"] in {"github", "gitlab"} and account["status"] == "connected",
            "Git connection unavailable",
            403,
        )
        write = direction == "push"
        need = "git_write" if write else "git_read"
        require(
            need in account["capabilities"] and repo.get("write" if write else "read") is not False,
            "Authorize Git " + ("write" if write else "read") + " access in Settings",
            403,
        )
        require(not write or git_policy(s.config) != "local_only", "Project policy blocks external pushes", 403)
        if "permissions" in account:
            access = account["permissions"].get("contents")
            require(
                access == "write" or (not write and access == "read"),
                "GitHub App Contents permission required",
                403,
            )
        public_key = ""
        if binding["transport"] == "ssh":
            public_key = ssh_keys().get(binding["fingerprint"])
            require(public_key, "Select an available SSH agent key", 409)
        with s.client(account) as api:
            verified_endpoint(account, api.verify_git(repo, write, public_key), url)
        target = body.get("branch") or binding["branch"] or branch
        check_branch(cwd, target)
        ref = "refs/heads/" + target
        with transport(account, binding) as env:
            remote = tip(cwd, url, ref, env)
            require(remote or write, "Remote branch does not exist", 409)
            ahead = behind = 0
            if not clone and remote:
                if run(cwd, "cat-file", "-e", remote + "^{commit}", check=False).returncode:
                    run(
                        cwd,
                        "fetch",
                        "--no-write-fetch-head",
                        "--no-tags",
                        "--no-recurse-submodules",
                        url,
                        ref,
                        env=env,
                    )
                counts = git(cwd, "rev-list", "--left-right", "--count", head + "..." + remote)
                ahead, behind = map(int, counts.split())
                require(not (ahead and behind), "Branches diverged. Review the differences first.", 409)
                require(not write or not behind, "Remote is ahead. Pull and review first.", 409)
            commits = []
            if not clone:
                revisions = remote + ".." + head if write and remote else head if write else head + ".." + remote
                commits = git(cwd, "log", "--format=%h %s", "-20", revisions).splitlines()
        return (
            {
                "direction": direction,
                "actor": s.actor,
                "project": s.project,
                "provider": account["provider"],
                "connection": account["id"],
                "identity": account["identity"],
                "account_revision": account["revision"],
                "resource": repo["id"],
                "name": repo["name"],
                "transport": binding["transport"],
                "credential_epoch": account.get("credential_epoch", 0),
                "binding_revision": binding["revision"],
                "checkout": body.get("checkout", ""),
                "location": str(cwd),
                "branch": branch,
                "head": head,
                "target": target,
                "remote": remote,
                "ahead": ahead,
                "behind": behind,
                "commits": commits,
                "url": repo["url"],
                "destination": str(destination) if clone else "",
                "new_branch": not remote,
                "policy": git_policy(s.config),
            },
            account,
            binding,
        )

    def apply(self, plan, account, binding):
        cwd = Path(plan["location"])
        url, action = binding["url"], plan["direction"]
        ref = "refs/heads/" + plan["target"]
        with transport(account, binding) as env:
            if action == "clone":
                target = Path(plan["destination"])
                target.mkdir(mode=0o700)
                run(
                    cwd,
                    "clone",
                    "--single-branch",
                    "--no-recurse-submodules",
                    "--branch",
                    plan["target"],
                    "--",
                    url,
                    str(target),
                    env=env,
                )
                return git(target, "rev-parse", "HEAD")
            require(
                git(cwd, "rev-parse", "HEAD") == plan["head"]
                and git(cwd, "symbolic-ref", "--short", "HEAD") == plan["branch"],
                "Checkout changed. Preview again.",
                409,
            )
            if action == "pull":
                with self.service.guard(self.service, cwd):
                    ensure_clean(cwd)
                    require(git(cwd, "rev-parse", "HEAD") == plan["head"], "HEAD changed", 409)
                    if plan["behind"]:
                        run(cwd, "merge", "--ff-only", "--no-autostash", plan["remote"])
                    return git(cwd, "rev-parse", "HEAD")
            require(
                not run(cwd, "config", "--get-regexp", r"^url\..*\.pushinsteadof$", check=False).stdout,
                "Resolve Git push URL rewrites before publication",
                409,
            )
            if plan["head"] == plan["remote"]:
                return plan["head"]
            with reviewed_push(cwd, plan, env) as checked:
                run(
                    cwd,
                    "push",
                    "--porcelain",
                    "--no-follow-tags",
                    "--recurse-submodules=no",
                    url,
                    plan["head"] + ":" + ref,
                    env=checked,
                )
            return tip(cwd, url, ref, env)

    def reconcile(self, receipt, accounts, state):
        """Observe an uncertain operation without fetching, merging, cloning or pushing again."""
        receipt["outcome"] = "review"
        action = receipt["direction"]
        account = accounts.get(receipt["connection"])
        if not account or account["revision"] != receipt["account_revision"] or account["status"] != "connected":
            return
        try:
            if action == "clone":
                cwd = Path(receipt["destination"])
                require(not cwd.is_symlink() and (cwd / ".git").is_dir(), "Check the clone destination")
                repo = resource(account, receipt["resource"])
                verified_endpoint(account, repo, effective(cwd, "origin", "pull"))
            else:
                binding = state["repositories"].get(action)
                require(binding and binding["revision"] == receipt["binding_revision"], "Repository changed")
                cwd = self.service.checkout(self.root, receipt["checkout"])
                require(str(cwd) == receipt["location"], "Checkout changed")
            if action == "push":
                url = effective(cwd, binding["alias"], action)
                require(url == binding["url"], "Remote changed")
                verified_endpoint(account, resource(account, receipt["resource"]), url)
                with transport(account, binding) as env:
                    actual = tip(cwd, url, "refs/heads/" + receipt["target"], env)
            else:
                require(
                    git(cwd, "symbolic-ref", "--short", "HEAD") == (receipt["branch"] or receipt["target"]),
                    "Branch changed",
                )
                actual = git(cwd, "rev-parse", "HEAD")
            receipt["after"] = actual
            if actual == receipt["expected"]:
                receipt["outcome"] = "completed"
                receipt.pop("reason", None)
            self.service.audit(
                state,
                "git-reconciled",
                operation_id=receipt["operation_id"],
                after=actual,
                outcome=receipt["outcome"],
            )
        except (OSError, ValueError, KeyError):
            return

    def execute(self, body):
        s = self.service
        op = body["operation"]
        if op in {"git-bind", "git-remove", "git-catalog"}:
            with s.records(write=op != "git-catalog") as (accounts, state):
                if op == "git-catalog":
                    return self.catalog(accounts)
                return self.bind(body, accounts, state)
        # Share both the checkout selector and fetch lock with the rest of the host.
        with FileLock(s.state / "chat-worktrees.lock"), locked_path(s.state / "locks" / "git-fetch.lock"):
            if op in {"git-preview", "git-status", "git-existing"}:
                with s.records() as (accounts, state):
                    snapshot = (accounts, state)
                if op == "git-existing":
                    return self.existing(body, accounts)
                plan, _, _ = self._plan(body, *snapshot)
                if op == "git-status":
                    return plan
                preview = {
                    k: body[k]
                    for k in (
                        "checkout",
                        "direction",
                        "resource",
                        "branch",
                        "directory",
                        "transport",
                        "connection",
                        "account_revision",
                        "fingerprint",
                    )
                    if k in body
                }
                operation = uid()
                with s.records(write=True) as (_, state):
                    state["previews"] = {k: v for k, v in state["previews"].items() if v["expires"] > now()}
                    state["previews"][operation] = {"expires": now() + 300, "args": preview, "plan": plan}
                return {**plan, "operation_id": operation}
            operation = body["operation_id"]
            require(body.get("confirmed") is True, "Confirm this Git operation", 409)
            with s.records(write=True) as (accounts, state):
                existing = state["operations"].get(operation)
                if existing:
                    if existing["outcome"] in {"running", "review"}:
                        self.reconcile(existing, accounts, state)
                    return existing
                preview = state["previews"].pop(operation, None)
                require(preview and preview["expires"] >= now(), "Preview expired. Review again.", 409)
                plan = preview["plan"]
                require(body.get("checkout", "") == plan["checkout"], "Select the reviewed checkout again", 409)
                require(
                    not plan["new_branch"] or body.get("create_branch") is True,
                    "Confirm creation of this remote branch",
                    409,
                )
                receipt = {
                    k: plan[k]
                    for k in (
                        "direction",
                        "project",
                        "actor",
                        "connection",
                        "resource",
                        "branch",
                        "target",
                        "head",
                        "remote",
                        "destination",
                        "location",
                        "checkout",
                        "binding_revision",
                        "account_revision",
                    )
                }
                expected = (
                    plan["head"]
                    if plan["direction"] == "push" or (plan["direction"] == "pull" and not plan["behind"])
                    else plan["remote"]
                )
                receipt.update(operation_id=operation, outcome="running", expected=expected, time=now())
                state["operations"] = dict(list(state["operations"].items())[-499:])
                state["operations"][operation] = receipt
            with s.records(write=True) as (accounts, state):
                receipt = state["operations"][operation]
                try:
                    current, account, binding = self._plan(preview["args"], accounts, state)
                    require(current == plan, "The branch, identity or binding changed. Preview again.", 409)
                    actual = self.apply(plan, account, binding)
                    receipt.update(after=actual, outcome="completed" if expected == actual else "review")
                except (ValueError, OSError) as exc:
                    receipt.update(
                        outcome="review" if getattr(exc, "status", 0) == 503 else "blocked",
                        reason=str(exc) if isinstance(exc, IntegrationError) else "Checkout unavailable",
                    )
                s.audit(
                    state,
                    "git-" + plan["direction"],
                    operation_id=operation,
                    outcome=receipt["outcome"],
                    connection=plan["connection"],
                    resource=plan["resource"],
                    target=plan["target"],
                    before=plan["remote"] if plan["direction"] == "push" else plan["head"],
                    after=receipt.get("after", ""),
                )
                return receipt
