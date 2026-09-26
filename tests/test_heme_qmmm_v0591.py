"""GROMACS–CP2K heme QM/MM route regressions."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow.heme_qmmm import (
    load_qmmm_bundle,
    prepare_qmmm_bundle,
    qmmm_complete_base_bundle,
    run_qmmm_bundle,
)
from workflow.heme_runner import run_heme_routes
from workflow.state_machine import WorkflowBlocked


class _Result:
    returncode = 0
    stdout = ""
    stderr = ""


class FakeGromacsRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def run(self, command, *, cwd, **_kwargs):
        argv = tuple(map(str, command))
        self.calls.append(argv)
        cwd = Path(cwd)
        if len(argv) > 1 and argv[1] == "grompp":
            output = Path(argv[argv.index("-o") + 1])
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text("TPR\n", encoding="utf-8")
        elif len(argv) > 1 and argv[1] == "mdrun":
            stem = argv[argv.index("-deffnm") + 1]
            (cwd / f"{stem}.gro").write_text(
                "qmmm\n1\n    1HEM     FE    1   0.000   0.000   0.000\n"
                "   1.00000   1.00000   1.00000\n",
                encoding="utf-8",
            )
            (cwd / f"{stem}.log").write_text(
                "CP2K interface active\nQuantum En. -123.45\nFinished mdrun\n",
                encoding="utf-8",
            )
        return _Result()


def _base_files(tmp_path: Path) -> tuple[Path, Path]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    topology = tmp_path / "base.top"
    topology.write_text(
        "[ moleculetype ]\nSystem 3\n\n[ molecules ]\nSystem 1\n",
        encoding="utf-8",
    )
    coordinates = tmp_path / "base.gro"
    coordinates.write_text(
        "base\n2\n"
        "  500HEM     FE    1   0.000   0.000   0.000\n"
        "  500HEM     NA    2   0.100   0.000   0.000\n"
        "   1.00000   1.00000   1.00000\n",
        encoding="utf-8",
    )
    return topology, coordinates


def _center(tmp_path: Path) -> dict:
    topology, coordinates = _base_files(tmp_path)
    return {
        "id": "component_2", "route": "qmmm", "heme_type": "b",
        "oxidation_state": 3, "spin_state": "high", "multiplicity": 6,
        "coordination_number": 4, "confirmed_ph": 7.4,
        "axial_ligands": [], "axial_ligands_confirmed": True,
        "state_confirmed": True, "forcefield_family": "amber",
        "qmmm": {
            "base_topology_mode": "import", "imported_topology": str(topology),
            "imported_coordinates": str(coordinates), "qm_group": "",
            "qm_charge": -1, "qm_multiplicity": 6, "qm_method": "PBE",
            "cp2k_input": "",
        },
    }


def _config(tmp_path: Path, center: dict, cp2k=None) -> tuple[dict, dict]:
    input_path = tmp_path / "input.pdb"
    input_path.write_text("END\n", encoding="ascii")
    config = {
        "project": {
            "input_structure": str(input_path),
            "output_directory": str(tmp_path / "md_project"),
            "parameterization_output_directory": str(tmp_path / "parameters"),
        },
        "forcefield": {"protein": "amber14sb"},
        "hardware": {"gmx_executable": "gmx"},
        "simulation": {"production_time_ns": "2 ps", "timestep_fs": 1.0},
        "heme": {"enabled": True, "centers": {"component_2": center}},
    }
    environment = {
        "gromacs_executable": "gmx",
        "gromacs_capabilities": {"qmmm_cp2k": cp2k},
        "optional_tools": {},
    }
    return config, environment


def test_qmmm_requires_verified_base_topology(tmp_path: Path) -> None:
    config, _environment = _config(tmp_path, _center(tmp_path))
    with pytest.raises(WorkflowBlocked, match="base MM topology"):
        prepare_qmmm_bundle(
            config, config["heme"]["centers"]["component_2"],
            None, None, FakeGromacsRunner(), tmp_path / "qmmm",
        )


def test_qmmm_unknown_capability_uses_smoke_and_persists_bundle(tmp_path: Path) -> None:
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=None)
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    result = run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    assert result["centers"][0]["evidence"]["status"] == "PASS"
    bundle = load_qmmm_bundle(config)
    mdp = bundle.mdp.read_text(encoding="utf-8")
    assert "qmmm-cp2k-active = yes" in mdp
    assert "qmmm-cp2k-qmcharge = -1" in mdp
    assert "qmmm-cp2k-qmmultiplicity = 6" in mdp
    assert "nsteps = 2000" in mdp
    assert bundle.tpr.name == "production.tpr"
    assert any(call[1] == "grompp" and "-n" in call for call in runner.calls)
    assert any(call[1] == "mdrun" and call[-1] == "10" for call in runner.calls)


def test_qmmm_production_uses_persisted_tpr_and_checkpoint_resume(tmp_path: Path) -> None:
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=True)
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    bundle = load_qmmm_bundle(config)
    production = bundle.root / "production"
    production.mkdir(exist_ok=True)
    (production / "qmmm.cpt").write_text("checkpoint\n", encoding="ascii")
    result = run_qmmm_bundle(bundle, runner, "gmx", config, resume=True)
    command = runner.calls[-1]
    assert command[command.index("-s") + 1].endswith("production.tpr")
    assert command[command.index("-cpt") + 1] == "5"
    assert "-cpi" in command and "-append" in command
    assert result["production_nsteps"] == 2000


def test_qmmm_uses_the_same_explicit_checkpoint_interval(tmp_path: Path) -> None:
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=True)
    config.setdefault("hardware", {})["checkpoint_interval_minutes"] = 9
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    run_qmmm_bundle(load_qmmm_bundle(config), runner, "gmx", config, resume=False)
    command = runner.calls[-1]
    assert command[command.index("-cpt") + 1] == "9"
    assert "-cpi" not in command and "-append" not in command


def test_qmmm_duration_change_invalidates_only_prepared_production_input(tmp_path: Path) -> None:
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=True)
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    config["simulation"]["production_time_ns"] = "3 ps"
    with pytest.raises(WorkflowBlocked, match="duration/timestep"):
        load_qmmm_bundle(config)
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    assert "nsteps = 3000" in load_qmmm_bundle(config).mdp.read_text(encoding="utf-8")


def test_qmmm_mcpb_base_manifest_is_exposed_to_whole_system_builder(tmp_path: Path) -> None:
    center = _center(tmp_path)
    topology, coordinates = _base_files(tmp_path / "complete")
    manifest = tmp_path / "mcpb_bundle.json"
    manifest.write_text(
        __import__("json").dumps({"bundle": {
            "gromacs_topology": str(topology),
            "gromacs_coordinates": str(coordinates),
        }}),
        encoding="utf-8",
    )
    center["qmmm"].update({
        "base_topology_mode": "mcpb", "mcpb_bundle": str(manifest),
    })
    config, _environment = _config(tmp_path, center, cp2k=True)
    bundle = qmmm_complete_base_bundle(config)
    assert bundle is not None
    assert bundle["complete_topology_source"] == "mcpb"
    assert Path(bundle["gromacs_topology"]) == topology


def test_qmmm_post_system_prefers_ionized_project_over_unsolvated_import(tmp_path: Path) -> None:
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=True)
    project = Path(config["project"]["output_directory"])
    (project / "02_topology").mkdir(parents=True)
    (project / "05_ions").mkdir(parents=True)
    imported_topology = Path(center["qmmm"]["imported_topology"])
    imported_coordinates = Path(center["qmmm"]["imported_coordinates"])
    prepared_topology = project / "02_topology" / "topol.top"
    prepared_coordinates = project / "05_ions" / "ionized.gro"
    prepared_topology.write_bytes(imported_topology.read_bytes())
    prepared_coordinates.write_bytes(imported_coordinates.read_bytes())
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    bundle = load_qmmm_bundle(config)
    assert bundle.topology == prepared_topology
    assert bundle.coordinates == prepared_coordinates


def test_explicitly_disabled_cp2k_blocks_before_grompp(tmp_path: Path) -> None:
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=False)
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    with pytest.raises(WorkflowBlocked, match="disables CP2K"):
        run_heme_routes(
            config, Path(config["project"]["input_structure"]), [], [],
            environment, runner, phase="post-system",
        )
    assert not any(len(call) > 1 and call[1] == "grompp" for call in runner.calls)
