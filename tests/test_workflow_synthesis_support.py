import json
from pathlib import Path

from zf.core.config.loader import load_config
from zf.runtime.workflow_synthesis_support import admission_catalog, admission_contract, synthesis_prompt
from tests.test_web_workflow_proposals import _write_config


def test_synthesis_catalog_distinguishes_installed_skills_and_compiled_completion(tmp_path):
    config_path = tmp_path / "zf.yaml"
    _write_config(config_path)
    extra = tmp_path / "skills" / "optional-skill" / "SKILL.md"
    extra.parent.mkdir(parents=True)
    extra.write_text("# Optional method")
    catalog = admission_catalog(load_config(config_path), tmp_path)
    assert "optional-skill" in catalog["skills"]
    contract = admission_contract(catalog)
    assert all("optional-skill" not in bound for bound in contract["configured_role_skills"].values())
    assert contract["configured_completion_by_family"]["issue"]["id"] == "software_delivery"
    assert contract["configured_completion_by_family"]["issue"]["delivery_policy"] == "report_only"
    prompt = synthesis_prompt(request={"request_id": "R", "revision": 1}, requirement={"objective": "Preview before running"}, catalog=catalog)
    embedded = json.loads(prompt.split("Contract:\n", 1)[1])
    assert embedded["configured_completion_by_family"] == contract["configured_completion_by_family"]


def test_software_oa_receives_the_same_version_and_fields_as_admission(tmp_path):
    from zf.runtime.workflow_program_proposal import SYNTHESIS_V2
    from zf.runtime.workflow_synthesis_support import RESULT_KEYS

    config = tmp_path / "zf.yaml"
    _write_config(config)
    catalog = admission_catalog(load_config(config), tmp_path)
    catalog["run_program"] = {"software_request": True}
    prompt = synthesis_prompt(request={"request_id": "R", "revision": 2, "requirement_spec_ref": "requirements/R.json",
                                       "requirement_spec_digest": "a" * 64},
                              requirement={"source_ref": "prd.md"}, catalog=catalog)
    instruction, data = prompt.split("JSON input:\n")
    embedded = json.loads(data)
    fields = instruction.split("top-level output fields are ")[1].split(". ")[0].split(", ")
    assert set(fields) == RESULT_KEYS | {"returned_program"}
    assert "source_ref" not in fields
    assert embedded["schema_version"] == SYNTHESIS_V2
    assert embedded["requirement_ref"] == "requirements/R.json" and embedded["requirement"]["source_ref"] == "prd.md"
