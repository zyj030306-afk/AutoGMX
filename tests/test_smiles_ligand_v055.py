"""SMILES ligand search: validation + GAFF2 wrapper (0.5.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow import ligand
from workflow.errors import ConfigurationError


def test_validate_smiles_accepts_common_forms():
    for good in ("CS(C)=O", "CC(C)Cc1ccc(cc1)C(C)C(=O)O", "[NH4+]", "O=C(O)c1ccccc1", "c1ccccc1"):
        assert ligand.validate_smiles(good) == good


def test_validate_smiles_rejects_bad_input():
    for bad in ("", "   ", "CCO CCO", "rm -rf /", "C" * 501):
        with pytest.raises(ConfigurationError):
            ligand.validate_smiles(bad)


def test_parameterize_from_smiles_requires_amber(monkeypatch):
    monkeypatch.setattr(ligand, "generate_gaff2_topology_from_smiles",
                        lambda *a, **k: (Path("x.itp"), Path("x.gro")))
    with pytest.raises(ConfigurationError):
        ligand.parameterize_ligand_from_smiles(
            "CS(C)=O", Path("/tmp/out"), object(), {"forcefield": {"protein": "charmm36"}})


def test_parameterize_from_smiles_returns_result(monkeypatch, tmp_path):
    captured = {}

    def fake_generate(smiles, output_dir, runner, *, file_stem, molecule_basename, net_charge, config=None):
        captured.update(smiles=smiles, basename=molecule_basename, charge=net_charge)
        return tmp_path / f"{molecule_basename}.itp", tmp_path / f"{molecule_basename}.gro"

    monkeypatch.setattr(ligand, "generate_gaff2_topology_from_smiles", fake_generate)
    result = ligand.parameterize_ligand_from_smiles(
        "  CC(C)Cc1ccc(cc1)C(C)C(=O)O ", tmp_path, object(),
        {"forcefield": {"protein": "amber99sb-ildn"}},
        molecule_basename="IBP", net_charge=-1,
    )
    assert isinstance(result, ligand.SmilesLigandResult)
    assert result.smiles == "CC(C)Cc1ccc(cc1)C(C)C(=O)O"   # stripped
    assert result.name == "IBP" and result.net_charge == -1
    assert result.itp.name == "IBP.itp" and result.gro.name == "IBP.gro"
    assert captured["charge"] == -1


def test_parameterize_from_smiles_rejects_bad_basename(monkeypatch, tmp_path):
    monkeypatch.setattr(ligand, "generate_gaff2_topology_from_smiles",
                        lambda *a, **k: (Path("x.itp"), Path("x.gro")))
    with pytest.raises(ValueError):
        ligand.parameterize_ligand_from_smiles(
            "CS(C)=O", tmp_path, object(), {"forcefield": {"protein": "amber14sb"}},
            molecule_basename="bad name!")
