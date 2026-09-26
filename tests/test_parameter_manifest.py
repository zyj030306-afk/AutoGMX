import json
import pytest
from pathlib import Path
from test_solvent_autoparam_v055 import MockRunner
from workflow.cosolvent import prepare_organic_solvent


def _config():
    return {"forcefield": {"protein": "amber99sb-ildn"},
            "environment": {"solution": {"category": "organic-solvent", "component": "DMSO",
            "amount": 5, "unit": "% v/v", "incorporation": "automatic-reviewed",
            "parameterization": "acpype", "smiles": "CS(C)=O"}}}


def test_failed_rerun_keeps_old_files_but_invalidates_current_manifest(tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    prepare_organic_solvent(_config(), tmp_path, MockRunner())
    old = (tmp_path / "cosolvent.itp").read_bytes()
    class Failure(MockRunner):
        def run(self, command, **kwargs):
            if "acpype" in Path(str(command[0])).name:
                raise RuntimeError("injected SQM failure")
            return super().run(command, **kwargs)
    with pytest.raises(RuntimeError, match="injected SQM"):
        prepare_organic_solvent(_config(), tmp_path, Failure())
    assert (tmp_path / "cosolvent.itp").read_bytes() == old
    current = json.loads((tmp_path / "parameter_manifest.json").read_text())
    assert current["complete"] is False
    assert current["status"] == "FAILED"


def test_each_attempt_has_fresh_generator_directory(tmp_path, monkeypatch):
    directories = []
    def fail(smiles, output_dir, runner, **kwargs):
        directories.append(output_dir)
        assert not (output_dir / "partial.itp").exists()
        (output_dir / "partial.itp").write_text("failed output")
        raise RuntimeError("injected failure")
    monkeypatch.setattr("workflow.cosolvent.generate_gaff2_topology_from_smiles", fail)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="injected"):
            prepare_organic_solvent(_config(), tmp_path, MockRunner())
    assert len(set(directories)) == 2
    assert not (tmp_path / "cosolvent.itp").exists()


def test_invalid_generated_charge_is_never_published(tmp_path, monkeypatch):
    from test_solvent_autoparam_v055 import _write_mock_acpype_output
    from workflow.errors import ValidationError
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    prepare_organic_solvent(_config(), tmp_path, MockRunner())
    old = (tmp_path / "cosolvent.gro").read_bytes()
    class BadCharge(MockRunner):
        def run(self, command, **kwargs):
            result = super().run(command, **kwargs)
            if "acpype" in Path(str(command[0])).name:
                name = command[command.index("-b") + 1]
                _write_mock_acpype_output(Path(kwargs["cwd"]) / f"{name}.acpype",
                                         name, [("C1", "c3", 1.0)])
            return result
    with pytest.raises(ValidationError, match="neutral"):
        prepare_organic_solvent(_config(), tmp_path, BadCharge())
    assert (tmp_path / "cosolvent.gro").read_bytes() == old
    assert json.loads((tmp_path / "parameter_manifest.json").read_text())["complete"] is False


def test_file_publication_failure_has_no_complete_manifest(tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    original = Path.replace
    def fail_second_file(path, target):
        if path.name == "publish-cosolvent.gro":
            raise PermissionError("injected publication failure")
        return original(path, target)
    monkeypatch.setattr(Path, "replace", fail_second_file)
    with pytest.raises(PermissionError, match="injected publication"):
        prepare_organic_solvent(_config(), tmp_path, MockRunner())
    status = json.loads((tmp_path / "parameter_manifest.json").read_text())
    assert status["status"] == "FAILED" and status["complete"] is False

def test_cosolvent_publishes_manifest_only_after_validation(tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    config = {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"solution": {"category": "organic-solvent", "component": "DMSO", "amount": 5, "unit": "% v/v", "incorporation": "automatic-reviewed", "parameterization": "acpype", "smiles": "CS(C)=O"}}}
    prepare_organic_solvent(config, tmp_path, MockRunner())
    manifest = json.loads((tmp_path / "parameter_manifest.json").read_text())
    assert manifest["parameter_source"] == "generic_gaff2"
    assert manifest["files"]["itp_sha256"] and manifest["files"]["gro_sha256"]
    assert manifest["complete"] is True
    assert manifest["chemical_identity_status"] == "NOT_VERIFIED"
