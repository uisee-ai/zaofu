"""Private ingress verifies Gateway context and rechecks current platform authorization."""

import asyncio
from contextvars import ContextVar
import time
from uuid import UUID

from zf.integrations.controller.binding import ManagedDenied
from zf.integrations.controller.installation import Installation
from zf.integrations.controller.workspace_transport import WorkspaceTransport


# None selects standalone credentials. Only a verified, write-enabled Gateway request sets True.
request_authority = ContextVar('zf_controller_request_authority', default=None)


# Reporting context is separate from request_authority. Never copy authentication
# credentials or a capability into an asynchronous provider thread.
request_subject: ContextVar[str | None] = ContextVar("zf_request_subject", default=None)
turn_subject: ContextVar[tuple[str, str] | None] = ContextVar("zf_turn_subject", default=None)


def run_attributed_turn(run, subject: str | None, operation: str, kwargs: dict):
    scope = turn_subject.set((operation, subject) if subject and operation else None)
    try:
        return run(**kwargs)
    finally:
        turn_subject.reset(scope)


# A child task inherits a reference. Clearing it at request exit invalidates
# late work, while a started execution keeps its immutable accounting snapshot.
_usage_context: ContextVar[dict | None] = ContextVar("zf_usage_context", default=None)


def usage_initiator(workspace: str, credentials: dict) -> str | None:
    ctx = (_usage_context.get() or {}).copy()
    if (not ctx or ctx["workspace_id"] != workspace
            or ctx["deployment_id"] != credentials["deployment_id"]
            or ctx["generation"] != credentials["generation"]):
        return None
    try:
        return str(UUID(str(ctx["sub"])))
    except ValueError:
        return None


class AccessVerifier:
    def __init__(self, config):
        self.config = config

    def verify(self, token, method, path):
        from joserfc import jwt
        from joserfc.jwk import KeySet
        import httpx2

        if not token or len(token) > 12000:
            raise ManagedDenied('Gateway access context required')
        # The issuer/JWKS URL is installation-pinned, never taken from an untrusted JWT.
        with httpx2.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
            response = client.get(self.config.gateway_origin + '/__zf/jwks.json')
            response.raise_for_status()
            if len(response.content) > 16384:
                raise ManagedDenied('invalid Gateway key response')
            keys = response.json()
        if not isinstance(keys.get('keys'), list) or not 1 <= len(keys['keys']) <= 4:
            raise ManagedDenied('invalid Gateway keys')
        if any(key.get('kty') != 'OKP' or key.get('crv') != 'Ed25519'
               or key.get('alg') != 'EdDSA' for key in keys['keys']):
            raise ManagedDenied('unsupported Gateway signing key')
        claims = jwt.decode(token, KeySet.import_key_set(keys), algorithms=['EdDSA']).claims
        now = time.time()
        credentials = Installation(self.config).credentials()
        if (type(claims.get('iat')) is not int or type(claims.get('exp')) is not int
                or not now - 25 <= claims['iat'] <= now + 3
                or not now < claims['exp'] <= claims['iat'] + 25
                or claims.get('iss') != self.config.gateway_origin
                or claims.get('origin') != self.config.gateway_origin
                or claims.get('aud') != 'zf-workspace:' + self.config.workspace_id
                or claims.get('workspace_id') != self.config.workspace_id
                or claims.get('deployment_id') != credentials['deployment_id']
                or claims.get('generation') != credentials['generation']
                or claims.get('method') != method or claims.get('path') != path):
            raise ManagedDenied('Gateway request binding mismatch')
        self.current(claims)
        return claims

    def current(self, claims):
        credentials = Installation(self.config).credentials()
        with WorkspaceTransport(self.config, credentials) as transport:
            result = transport.request('POST', '/internal/v1/me/access/check', {
                'protocol': 'zfc.control.v1', **{key: claims[key] for key in
                    ('sub', 'sid', 'auth_version', 'policy_version', 'origin')}})
        expected = {key: claims[key] for key in ('sub', 'sid', 'auth_version', 'policy_version',
                                                  'origin', 'workspace_id', 'deployment_id', 'generation')}
        if (result.get('protocol') != 'zfc.control.v1' or result.get('authorized') is not True
                or any(result.get(key) != value for key, value in expected.items())):
            raise ManagedDenied('platform authorization is no longer current')


