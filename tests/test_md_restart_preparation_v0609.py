"""Regression checks for the mutable root topology in a prepared project."""

from pathlib import Path

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.md_restart import build_restart_plan
from test_md_restart_planning_v0609 import (
    _complete_preparation, _complete_stage, _config, _config_path, _write_nonempty,
)


def _prepared_project(root: Path, *, source: Path | None = None):
    config = _config(replicas=1)
    if source is not None:
        config["project"]["input_structure"] = str(source)
    paths = _complete_preparation(root, config)
    # Like solvate/genion, change the working topology only after the original
    # topology and pre-solvation checkpoint have been written.
    paths["topology"].write_bytes(b"topology\nSOL 300\nNA 2\n")
    paths["postion"].write_bytes(paths["topology"].read_bytes())
    CheckpointStore(root, config).complete(
        "ions", [paths["ionized"], paths["ions_tpr"], paths["postion"]],
        inputs=[paths["preion"], paths["solvent"]],
    )
    _complete_stage(root, config, "npt", 1)
    (root / "06_em/em.gro").write_bytes(b"damaged")
    return config, paths


def test_normal_genion_topology_mutation_does_not_invalidate_preparation(tmp_path):
    config, _ = _prepared_project(tmp_path)
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")
    assert plan.earliest_stage == "em"


@pytest.mark.parametrize("relative", [
    "02_topology/topol_before_solvation.top", "02_topology/topol.top",
    "02_topology/topol_postion.top",
])
def test_corrupted_topology_snapshot_still_requires_prepare(tmp_path, relative):
    config, _ = _prepared_project(tmp_path)
    (tmp_path / relative).write_bytes(b"corrupt topology")
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")
    assert plan.earliest_stage == "prepare"


def test_external_input_is_readonly_evidence_never_a_restart_artifact(tmp_path):
    root = tmp_path / "project"
    source = _write_nonempty(tmp_path / "user-owned.pdb", b"external-source")
    config, paths = _prepared_project(root, source=source)
    CheckpointStore(root, config).complete("input_conversion", [paths["staged"]], inputs=[source])
    before = source.read_bytes(), source.stat().st_mtime_ns
    plan = build_restart_plan(root, _config_path(root), config, config, "archive")
    assert plan.earliest_stage == "em"
    assert all((root / item.relative_path).is_relative_to(root) for item in plan.artifacts)
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before
    source.write_bytes(b"changed-source")
    assert build_restart_plan(root, _config_path(root), config, config, "archive").earliest_stage == "prepare"


def test_prepare_plan_collects_json_and_parameterization_reports(tmp_path):
    config = _config()
    changed = {**config, "box": {"distance_nm": 2}}
    reports = (
        "system_composition.json", "box_comparison.json", "md_execution_plan.json",
        "component_charges.md", "protonation.md", "ligand_parameterization.json",
        "buffer_parameterization.json",
    )
    for name in reports:
        _write_nonempty(tmp_path / "reports" / name)
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, changed, "archive")
    assert {Path("reports") / name for name in reports} <= {item.relative_path for item in plan.artifacts}


def test_em_parameter_change_cannot_reuse_missing_preparation_input(tmp_path):
    config, paths = _prepared_project(tmp_path)
    new = {**config, "simulation": {**config["simulation"], "minimization_steps": 12345}}
    assert build_restart_plan(tmp_path, _config_path(tmp_path), config, new, "archive").earliest_stage == "em"
    paths["ionized"].unlink()
    assert build_restart_plan(tmp_path, _config_path(tmp_path), config, new, "archive").earliest_stage == "prepare"


def test_production_restart_collects_scalar_and_ensemble_plot_derivatives(tmp_path):
    config = _config()
    _complete_stage(tmp_path, config, "npt", 1)
    for relative in ("plots/rmsd.png", "plots/ensemble/mean.png",
                     "reports/ensemble_analysis.json", "reports/ensemble_analysis.md"):
        _write_nonempty(tmp_path / relative)
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")
    assert {"plots", "reports/ensemble_analysis.json", "reports/ensemble_analysis.md"} <= {
        item.relative_path.as_posix() for item in plan.artifacts
    }
