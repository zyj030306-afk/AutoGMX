from pathlib import Path

from workflow import pipeline


def test_project_validation_reuses_unchanged_record(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "input.pdb"
    source.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    project = tmp_path / "project"
    config = {
        "project": {"input_structure": str(source), "output_directory": str(project)},
        "components": {"selected": ["component_1"], "proteins": ["component_1"], "ligands": []},
        "environment": {
            "solution": {"category": "ion", "component": "NaCl", "amount": 0, "unit": "mM"},
            "ions": {"neutralize": True, "NaCl_mM": 0},
        },
        "ligand": {},
        "ligands": {},
    }
    calls = {"count": 0}

    def fake_validate(_config, *, require_gmx=True):
        calls["count"] += 1
        (project / "config" / "environment.yaml").write_text("gromacs: fake\n", encoding="utf-8")
        (project / "reports" / "solvent_selection_report.md").write_text("ok\n", encoding="utf-8")
        (project / "reports" / "structure_validation.md").write_text("ok\n", encoding="utf-8")
        (project / "reports" / "heme_workflow.json").write_text(
            '{"detected": false, "centers": [], "blocking": []}\n', encoding="utf-8",
        )
        (project / "reports" / "heme_workflow.md").write_text(
            "# Heme / iron-porphyrin workflow\n", encoding="utf-8",
        )
        return {
            "root": str(project), "environment": {"gromacs_executable": "gmx"},
            "components": [], "selected": [], "solvent_selection": {},
            "structure_validation": {},
        }

    monkeypatch.setattr(pipeline, "_validate_project_uncached", fake_validate)
    first = pipeline.validate_project(config)
    second = pipeline.validate_project(config)
    assert first["check_cache"]["reused"] is False
    assert second["check_cache"]["reused"] is True
    assert calls["count"] == 1

    source.write_text(source.read_text(encoding="utf-8") + "REMARK changed\n", encoding="utf-8")
    pipeline.validate_project(config)
    assert calls["count"] == 2
