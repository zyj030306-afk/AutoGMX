import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workflow import ligand
from workflow.ligand import LigandFiles
from workflow.rcsb_search import (
    ChemicalComponentMetadata,
    RcsbReverseCandidate,
    RcsbReverseSearchResult,
    reverse_search_rcsb,
)
from workflow.runner import CommandResult


INCHIKEY = "BSYNRYMUTXBXSQ-UHFFFAOYSA-N"


class RcsbReverseSearchTests(unittest.TestCase):
    def test_exact_inchikey_hit_is_confirmed_named_and_cached(self):
        calls = []

        def transport(url, body, _timeout):
            calls.append((url, body))
            if body is not None:
                query = json.loads(body.decode("ascii"))
                self.assertEqual(query["query"]["service"], "text_chem")
                return json.dumps({
                    "result_set": [{"identifier": "HET", "score": 1.0}],
                }).encode("utf-8")
            return json.dumps({
                "chem_comp": {
                    "id": "HET",
                    "name": "Example exact ligand",
                    "formula": "C2 H6 O",
                    "formula_weight": 46.07,
                    "type": "NON-POLYMER",
                },
                "rcsb_chem_comp_descriptor": {"InChIKey": INCHIKEY},
            }).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            result = reverse_search_rcsb("CCO", INCHIKEY, Path(directory), transport=transport)
            self.assertEqual(result.status, "exact_unique")
            self.assertEqual(result.confirmed_candidate.code, "HET")
            self.assertEqual(result.confirmed_candidate.metadata.name, "Example exact ligand")
            self.assertFalse(result.from_cache)
            self.assertTrue(result.cache_path.is_file())

            cached = reverse_search_rcsb(
                "CCO", INCHIKEY, Path(directory),
                transport=lambda *_args: self.fail("cached search repeated a network request"),
            )
            self.assertTrue(cached.from_cache)
            self.assertEqual(cached.confirmed_candidate.code, "HET")
            self.assertEqual(len(calls), 2)

    def test_graph_search_is_candidate_only_and_filters_bird_ids(self):
        search_count = 0

        def transport(url, body, _timeout):
            nonlocal search_count
            if body is None:
                return json.dumps({
                    "chem_comp": {
                        "id": "ABC", "name": "Candidate", "formula": "C2 H6 O",
                    },
                    "rcsb_chem_comp_descriptor": {
                        "InChIKey": "LFQSCWFLJHTTHZ-UHFFFAOYSA-N",
                    },
                }).encode("utf-8")
            search_count += 1
            query = json.loads(body.decode("ascii"))
            if query["query"]["service"] == "text_chem":
                return json.dumps({"result_set": []}).encode("utf-8")
            self.assertEqual(query["query"]["parameters"]["match_type"], "graph-exact")
            return json.dumps({
                "result_set": [
                    {"identifier": "ABC", "score": 0.95},
                    {"identifier": "PRD_000154", "score": 0.90},
                ],
            }).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            result = reverse_search_rcsb(
                "CCO", INCHIKEY, Path(directory), transport=transport,
                expected_heavy_elements={"C": 2, "O": 1},
            )
        self.assertEqual(search_count, 2)
        self.assertEqual(result.status, "graph_candidates")
        self.assertEqual(result.candidate_codes, ("ABC",))
        self.assertIsNone(result.confirmed_candidate)
        self.assertTrue(result.candidates[0].heavy_element_match)

    def test_graph_candidate_with_different_elements_is_rejected(self):
        def transport(_url, body, _timeout):
            if body is None:
                return json.dumps({
                    "chem_comp": {"id": "XYZ", "formula": "C3 H8 O"},
                    "rcsb_chem_comp_descriptor": {},
                }).encode("utf-8")
            query = json.loads(body.decode("ascii"))
            if query["query"]["service"] == "text_chem":
                return json.dumps({"result_set": []}).encode("utf-8")
            return json.dumps({
                "result_set": [{"identifier": "XYZ", "score": 0.9}],
            }).encode("utf-8")

        with tempfile.TemporaryDirectory() as directory:
            result = reverse_search_rcsb(
                "CCO", INCHIKEY, Path(directory), transport=transport,
                expected_heavy_elements={"C": 2, "O": 1},
            )
        self.assertEqual(result.status, "element_mismatch")
        self.assertEqual(result.candidate_codes, ())
        self.assertFalse(result.candidates[0].heavy_element_match)

    def test_network_failure_is_recorded_without_raising(self):
        def unavailable(_url, _body, _timeout):
            raise OSError("offline")

        with tempfile.TemporaryDirectory() as directory:
            result = reverse_search_rcsb("CCO", INCHIKEY, Path(directory), transport=unavailable)
            self.assertEqual(result.status, "unavailable")
            self.assertTrue(result.warnings)
            self.assertTrue(result.cache_path.is_file())


class DescriptorRecordTests(unittest.TestCase):
    def test_descriptor_record_reuses_same_mol2_check(self):
        class FakeRunner:
            def __init__(self):
                self.calls = []

            def run(self, command, *, cwd, **_kwargs):
                self.calls.append(tuple(command))
                output = (
                    "CCO\tligand\n" if "-ocan" in command
                    else INCHIKEY + "\n"
                )
                return CommandResult(tuple(command), 0, output, "", Path(cwd))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mol2 = root / "ligand_at_target_ph.mol2"
            mol2.write_text(
                "@<TRIPOS>MOLECULE\nL01\n1 0 1 0 0\nSMALL\nUSER_CHARGES\n\n"
                "@<TRIPOS>ATOM\n1 C1 0 0 0 C.3 1 L01 0.0\n",
                encoding="utf-8",
            )
            runner = FakeRunner()
            first = ligand._write_obabel_descriptor_record(
                mol2, root, "ligand", runner, obabel_executable="obabel",
            )
            second = ligand._write_obabel_descriptor_record(
                mol2, root, "ligand", runner, obabel_executable="obabel",
            )
            descriptors = ligand._load_ligand_structure_descriptors(root, "ligand")
            self.assertEqual(first, second)
            self.assertEqual(len(runner.calls), 2)
            self.assertEqual(descriptors.canonical_smiles, "CCO")
            self.assertEqual(descriptors.inchikey, INCHIKEY)


