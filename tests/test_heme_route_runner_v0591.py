"""Isolated heme route execution and template-resolution regressions."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow.components import identify_components
from workflow.heme import inspect_heme_centers
from workflow.heme_mcpb import _validate_qm_artifacts
from workflow.heme_runner import (
    heme_route_workspace,
    load_center_route_evidence,
    resolve_template,
    run_heme_routes,
)
from workflow.runner import CommandRunner
from workflow.state_machine import WorkflowBlocked


def _atom(record, serial, name, resname, chain, resid, x, y, z, element):
    return (
        f"{record:<6}{serial:5d} {name:^4} {resname:>3} {chain}{resid:4d}    "
        f"{x:8.3f}{y:8.3f}{z:8.3f}  1.00 20.00          {element:>2}"
    )


def _heme_pdb(path: Path) -> Path:
    lines = [
        _atom("ATOM", 1, "NE2", "HIS", "A", 1, 0.0, 0.0, 2.1, "N"),
        _atom("HETATM", 10, "FE", "HEM", "A", 500, 0.0, 0.0, 0.0, "FE"),
        _atom("HETATM", 11, "NA", "HEM", "A", 500, 2.0, 0.0, 0.0, "N"),
        _atom("HETATM", 12, "NB", "HEM", "A", 500, -2.0, 0.0, 0.0, "N"),
        _atom("HETATM", 13, "NC", "HEM", "A", 500, 0.0, 2.0, 0.0, "N"),
        _atom("HETATM", 14, "ND", "HEM", "A", 500, 0.0, -2.0, 0.0, "N"),
        _atom("HETATM", 15, "C1", "HEM", "A", 500, 3.0, 0.0, 0.0, "C"),
        "CONECT   10    1   11   12   13   14",
        "END",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


class _Result:
    returncode = 0
    stdout = ""
    stderr = ""


class FakeMcpbRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def run(self, command, *, cwd, **_kwargs):
        argv = tuple(map(str, command))
        self.calls.append(argv)
        cwd = Path(cwd)
        joined = " ".join(argv)
        if "MCPB.py" in joined:
            stage = argv[-1]
            if stage == "1":
                (cwd / "stage1.mol2").write_text("molecule\n", encoding="utf-8")
            elif stage == "2":
                (cwd / "small_opt.com").write_text(
                    "# opt\n\ntitle\n\n0 2\n", encoding="utf-8",
                )
                (cwd / "small_fc.com").write_text(
                    "# freq\n\ntitle\n\n0 2\n", encoding="utf-8",
                )
            elif stage == "3":
                (cwd / "heme.frcmod").write_text(
                    "MASS\nFE1 55.845\nBOND\nFE1-N1 100.0 2.0\n"
                    "ANGLE\nN1-FE1-N2 50.0 90.0\n",
                    encoding="utf-8",
                )
            elif stage == "4":
                (cwd / "system.prmtop").write_text("%VERSION\n", encoding="utf-8")
                (cwd / "system.inpcrd").write_text("coordinates\n", encoding="utf-8")
        elif "parmed" in joined:
            (cwd / "system.top").write_text(
                "[ moleculetype ]\nProtein 3\n\n[ molecules ]\nProtein 1\n",
                encoding="utf-8",
            )
            (cwd / "system.gro").write_text(
                "system\n1\n    1HEM     FE    1   0.000   0.000   0.000\n"
                "   1.00000   1.00000   1.00000\n",
                encoding="utf-8",
            )
        elif len(argv) > 1 and argv[1] == "grompp":
            Path(argv[argv.index("-o") + 1]).write_text("TPR\n", encoding="ascii")
        return _Result()


def _template(directory: Path) -> Path:
    directory.mkdir(parents=True)
    (directory / "forcefield.itp").write_text("; reviewed\n", encoding="utf-8")
    (directory / "aminoacids.rtp").write_text("[ HEM ]\n[ atoms ]\n", encoding="utf-8")
    (directory / "specbond.dat").write_text(
        "HEM FE 1 HIS NE2 1 0.21 HEM HIS1\n", encoding="utf-8",
    )
    return directory


def _center() -> dict:
    return {
        "route": "forcefield-template",
        "heme_type": "b",
        "oxidation_state": 3,
        "spin_state": "low",
        "multiplicity": 2,
        "coordination_number": 5,
        "confirmed_ph": 7.4,
        "axial_ligands": ["A:HIS1:NE2"],
        "axial_ligands_confirmed": True,
        "state_confirmed": True,
        "parameter_source": "reviewed source",
        "forcefield_family": "amber",
    }


def _config(tmp_path: Path, center: dict | None = None) -> dict:
    input_path = tmp_path / "input.pdb"
    input_path.write_text("END\n", encoding="ascii")
    return {
        "project": {
            "input_structure": str(input_path),
            "output_directory": str(tmp_path / "md_project"),
            "parameterization_output_directory": str(tmp_path / "parameters"),
        },
        "forcefield": {"protein": "amber14sb"},
        "heme": {"enabled": True, "centers": {"component_2": center or _center()}},
    }


def _environment(tmp_path: Path, template_count: int = 1) -> dict:
    prefix = tmp_path / "gromacs"
    top = prefix / "share" / "gromacs" / "top"
    for index in range(template_count):
        _template(top / f"reviewed_{index + 1}.ff")
    return {
        "gromacs_data_prefix": str(prefix),
        "gromacs_capabilities": {"qmmm_cp2k": None},
        "optional_tools": {},
    }


def test_route_workspace_is_under_unified_md_project(tmp_path: Path) -> None:
    config = _config(tmp_path)
    root = heme_route_workspace(config, "component_2")
    assert root.parents[2] == tmp_path / "md_project" / "parameterization"
    assert tmp_path / "parameters" not in root.parents


def test_exact_installed_template_is_selected_but_ambiguity_blocks(tmp_path: Path) -> None:
    center = {"id": "component_2", "protein_forcefield": "amber14sb", **_center()}
    selected = resolve_template(center, _environment(tmp_path / "one", 1))
    assert selected.name == "reviewed_1.ff"
    with pytest.raises(WorkflowBlocked, match="多个"):
        resolve_template(center, _environment(tmp_path / "two", 2))


def test_template_route_runs_and_reuses_verified_evidence(tmp_path: Path) -> None:
    config = _config(tmp_path)
    environment = _environment(tmp_path, 1)
    runner = CommandRunner(tmp_path / "logs", resume=True)
    first = run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [], environment, runner,
    )
    assert first["centers"][0]["evidence"]["status"] == "PASS"
    evidence = load_center_route_evidence(config, "component_2")
    assert Path(evidence["artifacts"]["template_directory"]).name == "reviewed_1.ff"

    second = run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [], environment, runner,
    )
    assert second["centers"][0]["state"]["nodes"]["template_validate"]["attempts"] == 1


def test_legacy_parameterization_directory_is_ignored(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config["project"]["parameterization_output_directory"] = str(
        tmp_path / "md_project" / "parameters"
    )
    root = heme_route_workspace(config, "component_2")
    assert root.parents[2] == tmp_path / "md_project" / "parameterization"


def test_manual_mcpb_blocks_then_resumes_at_qm_outputs(tmp_path: Path) -> None:
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    detected = inspect_heme_centers(pdb, atoms, components)[0]
    center = _center()
    center.update({
        "route": "mcpb", "mcpb": {"qm_engine": "manual"},
        "component_id": detected["component_id"],
    })
    config = _config(tmp_path, center)
    config["project"]["input_structure"] = str(pdb)
    environment = {
        "optional_tools": {"MCPB.py": "MCPB.py", "parmed": "parmed"},
        "gromacs_capabilities": {},
    }
    runner = FakeMcpbRunner()
    with pytest.raises(WorkflowBlocked, match="QM inputs are ready"):
        run_heme_routes(config, pdb, atoms, components, environment, runner)

    workspace = heme_route_workspace(config, "component_2")
    for qm_input in [*workspace.rglob("*.com"), *workspace.rglob("*.gjf")]:
        qm_input.with_suffix(".log").write_text(
            "Charge = 0 Multiplicity = 2\nNormal termination of Gaussian 16\n",
            encoding="utf-8",
        )
        marker = (
            "Cartesian Force Constants" if qm_input.stem == "small_fc"
            else "Current cartesian coordinates"
        )
        qm_input.with_suffix(".fchk").write_text(marker + "\n", encoding="utf-8")
    result = run_heme_routes(config, pdb, atoms, components, environment, runner)
    assert result["centers"][0]["evidence"]["status"] == "PASS"
    state = result["centers"][0]["state"]["nodes"]
    assert state["mcpb_step1"]["attempts"] == 1
    assert state["mcpb_qm"]["attempts"] == 2
    assert (workspace / "mcpb_bundle.json").is_file()
    assert any(len(call) > 1 and call[1] == "grompp" for call in runner.calls)


def test_mcpb_qm_validation_rejects_charge_mismatch_and_missing_hessian(tmp_path: Path) -> None:
    qm_input = tmp_path / "small_fc.com"
    qm_input.write_text("# freq\n\ntitle\n\n0 2\n", encoding="utf-8")
    qm_input.with_suffix(".log").write_text(
        "Charge = -1 Multiplicity = 2\nNormal termination of Gaussian 16\n",
        encoding="utf-8",
    )
    checks = _validate_qm_artifacts([qm_input])
    failed = {item["id"] for item in checks if item["status"] == "FAIL"}
    assert "small_fc_charge_multiplicity" in failed
    assert "small_fc_formatted_checkpoint" in failed
