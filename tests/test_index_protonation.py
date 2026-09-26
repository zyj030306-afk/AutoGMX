from pathlib import Path
import tempfile
import unittest

from workflow.components import parse_pdb_atoms
from workflow.errors import ValidationError
from workflow.protonation import apply_manual_overrides
from workflow.system_builder import read_index_groups, write_analysis_index


GRO = """system
8
    1ALA     N    1   0.100   0.100   0.100
    1ALA    CA    2   0.200   0.100   0.100
    1ALA     C    3   0.300   0.100   0.100
    2LIG    C1    4   0.400   0.100   0.100
    2LIG    O1    5   0.500   0.100   0.100
    3SOL    OW    6   0.600   0.100   0.100
    3SOL   HW1    7   0.610   0.100   0.100
    3SOL   HW2    8   0.590   0.100   0.100
   2.00000   2.00000   2.00000
"""

PDB = """ATOM      1  N   HIS A  12       0.000   0.000   0.000  1.00  0.00           N
ATOM      2  CA  HIS A  12       1.200   0.000   0.000  1.00  0.00           C
END
"""


class IndexProtonationTests(unittest.TestCase):
    def test_index_groups(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gro, ndx = root / "system.gro", root / "index.ndx"
            gro.write_text(GRO, encoding="utf-8")
            groups = write_analysis_index(gro, ndx)
            self.assertIsNotNone(groups["Receptor"])
            self.assertIsNotNone(groups["Ligand"])
            self.assertEqual(groups, read_index_groups(ndx))

    def test_component_and_qm_groups_use_exact_atom_ranges(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gro, ndx = root / "system.gro", root / "index.ndx"
            gro.write_text(GRO, encoding="utf-8")
            groups = write_analysis_index(
                gro, ndx,
                extra_atom_groups={"Component_component_3": [4, 5], "QM_Substrate": [4, 5]},
            )
            text = ndx.read_text(encoding="utf-8")
            self.assertIsNotNone(groups["QM_Substrate"])
            self.assertIn("[ QM_Substrate ]\n4 5", text)

    def test_manual_residue_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, output = root / "in.pdb", root / "out.pdb"
            source.write_text(PDB, encoding="utf-8")
            apply_manual_overrides(source, output, {"A:12": "HIE"})
            self.assertEqual({atom.resname for atom in parse_pdb_atoms(output)}, {"HIE"})

    def test_multiple_models_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "multi.pdb"
            path.write_text("MODEL        1\n" + PDB + "ENDMDL\nMODEL        2\n" + PDB + "ENDMDL\n", encoding="utf-8")
            with self.assertRaises(ValidationError):
                parse_pdb_atoms(path)


if __name__ == "__main__":
    unittest.main()
