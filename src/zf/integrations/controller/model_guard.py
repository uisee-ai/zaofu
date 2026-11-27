"""Pod-local CPA inference endpoint. Only this container mounts the upstream key."""

import json
import os
import sqlite3
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import UUID

import httpx2
from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, StreamingResponse

from zf.integrations.controller import model_receipts
from zf.integrations.controller.cpa_client import KEY_FILE, read_key
from zf.integrations.controller.workspace_transport import WorkspaceTransport


def authorize(client, model, grant):
    config = SimpleNamespace(
        endpoint=os.environ["ZF_CONTROLLER_URL"],
        issuer=os.environ["ZF_CONTROLLER_ISSUER"],
    )
    credentials = {
        "client_id": os.environ["ZF_CONTROLLER_CLIENT_ID"],
        "client_secret": os.environ["ZF_CONTROLLER_CLIENT_SECRET"],
    }
    with WorkspaceTransport(config, credentials) as transport:
        reply = transport.request(
            "POST",
            "/internal/v1/me/cpa-inference/authorize",
            {"client": client, "model": model, "reservation_id": grant},
        )
        return reply == {"authorized": True, "model": model, "client": client}


def create_app(
    *,
    check=authorize,
    upstream_transport=None,
    key_file=KEY_FILE,
    receipt_db=model_receipts.DATABASE,
):
    @asynccontextmanager
    async def lifespan(app):
        async with httpx2.AsyncClient(
            follow_redirects=False,
            transport=upstream_transport,
            timeout=httpx2.Timeout(300, connect=8),
        ) as upstream:
            app.state.upstream = upstream
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.api_route("/{client}/{path:path}", methods=["POST", "GET"])
    async def inference(client: str, path: str, request: Request):
        is_codex = client == "codex"
        if client not in ("codex", "claude") or not path.startswith("v1/"):
            return JSONResponse({"error": "unsupported_inference_route"}, 404)
        target = os.environ.get(
            "ZF_CPA_CODEX_URL" if is_codex else "ZF_CPA_CLAUDE_URL", ""
        )
        if not target:
            return JSONResponse({"error": "cpa_inference_endpoint_missing"}, 503)
        url = target.rstrip("/") + "/" + (path[3:] if is_codex else path)
        payload = None
        grant = None
        if request.method == "GET":
            if path != "v1/models":
                return JSONResponse({"error": "unsupported_inference_route"}, 404)
        else:
            supported = (
                {"v1/responses", "v1/responses/compact"}
                if is_codex
                else {"v1/messages", "v1/messages/count_tokens"}
            )
            if path not in supported:
                return JSONResponse({"error": "unsupported_inference_route"}, 404)
            token = request.headers.get("authorization", "").removeprefix(
                "Bearer "
            ) or request.headers.get("x-api-key", "")
            try:
                grant = str(UUID(token))
            except ValueError:
                return JSONResponse({"error": "model_grant_required"}, 403)
            data = bytearray()
            async for chunk in request.stream():
                if len(data) + len(chunk) > 32 * 1024 * 1024:
                    return JSONResponse({"error": "request_too_large"}, 413)
                data.extend(chunk)
            try:
                payload = json.loads(data)
                model = payload["model"]
                if not isinstance(model, str) or not model or len(model) > 160:
                    raise ValueError
            except (ValueError, KeyError, TypeError, RecursionError):
                return JSONResponse({"error": "exact_model_required"}, 422)
            try:
                ok = await run_in_threadpool(
                    check, "codex" if is_codex else "claude-code", model, grant
                )
            except httpx2.HTTPStatusError as exc:
                return JSONResponse(
                    {"error": "model_not_allowed"},
                    403 if exc.response.status_code < 500 else 503,
                )
            except (OSError, ValueError, httpx2.HTTPError):
                return JSONResponse({"error": "model_authorization_unavailable"}, 503)
            if not ok:
                return JSONResponse({"error": "model_not_allowed"}, 403)
        try:
            key = read_key(key_file)
            headers = {
                k: v
                for k, v in request.headers.items()
                if k
                in (
                    "accept",
                    "anthropic-version",
                    "anthropic-beta",
                    "openai-beta",
                    "user-agent",
                )
            }
            headers["authorization"] = "Bearer " + key
            # Prefer uncompressed streams and preserve upstream request IDs for accounting.
            headers["accept-encoding"] = "identity"
            if not is_codex:
                headers["x-api-key"] = key
            if grant:
                await run_in_threadpool(model_receipts.begin_request, receipt_db, grant)
            upstream = app.state.upstream
            params = (
                {"beta": "true"}
                if not is_codex and request.query_params.get("beta") == "true"
                else {}
            )
            req = upstream.build_request(
                request.method, url, headers=headers, params=params, json=payload
            )
            response = await upstream.send(req, stream=True)
        except (OSError, ValueError, sqlite3.Error, httpx2.HTTPError):
            return JSONResponse({"error": "cpa_inference_unavailable"}, 503)
        if grant and response.is_success:
            upstream_id = response.headers.get(
                "openai-request-id" if is_codex else "request-id"
            ) or response.headers.get("x-request-id")
            try:
                await run_in_threadpool(
                    model_receipts.observe_response, receipt_db, grant, upstream_id
                )
            except sqlite3.Error:
                pass  # The upstream call occurred. An absent request ID keeps the receipt pending.
        if response.is_redirect:
            await response.aclose()
            return JSONResponse({"error": "cpa_inference_redirect_refused"}, 502)
        headers = {
            k: v
            for k, v in response.headers.items()
            if k
            in (
                "content-type",
                "content-encoding",
                "request-id",
                "x-request-id",
                "retry-after",
                "openai-request-id",
            )
        }

        async def chunks():
            try:
                async for chunk in response.aiter_raw():
                    yield chunk
            finally:
                await response.aclose()

        return StreamingResponse(
            chunks(), status_code=response.status_code, headers=headers
        )

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        create_app(),
        host="127.0.0.1",
        port=16837,
        access_log=False,
        log_level="warning",
    )
