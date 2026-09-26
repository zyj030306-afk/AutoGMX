"""Restart configuration comparison and invalidation policy (v0.6.09)."""

from __future__ import annotations

import copy
import json
import os
import subprocess
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import MappingProxyType

import pytest

from workflow.md_restart import (
    RestartChange,
    canonical_restart_config,
    classify_restart_changes,
    earliest_restart_stage,
    RestartPlan,
    _stage_contract,
    build_restart_plan,
)
from workflow.checkpoint import CheckpointStore


def _config(**simulation_overrides: object) -> dict[str, object]:
    simulation: dict[str, object] = {
        "production_time_ns": 100,
        "trajectory_interval_ps": 10,
        "temperature_K": 300,
    }
    simulation.update(simulation_overrides)
    return {
        "project": {"input_structure": "input.pdb"},
        "simulation": simulation,
        "hardware": {"openmp_threads": 8, "cuda_graphs": True},
    }


def test_duration_units_and_numeric_types_compare_equal() -> None:
    old = _config(production_time_ns="100 ns", temperature_K=300)
    new = _config(production_time_ns="100000 ps", temperature_K=300.0)

    assert classify_restart_changes(old, new) == ()


def test_runtime_only_changes_do_not_move_restart_before_md() -> None:
    old = _config()
    new = copy.deepcopy(old)
    hardware = new["hardware"]
    assert isinstance(hardware, dict)
    hardware.update({"openmp_threads": 4, "cuda_graphs": False})

    changes = classify_restart_changes(old, new)

    assert {item.path for item in changes} == {
        "hardware.openmp_threads",
        "hardware.cuda_graphs",
    }
    assert earliest_restart_stage(changes, heating_enabled=False) == "md"


POLICY_CASES = [
    ("simulation.production_time_ns", 200, "md"),
    ("simulation.trajectory_interval_ps", 20, "md"),
    ("simulation.energy_interval_ps", 4, "md"),
    ("simulation.production_position_restraints", True, "md"),
    ("simulation.allow_production_restraints", True, "md"),
    ("simulation.production_restraint_reason", "membrane protocol", "md"),
    ("simulation.pressure_bar", 2.0, "npt"),
    ("simulation.npt_time_ps", 4000, "npt"),
    ("simulation.equilibration_pressure_coupling", "berendsen", "npt"),
    ("equilibration.require_stable_before_production", False, "npt"),
    ("workflow.protocol.npt_auto_extend_ps", 500, "npt"),
    ("workflow.protocol.npt_max_total_ps", 10000, "npt"),
    ("simulation.temperature_K", 310, "nvt"),
    ("simulation.nvt_time_ps", 2000, "nvt"),
    ("simulation.random_seed", 1234, "nvt"),
    ("simulation.position_restraints", False, "nvt"),
    ("simulation.timestep_fs", 4, "nvt"),
    ("simulation.constraints", "all-bonds", "nvt"),
    ("simulation.mass_repartition_factor", 3.0, "nvt"),
    ("workflow.protocol.heating.enabled", True, "nvt"),
    ("workflow.protocol.heating.start_K", 50, "nvt"),
    ("workflow.protocol.heating.duration_ps", 500, "nvt"),
    ("simulation.minimization_steps", 75000, "em"),
    ("simulation.em_force_tolerance_kj_mol_nm", 500, "em"),
    ("forcefield.protein", "amber14sb", "prepare"),
    ("environment.ph", 6.5, "prepare"),
    ("box.distance_nm", 1.5, "prepare"),
]


def _set_path(config: dict[str, object], path: str, value: object) -> None:
    parts = path.split(".")
    current = config
    for part in parts[:-1]:
        child = current.setdefault(part, {})
        assert isinstance(child, dict)
        current = child
    current[parts[-1]] = value


@pytest.mark.parametrize(("path", "value", "expected_stage"), POLICY_CASES)
def test_policy_maps_each_effective_change_to_its_earliest_stage(
    path: str, value: object, expected_stage: str,
) -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(new, path, value)

    changes = classify_restart_changes(old, new)

    assert len(changes) == 1
    assert changes[0].path == path
    assert changes[0].earliest_stage == expected_stage
    assert earliest_restart_stage(changes, heating_enabled=False) == expected_stage


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("simulation.temperature_K", 310),
        ("simulation.random_seed", 1234),
        ("simulation.timestep_fs", 4),
        ("simulation.constraints", "all-bonds"),
        ("simulation.mass_repartition_factor", 3.0),
    ],
)
def test_first_dynamics_changes_begin_at_heating_when_enabled(
    path: str, value: object,
) -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(new, path, value)

    changes = classify_restart_changes(old, new)

    assert earliest_restart_stage(changes, heating_enabled=True) == "heating"


