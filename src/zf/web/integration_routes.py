"""Authenticated Settings and project integration surface, with host-owned polling."""

from __future__ import annotations

import hmac
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path
from threading import Event, Lock, Thread
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from zf.core.workspace import WorkspaceRegistry
from zf.integrations import gitlab_webhooks
from zf.integrations.controller.binding import managed_config
from zf.integrations.trackers import IntegrationError, require
from zf.runtime.project_integrations import ProjectIntegrations, configured, digest, now
from zf.web.chat_checkout import checkout_catalog, resolve_checkout

log = logging.getLogger(__name__)


def actor_for(request):
    claims = request.scope.get("zf.access")
    if claims is not None:
        if not claims.get("sub"):
            raise HTTPException(403, "Verified identity required")
        return "gateway-" + digest([claims["workspace_id"], claims["sub"]])
    # Standalone ZaoFu has one local operator. Never accept user-provided owner or audience IDs.
    return "local-operator"


@contextmanager
def checkout_guard(service, cwd):
    from zf.runtime.environment_usage import environment_mutation
    from zf.web.agent_runtime_db import transaction
    from zf.web.main_bot_checkpoints import _check_writers, _ensure_checkpoint_table

    try:
        with ExitStack() as locks:
            conn = locks.enter_context(transaction(service.state))
            _ensure_checkpoint_table(conn)
            row = {"project_id": service.project, "thread_id": ""}
            _check_writers(
                conn,
                service.state,
                service.root,
                row,
                cwd,
                checkout_catalog(service.root)["worktrees"],
                locks=locks,
            )
            locks.enter_context(environment_mutation(cwd))
            yield
    except (RuntimeError, TimeoutError):
        raise IntegrationError("The worktree is in use. Stop active writers before updating it.", 409) from None


class Poller:
    def __init__(self, resolve, scopes):
        self.resolve, self.scopes = resolve, scopes
        self.lock = Lock()
        self.clients = 0
        self.thread = None
        self.touched = set()

    def start(self):
        with self.lock:
            self.clients += 1
            if self.clients == 1:
                self.stopped, self.wakeup = Event(), Event()
                self.thread = Thread(
                    target=self._run, args=(self.stopped, self.wakeup), name="integration-poll", daemon=True
                )
                self.thread.start()

    def stop(self):
        with self.lock:
            self.clients -= 1
            if self.clients:
                return
            thread = self.thread
            self.thread = None
            self.stopped.set()
            self.wakeup.set()
        thread.join(timeout=3)

    def notify(self, pid):
        with self.lock:
            self.touched.add(pid)
            if self.thread:
                self.wakeup.set()

    def _run(self, stopped, wakeup):
        pending = {}
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="integration-scan") as pool:
            while not stopped.is_set():
                wakeup.clear()
                for key, future in list(pending.items()):
                    if future.done():
                        if future.exception():
                            log.warning(
                                "Project integration refresh failed (%s)", type(future.exception()).__name__
                            )
                        del pending[key]
                try:
                    with self.lock:
                        ids = self.touched.copy()
                    ids.update(self.scopes())
                except Exception:
                    log.warning("Integration registry unavailable")
                    ids = set()
                for pid in ids:
                    try:
                        for owner in self.resolve(pid, "").owners():
                            service = self.resolve(pid, owner)
                            for binding in service.due():
                                key = (pid, owner, binding)
                                if key not in pending and not stopped.is_set():
                                    pending[key] = pool.submit(service.sync, binding)
                    except Exception as exc:
                        log.warning("Cannot read project integration state (%s)", type(exc).__name__)
                wakeup.wait(2 if pending else 15)
            for future in pending.values():
                future.cancel()


def _gitlab_authenticated(request: Request, row: dict, raw: bytes) -> bool:
    def single(name: str) -> str:
        values = request.headers.getlist(name)
        return values[0] if len(values) == 1 else ""

    secret = row["hook_secret"]
    if not row.get("hook_signed"):
        return hmac.compare_digest(single("x-gitlab-token").encode(), secret.encode())
    return gitlab_webhooks.valid_signature(
        secret, raw, single("webhook-id"), single("webhook-timestamp"), single("webhook-signature")
    )


