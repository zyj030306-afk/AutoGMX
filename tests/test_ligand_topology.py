from pathlib import Path
import tempfile
import unittest

from workflow.ligand import validate_ligand_files
from workflow.topology import install_ligand_in_topology, install_ligands_in_topology


ITP = """[ atomtypes ]
c1  c1  12.011  0.0 A 0.34 0.1

[ moleculetype ]
LIG 3

[ atoms ]
1 c1 1 LIG C1 1 -0.2 12.011
2 c1 1 LIG C2 1  0.2 12.011
"""

GRO = """ligand
2
    1LIG     C1    1   0.100   0.100   0.100
    1LIG     C2    2   0.200   0.100   0.100
   0.00000   0.00000   0.00000
"""

TOP = """#include \"amber99sb-ildn.ff/forcefield.itp\"
#include \"Protein.itp\"

[ system ]
test

[ molecules ]
Protein 1
"""


class LigandTopologyTests(unittest.TestCase):
    def test_atom_count_names_and_charge(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            itp, gro = root / "ligand.itp", root / "ligand.gro"
            itp.write_text(ITP, encoding="utf-8")
            gro.write_text(GRO, encoding="utf-8")
            result = validate_ligand_files(itp, gro, expected_charge=0)
            self.assertEqual(result.molecule_name, "LIG")
            self.assertEqual(result.atom_count, 2)
            self.assertAlmostEqual(result.net_charge, 0)

    def test_topology_include_precedes_moleculetypes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            itp, gro, top = root / "ligand.itp", root / "ligand.gro", root / "topol.top"
            itp.write_text(ITP, encoding="utf-8")
            gro.write_text(GRO, encoding="utf-8")
            top.write_text(TOP, encoding="utf-8")
            ligand = validate_ligand_files(itp, gro)
            install_ligand_in_topology(top, ligand)
            text = top.read_text(encoding="utf-8")
            self.assertLess(text.index('Protein.itp'), text.index('ligand.itp'))
            self.assertIn("LIG                  1", text)

    def test_name_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            itp, gro = root / "ligand.itp", root / "ligand.gro"
            itp.write_text(ITP, encoding="utf-8")
            gro.write_text(GRO.replace("C2", "O2"), encoding="utf-8")
            with self.assertRaises(Exception):
                validate_ligand_files(itp, gro)

    def test_multiple_ligands_share_deduplicated_atomtypes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            top = root / "topol.top"
            top.write_text(TOP, encoding="utf-8")
            ligands = []
            for number, name in enumerate(("L01", "L02"), 1):
                itp = root / f"ligand_{number:03d}.itp"
                gro = root / f"ligand_{number:03d}.gro"
                itp.write_text(ITP.replace("LIG", name), encoding="utf-8")
                gro.write_text(GRO.replace("LIG", name), encoding="utf-8")
                ligands.append(validate_ligand_files(itp, gro))
            install_ligands_in_topology(top, ligands)
            text = top.read_text(encoding="utf-8")
            shared = (root / "ligand_atomtypes.itp").read_text(encoding="utf-8")
            self.assertEqual(shared.count("c1 c1 12.011 0.0 A 0.34 0.1"), 1)
            self.assertLess(text.index("ligand_atomtypes.itp"), text.index("Protein.itp"))
            self.assertLess(text.index("Protein.itp"), text.index("ligand_001.itp"))
            self.assertIn("L01                  1", text)
            self.assertIn("L02                  1", text)


if __name__ == "__main__":
    unittest.main()
