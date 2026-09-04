"""RCSB ligand structure fetch + GAFF2 parameterization (0.5.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow import rcsb_fetch
from workflow.errors import ConfigurationError, ValidationError
from workflow.ligand import parameterize_ligand_from_rcsb


_SDF = (
    "ATP\n  CCTOOLS\n\n"
    " 47 49  0  0  1  0  0  0  0  0999 V2000\n"
    "    1.2000   -0.2260   -6.8500 P   0  0\n"
    "M  END\n$$$$\n"
).encode("utf-8")


def _opener(_url, _timeout):
    return _SDF


def _fail_ideal_then_model(url, _timeout):
    if url.endswith("_ideal.sdf"):
        raise OSError("404")
    return _SDF


def test_validate_ligand_code():
    assert rcsb_fetch.validate_ligand_code(" atp ") == "ATP"
    with pytest.raises(ValidationError):
        rcsb_fetch.validate_ligand_code("toolongcode")
    with pytest.raises(ValidationError):
        rcsb_fetch.validate_ligand_code("A/B")
    with pytest.raises(ValidationError, match="未知配体"):
        rcsb_fetch.validate_ligand_code("UNL")


def test_fetch_writes_and_parses_counts(tmp_path):
    result = rcsb_fetch.fetch_ligand_structure("ATP", tmp_path, opener=_opener)
    assert result.code == "ATP" and result.source == "ideal"
    assert result.path.is_file() and result.path.name == "ATP_ideal.sdf"
    assert result.atom_count == 47 and result.bond_count == 49
    assert result.url.startswith("https://files.rcsb.org/ligands/download/ATP_ideal.sdf")
    assert result.from_cache is False


def test_fetch_falls_back_to_model(tmp_path):
    result = rcsb_fetch.fetch_ligand_structure("XYZ", tmp_path, opener=_fail_ideal_then_model)
    assert result.source == "model"
    assert result.path.name == "XYZ_model.sdf"


def test_fetch_uses_cache_on_second_call(tmp_path):
    calls = {"n": 0}

    def counting(url, timeout):
        calls["n"] += 1
        return _SDF

    first = rcsb_fetch.fetch_ligand_structure("ATP", tmp_path, opener=counting)
    assert first.from_cache is False and calls["n"] == 1
    second = rcsb_fetch.fetch_ligand_structure("ATP", tmp_path, opener=counting)
    assert second.from_cache is True and calls["n"] == 1  # no new network call


def test_fetch_rejects_non_sdf(tmp_path):
    with pytest.raises(rcsb_fetch.RcsbError):
        rcsb_fetch.fetch_ligand_structure("ATP", tmp_path, opener=lambda u, t: b"<html>not sdf</html>")


class _MockRunner:
    """Emulate obabel (structure->mol2) and ACPYPE (->*_GMX.itp/gro)."""

    def __init__(self):
        self.commands = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        command = [str(c) for c in command]
        self.commands.append(command)
        cwd = Path(cwd)
        exe = Path(command[0]).name
        if "obabel" in exe:
            out = Path(command[command.index("-O") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                "@<TRIPOS>MOLECULE\nATP\n1 0 1 0 0\nSMALL\nUSER_CHARGES\n\n"
                "@<TRIPOS>ATOM\n1 C1 0.0 0.0 0.0 C.3 1 ATP 0.0\n"
                "@<TRIPOS>BOND\n@<TRIPOS>SUBSTRUCTURE\n1 ATP 1\n",
                encoding="utf-8",
            )
        elif "acpype" in exe:
            base = command[command.index("-b") + 1]
            adir = cwd / f"{base}.acpype"
            adir.mkdir(parents=True, exist_ok=True)
            (adir / f"{base}_GMX.itp").write_text(
                f"[ moleculetype ]\n{base} 3\n\n[ atoms ]\n1 c3 1 {base} C1 1 0.0 12.011\n",
                encoding="utf-8",
            )
            (adir / f"{base}_GMX.gro").write_text(
                f"x\n1\n    1{base:<5}   C1    1   0.000   0.000   0.000\n1 1 1\n", encoding="utf-8",
            )
        for out in expected_outputs:
            assert Path(out).is_file()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()


def _grant_tools(monkeypatch):
    import shutil
    monkeypatch.setattr(
        shutil, "which",
        lambda n: f"/usr/bin/{n}" if n in {"acpype", "obabel", "antechamber"} else None,
    )


def test_parameterize_from_rcsb_end_to_end(tmp_path, monkeypatch):
    _grant_tools(monkeypatch)
    monkeypatch.setattr(rcsb_fetch, "_default_opener", _opener)
    config = {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"ph": 7.0},
              "execution": {"ligand_backend": "auto"}}
    runner = _MockRunner()
    result = parameterize_ligand_from_rcsb(
        "ATP", tmp_path, runner, config, net_charge=0,
    )
    assert result.itp.is_file() and result.gro.is_file()
    assert result.structure.code == "ATP" and result.structure.atom_count == 47
    assert any("obabel" in Path(c[0]).name for c in runner.commands)
    assert any("acpype" in Path(c[0]).name for c in runner.commands)


def test_parameterize_from_rcsb_requires_confirmed_formal_charge(tmp_path, monkeypatch):
    _grant_tools(monkeypatch)
    monkeypatch.setattr(rcsb_fetch, "_default_opener", _opener)
    config = {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"ph": 7.0},
              "execution": {"ligand_backend": "auto"}}
    with pytest.raises(ConfigurationError, match="形式净电荷"):
        parameterize_ligand_from_rcsb("ATP", tmp_path, _MockRunner(), config)


def test_parameterize_from_rcsb_requires_amber(tmp_path, monkeypatch):
    monkeypatch.setattr(rcsb_fetch, "_default_opener", _opener)
    config = {"forcefield": {"protein": "charmm36-jul2022"}}
    with pytest.raises(ConfigurationError):
        parameterize_ligand_from_rcsb("ATP", tmp_path, _MockRunner(), config)
