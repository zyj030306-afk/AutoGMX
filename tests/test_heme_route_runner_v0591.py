"""Isolated heme route execution and template-resolution regressions."""

from __future__ import annotations

import json
from pathlib import Path
import os

import pytest

from workflow.components import identify_components
from workflow.heme import inspect_heme_centers
from workflow.heme_mcpb import _mcpb_decks, _mcpb_qm_checks
from workflow.errors import ValidationError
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


def _fixture_formchk(deck: Path) -> str:
    title = next(line for line in deck.read_text(encoding="ascii").splitlines() if "AutoGMX QM " in line)
    return (
        f"{title}\nCharge I 0\nMultiplicity I 2\nNumber of atoms I 1\n"
        "Current cartesian coordinates R N= 3\n 0.0 0.0 0.0\n"
        "Cartesian Force Constants R N= 6\n 1.0 0.0 1.0 0.0 0.0 1.0\n"
    )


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
                (cwd / "small_opt.com").write_text(
                    "$RunGauss\n%chk=model.chk\n# HF/STO-3G Opt\n\nsmall\n\n0 2\nH 0 0 0\n\n",
                    encoding="ascii",
                )
                (cwd / "small_fc.com").write_text(
                    "%chk=model.chk\n# HF/STO-3G Freq=NoRaman Geom=AllCheckpoint Guess=Read\n \n \n",
                    encoding="ascii",
                )
                (cwd / "large_mk.com").write_text(
                    "%chk=large.chk\n# HF/STO-3G Opt=ModRedundant Pop=MK\n\nlarge\n\n0 2\nH 0 0 0\n\n",
                    encoding="ascii",
                )
            elif stage == "2":
                (cwd / "heme.frcmod").write_text(
                    "MASS\nFE1 55.845\nBOND\nFE1-N1 100.0 2.0\n"
                    "ANGLE\nN1-FE1-N2 50.0 90.0\n",
                    encoding="utf-8",
                )
            elif stage == "4":
                (cwd / "heme_tleap.in").write_text(
                    "saveamberparm model system.prmtop system.inpcrd\n"
                    "solvatebox model TIP3PBOX 10\nsaveamberparm model solv.prmtop solv.inpcrd\nquit\n",
                    encoding="ascii",
                )
        elif argv[0] == "tleap":
            (cwd / "system.prmtop").write_text("%VERSION\n", encoding="utf-8")
            (cwd / "system.inpcrd").write_text("coordinates\n", encoding="utf-8")
        elif "parmed" in joined:
            assert "-e" in argv
            code = Path(argv[argv.index("-i") + 1]).read_text(encoding="utf-8")
            assert "format='gromacs'" in code and "format='gro'" in code
            (cwd / "system.top").write_text(
                "[ moleculetype ]\nProtein 3\n\n[ molecules ]\nProtein 1\n",
                encoding="utf-8",
            )
            (cwd / "system.gro").write_text(
                "system\n1\n    1HEM     FE    1   0.000   0.000   0.000\n"
                "   1.00000   1.00000   1.00000\n",
                encoding="utf-8",
            )
        elif len(argv) > 1 and argv[1] == "editconf":
            Path(argv[argv.index("-o") + 1]).write_bytes(Path(argv[argv.index("-f") + 1]).read_bytes())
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
        "route": "mcpb", "mcpb": {
            "qm_engine": "manual", "method": "PBE0", "basis": "def2SVP",
            "convergence": "tight", "max_cycles": 80, "memory_mb": 512, "cores": 2,
            "large_multiplicity": 2,
        },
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
    small, freq, large = _mcpb_decks(workspace)
    assert [call[-1] for call in runner.calls if "MCPB.py" in call[0]] == ["1"]
    for qm_input in (small, freq, large):
        deck = qm_input.read_text(encoding="ascii")
        assert "PBE0/def2SVP" in deck and "%mem=512MB" in deck and "%nprocshared=2" in deck
        if qm_input == freq:
            assert "Geom=AllCheckpoint Guess=Read" in deck and "MaxCycles" not in deck
            assert "AutoGMX QM" not in deck
        else:
            assert "MaxCycles=80" in deck
        source = (small if qm_input == freq else qm_input).read_text(encoding="ascii")
        identity = next(line for line in source.splitlines() if "AutoGMX QM " in line)
        qm_input.with_suffix(".log").write_text(
            f"{identity}\nCharge = 0 Multiplicity = 2\n"
            + ("Optimization completed.\n" if qm_input != freq else "")
            + "Normal termination of Gaussian 16\n",
            encoding="utf-8",
        )
    assert "ModRedundant" in large.read_text(encoding="ascii")
    fchk = small.with_suffix(".fchk")
    formatted = _fixture_formchk(small)
    fchk.write_text(formatted.replace("Cartesian Force Constants", "Other record"), encoding="ascii")
    with pytest.raises(ValidationError, match="Cartesian Force Constants"):
        _mcpb_qm_checks((small, freq, large))
    fchk.write_text(formatted, encoding="ascii")
    large_log = large.with_suffix(".log")
    valid = large_log.read_text(encoding="ascii")
    large_log.write_text(valid.replace("Optimization completed.\n", ""), encoding="ascii")
    with pytest.raises(ValidationError, match="did not converge"):
        _mcpb_qm_checks((small, freq, large))
    large_log.write_text(valid.replace("Charge = 0", "Charge = -1"), encoding="ascii")
    with pytest.raises(ValidationError, match="charge/multiplicity"):
        _mcpb_qm_checks((small, freq, large))
    large_log.write_text(valid, encoding="ascii")
    result = run_heme_routes(config, pdb, atoms, components, environment, runner)
    assert result["centers"][0]["evidence"]["status"] == "PASS"
    state = result["centers"][0]["state"]["nodes"]
    assert state["mcpb_step1"]["attempts"] == 1
    assert state["mcpb_qm"]["attempts"] == 2
    assert (workspace / "mcpb_bundle.json").is_file()
    assert any(len(call) > 1 and call[1] == "grompp" for call in runner.calls)


