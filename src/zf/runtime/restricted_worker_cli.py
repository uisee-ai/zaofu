"""Role-bound local RPC for Linux Codex workers with a read-only state mount.

A FIFO permits IPC on a read-only mount. The kernel side owns the directory
and replies. Only allow the existing capability-checked read and semantic
submission commands, worker liveness and assistance requests. Never forward a shell, a provider path or a check command.
"""
from __future__ import annotations

import errno
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import select
import subprocess
import sys
import tempfile
import threading
import time

from zf.core.config.schema import RoleConfig
from zf.core.state.atomic_io import atomic_write_text


PIPE_ENV = "ZF_RESTRICTED_WORKER_PIPE"
_LIMIT = 4 * 1024 * 1024
_READ = ("artifact", "read")
_RECOVER = ("artifact", "recover")
_ACCEPT = ("artifact", "handoff-accept")
_EVIDENCE = ("artifact", "handoff-evidence")
_HEARTBEAT = ("emit", "worker.heartbeat")
_HELP = ("recover", "assistance")
_ACTIONS = {_HEARTBEAT, _HELP, _READ, _RECOVER, _ACCEPT, _EVIDENCE, ("result", "submit"), ("result", "validate")}
_KEYS = ("ZF_ARTIFACT_READ_TOKEN_FILE", "ZF_RESULT_SUBMIT_TOKEN_FILE")


def _validated(argv: list[str], state: Path, *, role: str = "") -> list[str]:
    if (not isinstance(argv, list) or len(argv) > 48
            or not all(isinstance(arg, str) and len(arg) <= 8192 for arg in argv)
            or tuple(argv[:2]) not in _ACTIONS):
        raise ValueError("unsupported worker action")
    action = tuple(argv[:2])
    required = {"--operation"}
    flags = set()
    fields = {"--state-dir"}
    if action == _READ:
        required = {"--attempt"}
        flags.update({"--required", "--resume"})
        fields.update({"--reason", "--source", "--artifact", "--page-bytes", "--format",
                       "--pages", "--cursor", "--json-path", "--max-items", "--max-chars",
                       "--image-page", "--page-start", "--page-size"})
    elif action == _RECOVER:
        required = {"--attempt"}
        fields.update({"--cursor", "--delivery-cursor"})
    elif action == _ACCEPT:
        required.add("--digest")
    elif action == _EVIDENCE:
        fields.update({"--digest", "--source-operation", "--event", "--page-start", "--page-size"})
    elif action == _HEARTBEAT:
        required = {"--actor", "--task", "--payload"}
    elif action == _HELP:
        if argv[2:3] != ["request"]:
            raise ValueError("only a current worker can request assistance")
        required = {"--actor", "--operation-id", "--attempt-id", "--lease-id", "--question", "--evidence-ref"}
        fields.update({"--owner", "--tried"})
    else:
        # Scratch is resolved from the signed operation after role and
        # capability checks. Never accept a worker-supplied result path.
        mode = "--scratch" if "--scratch" in argv else "--stdin"
        if action == ("result", "submit") and "--binding" in argv:
            required = {"--binding"}
        flags.add(mode)
        required.add(mode)
        if action == ("result", "validate"):
            flags.add("--submit")
    fields.update(required - flags)
    prefix = 3 if action == _HELP else 2
    args = iter(argv[prefix:])
    seen = set()
    result = argv[:prefix]
    for flag in args:
        if flag not in flags | fields or (flag in seen and flag not in {"--tried", "--evidence-ref"}):
            raise ValueError("unexpected worker option")
        seen.add(flag)
        if flag in flags:
            result.append(flag)
            continue
        value = next(args, "")
        if not value or value.startswith("-") or "\0" in value:
            raise ValueError("invalid worker option value")
        if flag == "--actor" and value != role:
            raise ValueError("wrong worker identity")
        if flag == "--state-dir":
            if value != str(state):
                raise ValueError("wrong state directory")
            continue
        if flag in {"--attempt", "--operation"} and not re.fullmatch(r"[A-Za-z0-9_][\w.:@-]{0,255}", value):
            raise ValueError("invalid operation identity")
        if flag == "--binding" and not re.fullmatch("[0-9a-f]{16}", value):
            raise ValueError("invalid dispatch binding")
        if flag == "--digest" and not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError("invalid handoff digest")
        result.extend([flag, value])
    if not required.issubset(seen):
        raise ValueError("missing required worker option")
    if action == _HEARTBEAT:
        _bind_heartbeat(result, state, role)
    return [*result, "--state-dir", str(state)]


