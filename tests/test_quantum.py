from pathlib import Path
import tempfile
import unittest

from workflow.checkpoint import CheckpointStore
from workflow.components import Component
from workflow.quantum import run_qm_single_point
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