def register_integrations(app, resolve, auth_error, cookie, *, default_id, default_state, read_only):
    base = "/api/projects/{project_id}/integrations"
    cloud = managed_config()
    workspace = cloud.workspace if cloud else "default"

    def open_project(pid, actor):
        ctx = resolve(pid)
        if not ctx.config or not ctx.project_root:
            raise HTTPException(409, "Configure this project before connecting a source")
        if (ctx.project_root / ctx.config.project.state_dir).resolve() != ctx.state_dir.resolve():
            raise HTTPException(409, "Project state mismatch")
        return ProjectIntegrations(
            ctx.project_root,
            ctx.state_dir,
            default_id if pid == "default" else pid,
            actor,
            config=ctx.config,
            workspace=workspace,
            checkout=resolve_checkout,
            guard=checkout_guard,
        )

    def authorize(pid, request):
        if read_only or auth_error(
            "project-integrations",
            authorization=request.headers.get("authorization"),
            x_zf_web_token=request.headers.get("x-zf-web-token"),
            web_session_token=cookie(request),
        ):
            raise HTTPException(403, "Operator access required")
        if request.method == "POST" and not request.scope.get("zf.access"):
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host"):
                raise HTTPException(403, "Invalid origin")
        return open_project(pid, actor_for(request))

    def scopes():
        ids = {default_id} if default_id and configured(default_state) else set()
        for p in WorkspaceRegistry(workspace=workspace).list_projects():
            if p.state_dir_hint and configured(Path(p.state_dir_hint)):
                ids.add(p.project_id)
        return ids

    poller = Poller(open_project, scopes)
    app.state.integration_poller = poller
    if not read_only:
        app.router.add_event_handler("startup", poller.start)
        app.router.add_event_handler("shutdown", poller.stop)

    def response(fn):
        try:
            return JSONResponse(fn(), headers={"Cache-Control": "private, no-store"})
        except IntegrationError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        except (KeyError, TypeError, ValueError, AttributeError, OSError):
            raise HTTPException(422, "Invalid integration request or provider response") from None

    @app.get(base)
    def view(project_id: str, request: Request):
        service = authorize(project_id, request)
        return response(service.view)

    @app.post(base)
    async def action(project_id: str, request: Request):
        service = await run_in_threadpool(authorize, project_id, request)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "JSON required")
        raw = await request.body()
        if len(raw) > 65536:
            raise HTTPException(413, "Request too large")
        try:
            body = json.loads(raw)
        except ValueError:
            raise HTTPException(422, "Invalid JSON") from None
        if not isinstance(body, dict):
            raise HTTPException(422, "Object required")
        result = await run_in_threadpool(response, lambda: service.execute(body))
        if body.get("operation") in {"connect", "bind", "resume", "refresh", "disconnect"}:
            poller.notify(service.project)
        return result

    @app.post(base + "/hooks/{hook_id}")
    async def hook(project_id: str, hook_id: str, request: Request):
        if read_only or len(hook_id) != 32:
            raise HTTPException(403, "Webhook unavailable")
        raw = await request.body()
        if len(raw) > 1024 * 1024:
            raise HTTPException(413, "Delivery too large")

        def receive():
            for owner in open_project(project_id, "").owners():
                service = open_project(project_id, owner)
                with service.records(write=True) as (accounts, state):
                    for row in state["bindings"].values():
                        if row.get("hook_id") != hook_id or not row["enabled"]:
                            continue
                        account = accounts.get(row["connection"])
                        require(account and account["status"] == "connected", "Webhook unavailable", 403)
                        signature = hmac.new(row["hook_secret"].encode(), raw, sha256).hexdigest()
                        headers = request.headers
                        provider = account["provider"]
                        if provider == "github":
                            valid = hmac.compare_digest(
                                headers.get("x-hub-signature-256", ""), "sha256=" + signature
                            )
                        elif provider == "gitlab":
                            valid = _gitlab_authenticated(request, row, raw)
                        elif provider == "linear":
                            valid = hmac.compare_digest(headers.get("linear-signature", ""), signature)
                        else:
                            valid = hmac.compare_digest(headers.get("x-hub-signature", ""), "sha256=" + signature)
                        require(valid, "Invalid webhook", 403)
                        payload = json.loads(raw)
                        if provider == "github":
                            target = payload["repository"]["id"]
                            if account["auth"] == "installation":
                                require(
                                    str(payload["installation"]["id"]) == account["installation"],
                                    "Wrong installation",
                                    403,
                                )
                        elif provider == "gitlab":
                            target = payload["project"]["id"]
                            gitlab_webhooks.verify_origin(
                                headers.getlist("x-gitlab-instance"), account["site"], row["name"], payload["project"]
                            )
                        elif provider == "linear":
                            target = payload["data"]["teamId"]
                            require(payload["organizationId"] == account["tenant"], "Wrong organization", 403)
                        else:
                            target = payload["issue"]["fields"]["project"]["id"]
                            require(
                                https_origin_header(payload["issue"]["self"]) == account["site"],
                                "Wrong site",
                                403,
                            )
                        require(str(target) == row["resource"], "Wrong source", 403)
                        receipt = digest([hook_id, signature])
                        if receipt not in state["hooks"]:
                            state["hooks"][receipt] = now()
                            state["hooks"] = dict(list(state["hooks"].items())[-2000:])
                            row["next_sync"] = 0
                            service.audit(state, "hook", receipt=receipt)
                        return {"receipt": receipt}
            raise IntegrationError("Webhook unavailable", 403)

        result = await run_in_threadpool(response, receive)
        poller.notify(project_id)
        return result


def https_origin_header(value):
    url = urlsplit(value)
    return f"{url.scheme}://{url.netloc}"
