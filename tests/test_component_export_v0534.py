"""Two-component export and topology-charge provenance regressions."""

from __future__ import annotations

import csv
import inspect
import json
from pathlib import Path

from workflow.charge import (
    resolve_component_topology_charges,
    write_component_charge_outputs,
)
from workflow.components import Component
from workflow.pipeline import parameterize_project


def _component(identifier: str, kind: str, chain: str, atom_index: int) -> Component:
    return Component(
        id=identifier,
        label=f"{kind} {chain}",
        kind=kind,
        chain=chain,
        residue_names=["ALA" if kind == "protein" else "LIG"],
        residue_ids=["1"],
        atom_indices=[atom_index],
        atom_count=1,
        residue_count=1,
    )


def test_two_component_charge_outputs_record_both_uncertainty_types(tmp_path: Path) -> None:
    protein = _component("component_1", "protein", "A", 0)
    ligand = _component("component_2", "small-molecule ligand", "X", 1)
    results = resolve_component_topology_charges(
        [protein, ligand],
        {"Protein_chain_A": -1.0, "L01": 1.0},
        [{
            "component_id": ligand.id,
            "molecule_name": "L01",
            "net_charge": 1.0,
        }],
    )
    for index in (1, 2):
        (tmp_path / f"component_{index}.pdb").write_text(
            "REMARK AutoGMX separated component\nEND\n", encoding="utf-8",
        )

    outputs = write_component_charge_outputs(results, tmp_path, tmp_path / "reports")
    payload = json.loads(Path(outputs["json"]).read_text(encoding="utf-8"))
    assert [item["net_charge_e"] for item in payload] == [-1.0, 1.0]
    assert all(item["numerical_uncertainty_e"] == 0.0 for item in payload)
    assert all(
        item["chemical_state_uncertainty"] == "model-dependent-not-quantified"
        for item in payload
    )
    with Path(outputs["csv"]).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["numerical_uncertainty_e"] == "0.0"
    assert "protonation" in rows[1]["uncertainty_basis"]
    for index in (1, 2):
        text = (tmp_path / f"component_{index}.pdb").read_text(encoding="utf-8")
        assert "REMARK 951 AUTOGMX NET CHARGE" in text
        assert "REMARK 952 AUTOGMX CHARGE UNCERTAINTY" in text


def test_standalone_parameterization_exports_names_used_by_charge_writer(
    tmp_path: Path, monkeypatch,
) -> None:
    root = tmp_path / "project"
    parameterization_output = tmp_path / "chosen-parameterization-output"
    source = tmp_path / "input.pdb"
    source.write_text("END\n", encoding="utf-8")
    protein = _component("component_1", "protein", "A", 0)
    ligand = _component("component_2", "small-molecule ligand", "X", 1)
    components = [protein, ligand]

    monkeypatch.setattr(
        "workflow.pipeline.create_runtime",
        lambda *_args, **_kwargs: (
            root, object(), object(), {"gromacs_executable": "gmx"},
        ),
    )
    monkeypatch.setattr(
        "workflow.pipeline.ensure_pdb",
        lambda _source, target, *_args: target.write_text("END\n", encoding="utf-8"),
    )
    monkeypatch.setattr(
        "workflow.pipeline.identify_components", lambda _path: ([], components),
    )
    monkeypatch.setattr(
        "workflow.pipeline.recommend_solvent_plan",
        lambda *_args: {"blocking": [], "warnings": [], "recommendations": []},
    )
    monkeypatch.setattr(
        "workflow.pipeline.write_solvent_selection_report",
        lambda _plan, path: path.write_text("ok\n", encoding="utf-8"),
    )
    monkeypatch.setattr(
        "workflow.pipeline.write_selected_pdb",
        lambda _source, _selected, output, **_kwargs: output.write_text(
            "REMARK AutoGMX separated component\nEND\n", encoding="utf-8",
        ),
    )
    monkeypatch.setattr("workflow.pipeline.validate_structure", lambda *_args: {})
    monkeypatch.setattr("workflow.pipeline.write_validation_report", lambda *_args: None)
    monkeypatch.setattr(
        "workflow.pipeline.blocking_structure_issues", lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        "workflow.pipeline.build_topology",
        lambda *_args, **_kwargs: {
            "component_charges": [
                {
                    "component_id": component.id,
                    "component_label": component.label,
                    "component_kind": component.kind,
                    "file": f"component_{index}.pdb",
                    "molecule_type": "Protein_chain_A" if index == 1 else "L01",
                    "net_charge_e": float(-1 if index == 1 else 1),
                    "status": "exact",
                    "source": (
                        "gromacs-pdb2gmx-topology" if index == 1
                        else "gromacs-ligand-itp"
                    ),
                    "numerical_uncertainty_e": 0.0,
                    "chemical_state_uncertainty": "model-dependent-not-quantified",
                    "uncertainty_basis": "topology exact; chemistry model-dependent",
                }
                for index, component in enumerate(components, 1)
            ],
        },
    )
    monkeypatch.setattr("workflow.pipeline.append_gromacs_command_evidence", lambda *_args: None)

    result = parameterize_project({
        "project": {
            "input_structure": str(source),
            "output_directory": str(root),
            "parameterization_output_directory": str(parameterization_output),
        },
        "components": {
            "selected": [protein.id, ligand.id],
            "proteins": [protein.id],
            "ligands": [ligand.id],
            "protein": protein.id,
            "ligand": ligand.id,
            "primary_ligand": ligand.id,
        },
        "environment": {"buffer": {}},
    })

    run_root = Path(result["run_directory"])
    # 0.6.06 keeps standalone parameterization with its MD project.  The
    # legacy separate-output key remains loadable but is intentionally ignored.
    assert run_root.parent == root / "parameterization"
    assert not parameterization_output.exists()
    assert (run_root / "structure" / "component_1.pdb").is_file()
    assert (run_root / "structure" / "component_2.pdb").is_file()
    assert not (run_root / "structure" / "component_001.pdb").exists()
    assert result["selected_components"][1]["charge_numerical_uncertainty_e"] == 0.0
    assert Path(result["charge_outputs"]["report"]).is_file()


def test_legacy_parameterization_output_is_ignored_for_unified_project(
    tmp_path: Path, monkeypatch,
) -> None:
    del tmp_path, monkeypatch
    source = inspect.getsource(parameterize_project)
    assert 'parameterization_root = root / "parameterization"' in source
    assert "parameterization_output_directory" not in source