class ManagedAccessMiddleware:
    def __init__(self, app, config, verifier=None, *, read_only=False):
        self.app, self.config = app, config
        self.verifier = verifier or AccessVerifier(config)
        self.read_only = read_only

    async def __call__(self, scope, receive, send):
        if scope['type'] not in {'http', 'websocket'}:
            return await self.app(scope, receive, send)
        context = request_authority.set(False)
        subject = request_subject.set(None)
        snapshot = {}
        scope_token = _usage_context.set(snapshot)
        task = None
        started = False

        async def tracked_send(message):
            nonlocal started
            if message['type'] in {'http.response.start', 'websocket.accept'}:
                started = True
            await send(message)

        async def denied():
            if scope['type'] == 'websocket':
                await send({'type': 'websocket.close', 'code': 4403})
            elif not started:
                await send({'type': 'http.response.start', 'status': 403,
                            'headers': [(b'content-type', b'application/json'), (b'cache-control', b'no-store')]})
                await send({'type': 'http.response.body', 'body': b'{"error":"managed_access_denied"}'})
            else:
                await send({'type': 'http.response.body', 'body': b'', 'more_body': False})

        application_error = False
        try:
            headers = scope.get('headers', [])
            tokens = [v.decode('ascii') for k, v in headers if k.lower() == b'x-zf-access-context']
            if len(tokens) != 1:
                raise ManagedDenied('one Gateway context required')
            method = scope.get('method', 'WEBSOCKET')
            claims = await asyncio.to_thread(self.verifier.verify, tokens[0], method, scope['path'])
            scope['zf.access'] = claims
            # Gateway enforces browser Origin too; enforce it again before local side effects.
            origins = [v.decode('ascii') for k, v in headers if k.lower() == b'origin']
            if ((method not in {'GET', 'HEAD', 'OPTIONS'} or scope['type'] == 'websocket')
                    and origins != [self.config.gateway_origin]):
                raise ManagedDenied('managed request origin mismatch')
            if not self.read_only:
                snapshot.update({k: claims.get(k) for k in ("workspace_id", "deployment_id", "generation", "sub")})
            request_authority.set(not self.read_only)
            if method == "POST" and not self.read_only:
                request_subject.set(claims.get("sub"))
            task = asyncio.create_task(self.app(scope, receive, tracked_send))
            while True:
                done, _ = await asyncio.wait({task}, timeout=8)
                if done:
                    application_error = True
                    return await task
                await asyncio.to_thread(self.verifier.current, claims)
        except asyncio.CancelledError:
            raise
        except Exception:
            if application_error:
                raise
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await denied()
        finally:
            if task and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            snapshot.clear()
            _usage_context.reset(scope_token)
            request_authority.reset(context)
            request_subject.reset(subject)


class _StandaloneReadOnlyMiddleware:
    """Enforce read_only=True on standalone apps even when local_account is None."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        from zf.web.local_login import LocalGrant, current_grant

        if current_grant.get() is not None:
            return await self.app(scope, receive, send)
        token = current_grant.set(LocalGrant(writable=False, binding="read_only"))
        try:
            return await self.app(scope, receive, send)
        finally:
            current_grant.reset(token)


def install_access(app, *, read_only=False):
    from zf.integrations.controller.binding import managed_config

    config = managed_config()
    if config is not None:
        # Eager credential check: misconfigured managed Web must never bind a public socket.
        Installation(config).credentials()
        app.add_middleware(ManagedAccessMiddleware, config=config, read_only=read_only)
        from zf.integrations.controller.exports import install_export_route
        install_export_route(app, config)
        from zf.integrations.controller.team_agents import install_report_route
        install_report_route(app, config)
    elif read_only:
        app.add_middleware(_StandaloneReadOnlyMiddleware)
