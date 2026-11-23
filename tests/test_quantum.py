from pathlib import Path
import json
import os
import re
import tempfile
import unittest

import pytest

from workflow.checkpoint import CheckpointStore
from workflow.components import Component
from workflow.errors import ValidationError
from workflow.gaussian import run_gaussian
from workflow.gaussian_substrate import read_verified_gaussian_preparation
from workflow.quantum import run_qm_single_point, run_substrate_qm
from workflow.reporting import generate_report
from workflow.runner import CommandResult


class _FakeRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def run(self, command, *, cwd, **_kwargs):
        values = [str(item) for item in command]
        self.commands.append(values)
        if values[0] == "obabel":
            Path(values[3]).write_text("2\nsubstrate\nC 0 0 0\nH 0 0 1\n", encoding="utf-8")
            stdout = "1 molecule converted"
        else:
            stdout = "| TOTAL ENERGY      -12.3456789000 Eh |"
        return CommandResult(tuple(values), 0, stdout, "", Path(cwd))


class QuantumTests(unittest.TestCase):
    def test_selected_substrate_runs_xtb_single_point_and_records_energy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target.pdb"
            target.write_text("ATOM      1  C1  LIG A   1       0.000   0.000   0.000  1.00  0.00           C\n", encoding="utf-8")
            component = Component(
                "component_3", "LIG chain A", "small-molecule ligand", "A",
                ["LIG"], ["1"], [0], 1, 1,
            )
            config = {
                "qm": {
                    "enabled": True, "target_component": "component_3", "method": "gfn2",
                    "charge": -1, "unpaired_electrons": 0, "solvent": "water",
                },
                "environment": {"ph": 7.4},
                "hardware": {"openmp_threads": 4},
            }
            runner = _FakeRunner()
            checkpoints = CheckpointStore(root, config)
            summary = run_qm_single_point(
                target, component, config, root, runner, checkpoints,
                {"optional_tools": {"xtb": "xtb", "obabel": "obabel"}},
            )
            self.assertIsNotNone(summary)
            self.assertAlmostEqual(summary["energy_hartree"], -12.3456789)
            self.assertEqual(summary["component_id"], "component_3")
            xtb = runner.commands[1]
            self.assertIn("--gfn", xtb)
            self.assertIn("--chrg", xtb)
            self.assertIn("--alpb", xtb)
            self.assertTrue((root / "analysis" / "qm" / "initial_substrate" / "qm_summary.json").is_file())


if __name__ == "__main__":
    unittest.main()