class SelectedLigandIntegrationTests(unittest.TestCase):
    def test_selected_pose_records_reverse_identity_without_replacing_pose(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "complex.pdb"
            source.write_text(
                "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
                "HETATM    2  C1  UNL B   2       2.000   0.000   0.000  1.00  0.00           C  \n"
                "HETATM    3  O1  UNL B   2       3.200   0.000   0.000  1.00  0.00           O  \nEND\n",
                encoding="utf-8",
            )
            generated = root / "generated"

            def fake_prepare(_pdb, _config, output_dir, _runner, **_kwargs):
                output_dir = Path(output_dir)
                itp, gro = output_dir / "ligand.itp", output_dir / "ligand.gro"
                itp.write_text("[ moleculetype ]\nL01 3\n", encoding="utf-8")
                gro.write_text("selected pose\n0\n0 0 0\n", encoding="utf-8")
                (output_dir / "ligand_structure_descriptors.json").write_text(
                    json.dumps({
                        "status": "PASS",
                        "canonical_smiles": "CO",
                        "inchikey": INCHIKEY,
                        "source_mol2": str(output_dir / "ligand_from_wsl.mol2"),
                        "source_sha256": "abc",
                        "perception": "openbabel-from-pdb-coordinates",
                        "warnings": ["inferred graph"],
                    }),
                    encoding="utf-8",
                )
                return LigandFiles(itp, gro, None, "L01", "L01", 2, 0.0)

            metadata = ChemicalComponentMetadata(
                "ABC", "Resolved ligand", "C H4 O", 32.04, "NON-POLYMER",
                INCHIKEY, "CO",
            )
            search_result = RcsbReverseSearchResult(
                canonical_smiles="CO",
                inchikey=INCHIKEY,
                status="exact_unique",
                candidates=(RcsbReverseCandidate(
                    "ABC", "inchikey-exact", True, 1.0, metadata,
                ),),
                warnings=(),
                queried_at_utc="2026-01-01T00:00:00+00:00",
                from_cache=False,
                cache_path=root / "cache.json",
            )
            with patch("workflow.ligand.prepare_ligand", side_effect=fake_prepare), patch(
                "workflow.rcsb_search.reverse_search_rcsb", return_value=search_result,
            ) as reverse_search:
                result = ligand.parameterize_selected_ligand(
                    source,
                    "component_2",
                    generated,
                    object(),
                    {"forcefield": {"protein": "amber99sb-ildn"}},
                    net_charge=0,
                )
            self.assertEqual(result.database_search.confirmed_candidate.code, "ABC")
            reverse_search.assert_called_once()
            report = json.loads(result.identification_report.read_text(encoding="utf-8"))
            self.assertEqual(report["database_search"]["confirmed_code"], "ABC")
            self.assertEqual(report["parameterization"]["status"], "PASS")
            self.assertIn("selected-coordinate", report["parameterization"]["route"])

    def test_reverse_identity_report_survives_acpype_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "complex.pdb"
            source.write_text(
                "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
                "HETATM    2  C1  UNL B   2       2.000   0.000   0.000  1.00  0.00           C  \n"
                "HETATM    3  O1  UNL B   2       3.200   0.000   0.000  1.00  0.00           O  \nEND\n",
                encoding="utf-8",
            )
            generated = root / "failed"

            def failing_prepare(_pdb, _config, output_dir, _runner, **_kwargs):
                output_dir = Path(output_dir)
                (output_dir / "ligand_structure_descriptors.json").write_text(
                    json.dumps({
                        "status": "PASS",
                        "canonical_smiles": "CO",
                        "inchikey": INCHIKEY,
                        "source_mol2": str(output_dir / "ligand_from_wsl.mol2"),
                        "source_sha256": "abc",
                        "perception": "openbabel-from-pdb-coordinates",
                        "warnings": [],
                    }),
                    encoding="utf-8",
                )
                raise RuntimeError("ACPYPE failed after MOL2 conversion")

            search_result = RcsbReverseSearchResult(
                "CO", INCHIKEY, "no_match", (), (),
                "2026-01-01T00:00:00+00:00", False, root / "cache.json",
            )
            with patch("workflow.ligand.prepare_ligand", side_effect=failing_prepare), patch(
                "workflow.rcsb_search.reverse_search_rcsb", return_value=search_result,
            ):
                with self.assertRaisesRegex(RuntimeError, "ACPYPE failed"):
                    ligand.parameterize_selected_ligand(
                        source,
                        "component_2",
                        generated,
                        object(),
                        {"forcefield": {"protein": "amber99sb-ildn"}},
                    )
            report = json.loads(
                (generated / "ligand_identification.json").read_text(encoding="utf-8")
            )
            attempt = json.loads(
                (generated / "parameterization_record.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["database_search"]["status"], "no_match")
            self.assertEqual(report["parameterization"]["status"], "FAIL")
            self.assertEqual(attempt["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
