"""The evaluation harness must keep answers and behavior out of selection prompts."""

from pathlib import Path
import runpy

import pytest

ROOT = Path(__file__).resolve().parents[1]
MOD = runpy.run_path(str(ROOT / "scripts/eval-developer-skills.py"))


def test_description_and_body_are_separate_and_bilingual():
    selection = MOD["probe"](ROOT, "selection")
    behavior = MOD["probe"](ROOT, "behavior")
    for sample in [selection, behavior]:
        assert set(sample) == {"instruction", "methods", "questions"}
        for i in range(1, 6):
            assert sample["questions"][f"zh-{i}"]["request"] != sample["questions"][f"en-{i}"]["request"]
    assert set(behavior["methods"]) == set(selection["methods"])
    for name, body in behavior["methods"].items():
        if name in selection["methods"]:
            assert selection["methods"][name] not in body
            assert body not in selection["methods"][name]
        assert body == (ROOT / "skills" / name / "SKILL.md").read_text().split("---", 2)[2].strip()


@pytest.mark.parametrize("phase", ["selection", "behavior"])
def test_missing_or_wrong_answers_do_not_pass(phase):
    _, answers = MOD["cases"](phase)
    count = 25 if phase == "selection" else 14
    assert MOD["score"](phase, answers)["passed"] == 2 * count
    answers["zh-5"] = "zf-verify-zaofu"
    result = MOD["score"](phase, answers)
    assert result["per_language"] == {"zh": count - 1, "en": count}
    assert result["false_activations"] == (["zh-5"] if phase == "selection" else [])
    del answers["en-1"]
    with pytest.raises(ValueError):
        MOD["score"](phase, answers)

def test_comparison_reads_the_selected_checkout_and_minimal_hides_methods(tmp_path):
    import json
    import shutil

    (tmp_path / "skills").mkdir()
    name = "zf-cr"
    shutil.copytree(ROOT / "skills" / name, tmp_path / "skills" / name)
    (tmp_path / "skills/publication.json").write_text(json.dumps({"developer_mirrors": [name]}))
    assert list(MOD["probe"](tmp_path, "selection")["methods"]) == [name]
    for phase in ("selection", "behavior"):
        full = MOD["probe"](ROOT, phase)
        control = MOD["probe"](ROOT, phase, minimal=True)
        assert control["questions"] == full["questions"]
        assert control["methods"].keys() == full["methods"].keys()
        assert not any(control["methods"].values())
    assert set(MOD["cases"]("selection")[1].values()) == set(MOD["probe"](ROOT, "selection")["methods"]) | {"none"}


def test_target_project_and_developer_misses_are_distinct():
    _, answers = MOD["cases"]("selection")
    assert answers["zh-13"] == answers["en-14"] == "none"
    answers.update({"zh-13": "zf-cr", "zh-1": "none", "en-2": "zf-ci-failure-triage"})
    score = MOD["score"]("selection", answers)
    assert score["false_activations"] == ["zh-13"]
    assert score["missed_triggers"] == ["zh-1"]
    assert score["wrong_method"] == ["en-2"]


def test_comparable_catalogs_are_scored_on_same_blind_requests():
    pair = MOD["compare_catalogs"](ROOT)
    assert pair["original"]["questions"] == pair["candidate"]["questions"]
    assert len(pair["original"]["methods"]) == 8 and len(pair["candidate"]["methods"]) == 12
    assert len(pair["candidate"]["questions"]) == 50
    _, key = MOD["cases"]("selection")
    assert pair["original"]["unavailable"] == 8
    assert pair["candidate"]["unavailable"] == 0
    assert all(key[f"en-{i}"] == "none" for i in range(20, 26))
    assert not any("answer" in q for q in pair["candidate"]["questions"].values())


def test_codex_prompt_probe_distinguishes_visibility_drift_and_path_length(tmp_path):
    probe = runpy.run_path(str(ROOT / "scripts/probe-codex-skill-catalog.py"))
    skills = {"zf-demo": ("Review code.", "Read the bound input first."),
              "zf-explicit": ("Optional.", "Explicit-only procedure.")}

    def view(root, description="", body=""):
        prompt = [{"content": [{"text": f"- zf-demo: {description}(file: {root}/zf-demo/SKILL.md)"}]}, body]
        return probe["inspect_prompt"](prompt, skills, root)

    default = view(tmp_path)
    assert default["listed"] == ["zf-demo"] and default["unlisted"] == ["zf-explicit"]
    assert not default["descriptions"] and not default["body_prefixes"]
    enabled = view(tmp_path, "Review code. ", "Read the bound input first.")
    assert enabled["descriptions"] == enabled["body_prefixes"] == ["zf-demo"]
    report = {"cli": "v1", "model_override": "", "installed": 2,
              "default": default, "descriptions_enabled": enabled}
    assert probe["changes"](report, dict(report, default=view(tmp_path / "deeper"))) == []
    diff = probe["changes"](report, dict(report, cli="v2", default=enabled))
    assert {"cli", "default.descriptions", "default.body_prefixes"}.issubset(diff)
    with pytest.raises(ValueError, match="No recognizable"):
        probe["inspect_prompt"]([], skills, tmp_path)
    with pytest.raises(ValueError, match="No recognizable"):
        probe["inspect_prompt"]([], skills, tmp_path, expect_empty=True)
    other = ["- system-method: (file: r0/system-method/SKILL.md)"]
    empty = probe["inspect_prompt"](other, skills, tmp_path, expect_empty=True)
    assert empty["listed"] == [] and empty["unlisted"] == sorted(skills)