@pytest.mark.parametrize(
    ("before", "after"),
    [(2, 3), (3, 2), (1, 3), (3, 1)],
)
def test_replica_count_change_is_deferred_to_replica_planning(
    before: int, after: int,
) -> None:
    changes = classify_restart_changes(
        _config(replicas=before), _config(replicas=after),
    )

    assert len(changes) == 1
    assert changes[0].path == "simulation.replicas"
    assert changes[0].earliest_stage is None
    assert "replica" in changes[0].reason.lower()
    assert earliest_restart_stage(changes, heating_enabled=False) == "md"


@pytest.mark.parametrize(
    "path",
    [
        "simulation.nvt_time_ps",
        "simulation.npt_time_ps",
        "simulation.production_time_ns",
        "simulation.trajectory_interval_ps",
        "simulation.energy_interval_ps",
    ],
)
def test_duration_boolean_is_not_normalized_as_numeric_one(path: str) -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(old, path, True)
    _set_path(new, path, 1)

    changes = classify_restart_changes(old, new)

    assert len(changes) == 1
    assert changes[0].path == path
    assert changes[0].before is True
    assert changes[0].after == (1000.0 if path.endswith("time_ns") else 1.0)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("hardware.memory_limit_percent", 60),
        ("analysis.rmsd", False),
        ("free_energy.enabled", True),
    ],
)
def test_each_runtime_prefix_defers_to_the_new_md_attempt(
    path: str, value: object,
) -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(new, path, value)

    changes = classify_restart_changes(old, new)

    assert len(changes) == 1
    assert changes[0].earliest_stage is None
    assert earliest_restart_stage(changes, heating_enabled=False) == "md"


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("project.input_structure", "replacement.pdb"),
        ("components.selected", ["protein", "ligand"]),
        ("environment.ph", 6.5),
        ("forcefield.protein", "amber14sb"),
        ("ligand.parameterization", "acpype"),
        ("ligands.LIG.net_charge", -1),
        ("heme.enabled", True),
        ("qm.enabled", True),
        ("box.distance_nm", 1.5),
    ],
)
def test_each_prepare_prefix_rebuilds_system_preparation(
    path: str, value: object,
) -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(new, path, value)

    changes = classify_restart_changes(old, new)

    assert len(changes) == 1
    assert changes[0].earliest_stage == "prepare"


def test_unknown_simulation_field_conservatively_rebuilds_prepare() -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(new, "simulation.future_integrator_knob", "new-value")

    changes = classify_restart_changes(old, new)

    assert len(changes) == 1
    assert changes[0].earliest_stage == "prepare"
    assert "unrecognized" in changes[0].reason.lower()
    assert "conservative" in changes[0].reason.lower()


def test_changes_are_sorted_and_the_earliest_invalidated_stage_wins() -> None:
    old = _config()
    new = copy.deepcopy(old)
    _set_path(new, "simulation.pressure_bar", 2)
    _set_path(new, "simulation.minimization_steps", 75000)
    _set_path(new, "hardware.openmp_threads", 4)

    changes = classify_restart_changes(old, new)

    assert [change.path for change in changes] == [
        "hardware.openmp_threads",
        "simulation.minimization_steps",
        "simulation.pressure_bar",
    ]
    assert earliest_restart_stage(changes, heating_enabled=True) == "em"


def test_boolean_and_numeric_values_are_not_treated_as_equivalent() -> None:
    old = _config(production_position_restraints=True)
    new = _config(production_position_restraints=1)

    changes = classify_restart_changes(old, new)

    assert [change.path for change in changes] == [
        "simulation.production_position_restraints",
    ]


def test_canonical_config_is_sorted_copied_and_ignores_internal_runtime_data() -> None:
    original = {
        "simulation": {"temperature_K": 300.0, "production_time_ns": "0.1 us"},
        "_config_path": "project.yaml",
        "runtime": {"pid": 123},
    }

    canonical = canonical_restart_config(original)

    assert list(canonical) == ["simulation"]
    assert list(canonical["simulation"]) == ["production_time_ns", "temperature_K"]
    assert canonical["simulation"] == {
        "production_time_ns": 100000.0,
        "temperature_K": 300,
    }
    assert original["simulation"]["production_time_ns"] == "0.1 us"


