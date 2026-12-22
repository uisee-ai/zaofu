"""Exercise the file reader used by Files and the checkpoint selection used by replies."""

import base64
import os
from pathlib import Path
import subprocess

import pytest

from zf.web.main_bot_checkpoints import list_workspace_files, read_workspace_file

ENTRY = '<link rel="stylesheet" href="src/play.css"><canvas></canvas><script src="src/play.js"></script>'
SCRIPT = 'document.querySelector("canvas").width = 522'
STYLE = 'canvas { color: navy; }'
BUNDLE = f'<style>\n{STYLE}</style><canvas></canvas><script>\n{SCRIPT}</script>'
PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


@pytest.fixture
def game(tmp_path: Path) -> Path:
    root = tmp_path / "games"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], check=True, cwd=root)
    (root / ".gitignore").write_text("/dist/\n")
    (root / "dist").mkdir()
    (root / "src").mkdir()
    (root / "index.html").write_text(ENTRY)
    (root / "src/play.js").write_text(SCRIPT)
    (root / "src/play.css").write_text(STYLE)
    (root / "dist/frog.html").write_text(BUNDLE)
    return root


def test_files_lists_ignored_page_without_exposing_arbitrary_ignored_files(game):
    (game / "dist/key.txt").write_text("not an entry")
    (game / "dist/.config.html").write_text("hidden")
    (game / "dist/linked.html").symlink_to(game / "index.html")
    assert [f["path"] for f in list_workspace_files(game, query="dist/")] == ["dist/frog.html"]


def test_live_assets_match_the_bundle_and_reject_stale_outputs(game):
    def read():
        return read_workspace_file(game, "index.html")

    live = read()
    assert live["content"] == ENTRY
    assert live["preview"]["html"] == BUNDLE
    assert live["preview"]["entry"] == "dist/frog.html"
    (game / "src/play.js").write_text("playNewGame()")
    preview = read()["preview"]
    assert "playNewGame()" in preview["html"] and "entry" not in preview


def test_deferred_scripts_run_after_markup_without_executing_fallback_text(game):
    (game / "index.html").write_text(
        '<head><script defer src="src/play.js">ignored()</script></head>'
        '<body><canvas></canvas><script src="src/play.js">ignored()</script></body>'
    )
    page = read_workspace_file(game, "index.html")["preview"]["html"]
    assert "ignored()" not in page
    assert page.count(SCRIPT) == 2
    assert page.index("<canvas>") < page.index(SCRIPT) < page.rindex(SCRIPT) < page.index("</body>")


def test_css_and_images_inline_from_the_owning_folder(game):
    (game / "pixel.png").write_bytes(PIXEL)
    (game / "src/play.css").write_text('body {background:url("../pixel.png?v=1")}')
    (game / "index.html").write_text(ENTRY + '<img alt="ok" src="pixel.png">')
    page = read_workspace_file(game, "index.html")["preview"]["html"]
    assert page.count("data:image/png;base64,") == 2
    assert "src/play" not in page and "pixel.png" not in page
    assert read_workspace_file(game, "pixel.png")["preview"]["media"].endswith(base64.b64encode(PIXEL).decode())


@pytest.mark.parametrize("ref", [
    "../outside.js", "%2E%2E/outside.js", "/src/play.js", "//test.invalid/play.js", "https://test.invalid/a.js",
    ".git/config.js", "private/data.js", "symlink.js", "hardlink.js", "src/escape/code.js", "wrong.txt",
    "node_modules/alias.js", "missing.js", "bad.js", "too-big.js", "../../src/play.js",
])
def test_fail_closed_for_unsafe_or_incomplete_assets(game, ref):
    (game.parent / "outside.js").write_text("outside()")
    (game.parent / "code.js").write_text("outside()")
    (game / "symlink.js").symlink_to(game.parent / "outside.js")
    (game / "src/escape").symlink_to(game.parent, target_is_directory=True)
    os.link(game.parent / "outside.js", game / "hardlink.js")
    for name in (".git/config.js", "private/data.js", "wrong.txt", "node_modules/alias.js"):
        (game / name).parent.mkdir(exist_ok=True)
        (game / name).write_text("sensitive()")
    (game / "bad.js").write_text("</script><script>bad()")
    (game / "too-big.js").write_bytes(b"X" * 2_097_152)
    (game / "index.html").write_text(f'<script src="{ref}"></script>')
    assert read_workspace_file(game, "index.html", state_dir=game / "private")["preview"] == {"error": "assets"}


def test_bounded_media_and_filtered_outputs(game):
    for name, data in (("invalid.png", b"<html>"), ("bad.pdf", b"wrong"), ("big.pdf", b"%PDF-" + b"0"*8_388_608),
                       ("active.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>')):
        (game / name).write_bytes(data)
        assert read_workspace_file(game, name)["preview"] == {"error": "media"}
    assert not list_workspace_files(game, state_dir=game / "dist", query="dist/")
    (game / "doc.pdf").write_bytes(b"%PDF-1.7\n")
    assert read_workspace_file(game, "doc.pdf")["preview"]["media"].startswith("data:application/pdf;base64,")
