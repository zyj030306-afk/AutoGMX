from pathlib import Path

import pytest

from workflow.config import default_config_path, load_yaml
from workflow.errors import ValidationError
from workflow.molecular_ions import (
    counterions_per_molecule,
    estimate_molecular_ion_count,
    prepare_molecular_ion,
)
from workflow.system_builder import box_volume_nm3


NH4_ITP = """[ atomtypes ]
n4 n4 14.007 0.0 A 0.32 0.2
h4 h4 1.008 0.0 A 0.10 0.05

[ moleculetype ]
NH4 3

[ atoms ]
1 n4 1 NH4 N  1 -0.4000 14.007
2 h4 1 NH4 H1 1  0.3500 1.008
3 h4 1 NH4 H2 1  0.3500 1.008
4 h4 1 NH4 H3 1  0.3500 1.008
5 h4 1 NH4 H4 1  0.3500 1.008
"""

NH4_GRO = """reviewed ammonium
5
    1NH4      N    1   0.100   0.100   0.100
    1NH4     H1    2   0.110   0.100   0.100
    1NH4     H2    3   0.090   0.100   0.100
    1NH4     H3    4   0.100   0.110   0.100
    1NH4     H4    5   0.100   0.090   0.100
   0.00000   0.00000   0.00000
"""


def _config(itp: Path, gro: Path, *, charge: int = 1) -> dict:
    config = load_yaml(default_config_path())
    config["environment"]["solution"] = {
        "category": "ion", "component": "NH4Cl", "amount": 150, "unit": "mM",
        "incorporation": "automatic-reviewed", "neutralize": True,
        "itp": str(itp), "gro": str(gro), "prm": None,
        "forcefield_family": "amber", "molecular_ion_charge": charge,
        "counterion": "CL", "counterion_charge": -1,
    }
    return config


def test_molecular_ion_count_and_triclinic_volume() -> None:
    assert estimate_molecular_ion_count(100.0, 150.0) == 9
    assert box_volume_nm3([2.0, 3.0, 4.0]) == pytest.approx(24.0)
    assert box_volume_nm3([2.0, 3.0, 4.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]) == pytest.approx(24.0)


def test_reviewed_ammonium_is_validated_and_staged(tmp_path: Path) -> None:
    itp, gro = tmp_path / "nh4.itp", tmp_path / "nh4.gro"
    itp.write_text(NH4_ITP, encoding="utf-8")
    gro.write_text(NH4_GRO, encoding="utf-8")
    prepared = prepare_molecular_ion(_config(itp, gro), tmp_path / "topology")
    assert prepared is not None
    assert prepared.molecule_name == "NH4"
    assert prepared.residue_name == "NH4"
    assert prepared.net_charge == pytest.approx(1.0)
    assert counterions_per_molecule(_config(itp, gro)["environment"]["solution"]) == 1


def test_declared_molecular_charge_must_match_itp(tmp_path: Path) -> None:
    itp, gro = tmp_path / "nh4.itp", tmp_path / "nh4.gro"
    itp.write_text(NH4_ITP, encoding="utf-8")
    gro.write_text(NH4_GRO, encoding="utf-8")
    with pytest.raises(ValidationError, match="topology charge"):
        prepare_molecular_ion(_config(itp, gro, charge=2), tmp_path / "topology")
