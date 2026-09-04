"""Scientific MD setup, quality-gate and planning regressions (v0.5.37)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflow.box_selection import compare_box_candidates, write_box_comparison
from workflow.components import AtomRecord, Component
from workflow.config import default_config_path, load_yaml
from workflow.diagnostics import diagnose
from workflow.errors import ConfigurationError
from workflow.md_planning import build_md_execution_plan, write_md_execution_plan
from workflow.md_policy import validate_md_policy
from workflow.mdp import render_mdp
from workflow.project_manifest import write_file_manifest, write_software_versions
from workflow.quality_control import inspect_stage, write_equilibration_diagnostics
from workflow.stage_status import update_stage_status


def _config() -> dict:
    return load_yaml(default_config_path())


def _geometry(*, elongated: bool = False):
    xmax = 80.0 if elongated else 20.0
    atoms = [
        AtomRecord(0, "ATOM", 1, "CA", "", "ALA", "A", "1", 0, 0, 0, "C"),
        AtomRecord(1, "ATOM", 2, "CA", "", "ALA", "A", "2", xmax, 20, 20, "C"),
    ]
    component = Component(
        id="component_1", label="Protein chain A", kind="protein", chain="A",
        residue_names=["ALA"], residue_ids=["1", "2"], atom_indices=[0, 1],
        atom_count=2, residue_count=2,
    )
    return atoms, [component]


def test_4fs_requires_explicit_hydrogen_mass_repartitioning() -> None:
    config = _config()
    config["simulation"]["timestep_fs"] = 4
    with pytest.raises(ConfigurationError, match="mass repartitioning"):
        validate_md_policy(config)

    config["simulation"]["mass_repartition_factor"] = 3
    validate_md_policy(config)
    mdp = render_mdp("md", config)
    assert "dt                        = 0.004" in mdp
    assert "mass-repartition-factor   = 3" in mdp


def test_production_restraints_need_expert_reason() -> None:
    config = _config()
    config["simulation"]["production_position_restraints"] = True
    with pytest.raises(ConfigurationError, match="expert override"):
        validate_md_policy(config)
    config["simulation"]["allow_production_restraints"] = True
    config["simulation"]["production_restraint_reason"] = "Maintain a defined experimental pulling reference"
    validate_md_policy(config)
    assert "define                    = -DPOSRES" in render_mdp("md", config)


def test_box_distance_cannot_be_smaller_than_generated_cutoff() -> None:
    config = _config()
    config["forcefield"]["protein"] = "charmm36-jul2022"
    config["box"]["distance_nm"] = 1.0
    with pytest.raises(ConfigurationError, match="largest cutoff"):
        validate_md_policy(config)


def test_box_comparison_recommends_shape_and_writes_audit(tmp_path: Path) -> None:
    atoms, components = _geometry()
    compact = compare_box_candidates(
        atoms, components, ["component_1"], distance_nm=1.2,
    )
    assert compact["recommended_type"] == "dodecahedron"
    assert {item["type"] for item in compact["candidates"]} == {
        "dodecahedron", "cubic", "octahedron", "triclinic",
    }
    assert all(item["estimated_water_molecules"] >= 0 for item in compact["candidates"])
    json_path, md_path = write_box_comparison(compact, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["recommended_type"] == "dodecahedron"
    assert "最终值必须" in md_path.read_text(encoding="utf-8")

    elongated_atoms, elongated_components = _geometry(elongated=True)
    elongated = compare_box_candidates(
        elongated_atoms, elongated_components, ["component_1"], distance_nm=1.2,
    )
    assert elongated["recommended_type"] == "triclinic"


def test_em_maximum_force_is_a_blocking_quality_gate(tmp_path: Path) -> None:
    for suffix in ("gro", "edr"):
        (tmp_path / f"em.{suffix}").write_bytes(b"x")
    (tmp_path / "em.log").write_text(
        "Steepest Descents\nMaximum force = 1520.0 on atom 42\n",
        encoding="utf-8",
    )
    result = inspect_stage(tmp_path, "em", ["gro", "edr", "log"], _config())
    assert result["status"] == "FAIL"
    assert any("required <= 1000" in item["message"] for item in result["findings"])


def _write_npt_summary(path: Path, *, drifting: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for index in range(20):
        temperature = 310.0 + (index * 1.0 if drifting else (index % 2) * 0.2)
        density = 1000.0 + (index * 8.0 if drifting else (index % 3) * 0.5)
        volume = 100.0 + (index * 0.8 if drifting else (index % 2) * 0.1)
        rows.append(f"{index * 10} {temperature} 1.0 {density} {volume}")
    path.write_text(
        '@ s0 legend "Temperature"\n@ s1 legend "Pressure"\n'
        '@ s2 legend "Density"\n@ s3 legend "Volume"\n'
        + "\n".join(rows) + "\n",
        encoding="utf-8",
    )


def test_equilibration_report_proposes_window_and_ess(tmp_path: Path) -> None:
    path = tmp_path / "08_npt" / "npt_summary.xvg"
    _write_npt_summary(path, drifting=False)
    config = _config()
    config["simulation"]["replicas"] = 1
    result = write_equilibration_diagnostics(tmp_path, config)
    assert result["assessable"] is True
    assert result["stable_candidate"] is True
    assert result["replicas"][0]["candidate_start_ps"] == 100.0
    for name in ("equilibration_report.html", "equilibration_windows.csv", "effective_sample_size.csv"):
        assert (tmp_path / "reports" / name).is_file()

    _write_npt_summary(path, drifting=True)
    drifting = write_equilibration_diagnostics(tmp_path, config)
    assert drifting["stable_candidate"] is False


def test_execution_plan_and_stage_status_are_auditable(tmp_path: Path) -> None:
    config = _config()
    config["simulation"]["replicas"] = 3
    config["simulation"]["random_seed"] = 100
    selected = [{"id": "component_1", "label": "Protein A", "atom_count": 1000}]
    plan = build_md_execution_plan(config, selected)
    assert plan["replica_seeds"] == [100, 101, 102]
    assert next(item for item in plan["stages"] if item["stage"] == "md")["position_restraints"] is False
    json_path, md_path = write_md_execution_plan(plan, tmp_path / "reports")
    assert json_path.is_file() and md_path.is_file()

    status_path = update_stage_status(tmp_path, "npt", 2, "running", detail="test")
    update_stage_status(tmp_path, "npt", 2, "passed", files=["npt.cpt"])
    status = json.loads(status_path.read_text(encoding="utf-8"))
    record = status["stages"]["npt:replica_002"]
    assert record["status"] == "passed" and record["files"] == ["npt.cpt"]

    versions = write_software_versions(tmp_path, {
        "gromacs_version": "2025.1", "gromacs_executable": "gmx",
        "python": "3.12", "platform": "test", "optional_tools": {"xtb": True},
    })
    (tmp_path / "09_md").mkdir()
    (tmp_path / "09_md" / "md.xtc").write_bytes(b"trajectory")
    manifest = write_file_manifest(tmp_path)
    assert "gromacs_version=2025.1" in versions.read_text(encoding="utf-8")
    manifest_text = manifest.read_text(encoding="utf-8")
    assert "09_md/md.xtc" in manifest_text
    assert "file_manifest.csv" not in manifest_text


@pytest.mark.parametrize(
    ("message", "cause_fragment"),
    [
        ("A timestep above 2.5 fs requires explicit hydrogen mass repartitioning", "4 fs"),
        ("box.distance_nm=0.8 is smaller than the generated MDP's largest cutoff", "模拟盒"),
        ("Maximum force 1520; required <= 1000", "能量最小化"),
        ("NPT diagnostics did not identify a stable candidate", "NPT"),
    ],
)
def test_new_md_failures_have_actionable_diagnoses(message: str, cause_fragment: str) -> None:
    matches = diagnose(message)
    assert any(cause_fragment in item["cause"] for item in matches)