def test_restart_change_is_immutable() -> None:
    change = RestartChange("simulation.temperature_K", 300, 310, "nvt", "temperature")

    with pytest.raises(FrozenInstanceError):
        change.after = 315  # type: ignore[misc]


def test_restart_change_snapshots_are_recursively_immutable() -> None:
    old_selected = [{"name": "protein", "metadata": {"tags": ["old"]}}]
    new_selected = [{"name": "protein", "metadata": {"tags": ["new"]}}]
    old = _config()
    new = _config()
    _set_path(old, "components.selected", old_selected)
    _set_path(new, "components.selected", new_selected)

    change = classify_restart_changes(old, new)[0]
    before_snapshot = change.before
    after_snapshot = change.after

    old_selected[0]["metadata"]["tags"].append("mutated")
    new_selected.append({"name": "ligand"})
    new_selected[0]["metadata"]["tags"].append("mutated")

    assert change.before == before_snapshot
    assert change.after == after_snapshot

    def assert_deeply_immutable(value: object) -> None:
        assert not isinstance(value, (dict, list, set, bytearray))
        if isinstance(value, tuple):
            for item in value:
                assert_deeply_immutable(item)

    assert_deeply_immutable(change.before)
    assert_deeply_immutable(change.after)


# ---------------------------------------------------------------------------
# Task 2: validated endpoints and per-replica planning
# ---------------------------------------------------------------------------


def _config_path(root: Path) -> Path:
    path = root / "config" / "project.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _complete_stage(
    root: Path, config: dict[str, object], stage: str, replica: int,
) -> list[Path]:
    heating = config.get("workflow", {})
    heating = heating.get("protocol", {}) if isinstance(heating, dict) else {}
    heating = heating.get("heating", {}) if isinstance(heating, dict) else {}
    heating_enabled = bool(
        isinstance(heating, dict)
        and heating.get("enabled")
        and float(heating.get("duration_ps", 0) or 0) > 0
    )
    previous = {
        "heating": "em",
        "nvt": "heating" if heating_enabled else "em",
        "npt": "nvt",
        "md": "npt",
    }.get(stage)
    if previous is not None:
        predecessor_replica = 1 if previous == "em" else replica
        predecessor = _stage_contract(root, config, previous, predecessor_replica)
        if not CheckpointStore(root, config).marker(predecessor.marker_name).is_file():
            _complete_stage(root, config, previous, predecessor_replica)
    contract = _stage_contract(root, config, stage, replica)
    contract.stage_dir.mkdir(parents=True, exist_ok=True)
    contract.tpr.write_bytes(b"tpr")
    for output in contract.outputs:
        output.write_bytes(output.name.encode("ascii"))
    CheckpointStore(root, config).complete(
        contract.marker_name, contract.outputs, inputs=[contract.tpr],
    )
    return list(contract.outputs)


def _write_nonempty(path: Path, content: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if content is not None else path.name.encode("ascii"))
    return path


def _complete_preparation(
    root: Path, config: dict[str, object], *, branch: str = "solvate",
) -> dict[str, Path]:
    """Create a compact but exact preparation checkpoint chain for planning."""

    store = CheckpointStore(root, config)
    source = _write_nonempty(root / "input.pdb", b"source")
    staged = _write_nonempty(root / "input" / "complex_input.pdb", b"staged")
    store.complete("input_conversion", [staged], inputs=[source])

    clean = _write_nonempty(root / "01_structure" / "complex_clean.pdb", b"clean")
    store.complete("structure", [clean], inputs=[staged])

    topology = _write_nonempty(root / "02_topology" / "topol.top", b"topology")
    coordinates = _write_nonempty(root / "02_topology" / "complex.gro", b"coordinates")
    metadata = _write_nonempty(
        root / "02_topology" / "topology_components.json", b"{}",
    )
    store.complete("topology", [topology, coordinates, metadata], inputs=[clean])

    base = _write_nonempty(
        root / "02_topology" / "topol_before_solvation.top", b"topology",
    )
    store.complete(
        "topology_before_solvation", [base], inputs=[coordinates, metadata],
    )
    boxed = _write_nonempty(root / "03_box" / "boxed.gro", b"boxed")
    store.complete("box", [boxed], inputs=[coordinates])

    if branch != "solvate":
        raise ValueError(f"Unsupported test branch: {branch}")
    solvent = _write_nonempty(root / "04_solvation" / "solvated.gro", b"solvent")
    store.complete("solvate", [solvent], inputs=[boxed, base])

    preion = _write_nonempty(root / "02_topology" / "topol_preion.top", b"topology")
    store.complete("preion_topology", [preion], inputs=[solvent])
    ionized = _write_nonempty(root / "05_ions" / "ionized.gro", b"ionized")
    ions_tpr = _write_nonempty(root / "05_ions" / "ions.tpr", b"ions-tpr")
    postion = _write_nonempty(root / "02_topology" / "topol_postion.top", b"topology")
    store.complete("ions", [ionized, ions_tpr, postion], inputs=[preion, solvent])
    _write_nonempty(root / "config" / "index.ndx", b"[ System ]\n1\n")
    return {
        "source": source,
        "staged": staged,
        "clean": clean,
        "topology": topology,
        "box": boxed,
        "solvent": solvent,
        "preion": preion,
        "ionized": ionized,
        "ions_tpr": ions_tpr,
        "postion": postion,
    }