@pytest.mark.parametrize("mode", ["export", "run"])
def test_gaussian_substrate_job_captures_verifiable_conditions(tmp_path, mode):
    target = tmp_path / "ligand.pdb"
    target.write_text(
        "HETATM    1  H1  LIG A   1       0.000   0.000   0.000  1.00  0.00           H\n"
        "HETATM    2  H2  LIG A   1       0.000   0.000   0.820  1.00  0.00           H\nEND\n",
        encoding="ascii",
    )
    component = Component("ligand", "ligand", "small-molecule ligand", "A", ["LIG"], ["1"], [0, 1], 2, 1)
    program = tmp_path / ("g16.exe" if os.name == "nt" else "g16")
    if mode == "run":
        program.touch()
    config = {"qm": {"enabled": True, "engine": "gaussian", "mode": mode,
                     "target_component": "ligand", "charge": 0, "multiplicity": 1,
                     "executable": str(program), "gaussian": {
                         "method": "HF", "basis": "STO-3G", "cores": 2, "memory_mb": 512,
                         "convergence": "tight", "max_cycles": 30,
                     }}}
    calls = []

    class Driver:
        def run(self, argv, *, cwd, stdin, required_inputs, **kwargs):
            assert mode == "run"
            calls.append(argv)
            deck = required_inputs[0]
            title = re.search(r"^AutoGMX [a-f0-9]+$", deck.read_text(encoding="ascii"), re.M)[0]
            log = (
                f"{title}\n Charge = 0 Multiplicity = 1\n Optimization completed.\n"
                " Standard orientation:\n --------\n center heading\n --------\n"
                " 1 1 0 0.0 0.0 0.0\n 2 1 0 0.0 0.0 0.740\n --------\n"
                " Normal termination of Gaussian 16\n"
            )
            if os.name == "nt":
                assert stdin is None
                Path(argv[2]).write_text(log, encoding="ascii")
            else:
                assert "Opt=(tight,MaxCycles=30)" in stdin
            return CommandResult(tuple(argv), 0, log, "", cwd)

    runner = Driver()
    checkpoints = CheckpointStore(tmp_path, config)
    summary = run_substrate_qm(target, component, config, tmp_path, runner, checkpoints, {})
    content = Path(summary["input"]).read_text(encoding="ascii")
    assert "%nprocshared=2\n" in content and "%mem=512MB\n" in content
    assert "HF/STO-3G Opt=(tight,MaxCycles=30)" in content
    assert summary["status"] == ("completed" if mode == "run" else "exported")
    assert ("optimized_xyz" in summary) == (mode == "run")
    assert run_substrate_qm(target, component, config, tmp_path, runner, checkpoints, {}) == summary
    assert len(calls) == (1 if mode == "run" else 0)
    metadata = tmp_path / "config" / "project_metadata.json"
    metadata.parent.mkdir()
    metadata.write_text(json.dumps({"qm": summary}), encoding="utf-8")
    assert read_verified_gaussian_preparation(tmp_path, config) == summary
    report, _ = generate_report(tmp_path, config)
    text = report.read_text(encoding="utf-8")
    assert "Gaussian Substrate Preparation" in text
    assert ("Geometry optimization converged" in text) == (mode == "run")
    artifact = Path(summary["input"])
    artifact.write_text(content + "\n", encoding="ascii")
    assert read_verified_gaussian_preparation(tmp_path, config) is None
    artifact.write_text(content, encoding="ascii")
    summary_path = artifact.parent.parent / "qm_summary.json"
    summary_path.write_text('{"status":', encoding="utf-8")
    report, _ = generate_report(tmp_path, config)
    assert "Gaussian Substrate Preparation" not in report.read_text(encoding="utf-8")

    recovered = run_substrate_qm(target, component, config, tmp_path, runner, checkpoints, {})
    assert recovered["identity"] == summary["identity"]
    assert recovered["status"] == summary["status"]
    assert recovered["input"] != summary["input"]
    assert artifact.read_text(encoding="ascii") == content
    assert len(calls) == (2 if mode == "run" else 0)
    metadata.write_text(json.dumps({"qm": recovered}), encoding="utf-8")
    assert read_verified_gaussian_preparation(tmp_path, config) == recovered

    config["qm"]["gaussian"]["max_cycles"] = 31
    assert read_verified_gaussian_preparation(tmp_path, config) is None
    report, _ = generate_report(tmp_path, config)
    assert "Gaussian Substrate Preparation" not in report.read_text(encoding="utf-8")
    if mode == "export":
        changed = run_substrate_qm(target, component, config, tmp_path, runner, checkpoints, {})
        assert changed["identity"] != summary["identity"]
    config["qm"]["multiplicity"] = 2
    with pytest.raises(ValidationError, match="incompatible with multiplicity"):
        run_substrate_qm(target, component, config, tmp_path, runner, checkpoints, {})


@pytest.mark.skipif(os.name != "nt", reason="Windows Gaussian command-line adapter")
@pytest.mark.parametrize("exit_code", [0xC0000005, -1073741819])
def test_gaussian_windows_access_violation_keeps_job_files(tmp_path, exit_code):
    deck = tmp_path / "substrate.gjf"
    deck.write_text("test input", encoding="ascii")
    log = deck.with_suffix(".log")

    class CrashingGaussian:
        def run(self, argv, *, cwd, **kwargs):
            log.write_text("partial Gaussian log", encoding="ascii")
            return CommandResult(tuple(argv), exit_code, "", "", cwd)

    with pytest.raises(ValidationError, match=r"Windows access violation \(0xC0000005\)") as exc:
        run_gaussian(CrashingGaussian(), tmp_path / "g16.exe", deck)

    assert str(tmp_path) in str(exc.value)
    assert deck.read_text(encoding="ascii") == "test input"
    assert log.read_text(encoding="ascii") == "partial Gaussian log"
