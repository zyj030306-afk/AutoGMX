import json
import pytest
from test_parameter_manifest import _config
from test_solvent_autoparam_v055 import MockRunner
from workflow.cosolvent import prepare_organic_solvent
from workflow.solution_package import verify_solution_manifest
from workflow.errors import ValidationError


@pytest.mark.parametrize("mutation", ["none", "missing", "scalar", "failed", "species", "hash", "gro", "prm"])
def test_manifest_integrity(tmp_path, monkeypatch, mutation):
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    config = _config()
    files = prepare_organic_solvent(config, tmp_path, MockRunner())
    path = tmp_path / "parameter_manifest.json"
    payload = json.loads(path.read_text())
    if mutation == "missing":
        path = tmp_path / "missing.json"
    elif mutation == "scalar":
        path.write_text("[]")
    elif mutation == "gro":
        files.gro.write_text(files.gro.read_text() + "; changed")
    elif mutation != "none":
        if mutation == "failed":
            payload["complete"] = False
        elif mutation == "species":
            payload["species_id"] = "ethanol"
        elif mutation == "hash":
            payload["files"]["itp_sha256"] = "0" * 64
        elif mutation == "prm":
            payload["files"]["prm_sha256"] = "0" * 64
        path.write_text(json.dumps(payload))
    def verify():
        return verify_solution_manifest(path, config["environment"]["solution"],
                                        itp=files.itp, gro=files.gro, prm=files.prm)
    if mutation == "none":
        assert verify()["chemical_identity_status"] == "NOT_VERIFIED"
    else:
        with pytest.raises(ValidationError, match="SOLUTION_"):
            verify()
