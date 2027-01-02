"""Diff headers in Python verification helpers are display labels, not file reads."""

from types import SimpleNamespace

import pytest

from tests.test_light_flow import _light_config
from zf.runtime.light_flow import light_preview_scope_blockers
from zf.runtime.task_map import verification_scope_errors

CHECK = """python3 - <<'PY'
import difflib
path = 'docs/export.md'
after = open(path, 'rb').readlines()
for line in difflib.diff_bytes(difflib.unified_diff, [], after, fromfile=b'before/docs/export.md', tofile=b'after/docs/export.md'):
    print(line)
PY"""


@pytest.mark.parametrize("path", ["docs/export.md", "before/docs/export.md", "other/private.md"])
def test_light_preview_scopes_the_actual_input_even_when_it_matches_a_label(tmp_path, path):
    config = _light_config()
    command = CHECK.replace("path = 'docs/export.md'", f"path = '{path}'")
    config.quality_gates = {"static": SimpleNamespace(enabled=True, required_checks=[command])}
    blockers = light_preview_scope_blockers(
        config, flow_kind="prd", state_dir=tmp_path,
        requirement={"request_id": "export", "scope": ["docs/export.md"], "source_refs": {"integration_review": True}},
    )
    if path == "docs/export.md":
        assert not blockers
    else:
        assert [b["kind"] for b in blockers] == ["verification_path_out_of_scope"]
        assert repr(path) in blockers[0]["message"]


@pytest.mark.parametrize("command", [
    CHECK.replace("difflib.diff_bytes", "write_report"),
    CHECK.replace("difflib.unified_diff", "custom_diff"),
    CHECK.replace("import difflib", "import another_module as difflib"),
    CHECK.replace("path =", "from writer import difflib\npath ="),
    CHECK.replace("path =", "difflib.diff_bytes = write_report\npath ="),
    CHECK.replace("path =", "difflib = custom\npath ="),
    CHECK.replace("tofile=b", "tofile=read_bytes(b").replace("md'):", "md')):"),
    CHECK.replace("import difflib", "broken syntax"),
    CHECK.replace("<<'PY'", "<<PY"),
    "cp fromfile=before/docs/export.md tofile=after/docs/export.md",
])
def test_unverified_label_arguments_stay_in_scope(command):
    errors = verification_scope_errors({"allowed_paths": ["docs/export.md"]}, command, payload={})
    assert any("outside" in error and "after/docs/export.md" in error for error in errors)


@pytest.mark.parametrize("function", ["unified_diff", "context_diff"])
def test_inline_text_headers_do_not_hide_the_adjacent_real_file(function):
    command = f"""python - <<"END"
import difflib
title = '对照'; difflib.{function}([], [], fromfile='a/docs/export.md', tofile='b/docs/export.md'); path = 'b/docs/export.md'
END"""
    errors = verification_scope_errors({"allowed_paths": ["docs/export.md"]}, command, payload={})
    assert len(errors) == 1 and repr("b/docs/export.md") in errors[0]
