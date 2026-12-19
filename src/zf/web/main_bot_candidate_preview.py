"""Produce a bounded srcDoc from the *verified Git tree*, never a mutable checkout.

The index can declare classic scripts, styles, and passive SVG backgrounds.
The caller supplies the verified commit. The isolated document is
separate from the existing, deliberately inline-only HTML snippet preview.
"""

from __future__ import annotations

import base64
import hashlib
import re
import subprocess
import xml.etree.ElementTree as ET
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


def _unchanged_plan(root: Path, row: bytes, plans: dict[str, str]) -> bool:
    # A path match alone would hide local edits. Only classify an exact, untracked copy.
    if not row.startswith(b"?? docs/plans/"):
        return False
    try:
        name = row[3:].decode("utf-8")
    except UnicodeError:
        return False
    expected = plans.get(name)
    if not expected or len(expected) > _MAX_BYTES:
        return False
    path = root / name
    try:
        if path.resolve() != path or not path.is_file():
            return False
        with path.open("rb") as stream:
            return stream.read(_MAX_BYTES + 1) == expected.encode("utf-8")
    except (OSError, RuntimeError, UnicodeError):
        return False


def root_status(root: Path | None, state: Path, *, plans: dict[str, str] | None = None) -> dict:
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
        # Keep untracked directories collapsed outside the planner's output tree.
        if plans:
            for directory in (b"docs/", b"docs/plans/"):
                marker = b"?? " + directory
                if marker in rows:
                    rows.remove(marker)
                    paths = _git(root, "ls-files", "--others", "--exclude-standard", "-z", "--",
                                 directory.decode()).split(b"\0")
                    rows.extend(b"?? " + path for path in paths if path)
                    break
        changes = [row for row in rows if row and not any(
            row[3:].startswith((name + "/").encode()) for name in excluded
        )]
        copies = sum(_unchanged_plan(root, row, plans) for row in changes) if plans else 0
        summary.update(dirty=bool(changes), plan_files=copies, has_other_changes=len(changes) > copies)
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
# form target, nested document, event attribute, URL or alternate resource loader.
_TAGS = frozenset("""
    title main article aside header footer section nav div span em strong b i small p
    h1 h2 h3 h4 h5 h6 label button br hr canvas progress meter output ul ol li dl dt dd
    details summary dialog form input select option textarea fieldset legend kbd mark pre code time sub sup table thead tbody tr th td
""".split())
_ATTRIBUTES = frozenset("""
    id class role style title disabled hidden tabindex type name value width height min max
    dir lang translate inert open autofocus accesskey draggable datetime
""".split())


_FORM_FIELDS = {
    "label": {"for"},
    "input": {"placeholder", "required", "readonly", "checked", "maxlength", "minlength",
              "step", "autocomplete", "autocapitalize", "spellcheck", "inputmode"},
    "textarea": {"placeholder", "required", "readonly", "rows", "cols", "maxlength"},
    "select": {"required", "multiple"},
    "option": {"selected"},
}
_SHAPES = frozenset("svg symbol use g defs path circle ellipse rect line polygon polyline".split())
_PAINT = frozenset("xmlns viewbox d cx cy r rx ry x y x1 y1 x2 y2 fill fill-rule stroke stroke-width "
                   "stroke-linejoin stroke-linecap points transform opacity".split())


def _image_url(raw: str) -> str:
    # A CSS image never becomes an active document. Reject foreign elements and nonlocal references too.
    if re.search(r"<!(?!--)|<\?", raw):
        raise PreviewError("预览仅支持静态 SVG。")
    try:
        svg = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise PreviewError("SVG 格式无效。") from exc
    namespace = "{http://www.w3.org/2000/svg}"
    if svg.tag != namespace + "svg":
        raise PreviewError("SVG 命名空间无效。")
    allowed = _SHAPES | {"title", "linearGradient", "radialGradient", "stop", "filter",
                         "feColorMatrix", "feTurbulence"}
    for node in svg.iter():
        if not node.tag.startswith(namespace) or node.tag[len(namespace):] not in allowed:
            raise PreviewError("SVG 含不支持的元素。")
        for key, value in node.attrib.items():
            if (key.lower().startswith("on") or key == "style" or "}" in key
                    or (key == "href" and not re.fullmatch(r"#[\w-]+", value))
                    or ("url" in value.lower() and not re.fullmatch(r"url\(#[\w-]+\)", value))):
                raise PreviewError("SVG 不允许事件和外部资源。")
    return "url(data:image/svg+xml;base64," + base64.b64encode(raw.encode()).decode() + ")"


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
        self.local_forms = False
        self.images = False
        self.svg_depth = 0
        self.inline_content = False

    def _style(self, source: str, directory: str = "") -> None:
        def asset(match: re.Match[str]) -> str:
            self.images = True
            path = directory + match[2].removeprefix("./")
            return _image_url(self.files.read(path, ".svg"))

        token = re.compile(r"""url\(\s*(['"]?)([\w./-]+\.svg)\1\s*\)""", re.I)
        if re.search(r"</style|@import|url\s*\(", token.sub("", source), re.I):
            raise PreviewError("暂不支持附带额外资源的样式。")
        self.parts.append(f"<style>{token.sub(asset, source)}</style>")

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
        if tag == "svg" or self.svg_depth:
            if tag not in _SHAPES:
                raise PreviewError("不支持交互式 SVG 元素。")
            if tag == "svg":
                self.svg_depth += 1
            for key, value in fields.items():
                if key == "href" and tag == "use" and re.fullmatch(r"#[\w-]+", value):
                    continue
                if (key not in (_PAINT | {"class", "id", "role", "width", "height"})
                        and not key.startswith("aria-")) or re.search(r"url|\\", value, re.I):
                    raise PreviewError("不支持外部 SVG 引用或事件。")
            safe = fields
        elif tag in {"html", "head", "body"}:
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
            path = fields.get("href", "").removeprefix("./")
            self._style(self.files.read(path, ".css"), path[:path.rfind("/") + 1])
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
            if tag == "form":
                self.local_forms = True
            if tag == "input" and fields.get("type", "text").lower() not in {
                "text", "number", "checkbox", "radio", "button", "submit", "range", "search"
            }:
                raise PreviewError("不支持此输入类型。")
            safe = {k: v for k, v in fields.items()
                    if k in _ATTRIBUTES or k in _FORM_FIELDS.get(tag, ()) or re.fullmatch(r"(?:data|aria)-[a-z0-9_-]+", k)}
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
        elif tag in _SHAPES and self.svg_depth:
            if tag == "svg":
                self.svg_depth -= 1
            self.parts.append(f"</{tag}>")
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
        if self.svg_depth or (self.local_policy and self.images):
            raise PreviewError("SVG 未闭合或原页面策略限制图形资源。")
        if self.inline:
            raise PreviewError("脚本或样式标签不完整。")
        hashes = sorted({base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in self.scripts})
        sources = " ".join(f"'sha256-{digest}'" for digest in hashes) or "'none'"
        csp = (f"default-src 'none'; script-src {sources}; style-src 'unsafe-inline'; "
               "connect-src 'none'; object-src 'none'; frame-src 'none'; worker-src 'none'; "
               "form-action 'none'; base-uri 'none'")
        if self.images:
            csp += "; img-src data:"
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
    return {"local_forms": document.local_forms, "html": html, "commit": commit, "entry": "index.html", "files": manifest,
            "digest": digest_json([commit, manifest])}