def test_identical_parameters_reuse_valid_npt_and_restart_md(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)

    plan = build_restart_plan(
        tmp_path, _config_path(tmp_path), config, copy.deepcopy(config),
        "archive", restart_id="restart-001",
    )

    assert plan.replicas[0].reuse_through == "npt"
    assert plan.replicas[0].restart_from == "md"


def test_damaged_npt_endpoint_moves_plan_back_to_npt(tmp_path: Path) -> None:
    config = _config(replicas=1)
    outputs = _complete_stage(tmp_path, config, "npt", 1)
    outputs[0].write_bytes(b"changed")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "npt"


def test_zero_ps_partial_md_without_cpt_is_restartable_not_reusable(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    md = tmp_path / "09_md"
    md.mkdir()
    for name in ("md.xtc", "md.edr", "md.log", "md.tpr"):
        (md / name).write_bytes(b"partial")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "md"
    assert "09_md" in {item.relative_path.parts[0] for item in plan.artifacts}


def test_replica_increase_preserves_old_endpoints_and_builds_new_replica(
    tmp_path: Path,
) -> None:
    old = _config(replicas=2)
    new = _config(replicas=3)
    for replica in (1, 2):
        _complete_stage(tmp_path, old, "npt", replica)

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")

    assert [(row.replica, row.restart_from) for row in plan.replicas] == [
        (1, "md"), (2, "md"), (3, "nvt"),
    ]


def test_replica_decrease_collects_removed_replica_outputs(tmp_path: Path) -> None:
    old = _config(replicas=3)
    new = _config(replicas=2)
    removed = tmp_path / "09_md" / "replica_003" / "md.xtc"
    removed.parent.mkdir(parents=True)
    removed.write_bytes(b"old")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")

    assert any(item.relative_path == Path("09_md/replica_003") for item in plan.artifacts)


@pytest.mark.parametrize(("old_count", "new_count"), [(1, 2), (2, 1)])
def test_single_multi_layout_change_rebuilds_replica_equilibration(
    tmp_path: Path, old_count: int, new_count: int,
) -> None:
    old = _config(replicas=old_count)
    new = _config(replicas=new_count)
    for replica in range(1, old_count + 1):
        _complete_stage(tmp_path, old, "npt", replica)

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")

    assert all(row.restart_from == "nvt" for row in plan.replicas)
    assert all(any("目录布局" in reason for reason in row.reasons) for row in plan.replicas)


def test_restart_plan_serialization_is_json_safe_and_immutable(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    plan = build_restart_plan(
        tmp_path, _config_path(tmp_path), config, copy.deepcopy(config),
        "archive", restart_id="restart-json",
    )

    payload = plan.to_dict()
    assert payload["schema_version"] == 1
    assert payload["earliest_stage"] == "md"
    assert json.loads(json.dumps(payload, ensure_ascii=False))["restart_id"] == "restart-json"
    assert isinstance(plan, RestartPlan)


def test_missing_nvt_in_an_otherwise_valid_chain_moves_restart_to_nvt(
    tmp_path: Path,
) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / ".checkpoints" / "nvt_r001.json").unlink()

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "nvt"
    assert plan.replicas[0].reuse_through == "em"


def test_broken_em_moves_restart_to_prepare_even_if_later_markers_validate(
    tmp_path: Path,
) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "prepare"
    assert plan.replicas[0].reuse_through is None


def test_broken_em_with_prepared_system_restarts_at_em(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_preparation(tmp_path, config)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "em"


def test_isolated_input_conversion_marker_does_not_prove_preparation(
    tmp_path: Path,
) -> None:
    config = _config(replicas=1)
    source = _write_nonempty(tmp_path / "input.pdb", b"source")
    staged = _write_nonempty(tmp_path / "input" / "complex_input.pdb", b"staged")
    CheckpointStore(tmp_path, config).complete(
        "input_conversion", [staged], inputs=[source],
    )
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "prepare"


@pytest.mark.parametrize(
    ("marker", "damaged_relative"),
    [
        ("ions", None),
        (None, "03_box/boxed.gro"),
        (None, "04_solvation/solvated.gro"),
        (None, "05_ions/ionized.gro"),
    ],
)
def test_incomplete_or_damaged_preparation_chain_falls_back_to_prepare(
    tmp_path: Path, marker: str | None, damaged_relative: str | None,
) -> None:
    config = _config(replicas=1)
    _complete_preparation(tmp_path, config)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")
    if marker is not None:
        (tmp_path / ".checkpoints" / f"{marker}.json").unlink()
    if damaged_relative is not None:
        (tmp_path / damaged_relative).write_bytes(b"damaged")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "prepare"


@pytest.mark.parametrize("marker", ["box", "solvate", "ions"])
def test_malformed_preparation_marker_falls_back_to_prepare(
    tmp_path: Path, marker: str,
) -> None:
    config = _config(replicas=1)
    _complete_preparation(tmp_path, config)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")
    (tmp_path / ".checkpoints" / f"{marker}.json").write_bytes(b"not-json")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "prepare"


@pytest.mark.parametrize("relative", ["02_topology/topol.top", "config/index.ndx"])
def test_missing_direct_em_preparation_input_falls_back_to_prepare(
    tmp_path: Path, relative: str,
) -> None:
    config = _config(replicas=1)
    _complete_preparation(tmp_path, config)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")
    (tmp_path / relative).unlink()

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "prepare"


def test_preparation_preview_preserves_every_marker_identity_and_metadata(
    tmp_path: Path,
) -> None:
    config = _config(replicas=1)
    _complete_preparation(tmp_path, config)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")
    markers = tuple(sorted((tmp_path / ".checkpoints").glob("*.json")))
    before = {
        path: (
            path.read_bytes(), path.stat().st_ino, path.stat().st_size,
            path.stat().st_mtime_ns, path.stat().st_ctime_ns,
        )
        for path in markers
    }

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "em"
    assert {
        path: (
            path.read_bytes(), path.stat().st_ino, path.stat().st_size,
            path.stat().st_mtime_ns, path.stat().st_ctime_ns,
        )
        for path in markers
    } == before


def test_missing_heating_predecessor_moves_restart_back_through_valid_em(
    tmp_path: Path,
) -> None:
    config = _config(replicas=1)
    _set_path(config, "workflow.protocol.heating.enabled", True)
    _set_path(config, "workflow.protocol.heating.duration_ps", 100)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / ".checkpoints" / "heating_r001.json").unlink()

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "heating"
    assert plan.replicas[0].reuse_through == "em"


@pytest.mark.parametrize(
    ("changed_path", "changed_value", "expected"),
    [
        ("forcefield.protein", "amber14sb", "prepare"),
        ("project.input_structure", "replacement.pdb", "prepare"),
        ("simulation.minimization_steps", 90000, "em"),
    ],
)
def test_scientific_policy_precedes_replica_layout_or_allocation(
    tmp_path: Path, changed_path: str, changed_value: object, expected: str,
) -> None:
    old = _config(replicas=1)
    new = copy.deepcopy(old)
    _set_path(new, "simulation.replicas", 3)
    _set_path(new, changed_path, changed_value)
    if expected == "em":
        _complete_preparation(tmp_path, old)
    _complete_stage(tmp_path, old, "npt", 1)

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")

    assert [row.restart_from for row in plan.replicas] == [expected] * 3


@pytest.mark.parametrize(
    ("changed_path", "changed_value"),
    [
        ("box.distance_nm", 1.5),
        ("forcefield.protein", "amber14sb"),
        ("project.input_structure", "replacement.pdb"),
    ],
)
def test_prepare_plan_collects_generated_preparation_and_simulation_descendants(
    tmp_path: Path, changed_path: str, changed_value: object,
) -> None:
    old = _config(replicas=1)
    new = copy.deepcopy(old)
    _set_path(new, changed_path, changed_value)
    for relative in (
        "01_structure/complex_clean.pdb", "02_topology/topol.top",
        "03_box/boxed.gro", "04_solvation/solvated.gro",
        "05_ions/ionized.gro", "06_em/em.gro", "07_nvt/nvt.gro",
        "08_npt/npt.gro", "09_md/md.xtc", "config/mdp/nvt.mdp",
    ):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old")
    checkpoints = tmp_path / ".checkpoints"
    checkpoints.mkdir(exist_ok=True)
    for name in ("input_conversion", "structure", "topology", "box", "ions", "npt_r001"):
        (checkpoints / f"{name}.json").write_text("{}", encoding="utf-8")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")
    paths = {item.relative_path.as_posix() for item in plan.artifacts}

    assert {"01_structure", "02_topology", "03_box", "04_solvation", "05_ions"} <= paths
    assert {"06_em", "07_nvt", "08_npt", "09_md", "config/mdp"} <= paths
    assert {path.name for path in plan.invalidated_markers} >= {
        "input_conversion.json", "structure.json", "topology.json",
        "box.json", "ions.json", "npt_r001.json",
    }


def test_replica_decrease_invalidates_removed_normal_grompp_and_analysis_markers(
    tmp_path: Path,
) -> None:
    old = _config(replicas=3)
    new = _config(replicas=2)
    for replica in (1, 2):
        _complete_stage(tmp_path, old, "npt", replica)
    checkpoints = tmp_path / ".checkpoints"
    expected = {
        "heating_r003.json", "heating_r003_grompp.json",
        "nvt_r003.json", "nvt_r003_grompp.json",
        "npt_r003.json", "npt_r003_grompp.json",
        "md_r003.json", "md_r003_grompp.json", "analysis_r003.json",
    }
    for name in expected:
        (checkpoints / name).write_text("{}", encoding="utf-8")

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")

    assert expected <= {path.name for path in plan.invalidated_markers}


def test_preview_validation_preserves_marker_bytes_metadata_and_file_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    marker = tmp_path / ".checkpoints" / "npt_r001.json"
    before_bytes = marker.read_bytes()
    before = marker.stat()

    def fail_if_called(*_args, **_kwargs) -> bool:
        raise AssertionError("preview must not call mutating CheckpointStore.is_complete")

    monkeypatch.setattr(CheckpointStore, "is_complete", fail_if_called)

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")
    after = marker.stat()

    assert plan.replicas[0].restart_from == "md"
    assert marker.read_bytes() == before_bytes
    assert (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) == (
        before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns,
    )


def test_marker_config_hash_mismatch_is_not_migrated_during_preview(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    marker = tmp_path / ".checkpoints" / "nvt_r001.json"
    payload = json.loads(marker.read_text(encoding="utf-8"))
    payload["config_hash"] = "different"
    marker.write_text(json.dumps(payload), encoding="utf-8")
    before = marker.read_bytes()

    plan = build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")

    assert plan.replicas[0].restart_from == "nvt"
    assert marker.read_bytes() == before


def _symlink_or_skip(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"links unavailable: {exc}")


def test_linked_checkpoint_directory_is_rejected(tmp_path: Path) -> None:
    config = _config(replicas=1)
    outside = tmp_path.parent / f"{tmp_path.name}-outside-checkpoints"
    outside.mkdir(exist_ok=True)
    _symlink_or_skip(tmp_path / ".checkpoints", outside, directory=True)

    with pytest.raises(ValueError, match="Symlink|junction|reparse"):
        build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")


def test_linked_preparation_marker_is_rejected(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_preparation(tmp_path, config)
    _complete_stage(tmp_path, config, "npt", 1)
    (tmp_path / "06_em" / "em.gro").write_bytes(b"corrupt")
    marker = tmp_path / ".checkpoints" / "ions.json"
    outside = tmp_path.parent / f"{tmp_path.name}-outside-ions-marker.json"
    outside.write_bytes(marker.read_bytes())
    marker.unlink()
    _symlink_or_skip(marker, outside)

    with pytest.raises(ValueError, match="Symlink|junction|reparse"):
        build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")


def test_symlink_project_root_is_rejected_before_resolution(tmp_path: Path) -> None:
    real_root = tmp_path / "real-project"
    real_root.mkdir()
    config = _config(replicas=1)
    _config_path(real_root)
    linked_root = tmp_path / "linked-project"
    _symlink_or_skip(linked_root, real_root, directory=True)

    with pytest.raises(ValueError, match="Symlink|junction|reparse project root"):
        build_restart_plan(
            linked_root, linked_root / "config" / "project.yaml",
            config, config, "archive",
        )


def test_windows_junction_project_root_is_rejected_before_resolution(
    tmp_path: Path,
) -> None:
    if os.name != "nt" or not hasattr(Path, "is_junction"):
        pytest.skip("Windows junctions are unavailable")
    real_root = tmp_path / "real-junction-project"
    real_root.mkdir()
    config = _config(replicas=1)
    _config_path(real_root)
    linked_root = tmp_path / "junction-project"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(linked_root), str(real_root)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        pytest.skip(f"junction creation unavailable: {result.stderr or result.stdout}")

    with pytest.raises(ValueError, match="Symlink|junction|reparse project root"):
        build_restart_plan(
            linked_root, linked_root / "config" / "project.yaml",
            config, config, "archive",
        )


@pytest.mark.parametrize("linked_part", ["marker", "tpr", "output"])
def test_reuse_contract_rejects_linked_marker_tpr_or_output(
    tmp_path: Path, linked_part: str,
) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    contract = _stage_contract(tmp_path, config, "npt", 1)
    marker = tmp_path / ".checkpoints" / "npt_r001.json"
    selected = {"marker": marker, "tpr": contract.tpr, "output": contract.outputs[0]}[linked_part]
    outside = tmp_path.parent / f"outside-{linked_part}"
    outside.write_bytes(selected.read_bytes())
    selected.unlink()
    _symlink_or_skip(selected, outside)

    with pytest.raises(ValueError, match="Symlink|junction|reparse"):
        build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")


def test_artifact_tree_rejects_a_linked_descendant(tmp_path: Path) -> None:
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    analysis = tmp_path / "analysis"
    analysis.mkdir()
    outside = tmp_path.parent / "outside-analysis.txt"
    outside.write_bytes(b"outside")
    _symlink_or_skip(analysis / "linked.txt", outside)

    with pytest.raises(ValueError, match="Symlink|junction|reparse"):
        build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")


def test_artifact_tree_rejects_windows_junction(tmp_path: Path) -> None:
    if os.name != "nt" or not hasattr(Path, "is_junction"):
        pytest.skip("Windows junctions are unavailable")
    config = _config(replicas=1)
    _complete_stage(tmp_path, config, "npt", 1)
    outside = tmp_path.parent / "outside-analysis-directory"
    outside.mkdir(exist_ok=True)
    (outside / "result.dat").write_bytes(b"outside")
    link = tmp_path / "analysis"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        pytest.skip(f"junction creation unavailable: {result.stderr or result.stdout}")

    with pytest.raises(ValueError, match="Symlink|junction|reparse"):
        build_restart_plan(tmp_path, _config_path(tmp_path), config, config, "archive")


def test_restart_plan_snapshots_and_collections_are_deeply_immutable(
    tmp_path: Path,
) -> None:
    old = _config(replicas=1)
    _set_path(old, "components.selected", [{"id": "protein"}])
    new = copy.deepcopy(old)
    _complete_stage(tmp_path, old, "npt", 1)
    plan = build_restart_plan(tmp_path, _config_path(tmp_path), old, new, "archive")

    old["components"]["selected"][0]["id"] = "mutated"  # type: ignore[index]
    assert isinstance(plan.old_config, MappingProxyType)
    assert plan.old_config["components"]["selected"][0]["id"] == "protein"  # type: ignore[index]
    with pytest.raises(TypeError):
        plan.old_config["simulation"] = {}  # type: ignore[index]
    with pytest.raises(TypeError):
        plan.old_config["components"]["selected"][0]["id"] = "x"  # type: ignore[index]

    payload = plan.to_dict()
    payload["old_config"]["components"]["selected"][0]["id"] = "payload-mutation"
    payload["replicas"].append({})
    assert plan.old_config["components"]["selected"][0]["id"] == "protein"  # type: ignore[index]
    assert len(plan.replicas) == 1
