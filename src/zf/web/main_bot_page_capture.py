"""Read a confirmed project service without cookies, redirects or arbitrary URLs."""

from __future__ import annotations

import hashlib
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
import uuid

from zf.core.security.redaction import redact_text

_IMAGE = "mcp/playwright:latest"
_SENSITIVE = re.compile(
    r"(?i)password|passwd|authorization|bearer|secret|cookie|credential|api[ _-]?key|token|"
    r"session[_-]?id|private[ _-]?key|登录|密码|令牌|验证码|\S+@\S+\.\S+|\d{12,}|[a-zA-Z0-9_-]{32,}"
)


def safe_text(value: str) -> str:
    text = " ".join(value.split())
    text = re.sub(r"((?:https?://|/)[^?#\s]*)[?#]\S+", r"\1", text)
    if _SENSITIVE.search(text) or redact_text(text) != text:
        return "[redacted]"
    return text


def _get(port: int, path: str) -> tuple[str, str]:
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", path, headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("The service did not return a page. Redirects are not followed.")
        data = response.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError("Page or asset exceeds the 1 MiB preview limit.")
        return response.headers.get_content_type(), data.decode("utf-8", "replace")
    except (OSError, HTTPException) as exc:
        raise ValueError("The selected service is unavailable. Check its log.") from exc
    finally:
        connection.close()


class _Page(HTMLParser):
    """A script-free text fallback. Never return HTML from a project to the dashboard."""

    _void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr", "track"}
    _omit = {"head", "script", "style", "noscript", "template", "form", "textarea", "select", "iframe", "svg"}

    def __init__(self):
        super().__init__()
        self.stack = [("root", "", False)]
        self.entries: list[dict] = []
        self.assets: set[str] = set()
        self.counts: dict[tuple[str, str], int] = {}

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "script" or (tag == "link" and fields.get("rel") == "stylesheet"):
            asset = fields.get("src" if tag == "script" else "href") or ""
            if re.fullmatch(r"/?(?:[\w-]+/)*[\w.-]+\.(?:css|js|mjs)", asset, re.ASCII):
                self.assets.add("/" + asset.lstrip("/"))
        if tag in self._void:
            return
        if len(self.stack) > 64 or len(tag) > 48:
            raise ValueError("The document is too deeply nested for annotation.")
        _, parent, hidden = self.stack[-1]
        index = self.counts.get((parent, tag), 0) + 1
        self.counts[parent, tag] = index
        key = fields.get("data-testid") or fields.get("id") or ""
        hidden = hidden or tag in self._omit or "hidden" in fields or fields.get("aria-hidden") == "true"
        hidden = hidden or "contenteditable" in fields
        hidden = hidden or bool(_SENSITIVE.search(key + " " + (fields.get("class") or "")))
        label = f"#{key}" if re.fullmatch(r"[a-zA-Z][\w-]{0,47}", key) else f":nth-of-type({index})"
        self.stack.append((tag, f"{parent}/{tag}{label}", hidden))

    def handle_endtag(self, tag):
        for n in range(len(self.stack) - 1, 0, -1):
            if self.stack[n][0] == tag:
                del self.stack[n:]
                return

    def handle_data(self, data):
        _, target, hidden = self.stack[-1]
        text = safe_text(data)
        if not hidden and target and 0 < len(text) <= 360 and len(self.entries) < 400 and text != "[redacted]":
            self.entries.append({"target": target, "text": text})


def _render(source: dict) -> dict:
    """No mounts, browser profile, project cookies, external network or forwarded host environment."""
    name = "zf-annotate-" + uuid.uuid4().hex
    script = Path(__file__).with_name("page_renderer.cjs").read_text(encoding="utf-8")
    command = ["docker", "run", "--pull=never", "--rm", "-i", "--name", name,
               "--network", "none", "--memory", "768m", "--cpus", "1.5", "--pids-limit", "150",
               "--cap-drop=ALL", "--security-opt", "no-new-privileges", "--read-only",
               "--tmpfs", "/tmp:rw,size=256m", "--shm-size=128m", "-e", "HOME=/tmp",
               "-w", "/app", "--entrypoint", "node", _IMAGE, "-e", script]
    try:
        result = subprocess.run(command, input=json.dumps(source, ensure_ascii=False).encode(),
                                capture_output=True, timeout=18, check=True)
        if len(result.stdout) > 3_000_000:
            raise ValueError("Preview is too large. Try text only.")
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired as exc:
        subprocess.run(["docker", "stop", "--time", "1", name], capture_output=True, timeout=8)
        raise ValueError("Isolated rendering timed out. Try text only.") from exc
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        raise ValueError("Isolated rendering requires a local mcp/playwright:latest image. Try text only.") from exc


def capture_page(url: str, *, visual: bool, crop: str = "") -> dict:
    endpoint = urlsplit(url)
    if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port
            or endpoint.username is not None or endpoint.password is not None
            or endpoint.path not in {"", "/"} or endpoint.query or endpoint.fragment):
        raise ValueError("Only the confirmed local service root can be captured.")
    kind, html = _get(endpoint.port, "/")
    if kind != "text/html":
        raise ValueError("Open a service returning HTML.")
    document = _Page()
    document.feed(html)
    document.close()
    result = {"entries": document.entries}
    if visual:
        assets = {}
        budget = 4_194_304
        for path in sorted(document.assets)[:8]:
            media, data = _get(endpoint.port, path)
            if media in {"application/javascript", "text/javascript", "text/css"}:
                budget -= len(data.encode())
                if budget < 0:
                    raise ValueError("Assets exceed the preview budget. Try text only.")
                assets[path] = {"media": media, "body": data}
        result = _render({"html": html, "assets": assets, "crop": crop})
    fingerprints = []
    for entry in result["entries"]:
        if (safe_text(entry["text"]) != entry["text"] or _SENSITIVE.search(entry["target"])
                or redact_text(entry["target"]) != entry["target"]):
            raise ValueError("Sensitive page content detected. Use text only.")
        entry["fingerprint"] = hashlib.sha256(json.dumps(
            [entry["target"], entry["text"]], ensure_ascii=False).encode()).hexdigest()
        fingerprints.append(entry["fingerprint"])
    # The observed value may change on replay. If the other visible values
    # (for example the order or quantity) differ, require a new selection.
    for i, entry in enumerate(result["entries"]):
        context = [entry.get("anchor", ""), *fingerprints[:i], "-", *fingerprints[i + 1:]]
        entry["anchor"] = hashlib.sha256("".join(context).encode()).hexdigest()
    return result
