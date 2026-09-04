"""Safe recovery of deterministic 01_structure outputs during resume."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow import pipeline
from workflow.checkpoint import CheckpointStore
from workflow.components import identify_components
from workflow.errors import ValidationError
from workflow.structure import write_selected_pdb


PDB = """\
ATOM      1  N   ALA A   1      10.000  10.000  10.000  1.00 20.00           N
ATOM      2  CA  ALA A   1      11.450  10.000  10.000  1.00 20.00           C
ATOM      3  C   ALA A   1      12.000  11.400  10.000  1.00 20.00           C
ATOM      4  O   ALA A   1      11.400  12.400  10.000  1.00 20.00           O
TER
END
"""


class _ReachedTopology(RuntimeError):
    pass


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, tamper=False):
    root = tmp_path / "project"
    for name in ("input", "reports", "01_structure", "02_topology", ".staging"):
        (root / name).mkdir(parents=True, exist_ok=True)
    source = tmp_path / "source.pdb"
    prepared = root / "input" / "complex_input.pdb"
    source.write_text(PDB, encoding="utf-8")
    prepared.write_text(PDB, encoding="utf-8")
    atoms, components = identify_components(prepared)
    component = components[0]
    config = {
        "project": {"input_structure": str(source), "output_directory": str(root)},
        "components": {
            "selected": [component.id], "proteins": [component.id], "ligands": [],
            "protein": component.id, "ligand": None,
        },
        "environment": {
            "ph": 7.4, "buffer": {"name": "none", "concentration_mM": 0, "explicit": False},
            "solution": {"category": "ion", "component": "NaCl", "amount": 0},
            "salt": {"component": "NaCl", "amount_mM": 0, "neutralize": True},
            "special_components": {"structural_water": "remove"},
        },
        "forcefield": {"protein": "amber99sb-ildn", "ligand": "gaff2", "water": "tip3p"},
    }
    store = CheckpointStore(root, config)
    store.complete("input_conversion", [prepared], inputs=[source])
    component_output = root / "01_structure" / "component_1.pdb"
    clean = root / "01_structure" / "complex_clean.pdb"
    write_selected_pdb(
        prepared, [component], component_output,
        title=f"AutoGMX separated component 1: {component.id} ({component.label})",
    )
    write_selected_pdb(prepared, [component], clean)
    if tamper:
        component_output.write_text("user data\n", encoding="utf-8")

    environment = {"gromacs_executable": "gmx"}
    monkeypatch.setattr(pipeline, "validate_project", lambda *_a, **_k: {
        "environment": environment, "heme_workflow": {},
    })
    monkeypatch.setattr(
        pipeline, "create_runtime",
        lambda *_a, **_k: (root, object(), store, environment),
    )
    monkeypatch.setattr(
        pipeline, "recommend_solvent_plan", lambda *_a, **_k: {"blocking": []},
    )
    monkeypatch.setattr(pipeline, "write_solvent_selection_report", lambda *_a, **_k: None)
    monkeypatch.setattr(pipeline, "embedded_heme_components", lambda *_a, **_k: [])
    monkeypatch.setattr(pipeline, "_select_structural_waters", lambda *_a, **_k: ([], {
        "policy": "remove", "reference_components": [], "detected": 0, "retained": 0,
        "cutoff_nm": 0.5, "waters": [], "note": "test",
    }))
    monkeypatch.setattr(pipeline, "validate_structure", lambda *_a, **_k: {})
    monkeypatch.setattr(pipeline, "write_validation_report", lambda *_a, **_k: None)
    monkeypatch.setattr(pipeline, "blocking_structure_issues", lambda *_a, **_k: [])
    monkeypatch.setattr(
        pipeline, "build_topology",
        lambda *_a, **_k: (_ for _ in ()).throw(_ReachedTopology()),
    )
    return root, config, store, component_output


def test_resume_adopts_byte_identical_structure_outputs_without_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, config, store, component_output = _project(tmp_path, monkeypatch)
    original = component_output.read_bytes()
    with pytest.raises(_ReachedTopology):
        pipeline.prepare_project(config)
    assert component_output.read_bytes() == original
    assert store.marker("structure").is_file()
    assert store.is_complete(
        "structure",
        [root / "01_structure" / "component_1.pdb", root / "01_structure" / "complex_clean.pdb"],
        inputs=[root / "input" / "complex_input.pdb"],
    )


def test_resume_still_refuses_mismatched_untracked_structure_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _root, config, store, component_output = _project(tmp_path, monkeypatch, tamper=True)
    with pytest.raises(ValidationError, match="does not match"):
        pipeline.prepare_project(config)
    assert component_output.read_text(encoding="utf-8") == "user data\n"
    assert not store.marker("structure").exists()


def test_resume_accepts_legacy_component_title_when_structure_is_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, config, store, component_output = _project(tmp_path, monkeypatch)
    lines = component_output.read_text(encoding="utf-8").splitlines()
    lines[0] = "REMARK 950 Legacy AutoGMX component title and label"
    component_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    original = component_output.read_bytes()

    with pytest.raises(_ReachedTopology):
        pipeline.prepare_project(config)

    assert component_output.read_bytes() == original
    marker = store.marker("structure").read_text(encoding="utf-8")
    assert "provenance_text_only_differences" in marker
    assert "component_1.pdb" in marker


def test_resume_rejects_coordinate_change_even_when_title_is_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _root, config, store, component_output = _project(tmp_path, monkeypatch)
    text = component_output.read_text(encoding="utf-8")
    text = text.replace("REMARK 950", "REMARK 950 legacy", 1).replace("10.000", "10.100", 1)
    component_output.write_text(text, encoding="utf-8")

    with pytest.raises(ValidationError, match="does not match"):
        pipeline.prepare_project(config)

    assert "10.100" in component_output.read_text(encoding="utf-8")
    assert not store.marker("structure").exists()
