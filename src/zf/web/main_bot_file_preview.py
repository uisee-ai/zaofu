"""Bounded, read-only assets for the Main Agent file reader.

The caller chooses either a server-selected Git tree or the current checkout.
A missing historical dependency must never fall back to the live filesystem.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from contextlib import contextmanager
from html import escape
from html.parser import HTMLParser
import os
from pathlib import Path, PurePosixPath
import re
import stat
from urllib.parse import unquote, urlsplit

from zf.runtime.checkout_service import service_output
from zf.web.main_bot_candidate_preview import _image_url
from zf.web.main_bot_checkpoint_git import git_bytes, git_output

HTML = (".html", ".htm")
MARKDOWN = (".md", ".markdown")
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
MEDIA = (*IMAGES, ".pdf")
OUTPUTS = ("dist", "build", "out")
MAX_MEDIA = 8 * 1024 * 1024
MAX_HTML = 2 * 1024 * 1024
_MAX_RESOURCES = 48
_CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^'"()]*?))\s*\)""", re.I)


def output_path(path: str) -> bool:
    return path.partition("/")[0] in OUTPUTS and path.lower().endswith(HTML + MARKDOWN + MEDIA)


def _check(root: Path, state: Path | None, path: str) -> None:
    resolved_root = root.resolve()
    resolved_state = state.resolve() if state else None
    if (not path or len(path) > 1024 or re.search(r"[\\:\x00-\x1f]", path)
            or any(not part or part.startswith(".") or part == "node_modules" for part in path.split("/"))
            or (resolved_state and resolved_state.is_relative_to(resolved_root)
                and (resolved_root / path).is_relative_to(resolved_state))):
        raise ValueError("unsafe path")


