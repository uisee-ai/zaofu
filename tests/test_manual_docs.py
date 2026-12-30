from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path
from types import ModuleType

import pytest

from zf.cli.main import build_parser


ROOT = Path(__file__).resolve().parents[1]


def _load_manual_docs() -> ModuleType:
    path = ROOT / "scripts" / "manual-docs.py"
    spec = importlib.util.spec_from_file_location("zf_manual_docs", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["zf_manual_docs"] = module
    spec.loader.exec_module(module)
    return module


def _load_script(name: str, module_name: str) -> ModuleType:
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_public_guides_are_bilingual_and_linked_from_their_readme() -> None:
    docs = _load_manual_docs()
    guides = {
        lang: {docs.MANUAL_DIR / f"{topic}{suffix}.md" for topic in ("quickstart", "architecture")}
        for lang, suffix in (("zh", ""), ("en", ".en"))
    }
    assert set(docs.MANUAL_DIR.rglob("*.md")) == guides["zh"] | guides["en"]
    for lang, expected in guides.items():
        assert docs._guide_links(lang) == expected


def test_coverage_report_is_available_on_demand(capsys: pytest.CaptureFixture[str]) -> None:
    docs = _load_manual_docs()
    for lang, title in (("en", "ZaoFu Capability Coverage Catalog"), ("zh", "ZaoFu 能力覆盖清单")):
        assert docs.main(["generate", "--language", lang]) == 0
        report = capsys.readouterr().out
        assert title in report
        assert "controlled-workflow-start" in report
        assert "(docs/manual/quickstart.en.md)" in report
        assert "(docs/manual/architecture.md)" in report


def test_readme_links_cover_html_and_both_targets_of_a_video_preview() -> None:
    docs = _load_manual_docs()
    links = docs._local_links(
        ROOT / "README.md",
        '[![preview](hero.png)](overview.mp4) <a href="guide.md#install">Start</a>',
    )
    assert set(links.values()) == {ROOT / name for name in ("hero.png", "overview.mp4", "guide.md")}


def test_both_readmes_open_the_same_player_and_offer_the_original_mp4() -> None:
    player = (
        "https://htmlpreview.github.io/?https://github.com/uisee-ai/zaofu/"
        "blob/dev_nightly_1225/assets/readme/watch.html"
    )
    preview = "assets/readme/aeris-preview.gif"
    video = "assets/readme/zaofu-threejs.mp4"
    with (ROOT / preview).open("rb") as stream:
        header = stream.read(1024)
        assert header.startswith(b"GIF89a")
        assert b"NETSCAPE2.0" in header
    with (ROOT / video).open("rb") as stream:
        assert stream.read(8)[4:] == b"ftyp"
    docs = _load_manual_docs()
    for name in ("README.md", "README.zh-CN.md"):
        source = ROOT / name
        readme = source.read_text(encoding="utf-8")
        assert f"]({preview})]({player})" in readme
        assert f'href="{player}"' in readme
        assert f'href="{video}?raw=1"' in readme
        targets = docs._local_links(source, readme)
        assert {link for link, path in targets.items() if path.suffix == ".mp4"} == {f"{video}?raw=1"}
        assert targets[f"{video}?raw=1"] == ROOT / video


def test_demo_player_uses_the_local_poster_and_one_video_source() -> None:
    assets = ROOT / "assets" / "readme"
    html = (assets / "watch.html").read_text(encoding="utf-8")
    assert "<video controls" in html
    assert 'poster="aeris.png"' in html
    assert html.count("<source ") == 1
    assert '<source src="zaofu-threejs.mp4" type="video/mp4">' in html
    with (assets / "aeris.png").open("rb") as preview:
        header = preview.read(24)
        assert header[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", header[16:24]) == (1920, 1080)


def test_manual_docs_currentness_gate_is_green() -> None:
    manual_docs = _load_manual_docs()

    assert manual_docs.currentness_errors() == []


def test_user_manual_does_not_depend_on_design_docs() -> None:
    manual_docs = _load_manual_docs()

    assert manual_docs.design_reference_errors() == []
    coverage = manual_docs.load_coverage()
    assert all("design" not in capability for capability in coverage["capabilities"])


def test_manual_cli_examples_and_execution_matrix_track_parser() -> None:
    manual_docs = _load_manual_docs()
    commands = _load_script("manual_commands.py", "zf_manual_commands_test")
    smoke = _load_script("manual-command-smoke.py", "zf_manual_command_smoke")

    assert smoke.DEFAULT_MATRIX == commands.COMMAND_MATRIX
    assert manual_docs.command_contract_errors() == []


def test_workflow_scope_can_name_a_new_file_but_scripts_must_exist(tmp_path: Path) -> None:
    commands = _load_script("manual_commands.py", "zf_manual_commands_test")
    commands.ROOT = tmp_path
    (tmp_path / "guide.md").write_text(
        "```bash\n"
        "zf workflow run 'Add Undo' --scope tests/test_notes.py\n"
        "python scripts/missing.py\n"
        "```\n",
        encoding="utf-8",
    )
    assert commands.local_command_reference_errors(tmp_path) == [
        "guide.md:3: missing repo-local command path 'scripts/missing.py'"
    ]


def test_guide_heredocs_and_output_paths_are_not_commands(tmp_path: Path) -> None:
    commands = _load_script("manual_commands.py", "zf_manual_commands_test")
    commands.ROOT = tmp_path
    (tmp_path / "guide.md").write_text(
        "```bash\n"
        "cat > tests/test_notes.py <<'END'\n"
        "zf invalid-command scripts/example.py\n"
        "END\n"
        "cat << 'PRD' >> tests/notes.md\n"
        "Only edit tests/test_notes.py.\n"
        "PRD\n"
        "zf status --workers 2> tests/errors.txt\n"
        "python scripts/missing.py > tests/result.txt\n"
        "```\n",
        encoding="utf-8",
    )
    snippets = commands.collect_manual_commands(tmp_path)
    assert [(s.line, s.argv) for s in snippets] == [(8, ("status", "--workers"))]
    assert commands.local_command_reference_errors(tmp_path) == [
        "guide.md:9: missing repo-local command path 'scripts/missing.py'"
    ]


def test_manual_command_contract_rejects_unknown_cli_option() -> None:
    commands = _load_script("manual_commands.py", "zf_manual_commands_test")

    error, path = commands.validate_command_argv(
        ("status", "--workers", "--state-dir", "/tmp/state"),
        build_parser(),
    )

    assert path == ("zf", "status")
    assert error == "unknown option '--state-dir' for zf status"


def test_manual_smoke_terminal_evidence_is_tolerant_and_payload_specific(
    tmp_path: Path,
) -> None:
    smoke = _load_script("manual-command-smoke.py", "zf_manual_command_smoke")
    events = tmp_path / "events.jsonl"
    events.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "task.status_changed",
                        "id": "evt-old",
                        "task_id": "TASK-1",
                        "payload": {"to": "in_progress"},
                    }
                ),
                "{broken",
                json.dumps(
                    {
                        "type": "task.status_changed",
                        "id": "evt-done",
                        "ts": "2026-08-03T00:00:00+00:00",
                        "task_id": "TASK-1",
                        "payload": {"to": "done"},
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    evidence, malformed = smoke.terminal_evidence(
        events,
        [
            {
                "event_type": "task.status_changed",
                "task_id": "TASK-1",
                "payload": {"to": "done"},
            }
        ],
    )

    assert malformed == [2]
    assert evidence[0]["found"] is True
    assert evidence[0]["event_id"] == "evt-done"
    assert evidence[0]["line"] == 3


def test_manual_smoke_state_change_scope_is_explicit() -> None:
    smoke = _load_script("manual-command-smoke.py", "zf_manual_command_scope")

    assert smoke._unexpected_state_changes(
        "completed-project-projection-refresh",
        ["projections/read_model.sqlite"],
        "completed-original",
    ) == []
    assert smoke._unexpected_state_changes(
        "completed-project-projection-refresh",
        ["events.jsonl"],
        "completed-original",
    ) == ["events.jsonl"]


def test_release_capability_template_passes_smoke_gate() -> None:
    manual_docs = _load_manual_docs()
    template = manual_docs.REFERENCE_DIR / "release-capability-template.md"

    assert manual_docs.release_errors(template, ["controlled-workflow-start"]) == []


def test_release_check_rejects_unrelated_guide(tmp_path: Path) -> None:
    docs = _load_manual_docs()
    template = (docs.REFERENCE_DIR / "release-capability-template.md").read_text(encoding="utf-8")
    notes = tmp_path / "release.md"
    notes.write_text(
        template.replace("../../docs/manual/quickstart.en.md", "/docs/manual/architecture.en.md"),
        encoding="utf-8",
    )
    assert docs.release_errors(notes, ["controlled-workflow-start"]) == [
        "controlled-workflow-start: Manual / 文档 must link a cataloged manual"
    ]
