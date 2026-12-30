"""Private sandbox protocol v1. TLS relay and untrusted runner use distinct containers."""
from __future__ import annotations

import base64
import ctypes as ct
import errno
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time

from zf.web.sandbox_files import decode, snapshot

IPC = "/ipc/run.sock"
MAX_BODY = 28 * 1024 * 1024
PORT = 9443
PROTOCOL = "zfc.sandbox.v1"


def send(stream, data: bytes):
    if len(data) > MAX_BODY:
        raise ValueError
    stream.sendall(len(data).to_bytes(4, "big") + data)


def receive(stream, limit=MAX_BODY):
    def read(n):
        result = bytearray()
        while len(result) < n:
            block = stream.recv(n - len(result))
            if not block:
                raise ValueError
            result.extend(block)
        return bytes(result)
    size = int.from_bytes(read(4), "big")
    if size > limit:
        raise ValueError
    return read(size)


def _restrict():
    """Further restrict the shell after the container runtime has installed its own policy."""
    lib = ct.CDLL("libseccomp.so.2")
    ptr = ct.c_void_p
    lib.seccomp_init.argtypes = [ct.c_uint32]
    lib.seccomp_init.restype = ptr
    lib.seccomp_syscall_resolve_name.argtypes = [ct.c_char_p]
    lib.seccomp_rule_add.argtypes = [ptr, ct.c_uint32, ct.c_int, ct.c_uint]
    lib.seccomp_load.argtypes = [ptr]
    lib.seccomp_release.argtypes = [ptr]
    ctx = lib.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError
    try:
        for name in (b"socket", b"connect", b"bind", b"listen", b"accept", b"accept4",
                     b"io_uring_setup", b"ptrace", b"process_vm_writev", b"setpgid", b"setsid"):
            nr = lib.seccomp_syscall_resolve_name(name)
            if nr < 0 or lib.seccomp_rule_add(ctx, 0x00050000 | errno.EPERM, nr, 0):
                raise RuntimeError
        if lib.seccomp_load(ctx):
            raise RuntimeError
    finally:
        lib.seccomp_release(ctx)
    for key, value in ((resource.RLIMIT_FSIZE, 8 << 20), (resource.RLIMIT_CORE, 0),
                       (resource.RLIMIT_NOFILE, 512), (resource.RLIMIT_NPROC, 192)):
        resource.setrlimit(key, (value, value))


def run(body: bytes):
    job = json.loads(body)
    command = job["command"]
    if (not isinstance(command, str) or not command.strip() or "\0" in command or len(command) > 32768
            or job["protocol"] != PROTOCOL or type(job["timeout"]) is not int or not 1 <= job["timeout"] <= 120):
        raise ValueError
    inputs = decode(job["files"])
    # Only dependency caches survive a call. The Controller never reassigns this Pod.
    with tempfile.TemporaryDirectory(dir="/work") as tmp, tempfile.TemporaryFile(dir="/tmp") as output:
        root = Path(tmp)
        for name, data in inputs.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                target.write(data)
        env = {
            "PATH": "/opt/zaofu/.venv/bin:/usr/local/bin:/usr/bin:/bin",
            "HOME": "/tmp/home", "TMPDIR": "/tmp", "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "GIT_TERMINAL_PROMPT": "0",
            "PIP_NO_INDEX": "1", "PIP_CACHE_DIR": "/tmp/pip", "UV_OFFLINE": "true",
            "npm_config_cache": "/tmp/npm", "npm_config_offline": "true",
        }
        os.makedirs(env["HOME"], exist_ok=True)
        proc = subprocess.Popen(["/bin/bash", "--noprofile", "--norc", "-c", command],
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                cwd=root, env=env, start_new_session=True, preexec_fn=_restrict)
        try:
            code = proc.wait(timeout=job["timeout"])
        except subprocess.TimeoutExpired:
            return {"status": "timeout"}
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        output.seek(0)
        result = {"status": "failed" if code else "ok", "code": code,
                  "output": output.read(65536).decode(errors="replace")}
        if not code:
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                result["files"] = snapshot(fd, output=True)
            finally:
                os.close(fd)
        return result


def runner():
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(IPC)
        os.chmod(IPC, 0o660)
        listener.listen(1)
        while True:
            with listener.accept()[0] as stream:
                stream.settimeout(10)
                try:
                    result = run(receive(stream))
                    send(stream, json.dumps(result).encode())
                except Exception:
                    try:
                        send(stream, b'{"status":"rejected"}')
                    except OSError:
                        pass


class Grants:
    def __init__(self, key):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        self.verifier = Ed25519PublicKey.from_public_bytes(key)
        self.used = set()
        self.scope = None

    def consume(self, ticket, body):
        message = base64.b64decode(ticket["message"], validate=True)
        self.verifier.verify(base64.b64decode(ticket["signature"], validate=True), message)
        grant = json.loads(message)
        if (grant["protocol"] != PROTOCOL or not 0 < grant["expires"] - time.time() <= 45
                or grant["digest"] != hashlib.sha256(body).hexdigest()
                or grant["id"] in self.used or len(self.used) >= 4096
                or self.scope not in {None, grant["scope"]}):
            raise ValueError
        self.scope = grant["scope"]
        self.used.add(grant["id"])
        return grant["id"]


def relay():
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain("/tls/cert", "/tls/key")
    grants = Grants(Path("/tls/verify").read_bytes())
    with socket.socket() as listener:
        listener.bind(("0.0.0.0", PORT))
        listener.listen(4)
        while True:
            with listener.accept()[0] as peer:
                try:
                    peer.settimeout(10)
                    with tls.wrap_socket(peer, server_side=True) as stream:
                        ticket = json.loads(receive(stream, 4096))
                        body = receive(stream)
                        call_id = grants.consume(ticket, body)
                        with socket.socket(socket.AF_UNIX) as worker:
                            worker.settimeout(130)
                            worker.connect(IPC)
                            send(worker, body)
                            result = receive(worker)
                        send(stream, call_id.encode())
                        send(stream, result)
                except Exception:
                    # Never include peer data, grant material or shell output in container logs.
                    continue


if __name__ == "__main__":
    {"runner": runner, "relay": relay}[sys.argv[1]]()