def test_mcpb_gaussian_shares_checkpoint_before_formchk(tmp_path: Path) -> None:
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    detected = inspect_heme_centers(pdb, atoms, components)[0]
    # Amber preparations use a standalone ion residue and can renumber Fe.
    prepared = tmp_path / "prepared.pdb"
    prepared.write_text(pdb.read_text(encoding="ascii").replace(
        next(atom.raw for atom in atoms if atom.serial == 10),
        _atom("HETATM", 40, "FE", "FE", "A", 801, 0.0, 0.0, 0.0, "FE"),
    ), encoding="ascii")
    for name in ("FE.mol2", "HEM.mol2"):
        (tmp_path / name).write_text("fixture\n", encoding="ascii")
    reviewed = tmp_path / "reviewed.in"
    reviewed.write_text(
        "original_pdb prepared.pdb\ngroup_name reviewed\nion_ids 40\n"
        "ion_mol2files FE.mol2\nnaa_mol2files HEM.mol2\n"
        "smmodel_spin 2\nlgmodel_spin 2\n", encoding="ascii",
    )
    program = tmp_path / ("g16.exe" if os.name == "nt" else "g16")
    formatter = tmp_path / ("formchk.exe" if os.name == "nt" else "formchk")
    program.touch()
    formatter.touch()
    center = {
        **_center(), "route": "mcpb", "component_id": detected["component_id"],
        "mcpb": {"qm_engine": "gaussian", "qm_executable": str(program),
                 "convergence": "tight", "reviewed_input": str(reviewed)},
    }
    config = _config(tmp_path, center)
    config["project"]["input_structure"] = str(pdb)
    events = []

    class DirectRunner(FakeMcpbRunner):
        def run(self, command, *, cwd, **kwargs):
            if str(command[0]) == str(program):
                deck = kwargs["required_inputs"][0]
                events.append(deck.stem)
                scratch = Path(kwargs["env"]["GAUSS_SCRDIR"])
                checkpoint = (scratch if os.name == "nt" else cwd) / "model.chk"
                if deck.stem == "small_opt":
                    checkpoint.write_text("geometry", encoding="ascii")
                if deck.stem == "small_fc":
                    assert checkpoint.read_text(encoding="ascii") == "geometry"
                    checkpoint.write_text("hessian", encoding="ascii")
                source = deck.with_name("small_opt.com") if deck.stem == "small_fc" else deck
                title = next(line for line in source.read_text(encoding="ascii").splitlines() if "AutoGMX QM " in line)
                result = _Result()
                result.stdout = (
                    f"{title}\n Charge = 0 Multiplicity = 2\n"
                    + (" Optimization completed.\n" if deck.stem != "small_fc" else "")
                    + " Normal termination of Gaussian 16\n"
                )
                if os.name == "nt":
                    assert kwargs["stdin"] is None
                    Path(command[2]).write_text(result.stdout, encoding="ascii")
                return result
            if str(command[0]) == str(formatter):
                events.append("formchk")
                assert Path(command[1]).read_text(encoding="ascii") == "hessian"
                Path(command[2]).write_text(_fixture_formchk(cwd / "small_opt.com"), encoding="ascii")
                return _Result()
            if command[0] == "MCPB.py" and command[-1] == "2":
                events.append("step2")
            return super().run(command, cwd=cwd, **kwargs)

    result = run_heme_routes(
        config, pdb, atoms, components,
        {"optional_tools": {"MCPB.py": "MCPB.py", "parmed": "parmed", "formchk": str(formatter)}},
        DirectRunner(),
    )
    assert events == ["small_opt", "small_fc", "formchk", "large_mk", "step2"]
    assert result["centers"][0]["evidence"]["status"] == "PASS"
    workspace = heme_route_workspace(config, "component_2")
    record = json.loads((workspace / "heme_mcpb.chemistry.json").read_text(encoding="utf-8"))
    assert record["reviewed_center_mapping"]["selected_iron"] == 10
    assert record["reviewed_center_mapping"]["reviewed_iron"] == 40
