from workflow.solution_preflight import SolutionComponentPreflight


def assess(**updates):
    solution = dict(category="organic-solvent", component="DMSO", amount=5,
                    unit="% v/v", parameterization="acpype", smiles="CS(=O)C")
    solution.update(updates)
    return SolutionComponentPreflight.evaluate(
        solution, "amber99sb-ildn", available_tools={"obabel": True, "acpype": True, "antechamber": True})


def test_zero_amount_needs_no_topology_or_tools():
    assert assess(amount=0, smiles="", parameterization="import")["status"] == "NOT_REQUIRED"


def test_amber_auto_is_pending_generation_not_ready():
    result = assess()
    assert result["status"] == "NEEDS_PARAMETERIZATION"
    assert result["can_proceed"]


def test_missing_import_offers_auto_without_switching_source():
    result = assess(parameterization="import")
    assert result["status"] == "NEEDS_USER_CHOICE"
    assert result["parameterization_mode"] == "import"
    assert result["recommended_mode"] == "acpype"
    assert "ACPYPE/GAFF2" in result["message"]
    assert not result["can_proceed"]


def test_non_amber_auto_is_blocked():
    result = SolutionComponentPreflight.evaluate(
        dict(category="organic-solvent", component="DMSO", amount=5, parameterization="acpype"),
        "charmm36m")
    assert result["status"] == "INCOMPATIBLE_FORCEFIELD"
    assert result["error_code"] == "COSOLVENT_FORCEFIELD_INCOMPATIBLE"


def test_selected_backend_tools_are_reported_individually():
    result = SolutionComponentPreflight.evaluate(
        dict(category="organic-solvent", component="DMSO", amount=5,
             parameterization="acpype", smiles="CS(=O)C"),
        "amber14sb", available_tools={"obabel": True, "acpype": False, "antechamber": False})
    assert result["status"] == "TOOLCHAIN_MISSING"
    assert result["missing_requirements"] == ["acpype", "antechamber"]
    assert not result["can_proceed"]


def test_molecular_ion_message_is_distinct():
    result = assess(category="ion", component="NH4Cl", parameterization="import")
    assert result["category"] == "MOLECULAR_ION"
    assert "分子离子" in result["message"]
    assert "共溶剂" not in result["message"]


def test_reviewed_and_invalid_charge_share_topology_validation(tmp_path):
    from test_solvent_autoparam_v055 import _write_mock_acpype_output, _NEUTRAL_ATOMS
    _write_mock_acpype_output(tmp_path, "COS", _NEUTRAL_ATOMS)
    fields = dict(parameterization="import", itp=str(tmp_path / "COS_GMX.itp"),
                  gro=str(tmp_path / "COS_GMX.gro"), forcefield_family="amber")
    assert assess(**fields)["status"] == "READY_REVIEWED"
    _write_mock_acpype_output(tmp_path, "COS", [("C1", "c3", 1.0)])
    result = assess(**fields)
    assert result["status"] == "VALIDATION_FAILED"
    assert result["error_code"] == "COSOLVENT_CHARGE_INVALID"


def test_import_atom_count_and_multiple_residues_are_rejected(tmp_path):
    from test_solvent_autoparam_v055 import _write_mock_acpype_output, _NEUTRAL_ATOMS
    _write_mock_acpype_output(tmp_path, "COS", _NEUTRAL_ATOMS)
    gro = tmp_path / "COS_GMX.gro"
    fields = dict(parameterization="import", itp=str(tmp_path / "COS_GMX.itp"),
                  gro=str(gro), forcefield_family="amber")
    lines = gro.read_text().splitlines()
    lines[3] = "    2" + lines[3][5:]
    gro.write_text("\n".join(lines) + "\n")
    assert assess(**fields)["status"] == "VALIDATION_FAILED"
    lines[1] = "2"
    del lines[4]
    gro.write_text("\n".join(lines) + "\n")
    assert assess(**fields)["status"] == "VALIDATION_FAILED"
