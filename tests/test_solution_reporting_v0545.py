import json
from pathlib import Path

from workflow.solution_planner import PlanningContext, plan_solution_recipe
from workflow.solution_reporting import (
    render_solution_plan_markdown,
    solution_plan_payload,
    write_solution_plan_reports,
)
from workflow.solution_schema import normalize_solution_recipe


def _plan():
    config = {
        "environment": {
            "solvents": {
                "schema_version": 1,
                "base": {"species": "water", "model": "tip3p"},
                "composition_basis": "percent_vv",
                "cosolvents": [{
                    "id": "dmso_bulk", "species": "DMSO",
                    "target": {"value": 5, "unit": "percent_vv"},
                }],
            },
            "buffers": {"schema_version": 1, "items": []},
            "salts": {
                "schema_version": 1,
                "items": [{
                    "id": "nacl", "salt": "NaCl", "target": {"value": 150, "unit": "mM"},
                }],
            },
            "ions": {
                "schema_version": 1, "mode": "salts", "direct": [],
                "target_ionic_strength_M": None, "mixture_ratios": {},
                "neutralize": True, "neutralization_strategy": "add_counterions",
                "preferred_positive_counterion": "Na+", "preferred_negative_counterion": "Cl-",
            },
        }
    }
    return plan_solution_recipe(
        normalize_solution_recipe(config),
        PlanningContext(box_volume_nm3=1000, temperature_K=300),
    )


def test_payload_contains_machine_readable_evidence_and_safety_state() -> None:
    payload = solution_plan_payload(_plan())
    assert payload["schema_version"] == 1
    assert payload["software_version"]
    assert payload["status"] in {"ready", "needs_review", "blocked"}
    assert payload["planning"]["volume_nm3"] == 1000
    assert payload["components"]
    assert any(component["calculation_evidence"] for component in payload["components"])
    assert payload["stage_limit"]


def test_markdown_contains_formula_provenance_risk_and_stage_limit() -> None:
    text = render_solution_plan_markdown(_plan())
    assert "0.602214076" in text
    assert "来源" in text
    assert "风险" in text
    assert "尚未证明多组分拓扑和坐标已构建" in text
    assert "离子强度" in text


def test_reports_are_utf8_json_and_markdown_without_leftover_temp_files(tmp_path: Path) -> None:
    json_path, markdown_path = write_solution_plan_reports(_plan(), tmp_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    text = markdown_path.read_text(encoding="utf-8")

    assert json_path.name == "solution_plan.json"
    assert markdown_path.name == "solution_plan.md"
    assert payload["schema_version"] == 1
    assert "溶液配方规划报告" in text
    assert not list(tmp_path.glob("*.tmp"))