def _bind_heartbeat(args: list[str], state: Path, role: str) -> None:
    from zf.core.state.task_attempts import TaskAttemptStore
    from zf.runtime.worker_heartbeat_binding import heartbeat_binding_error

    task = args[args.index("--task") + 1]
    index = args.index("--payload") + 1
    payload = json.loads(args[index])
    if (not isinstance(payload, dict) or payload.get("instance_id") != role
            or payload.get("current_task_id") != task or payload.get("state") not in ("busy", "idle", "blocked")
            or set(payload) - {"instance_id", "current_task_id", "state", "last_action_ts", "context_used_ratio"}):
        raise ValueError("invalid heartbeat fields")
    error, row = heartbeat_binding_error(TaskAttemptStore(state / "task_attempts.json"),
                                         actor=role, task_id=task, payload=payload)
    if error or not row or row.get("instance_id") != role:
        raise ValueError("worker needs a current attempt")
    args[index] = json.dumps({**payload, "attempt_id": row["attempt_id"], "dispatch_id": row["dispatch_id"]})


def _key(argv: list[str]) -> str:
    return _KEYS[0 if tuple(argv[:2]) in {_READ, _RECOVER} else 1]


def _sign(key: bytes, nonce: str, argv: list[str], body: str) -> str:
    raw = json.dumps([nonce, argv, body]).encode()
    return hmac.digest(key, raw, "sha256").hex()


def request(pipe: Path, argv: list[str], body: str) -> list:
    flags = os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    key = Path(os.environ[_key(argv)]).read_bytes()
    # Reconnect only before opening the FIFO. Never repeat a partial write
    # or a missing reply. Bind reconnect signatures to this server incarnation.
    try:
        fd = os.open(pipe, flags)
    except OSError as exc:
        if exc.errno not in (errno.ENXIO, errno.ENOENT):
            raise
        from zf.runtime.restricted_worker_reconnect import replacement_pipe
        pipe = replacement_pipe(pipe)
        fd = os.open(pipe, flags)
        key = hmac.digest(key, pipe.parent.name.encode(), "sha256")
    with os.fdopen(fd, "wb", buffering=0) as out:
        return _exchange(out, pipe, key, argv, body)


def _exchange(out, pipe: Path, key: bytes, argv: list[str], body: str) -> list:
    nonce = secrets.token_hex(16)
    frame = json.dumps([nonce, argv, body, _sign(key, nonce, argv, body)]).encode() + b"\n"
    if len(frame) > _LIMIT:
        raise ValueError("worker request too large")
    deadline = time.monotonic() + 90
    # Serialize clients per launch. The reader never takes this advisory lock.
    fcntl.flock(out, fcntl.LOCK_EX)
    remaining = memoryview(frame)
    while remaining:
        if not select.select([], [out], [], max(0, deadline - time.monotonic()))[1]:
            raise TimeoutError("worker pipe unavailable")
        remaining = remaining[os.write(out.fileno(), remaining):]
    reply = pipe.parent / nonce
    while time.monotonic() < deadline:
        if reply.is_file():
            return json.loads(reply.read_text(encoding="utf-8"))
        time.sleep(.04)
    raise TimeoutError("worker reply missing; check the operation before retrying")


