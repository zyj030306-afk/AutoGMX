import json
from pathlib import Path

import pytest

from test_parameter_manifest import _config
from test_solvent_autoparam_v055 import MockRunner
from workflow.cosolvent import prepare_organic_solvent
from workflow.molecular_ions import prepare_molecular_ion


@pytest.fixture(params=["cosolvent", "molecular_ion"])
def route(request):
    config = _config()
    if request.param == "molecular_ion":
        config["environment"]["solution"].update(
            category="ion", component="NH4Cl", unit="mM", amount=150,
            smiles="[NH4+]", molecular_ion_charge=1, counterion="CL", counterion_charge=-1)
        return prepare_molecular_ion, config, request.param
    return prepare_organic_solvent, config, request.param


def test_failed_publication_restores_previous_pair(route, tmp_path, monkeypatch):
    prepare, config, stem = route
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    prepare(config, tmp_path, MockRunner())
    old = {suffix: (tmp_path / f"{stem}.{suffix}").read_bytes() for suffix in ("itp", "gro")}
    original = Path.replace
    def fail_gro(source, target):
        if source.name == f"publish-{stem}.gro":
            raise PermissionError("injected GRO publication failure")
        return original(source, target)
    monkeypatch.setattr(Path, "replace", fail_gro)
    class ChangedOutput(MockRunner):
        def run(self, command, **kwargs):
            result = super().run(command, **kwargs)
            if "acpype" in Path(str(command[0])).name:
                for itp in Path(kwargs["cwd"]).glob("*.acpype/*_GMX.itp"):
                    itp.write_text(itp.read_text() + "; new attempt\n")
            return result
    with pytest.raises(PermissionError, match="injected GRO"):
        prepare(config, tmp_path, ChangedOutput())
    for suffix, expected in old.items():
        assert (tmp_path / f"{stem}.{suffix}").read_bytes() == expected
    manifest = json.loads((tmp_path / "parameter_manifest.json").read_text())
    assert manifest["complete"] is False
    assert manifest["rollback_status"] == "RESTORED"


def test_failed_generation_does_not_reuse_old_package(route, tmp_path, monkeypatch):
    prepare, config, stem = route
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    prepare(config, tmp_path, MockRunner())
    class Failure(MockRunner):
        def run(self, command, **kwargs):
            if "acpype" in Path(str(command[0])).name:
                raise RuntimeError("injected ACPYPE failure")
            return super().run(command, **kwargs)
    with pytest.raises(RuntimeError, match="injected ACPYPE"):
        prepare(config, tmp_path, Failure())
    manifest = json.loads((tmp_path / "parameter_manifest.json").read_text())
    assert manifest["status"] == "FAILED"
    assert manifest["complete"] is False


def test_success_manifest_has_declared_and_fitted_charge(route, tmp_path, monkeypatch):
    prepare, config, stem = route
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    files = prepare(config, tmp_path, MockRunner())
    manifest = json.loads((tmp_path / "parameter_manifest.json").read_text())
    expected = 1 if stem == "molecular_ion" else 0
    assert manifest["formal_charge"] == expected
    assert manifest["partial_charge_sum"] == pytest.approx(files.net_charge)
    assert manifest["complete"] is True
    assert manifest["chemical_identity_status"] == "NOT_VERIFIED"


def test_first_failed_publication_leaves_no_formal_files(route, tmp_path, monkeypatch):
    prepare, config, stem = route
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    original = Path.replace
    def fail_gro(source, target):
        if source.name == f"publish-{stem}.gro":
            raise PermissionError("injected publication failure")
        return original(source, target)
    monkeypatch.setattr(Path, "replace", fail_gro)
    with pytest.raises(PermissionError, match="injected"):
        prepare(config, tmp_path, MockRunner())
    assert not (tmp_path / f"{stem}.itp").exists()
    assert not (tmp_path / f"{stem}.gro").exists()
    assert json.loads((tmp_path / "parameter_manifest.json").read_text())["complete"] is False


def test_rollback_failure_remains_explicit_and_incomplete(route, tmp_path, monkeypatch):
    prepare, config, stem = route
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    prepare(config, tmp_path, MockRunner())
    original = Path.replace
    def fail_publish_and_restore(source, target):
        if source.name in {f"publish-{stem}.gro", f"restore-{stem}.itp"}:
            raise PermissionError("injected locked target")
        return original(source, target)
    monkeypatch.setattr(Path, "replace", fail_publish_and_restore)
    with pytest.raises(PermissionError, match="injected"):
        prepare(config, tmp_path, MockRunner())
    manifest = json.loads((tmp_path / "parameter_manifest.json").read_text())
    assert manifest["complete"] is False
    assert manifest["rollback_status"] == "FAILED"
    assert manifest["rollback_errors"]
