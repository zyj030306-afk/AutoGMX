from pathlib import Path

import pytest

from workflow.config import load_config, salt_definition
from workflow.errors import ConfigurationError
from workflow.system_builder import planned_bulk_ion_counts
from md_workflow import parser


def _water_gro(path: Path) -> Path:
    atoms = "".join(
        f"{1:5d}{'SOL':<5}{name:>5}{index:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n"
        for index, (name, x, y, z) in enumerate(
            (("OW", 0.0, 0.0, 0.0), ("HW1", 0.01, 0.0, 0.0), ("HW2", 0.0, 0.01, 0.0)),
            start=1,
        )
    )
    path.write_text(
        f"water\n3\n{atoms}   1.00000   1.00000   1.00000\n",
        encoding="utf-8",
    )
    return path


def test_disabled_bulk_salt_is_zero_and_named_none() -> None:
    config = {
        "environment": {
            "salt": {
                "enabled": False,
                "component": "NaCl",
                "amount_mM": 0,
                "neutralize": True,
            },
            "solution": {
                "category": "ion",
                "component": "NaCl",
                "amount": 0,
                "unit": "mM",
                "incorporation": "automatic",
            },
        }
    }
    assert salt_definition(config) == {
        "component": None,
        "amount_mM": 0.0,
        "enabled": False,
        "neutralize": True,
    }


def test_disabled_bulk_salt_rejects_nonzero_amount() -> None:
    config = {"environment": {"salt": {"enabled": False, "amount_mM": 1}}}
    with pytest.raises(ConfigurationError, match="enabled=false"):
        salt_definition(config)


def test_legacy_salt_without_enabled_preserves_nacl() -> None:
    config = {"environment": {"salt": {"component": "NaCl", "amount_mM": 150, "neutralize": True}}}
    result = salt_definition(config)
    assert result["component"] == "NaCl"
    assert result["amount_mM"] == 150.0
    assert result["enabled"] is True


def test_loading_legacy_zero_millimolar_salt_does_not_inherit_enabled_default(
    tmp_path: Path,
) -> None:
    structure = tmp_path / "input.pdb"
    structure.write_text("END\n", encoding="utf-8")
    project = tmp_path / "project.yaml"
    project.write_text(
        "project:\n"
        "  input_structure: input.pdb\n"
        "  output_directory: output\n"
        "components:\n"
        "  selected: [component_1]\n"
        "  proteins: [component_1]\n"
        "  ligands: []\n"
        "environment:\n"
        "  salt: {component: NaCl, amount_mM: 0, neutralize: true}\n",
        encoding="utf-8",
    )
    loaded = load_config(project, validation_scope="topology")
    result = salt_definition(loaded)
    assert result["enabled"] is False
    assert result["component"] is None
    assert result["amount_mM"] == 0.0


def test_zero_bulk_salt_does_not_emit_paired_salt(tmp_path: Path) -> None:
    plan = planned_bulk_ion_counts(
        coordinates=_water_gro(tmp_path / "zero.gro"),
        cation="NA",
        anion="CL",
        target_mM=0.0,
        neutralize=False,
        current_net_charge_e=0.0,
    )
    assert plan["target_pairs"] == 0
    assert plan["add_cations"] == 0
    assert plan["add_anions"] == 0


def test_zero_bulk_salt_still_allows_neutralization(tmp_path: Path) -> None:
    plan = planned_bulk_ion_counts(
        coordinates=_water_gro(tmp_path / "negative.gro"),
        cation="NA",
        anion="CL",
        target_mM=0.0,
        neutralize=True,
        current_net_charge_e=-2.0,
    )
    assert plan["target_pairs"] == 0
    assert plan["add_cations"] == 2
    assert plan["add_anions"] == 0


def test_cli_exposes_no_external_salt_switch() -> None:
    args = parser().parse_args([
        "init", "--input", "input.pdb", "--no-external-salt", "--non-interactive",
    ])
    assert args.no_external_salt is True
