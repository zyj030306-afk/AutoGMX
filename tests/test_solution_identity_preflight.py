import json
from pathlib import Path
from workflow.solution_preflight import SolutionComponentPreflight

def _manifest(tmp_path, species, complete=True):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"species_id": species, "complete": complete, "status": "COMPLETE" if complete else "FAILED"}))
    return str(path)

def test_manifest_species_mismatch_blocks(tmp_path):
    result = SolutionComponentPreflight.evaluate({"category":"organic-solvent","component":"ethanol","amount":5,"parameterization":"import","itp":"x","gro":"y","forcefield_family":"amber","parameter_manifest":_manifest(tmp_path,"dmso")}, "amber99sb-ildn")
    assert result["status"] == "IDENTITY_MISMATCH"

def test_incomplete_manifest_blocks(tmp_path):
    result = SolutionComponentPreflight.evaluate({"category":"organic-solvent","component":"DMSO","amount":5,"parameterization":"import","itp":"x","gro":"y","forcefield_family":"amber","parameter_manifest":_manifest(tmp_path,"dmso",False)}, "amber99sb-ildn")
    assert result["status"] == "VALIDATION_FAILED"
