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
    for name, body in behavior["methods"].items():
        assert selection["methods"][name] not in body
        assert body not in selection["methods"][name]
        assert body == (ROOT / "skills" / name / "SKILL.md").read_text().split("---", 2)[2].strip()


@pytest.mark.parametrize("phase", ["selection", "behavior"])
def test_missing_or_wrong_answers_do_not_pass(phase):
    _, answers = MOD["cases"](phase)
    assert MOD["score"](phase, answers)["passed"] == 10
    answers["zh-5"] = "zf-verify-zaofu"
    result = MOD["score"](phase, answers)
    assert result["per_language"] == {"zh": 4, "en": 5}
    assert result["false_activations"] == (["zh-5"] if phase == "selection" else [])
    del answers["en-1"]
    with pytest.raises(ValueError):
        MOD["score"](phase, answers)