def forward(argv: list[str]) -> int | None:
    pipe = os.environ.get(PIPE_ENV)
    if not pipe or tuple(argv[:2]) not in _ACTIONS:
        return None
    try:
        data = sys.stdin.read(_LIMIT + 1) if "--stdin" in argv else ""
        code, output, error = request(Path(pipe), argv, data)
        sys.stdout.write(output)
        sys.stderr.write(error)
        return code
    except (OSError, ValueError, KeyError) as exc:
        print(f"restricted worker CLI unavailable: {exc}", file=sys.stderr)
        return 1


def bind_worker_pipe(role: RoleConfig, assignments: list[str]) -> None:
    if (sys.platform == "linux" and role.backend == "codex" and role.provider_session
            and role.provider_session.sandbox == "workspace-write"):
        identity = dict(item.split("=", 1) for item in assignments if "=" in item)
        pipe = start_worker_pipe(Path(identity["ZF_PROJECT_ROOT"]), Path(identity["ZF_STATE_DIR"]), identity)
        assignments.append(f"{PIPE_ENV}={pipe}")


def start_worker_pipe(root: Path, state: Path, identity: dict[str, str], *, reconnected: bool = False) -> Path:
    keys = {name: Path(identity[name]).read_bytes() for name in _KEYS}
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update({k: identity[k] for k in ("ZF_ROLE_INSTANCE", "ZF_ROLE_NAME", "ZF_ROLE_BACKEND") if k in identity})
    env.update(ZF_PROJECT_ROOT=str(root), ZF_STATE_DIR=str(state))
    parent = state / "processes"
    parent.mkdir(exist_ok=True)
    directory = tempfile.TemporaryDirectory(dir=parent, prefix="worker-cli-")
    pipe = Path(directory.name) / "request"
    signing = {k: hmac.digest(v, pipe.parent.name.encode(), "sha256") if reconnected else v
               for k, v in keys.items()}
    os.mkfifo(pipe, 0o600)
    reader = os.open(pipe, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW)

    def current() -> bool:
        return all(Path(identity[name]).read_bytes() == key for name, key in keys.items())

    def serve() -> None:
        seen: set[str] = set()
        previous = None
        pending = bytearray()
        with directory, os.fdopen(reader, "rb", buffering=0):
            while current():
                if not select.select([reader], [], [], 1)[0]:
                    continue
                pending.extend(os.read(reader, 65536))
                if len(pending) > _LIMIT:
                    pending.clear()
                if b"\n" not in pending:
                    continue
                raw, _, pending = pending.partition(b"\n")
                try:
                    nonce, argv, body, signature = json.loads(raw)
                    if not re.fullmatch("[0-9a-f]{32}", nonce) or nonce in seen:
                        continue
                except (ValueError, TypeError, RecursionError):
                    continue
                try:
                    if not isinstance(body, str) or not hmac.compare_digest(
                            signature, _sign(signing[_key(argv)], nonce, argv, body)):
                        raise ValueError("invalid worker signature")
                    action = _validated(argv, state, role=env["ZF_ROLE_INSTANCE"])
                    if not current():
                        return
                    seen.add(nonce)
                    # Pin the authenticated generation across exec. A later
                    # rotation must never give this call its successor's token.
                    key_name = _key(argv)
                    call_env = {**env, key_name.removesuffix("_FILE"): keys[key_name].decode().strip()}
                    run = subprocess.run([sys.executable, "-I", "-m", "zf.cli.main", *action],
                                         cwd=root, env=call_env, input=body, text=True, capture_output=True,
                                         timeout=75, check=False)
                    response = [run.returncode, run.stdout, run.stderr]
                except (ValueError, TypeError, OSError, KeyError, RecursionError, subprocess.TimeoutExpired):
                    response = [1, "", "Restricted action rejected or unavailable. Use artifact read "
                                "or result validate/submit --stdin or --scratch for this launch.\n"]
                if previous:
                    previous.unlink(missing_ok=True)
                previous = pipe.parent / nonce
                atomic_write_text(previous, json.dumps(response))

    def run_server() -> None:
        try:
            serve()
        except FileNotFoundError:
            # The worker was retired or the launch credential was rotated.
            pass

    threading.Thread(target=run_server, name="zf-worker-cli", daemon=True).start()
    return pipe
