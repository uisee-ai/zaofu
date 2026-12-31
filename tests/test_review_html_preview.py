"""File preview must match the exact regular file in a reviewed Git tree."""

import subprocess

from zf.web.main_bot_review import review_diff


def test_preview_regular_target_only(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    removed = tmp_path / "gone.html"
    removed.write_text("old")
    git("add", "--", removed.name)
    git("-c", "user.name=Example", "-c", "user.email=test@example.invalid", "commit", "-qm", "baseline")
    before = git("write-tree")
    removed.unlink()
    page = tmp_path / "duck[1].html"
    page.write_text("<h1>跳跳鸭</h1>")
    (tmp_path / "link.htm").symlink_to(page.name)
    (tmp_path / "text.txt").write_text("text")
    (tmp_path / "binary.html").write_bytes(b"\x00\x00")
    git("add", "--", removed.name, page.name, "link.htm", "text.txt", "binary.html")
    target = git("write-tree")
    expected = git("hash-object", page.name)
    page.write_text("later")
    result = review_diff(tmp_path / "state", tmp_path, base_tree=before, target_tree=target)
    assert result["file_count"] == 5
    assert {f["path"]: f["preview_blob"] for f in result["files"] if "preview_blob" in f} == {page.name: expected}
