"""Produce a bounded srcDoc from the *verified Git tree*, never a mutable checkout.

Only a root index and its declared classic scripts and styles are supported.
The caller supplies a verified commit, not a user path or a branch. This is
separate from the existing, deliberately inline-only HTML snippet preview.
"""

from __future__ import annotations

import base64
import hashlib
import re
import subprocess
from html import escape
from html.parser import HTMLParser
from pathlib import Path

from zf.runtime.workflow_git_readiness import git_environment
from zf.web.agent_runtime_db import digest_json

_OBJECT = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
_RESOURCE = re.compile(r"(?:[a-zA-Z0-9_-][a-zA-Z0-9._-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9._-]*")
_MAX_BYTES = 2 * 1024 * 1024
_MAX_FILES = 32
_MAX_SCRIPT_COUNT = 32


class PreviewError(ValueError):
    def __init__(self, reason: str, status: str = "unavailable"):
        super().__init__(reason)
        self.status = status


def _git(root: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "--no-replace-objects", "--literal-pathspecs",
             "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
            env={**git_environment(), "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
            capture_output=True, check=True, timeout=5,
        )
        return result.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreviewError("无法读取已验提交，请核对仓库与候选版本。") from exc


def _scope(root: Path, state: Path) -> list[str]:
    # These are literal pathspecs. State files are filtered from the result below.
    if state == root or Path(_git(root, "rev-parse", "--show-toplevel").decode().rstrip("\n")).resolve() != root:
        raise PreviewError("项目根与交付仓库不一致。")
    return [state.relative_to(root).as_posix()] if state.is_relative_to(root) else []


def root_status(root: Path | None, state: Path) -> dict:
    summary = {"branch": "", "head": "", "dirty": None}
    if not root:
        return summary
    try:
        root = root.resolve()
        excluded = _scope(root, state.resolve())
        summary["head"] = _git(root, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        summary["branch"] = _git(root, "branch", "--show-current").decode().strip()
        rows = _git(root, "status", "--porcelain=v1", "--no-renames", "--ignore-submodules=all",
                    "--untracked-files=normal", "-z").split(b"\0")
        summary["dirty"] = any(
            row and not any(row[3:].startswith((name + "/").encode()) for name in excluded) for row in rows
        )
    except (PreviewError, UnicodeError):
        pass
    return summary


def changed_files(root: Path | None, base: str, commit: str) -> list[str]:
    if not root or not _OBJECT.fullmatch(base) or not _OBJECT.fullmatch(commit):
        return []
    try:
        paths = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z", base, commit, "--")
        return paths.decode().rstrip("\0").split("\0")[:50] if paths else []
    except (PreviewError, UnicodeError):
        return []


class _Files:
    def __init__(self, root: Path, state: Path, commit: str):
        if not _OBJECT.fullmatch(commit):
            raise PreviewError("候选版本无效。")
        self.root = root.resolve()
        self.excluded = _scope(self.root, state.resolve())
        self.commit = commit
        self.files: dict[str, str] = {}
        self.remaining = _MAX_BYTES

    def read(self, raw_path: str, suffix: str) -> str:
        path = raw_path.removeprefix("./")
        if (not _RESOURCE.fullmatch(path) or not path.endswith(suffix) or len(path) > 512
                or any(path == name or path.startswith(name + "/") for name in self.excluded)):
            raise PreviewError("预览只允许仓库内声明的相对脚本和样式路径。")
        line = _git(self.root, "ls-tree", "-l", "-z", self.commit, "--", path)
        if not line:
            if path == "index.html":
                raise PreviewError("该版本没有根目录 index.html，请查看交付说明。", "unsupported")
            raise PreviewError("已验版本缺少入口引用的文件。", "missing")
        header, _, actual = line.partition(b"\t")
        mode, kind, oid, size = header.split()
        if mode not in (b"100644", b"100755") or kind != b"blob" or actual != path.encode() + b"\0":
            raise PreviewError("只允许普通文件，不支持链接或子模块。")
        if int(size) > self.remaining or len(self.files) >= _MAX_FILES:
            raise PreviewError("候选超出静态预览大小或文件数量限制。")
        data = _git(self.root, "cat-file", "blob", oid.decode())
        algo = "sha256" if len(oid) == 64 else "sha1"
        hashed = hashlib.new(algo, b"blob " + size + b"\0" + data).hexdigest()
        if len(data) != int(size) or hashed != oid.decode() or b"\0" in data:
            raise PreviewError("候选文件内容与清单不符。")
        self.files[path] = hashlib.sha256(data).hexdigest()
        self.remaining -= len(data)
        return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


# Reconstruct inert markup, rather than allowing an untrusted base, refresh,
# form, nested document, event attribute, URL or alternate resource loader.
_TAGS = frozenset("""
    title main article aside header footer section nav div span em strong b i small p
    h1 h2 h3 h4 h5 h6 label button br hr canvas progress meter output ul ol li dl dt dd
    details summary dialog kbd mark pre code time sub sup table thead tbody tr th td
""".split())
_ATTRIBUTES = frozenset("""
    id class role style title disabled hidden tabindex type name value width height min max
    dir lang translate inert open autofocus accesskey draggable
""".split())


def _check_local_policy(policy: str) -> None:
    # Repackaging changes external files to inline content. Only translate a
    # local-file policy when both scripts and styles authorize local sources.
    # Other policies, including nonces, explicit deny rules and sandbox
    # directives, cannot safely be represented by this preview.
    directives = {}
    for part in policy.split(";"):
        if not part.strip():
            continue
        name, *sources = part.lower().split()
        if (name in directives or name not in {"default-src", "script-src", "style-src", "img-src",
                                              "object-src", "connect-src"} or not sources
                or not set(sources) <= {"'self'", "file:", "'none'", "data:"}):
            raise PreviewError("无法保留原页面的内容安全策略。")
        directives[name] = set(sources)
    for name in ("script-src", "style-src"):
        sources = directives.get(name, directives.get("default-src", set()))
        if "'self'" not in sources or not sources <= {"'self'", "file:"}:
            raise PreviewError("原页面未授权本地脚本或样式。")


class _StaticDocument(HTMLParser):
    def __init__(self, files: _Files):
        super().__init__()
        self.files = files
        self.parts: list[str] = []
        self.scripts: list[str] = []
        self.inline = ""
        self.external = False
        self.local_policy = False
        self.inline_content = False

    def _style(self, source: str) -> None:
        if re.search(r"</style|@import|url\s*\(", source, re.I):
            raise PreviewError("暂不支持附带额外资源的样式。")
        self.parts.append(f"<style>{source}</style>")

    def _script(self, source: str) -> None:
        if len(self.scripts) >= _MAX_SCRIPT_COUNT or re.search(r"</script", source, re.I):
            raise PreviewError("不支持该脚本格式。")
        if re.search(r"\blocation\s*(?:\.\s*(?:href|assign|replace)\b|=)|\bwindow\s*\.\s*open\s*\(", source):
            raise PreviewError("静态预览不允许页面导航。")
        self.scripts.append(source)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = {name: value or "" for name, value in attrs}
        if len(fields) != len(attrs) or self.inline:
            raise PreviewError("页面包含有歧义的标签。")
        if tag in {"html", "head", "body"}:
            safe = {k: v for k, v in fields.items() if k in {"id", "class", "lang", "dir"}}
        elif tag == "meta":
            if "http-equiv" in fields:
                if (fields["http-equiv"].lower() != "content-security-policy"
                        or set(fields) != {"http-equiv", "content"} or self.local_policy):
                    raise PreviewError("不支持页面重定向或其他元数据。")
                _check_local_policy(fields["content"])
                self.local_policy = True
                return
            if "charset" in fields:
                return
            if fields.get("name", "").lower() not in {"viewport", "theme-color", "description", "color-scheme"}:
                raise PreviewError("不支持页面重定向或其他元数据。")
            safe = {k: v for k, v in fields.items() if k in {"name", "content"}}
        elif tag == "link" and fields.get("rel", "").lower() == "stylesheet":
            self._style(self.files.read(fields.get("href", ""), ".css"))
            return
        elif tag == "style":
            self.inline_content = True
            self.inline = tag
            return
        elif tag == "script":
            if fields.get("type", "").lower() not in {"", "text/javascript", "application/javascript"}:
                raise PreviewError("静态预览只支持传统 JavaScript 脚本。")
            self.inline = tag
            self.external = "src" in fields
            if not self.external:
                self.inline_content = True
            if self.external:
                self._script(self.files.read(fields["src"], ".js"))
            return
        elif tag in _TAGS:
            safe = {k: v for k, v in fields.items()
                    if k in _ATTRIBUTES or re.fullmatch(r"(?:data|aria)-[a-z0-9_-]+", k)}
            if safe != fields:
                raise PreviewError("页面含不支持的属性或内联事件。")
        else:
            raise PreviewError("不支持该页面结构，请查看交付说明。")
        if "style" in safe:
            self.inline_content = True
        rendered = "".join(f' {k}="{escape(v, quote=True)}"' for k, v in safe.items())
        self.parts.append(f"<{tag}{rendered}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"style", "script"}:
            self.inline = ""
        elif tag in _TAGS or tag == "head":
            self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.inline == "style":
            self._style(data)
        elif self.inline == "script":
            if not self.external:
                self._script(data)
        else:
            self.parts.append(escape(data, quote=False))

    def render(self) -> str:
        if self.local_policy and self.inline_content:
            raise PreviewError("原页面的策略未授权内联脚本或样式。")
        if self.inline:
            raise PreviewError("脚本或样式标签不完整。")
        hashes = sorted({base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in self.scripts})
        sources = " ".join(f"'sha256-{digest}'" for digest in hashes) or "'none'"
        csp = (f"default-src 'none'; script-src {sources}; style-src 'unsafe-inline'; "
               "connect-src 'none'; object-src 'none'; frame-src 'none'; worker-src 'none'; "
               "form-action 'none'; base-uri 'none'")
        prologue = ('<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
                    f'<meta http-equiv="Content-Security-Policy" content="{csp}">')
        # Classic deferred scripts run in declaration order after all elements exist.
        return (prologue + "".join(self.parts) +
                "".join(f"<script>{s}</script>" for s in self.scripts) + "</body></html>")


def preview_bundle(root: Path | None, state: Path, commit: str) -> dict:
    if root is None:
        raise PreviewError("当前项目没有可用的仓库。")
    files = _Files(root, state, commit)
    document = _StaticDocument(files)
    try:
        document.feed(files.read("index.html", ".html"))
        document.close()
        html = document.render()
    except (UnicodeError, AssertionError) as exc:
        raise PreviewError("预览只支持有效的 UTF-8 HTML、CSS 和 JavaScript。") from exc
    manifest = [{"path": path, "sha256": digest} for path, digest in sorted(files.files.items())]
    return {"html": html, "commit": commit, "entry": "index.html", "files": manifest,
            "digest": digest_json([commit, manifest])}
