"""Retry interrupted downloads, streaming tool output and reporting slow stages."""

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

NETWORK = re.compile(
    r"ECONNRESET|ETIMEDOUT|EAI_AGAIN|ECONNREFUSED|ENETUNREACH|EHOSTUNREACH|"
    r"connection (?:reset|closed|refused)|timed? out|timeout exceeded|temporary failure|"
    r"incomplete message|unexpected eof|curl: \((?:6|7|18|28|52|55|56)\)|"
    r"\b(?:HTTP(?:/\S+)?|E|status code)\s*(?:429|50[0234])\b", re.I,
)
PERMANENT = re.compile(
    r"EINTEGRITY|hash mismatch|does not match (?:the )?hash|certificate verify failed|"
    r"\b(?:HTTP(?:/\S+)?|E|status code)\s*(?:401|403|404)\b", re.I,
)


def progress(label: str, done: threading.Event) -> None:
    started = time.monotonic()
    if label == "npm":
        cache = os.environ.get("npm_config_cache") or Path.home() / ".npm"
    else:
        cache = os.environ.get("UV_CACHE_DIR") or Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "uv"
    while not done.wait(20):
        message = f"[ZaoFu] {label}: {int(time.monotonic() - started)}s elapsed"
        if label in ("npm", "Python", "Python mirror"):
            try:
                size = subprocess.check_output(["du", "-sk", str(cache)], stderr=subprocess.DEVNULL, timeout=5)
                message += f", cache size {int(size.split()[0]) / 1024:.1f} MiB"
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                pass
        print(message, file=sys.stderr, flush=True)


def fetch(label: str, command: list) -> int:
    for attempt in range(1, 4):
        print(f"[ZaoFu] {label} download attempt {attempt}/3", file=sys.stderr, flush=True)
        transient = permanent = False
        done = threading.Event()
        threading.Thread(target=progress, args=(label, done), daemon=True).start()
        try:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, errors="replace") as process:
                for line in process.stdout:
                    print(line, end="", flush=True)
                    transient |= bool(NETWORK.search(line))
                    # npm 10 can hide registry connection failures behind this internal error.
                    transient |= label == "npm" and "Exit handler never called!" in line
                    permanent |= bool(PERMANENT.search(line))
        finally:
            done.set()
        if process.returncode == 0:
            return 0
        if permanent or not transient or attempt == 3:
            print(f"[ZaoFu] {label} failed. Fix the error and rerun the same command. "
                  "Keep the package caches.", file=sys.stderr)
            return process.returncode
        print(f"[ZaoFu] {label} download interrupted. Retrying in {attempt}s.", file=sys.stderr)
        time.sleep(attempt)
    return 1


if __name__ == "__main__":
    sys.exit(fetch(sys.argv[1], sys.argv[2:]))
