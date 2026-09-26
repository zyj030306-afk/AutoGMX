from pathlib import Path

from workflow.components import Component
from workflow.config import default_config_path, load_yaml
from workflow.solvent_selection import (
    append_gromacs_command_evidence,
    compatible_water_models,
    recommend_solvent_plan,
    write_solvent_selection_report,
)


def _component(identifier: str, kind: str, residue: str) -> Component:
    return Component(
        identifier, residue, kind, "A", [residue], ["1"], [0], 1, 1,
    )


def test_forcefield_water_compatibility_table() -> None:
    assert compatible_water_models("amber14sb") == ("tip3p", "spce", "tip4p")
    assert compatible_water_models("charmm36-jul2022") == ("tip3p",)
    assert compatible_water_models("gromos54a7") == ("spc",)


def test_bulk_salt_can_coexist_with_reviewed_molecular_ion() -> None:
    config = load_yaml(default_config_path())
    config["environment"]["solution"].update({
        "component": "NH4Cl", "amount": 50, "incorporation": "automatic-reviewed",
        "molecular_ion_charge": 1, "counterion": "CL", "counterion_charge": -1,
    })
    plan = recommend_solvent_plan(config)
    assert plan["bulk_salt"]["amount_mM"] == 150
    assert plan["explicit_additive"]["component"] == "NH4Cl"
    assert any("分别计数" in item for item in plan["recommendations"])


def test_unreviewed_special_components_and_explicit_buffer_block(tmp_path: Path) -> None:
    config = load_yaml(default_config_path())
    config["environment"]["buffer"].update({
        "name": "HEPES", "concentration_mM": 20, "explicit": True,
    })
    components = [
        _component("component_1", "protein", "ALA"),
        _component("component_2", "ion", "ZN"),
        _component("component_3", "water", "HOH"),
    ]
    plan = recommend_solvent_plan(config, components)
    assert len(plan["blocking"]) >= 2
    assert any("ZN" in item for item in plan["blocking"])
    assert plan["warnings"]
    report = write_solvent_selection_report(plan, tmp_path / "solvent_selection_report.md")
    assert report.is_file()
    assert report.with_suffix(".json").is_file()


def test_report_appends_only_recorded_gromacs_commands_idempotently(tmp_path: Path) -> None:
    report = tmp_path / "solvent_selection_report.md"
    report.write_text("# report\n", encoding="utf-8")
    commands = tmp_path / "commands.log"
    commands.write_text(
        '{"command":["C:/gmx/bin/gmx.exe","solvate","-p","topol.top"]}\n'
        '{"command":["python","helper.py"]}\n',
        encoding="utf-8",
    )
    append_gromacs_command_evidence(report, commands)
    append_gromacs_command_evidence(report, commands)
    text = report.read_text(encoding="utf-8")
    assert text.count("## Recorded GROMACS commands") == 1
    assert "gmx.exe" in text
    assert "helper.py" not in text