@contextmanager
def _directory(root: Path, parts: list[str]) -> Iterator[int]:
    """Walk relative to directory descriptors so parent links cannot redirect a read."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def output_files(root: Path, state: Path | None) -> Iterator[str]:
    """Only expose supported files in conventional output folders, not all ignored files."""
    pending = list(OUTPUTS)
    seen = 0
    while pending:
        folder = pending.pop(0)
        try:
            _check(root, state, folder)
            with _directory(root, folder.split("/")) as fd, os.scandir(fd) as items:
                for item in items:
                    seen += 1
                    if seen > 512:
                        return
                    path = folder + "/" + item.name
                    try:
                        _check(root, state, path)
                    except ValueError:
                        continue
                    if item.is_dir(follow_symlinks=False) and path.count("/") <= 3:
                        pending.append(path)
                    elif output_path(path) and item.is_file(follow_symlinks=False):
                        info = item.stat(follow_symlinks=False)
                        if info.st_nlink == 1 and info.st_size <= MAX_MEDIA:
                            yield path
        except (OSError, ValueError):
            continue


def current_bytes(root: Path, state: Path | None, path: str, limit: int) -> tuple[bytes, int]:
    _check(root, state, path)
    *parts, name = path.split("/")
    with _directory(root, parts) as folder:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("not a regular file")
            return stream.read(limit + 1), info.st_size


def media_url(path: str, data: bytes) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    if not data or len(data) > MAX_MEDIA:
        raise ValueError("media size")
    if suffix == ".svg":
        return _image_url(data.decode("utf-8-sig"))[4:-1]
    types = {
        ".png": ("image/png", b"\x89PNG\r\n\x1a\n"), ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
        ".jpg": ("image/jpeg", b"\xff\xd8\xff"), ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
        ".webp": ("image/webp", b"RIFF"), ".pdf": ("application/pdf", b"%PDF-"),
    }
    mime, signature = types[suffix]
    if not data.startswith(signature) or (suffix == ".webp" and data[8:12] != b"WEBP"):
        raise ValueError("media type")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


class PreviewFiles:
    def __init__(self, root: Path, state: Path | None, tree: str = "", env: dict[str, str] | None = None):
        self.root = root
        self.state = state.resolve() if state else None
        self.tree = tree
        self.env = env
        self.remaining = MAX_HTML
        self.count = 0

    def read(self, path: str, limit: int) -> tuple[bytes, str]:
        _check(self.root, self.state, path)
        if not self.tree:
            data, _ = current_bytes(self.root, self.state, path, limit)
            if len(data) > limit:
                raise ValueError("asset size")
            return data, ""
        record = git_output(self.root, "ls-tree", "-lz", self.tree, "--", ":(literal)" + path, env=self.env)
        info, _, actual = record.partition("\t")
        if actual != path + "\0":
            raise ValueError("missing asset")
        mode, kind, oid, size = info.split()
        if mode not in ("100644", "100755") or kind != "blob" or int(size) > limit:
            raise ValueError("not a bounded Git blob")
        data = git_bytes(self.root, "cat-file", "blob", oid, env=self.env)
        if len(data) != int(size):
            raise ValueError("incomplete asset")
        return data, oid

    def resource(self, source: str, ref: str, extensions: tuple[str, ...]) -> tuple[str, bytes]:
        url = urlsplit(ref.strip())
        if url.scheme or url.netloc or ref.strip().startswith(("/", "\\")):
            raise ValueError("remote asset")
        parts = source.split("/")[:-1]
        for part in unquote(url.path, errors="strict").split("/"):
            if part == ".":
                continue
            if part == "..":
                if not parts:
                    raise ValueError("asset escapes project")
                parts.pop()
            else:
                parts.append(part)
        path = "/".join(parts)
        self.count += 1
        if not path.lower().endswith(extensions) or self.count > _MAX_RESOURCES:
            raise ValueError("unsupported asset")
        data, _ = self.read(path, self.remaining)
        self.remaining -= len(data)
        return path, data

    def image(self, source: str, ref: str) -> str:
        if ref.startswith(("data:image/", "#")):
            return ref
        return media_url(*self.resource(source, ref, IMAGES))

    def page(self, path: str, source: str) -> dict[str, str]:
        try:
            self.remaining -= len(source.encode())
            parser = _Page(self, path, source)
            parser.feed(source)
            parser.close()
            if not parser.edits and not parser.external:
                return {}
            html = parser.apply()
            content = html.encode()
            if len(content) > MAX_HTML:
                raise ValueError("page size")
            # Prefer an independent build only when every byte matches the resolved page.
            if not self.tree and not output_path(path):
                for index, candidate in enumerate(output_files(self.root, self.state)):
                    if index >= 32:
                        break
                    if not candidate.lower().endswith(HTML):
                        continue
                    try:
                        if (self.root / candidate).lstat().st_size != len(content):
                            continue
                        raw, _ = self.read(candidate, len(content))
                    except (ValueError, OSError):
                        continue
                    if raw == content:
                        return {"html": raw.decode(), "entry": candidate}
            return {"html": html}
        except (OSError, RuntimeError, ValueError, AssertionError):
            return {"error": "assets"}


def _text(raw: bytes) -> str:
    text = raw.decode("utf-8-sig")
    if "\0" in text or "PRIVATE KEY-----" in text or service_output(text) != text:
        raise ValueError("unsafe text asset")
    return text


class _Page(HTMLParser):
    """Replace resource tags at their original offsets, preserving all other source text."""

    def __init__(self, files: PreviewFiles, path: str, source: str):
        super().__init__(convert_charrefs=False)
        self.files, self.path, self.source = files, path, source
        self.lines = [0, *(m.end() for m in re.finditer("\n", source))]
        self.edits: list[tuple[int, int, str]] = []
        self.style = False
        self.external: tuple[int, str, bool] | None = None
        self.deferred: list[str] = []

    def source_offset(self) -> int:
        line, col = self.getpos()
        return self.lines[line - 1] + col

    def replace(self, old: str, new: str) -> None:
        if old == new:
            return
        start = self.source_offset()
        self.edits.append((start, start + len(old), new))

    def apply(self) -> str:
        if self.external:
            raise ValueError("unclosed script")
        chunks, pos = [], 0
        for start, end, new in self.edits:
            chunks.extend([self.source[pos:start], new])
            pos = end
        return "".join(chunks) + self.source[pos:] + "".join(self.deferred)

    def css(self, source: str, css: str) -> str:
        if re.search(r"</style|@import\b", css, re.I):
            raise ValueError("unsafe stylesheet")

        def inline(match: re.Match[str]) -> str:
            ref = next(value for value in match.groups() if value is not None)
            return 'url("' + self.files.image(source, ref) + '")'

        return _CSS_URL.sub(inline, css)

    def handle_data(self, data: str) -> None:
        if self.style:
            self.replace(data, self.css(self.path, data))

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self.style = False
        elif tag == "script" and self.external:
            # Browsers ignore the body of a script with a src attribute.
            start, script, defer = self.external
            end = self.source.index(">", self.source_offset()) + 1
            self.edits.append((start, end, "" if defer else script))
            if defer:
                self.deferred.append(script)
            self.external = None
        elif tag == "body" and self.deferred:
            self.replace("", "".join(self.deferred))
            self.deferred.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "style":
            self.style = True
        fields = {key: value or "" for key, value in attrs}
        raw = self.get_starttag_text()
        if tag == "script" and "src" in fields:
            if "integrity" in fields or "async" in fields or raw.endswith("/>"):
                raise ValueError("unsupported loader")
            _, data = self.files.resource(self.path, fields.pop("src"), (".js", ".mjs"))
            script = _text(data)
            if re.search(r"</script", script, re.I):
                raise ValueError("unsafe script")
            defer = fields.pop("defer", None) is not None and fields.get("type", "").lower() != "module"
            self.external = self.source_offset(), _tag(tag, fields) + "\n" + script + "</script>", defer
        elif tag == "link" and "stylesheet" in fields.get("rel", "").lower().split():
            if "integrity" in fields:
                raise ValueError("unsupported loader")
            path, data = self.files.resource(self.path, fields.get("href", ""), (".css",))
            keep = {k: v for k, v in fields.items() if k in ("media", "id", "title")}
            self.replace(raw, _tag("style", keep) + "\n" + self.css(path, _text(data)) + "</style>")
        else:
            if tag == "img" and fields.get("src"):
                fields["src"] = self.files.image(self.path, fields["src"])
                fields.pop("srcset", None)
            elif tag == "video" and fields.get("poster"):
                fields["poster"] = self.files.image(self.path, fields["poster"])
            elif "style" not in fields or "url(" not in fields["style"].lower():
                return
            if "style" in fields:
                fields["style"] = self.css(self.path, fields["style"])
            self.replace(raw, _tag(tag, fields))


def _tag(tag: str, fields: dict[str, str]) -> str:
    if any(not re.fullmatch(r"[\w:.-]+", key) for key in fields):
        raise ValueError("ambiguous attribute")
    return "<" + tag + "".join(f' {key}="{escape(value)}"' for key, value in fields.items()) + ">"
